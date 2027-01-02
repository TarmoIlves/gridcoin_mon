"""Wallet Safety Alerts & Desktop Notification tracker (100% Python stdlib).

Evaluates live node snapshots against safety & operational rules with strict
baseline initialization (no false alarms on startup) and per-rule cooldowns
so desktop notifications never spam.

Supported alerts:
  1. `fully_unlocked`   (critical) — encrypted wallet left fully Unlocked (not Staking Only)
  2. `mandatory_upgrade`(critical) — MANDATORY Gridcoin daemon hard-fork upgrade required
  3. `node_offline`     (critical) — node unreachable / transitioned online -> offline
  4. `beacon_expiring`  (warn/crit)— active beacon < 14 days remaining (or expired)
  5. `zero_peers`       (warn)     — online node has 0 P2P connections
  6. `sync_stalled`     (warn)     — block height stalled while syncing or > 30 min idle
  7. `pending_threshold`(info)     — pending research reward >= configured GRC threshold
  8. `new_stake`        (ok/event) — newly minted stake detected since previous poll
"""

import time

BEACON_LIFETIME_DAYS = 180.0
BEACON_WARN_DAYS = 14.0
SYNC_STALL_SYNCING_SEC = 1200.0  # 20 min without block progress while syncing
SYNC_STALL_IDLE_SEC = 2400.0     # 40 min without any new block while supposedly synced

DEFAULT_ALERT_CONFIG = {
    "alerts_desktop_notifications": True,
    "alert_fully_unlocked": True,
    "alert_beacon_expiring": True,
    "alert_new_stake": True,
    "alert_pending_research": True,
    "alert_pending_threshold": 500.0,
    "alert_zero_peers": True,
    "alert_node_offline": True,
    "alert_sync_stalled": True,
}

# Cooldown (seconds) between repeated desktop notifications for the same (node, rule)
_RULE_COOLDOWN_SEC = {
    "fully_unlocked": 900.0,      # 15 min reminder if still fully unlocked
    "mandatory_upgrade": 21600.0, # 6 hours
    "node_offline": 600.0,        # 10 min
    "beacon_expiring": 21600.0,   # 6 hours
    "zero_peers": 900.0,          # 15 min
    "sync_stalled": 1800.0,       # 30 min
    "pending_threshold": 14400.0, # 4 hours
    "new_stake": 15.0,            # per-stake event
}

_SEV_ORDER = {"critical": 0, "warn": 1, "info": 2, "ok": 3}


def alert_node_key(node_cfg):
    host = str((node_cfg or {}).get("host") or "127.0.0.1").strip().lower()
    port = int((node_cfg or {}).get("rpc_port") or 15715)
    net = str((node_cfg or {}).get("network") or "mainnet").strip().lower()
    return f"{host}:{port}:{net}"


def compute_beacon_days_left(summary):
    """Return estimated days remaining before beacon expires (or None if N/A)."""
    if not isinstance(summary, dict):
        return None
    direct = summary.get("beacon_days_left")
    if isinstance(direct, (int, float)):
        return round(float(direct), 1)
    age = summary.get("beacon_age")
    if isinstance(age, (int, float)) and age > 0:
        # Gridcoin `age` in beaconstatus is seconds (e.g. > 1000) or days if small
        age_days = (float(age) / 86400.0) if float(age) > 365.0 else float(age)
        return round(BEACON_LIFETIME_DAYS - age_days, 1)
    return None


class AlertTracker:
    """Stateful per-node alert evaluator with baseline seeding and cooldown hysteresis."""

    def __init__(self):
        self._node_state = {}  # node_key -> dict
        self._last_notif = {}  # (node_key, rule_id) -> unix ts

    def reset_node(self, node_cfg):
        nkey = alert_node_key(node_cfg)
        self._node_state.pop(nkey, None)

    def _can_notify(self, nkey, rule_id, now):
        cd = _RULE_COOLDOWN_SEC.get(rule_id, 900.0)
        last = self._last_notif.get((nkey, rule_id), 0.0)
        if (now - last) >= cd:
            self._last_notif[(nkey, rule_id)] = now
            return True
        return False

    def evaluate(
        self,
        node_cfg,
        cfg,
        online,
        summary=None,
        txs=None,
        daemon_update_info=None,
        now_ts=None,
    ):
        """Evaluate current node snapshot.

        Returns `(active_alerts, desktop_notifications)` where:
          - `active_alerts`: sorted list of active alert dicts `{id, severity, title, message, action}`
          - `desktop_notifications`: list of newly triggered `{id, severity, title, body}` to push
        """
        now = float(now_ts if now_ts is not None else time.time())
        c = dict(DEFAULT_ALERT_CONFIG)
        if isinstance(cfg, dict):
            c.update({k: cfg[k] for k in DEFAULT_ALERT_CONFIG if k in cfg})

        nkey = alert_node_key(node_cfg)
        node_name = str((node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node")
        prev = self._node_state.get(nkey)
        is_first = prev is None
        if prev is None:
            prev = {
                "was_online": bool(online),
                "last_blocks": int((summary or {}).get("blocks") or 0),
                "last_block_ts": now,
                "last_txcount": int((summary or {}).get("txcount") or 0),
                "last_stake_bal": float((summary or {}).get("stake") or 0.0),
                "last_immature_bal": float((summary or {}).get("immature") or 0.0),
                "seen_stake_txids": set(),
            }
            self._node_state[nkey] = prev

        active = []
        notifs = []
        desktop_ok = bool(c.get("alerts_desktop_notifications", True))

        def _add_alert(rule_id, severity, title, message, action="", notify=True):
            active.append({
                "id": rule_id,
                "severity": severity,
                "title": title,
                "message": message,
                "action": action,
            })
            if notify and desktop_ok and self._can_notify(nkey, rule_id, now):
                notifs.append({
                    "id": rule_id,
                    "severity": severity,
                    "title": f"{node_name}: {title}",
                    "body": message,
                })

        # 1. Node Offline
        if not online:
            if c.get("alert_node_offline", True):
                # Notify on online -> offline transition (not on initial cold boot if already offline)
                should_notify = (not is_first) and prev.get("was_online", False)
                _add_alert(
                    "node_offline",
                    "critical",
                    "Node Offline",
                    f"{node_name} is unreachable.",
                    notify=should_notify,
                )
            prev["was_online"] = False
            return active, notifs

        prev["was_online"] = True
        s = summary if isinstance(summary, dict) else {}
        unit = "tGRC" if s.get("is_testnet") else "GRC"

        # 2. Wallet left fully UNLOCKED (critical security alert — only when scope is confirmed full!)
        if (
            c.get("alert_fully_unlocked", True)
            and s.get("lock_state") == "unlocked"
            and s.get("lock_scope_known", True)
        ):
            _add_alert(
                "fully_unlocked",
                "critical",
                "Wallet Fully Unlocked",
                "Wallet is fully unlocked (can spend funds) instead of Staking Only! Lock or switch to Staking Only.",
                action="lock_wallet",
                notify=True,
            )

        # 3. MANDATORY daemon upgrade
        if isinstance(daemon_update_info, dict) and daemon_update_info.get("status") == "mandatory_update":
            latest_v = daemon_update_info.get("latest_version") or "latest"
            _add_alert(
                "mandatory_upgrade",
                "critical",
                "MANDATORY Daemon Upgrade",
                f"Gridcoin daemon upgrade to v{latest_v} is MANDATORY to avoid hard-fork divergence.",
                action="daemon_info",
                notify=True,
            )

        # 4. Beacon expiring (< 14 days)
        if c.get("alert_beacon_expiring", True):
            b_stat = str(s.get("beacon_status") or "").lower()
            days_left = compute_beacon_days_left(s)
            if days_left is not None and days_left < BEACON_WARN_DAYS:
                sev = "critical" if days_left <= 3.0 else "warn"
                msg = (
                    f"Beacon expired ({days_left:.1f}d) — renew immediately!"
                    if days_left <= 0
                    else f"Beacon expires in {days_left:.1f} days — renew before expiry."
                )
                _add_alert("beacon_expiring", sev, "Beacon Expiring", msg, action="beacon", notify=True)
            elif "expired" in b_stat:
                _add_alert(
                    "beacon_expiring",
                    "critical",
                    "Beacon Expired",
                    "Research beacon has expired — advertise a new beacon.",
                    action="beacon",
                    notify=True,
                )

        # 5. Zero peers
        conns = int(s.get("connections") or 0)
        if c.get("alert_zero_peers", True) and conns == 0:
            _add_alert(
                "zero_peers",
                "warn",
                "0 Peers Connected",
                "Node has 0 P2P peers — check network/firewall or add peers.",
                notify=(not is_first),
            )

        # 6. Sync / Block height stalled
        blocks = int(s.get("blocks") or 0)
        if blocks > prev["last_blocks"]:
            prev["last_blocks"] = blocks
            prev["last_block_ts"] = now
        elif c.get("alert_sync_stalled", True) and blocks > 0:
            stall_sec = now - prev["last_block_ts"]
            limit = SYNC_STALL_SYNCING_SEC if s.get("syncing") else SYNC_STALL_IDLE_SEC
            if stall_sec >= limit:
                mins = int(stall_sec // 60)
                _add_alert(
                    "sync_stalled",
                    "warn",
                    "Sync Stalled",
                    f"Block height ({blocks:,}) has not advanced for {mins} min.",
                    notify=True,
                )

        # 7. Pending research reward above threshold
        if c.get("alert_pending_research", True):
            try:
                pend_thresh = float(c.get("alert_pending_threshold") or 0.0)
            except (TypeError, ValueError):
                pend_thresh = 0.0
            pend_val = float(s.get("pending_reward") or 0.0)
            if pend_thresh > 0.0 and pend_val >= pend_thresh:
                _add_alert(
                    "pending_threshold",
                    "info",
                    "Pending Research Ready",
                    f"Pending research reward reached {pend_val:,.2f} {unit} (threshold {pend_thresh:,.0f} {unit}).",
                    notify=True,
                )

        # 8. New stake earned (event notification — baseline seeded on first poll)
        stake_txs = [
            tx for tx in (txs or [])
            if isinstance(tx, dict)
            and tx.get("type") in ("Staked", "Immature")
            and int(tx.get("confirmations") or 0) >= 0
            and tx.get("txid")
        ]
        cur_stake_ids = {str(tx["txid"]) for tx in stake_txs}
        txcount = int(s.get("txcount") or 0)
        stake_bal = float(s.get("stake") or 0.0)
        imm_bal = float(s.get("immature") or 0.0)

        if is_first:
            prev["seen_stake_txids"] = set(cur_stake_ids)
        else:
            new_ids = cur_stake_ids - prev["seen_stake_txids"]
            stake_detected_msg = ""
            if new_ids:
                newest = next((tx for tx in stake_txs if str(tx["txid"]) in new_ids), None)
                amt = float((newest or {}).get("amount") or 0.0)
                stake_detected_msg = (
                    f"Staked +{amt:,.2f} {unit}!" if amt > 0 else "New stake transaction detected!"
                )
            elif txcount > prev["last_txcount"] and (
                stake_bal > prev["last_stake_bal"] + 0.01 or imm_bal > prev["last_immature_bal"] + 0.01
            ):
                stake_detected_msg = "New stake minted on-chain!"

            prev["seen_stake_txids"].update(cur_stake_ids)
            if len(prev["seen_stake_txids"]) > 500:
                prev["seen_stake_txids"] = set(cur_stake_ids)

            if stake_detected_msg and c.get("alert_new_stake", True) and desktop_ok:
                if self._can_notify(nkey, "new_stake", now):
                    notifs.append({
                        "id": "new_stake",
                        "severity": "ok",
                        "title": f"{node_name}: New Stake Earned",
                        "body": stake_detected_msg,
                    })

        prev["last_txcount"] = txcount
        prev["last_stake_bal"] = stake_bal
        prev["last_immature_bal"] = imm_bal

        active.sort(key=lambda a: _SEV_ORDER.get(a["severity"], 9))
        return active, notifs


def format_alert_banner(active_alerts):
    """Build concise banner `(severity, text, primary_action)` from active alerts list."""
    if not active_alerts:
        return None
    top = active_alerts[0]
    extra = f" (+{len(active_alerts) - 1} more)" if len(active_alerts) > 1 else ""
    prefix = "⚠" if top["severity"] in ("critical", "warn") else "ℹ"
    return {
        "id": top["id"],
        "severity": top["severity"],
        "text": f"{prefix} {top['title']}: {top['message']}{extra}",
        "action": top.get("action") or "",
        "count": len(active_alerts),
    }


def alerts_summary_badge(active_alerts):
    """Return short badge for Fleet table (e.g. '2!' or '1w' or 'OK')."""
    if not active_alerts:
        return "OK"
    crits = sum(1 for a in active_alerts if a.get("severity") == "critical")
    warns = sum(1 for a in active_alerts if a.get("severity") == "warn")
    if crits:
        return f"{crits}!{f' {warns}w' if warns else ''}"
    if warns:
        return f"{warns}w"
    return f"{len(active_alerts)}i"
