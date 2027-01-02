"""Research operations (MRC, Side-Staking) and Node/Peer management RPC helpers.

Security invariants:
  - Strictly uses gridcoin_rpc.rpc_call (loopback or encrypted OpenSSH tunnel only).
  - All error strings are scrubbed with redact_secrets().
  - Destructive/stateful calls (createmrcrequest, stop, setban, disconnectnode) are
    intended to be invoked only after explicit user confirmation in GTK 4 / TUI.
"""

import re
import time

from core import gridcoin_rpc, ssh_tunnel
from core.config_manager import redact_secrets


def _safe_err(exc):
    return redact_secrets(str(exc))


def _strip_addr_port(addr):
    """Extract IP/host from 'ip:port' or '[ipv6]:port' for `setban`."""
    s = str(addr or "").strip()
    if not s:
        return ""
    if s.startswith("["):
        m = re.match(r"^\[([^\]]+)\](?::\d+)?$", s)
        return m.group(1) if m else s.strip("[]")
    # IPv4:port or hostname:port (single colon, no slash for CIDR)
    if s.count(":") == 1 and "/" not in s:
        return s.split(":", 1)[0].strip()
    return s


# ---------------------------------------------------------------------------
# Manual Reward Claim (MRC)
# ---------------------------------------------------------------------------

MRC_MIN_INTERVAL_DAYS = 14.0
MRC_BASE_FEE_PCT = 40.0
MRC_FOUNDATION_SHARE = 0.80
MRC_STAKER_SHARE = 0.20


def normalize_mrc_info(raw):
    """Normalize `getmrcinfo` output (real Gridcoin 5.5 summary schema + legacy queue shapes)."""
    base = {
        "available": False,
        "queue_count": 0,
        "pending_reward": 0.0,
        "min_fee": 0.0,
        "last_block_mrc_count": 0,
        "requests": [],
        # Real Gridcoin 5.4/5.5 `getmrcinfo` aggregate stats
        "total_mrcs_paid": 0,
        "total_mrcs_fee_boosted": 0,
        "total_research_rewards": 0.0,
        "total_foundation_fees": 0.0,
        "total_staker_fees": 0.0,
        "total_net_paid": 0.0,
        "total_min_fees": 0.0,
        "total_fee_boost": 0.0,
        "avg_fee_pct": 0.0,
        "raw": None,
    }
    if raw is None:
        return base

    if isinstance(raw, list):
        reqs = [r for r in raw if isinstance(r, dict)]
        tot_rew = sum(float(r.get("research_reward") or r.get("reward") or 0.0) for r in reqs)
        tot_fee = sum(float(r.get("fee") or r.get("minimum_fee") or 0.0) for r in reqs)
        out = dict(base)
        out.update({
            "available": True,
            "queue_count": len(reqs),
            "pending_reward": round(tot_rew, 8),
            "min_fee": round(tot_fee, 8),
            "requests": reqs,
            "raw": raw,
        })
        return out

    if isinstance(raw, dict):
        if raw.get("error"):
            out = dict(base)
            out["raw"] = raw
            return out
        reqs = []
        for key in ("requests", "mrc_requests", "queue", "pending", "mrc_details", "details"):
            val = raw.get(key)
            if isinstance(val, list):
                reqs = [r for r in val if isinstance(r, dict)]
                break

        def _num(*keys):
            for k in keys:
                v = raw.get(k)
                if v is not None and v != "":
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        continue
            return 0.0

        def _int(*keys):
            for k in keys:
                v = raw.get(k)
                if v is not None and v != "":
                    try:
                        return int(float(v))
                    except (TypeError, ValueError):
                        continue
            return 0

        q_cnt = _int("number_of_requests", "queue_count", "mrcs_in_queue", "count") or len(reqs)
        paid_cnt = _int("total_mrcs_paid")
        boosted_cnt = _int("total_mrcs_fee_boosted")
        tot_rew = _num("mrc_total_research_rewards")
        tot_found = _num("mrc_total_foundation_fees")
        tot_staker = _num("mrc_total_staker_fees")
        tot_net = _num("mrc_total_net_paid_to_researchers")
        tot_min_fee = _num("mrc_total_calculated_minimum_fees")
        tot_boost = _num("mrc_total_fee_boost")
        tot_fees = tot_found + tot_staker if (tot_found or tot_staker) else (tot_min_fee + tot_boost)
        avg_fee_pct = round((tot_fees / tot_rew) * 100.0, 2) if tot_rew > 0 else 0.0

        out = dict(base)
        out.update({
            "available": True,
            "queue_count": q_cnt,
            "pending_reward": _num("research_reward", "research_subsidy", "pending_reward", "accrual", "total_research_reward"),
            "min_fee": _num("minimum_fee", "min_fee", "calculated_minimum_fee", "fee"),
            "last_block_mrc_count": _int("last_block_mrc_count"),
            "requests": reqs,
            "total_mrcs_paid": paid_cnt,
            "total_mrcs_fee_boosted": boosted_cnt,
            "total_research_rewards": round(tot_rew, 8),
            "total_foundation_fees": round(tot_found, 8),
            "total_staker_fees": round(tot_staker, 8),
            "total_net_paid": round(tot_net, 8),
            "total_min_fees": round(tot_min_fee, 8),
            "total_fee_boost": round(tot_boost, 8),
            "avg_fee_pct": avg_fee_pct,
            "raw": raw,
        })
        return out

    out = dict(base)
    out["available"] = True
    out["raw"] = raw
    return out


def compute_mrc_fee_schedule(
    pending_reward,
    accrual_days,
    magnitude=0.0,
    magnitude_unit=0.25,
    custom_fee=None,
    wait_horizons=(7, 14, 30, 60, 90, 180),
):
    """Pure GridcoinStats-style MRC fee, loss & wait-savings calculator.

    Official Gridcoin MRC fee formula (v5.4+):
      - t < 14 days  -> locked / 100% fee (ineligible for MRC)
      - t >= 14 days -> min_fee_pct = 40% * (14 / t)
      - Fee split    -> 80% Gridcoin Foundation / 20% Block Staker
    """
    pend = max(0.0, float(pending_reward or 0.0))
    age = max(0.0, float(accrual_days or 0.0))
    mag = max(0.0, float(magnitude or 0.0))
    mag_u = float(magnitude_unit or 0.25)
    if mag_u <= 0:
        mag_u = 0.25
    daily_grc = round(mag * mag_u, 6)

    c_fee = None
    if custom_fee is not None and str(custom_fee).strip() != "":
        try:
            cf = float(custom_fee)
            if cf >= 0:
                c_fee = cf
        except (TypeError, ValueError):
            c_fee = None

    def _eval_point(label, wait_days, is_today=False):
        t_days = age + float(wait_days)
        est_pend = round(pend + daily_grc * float(wait_days), 8)
        eligible = t_days >= MRC_MIN_INTERVAL_DAYS - 1e-9
        if not eligible:
            min_pct = 100.0
            min_fee = est_pend
            eff_fee = est_pend
            eff_pct = 100.0
            net = 0.0
        else:
            min_pct = min(100.0, MRC_BASE_FEE_PCT * (MRC_MIN_INTERVAL_DAYS / t_days))
            min_fee = round(est_pend * (min_pct / 100.0), 8)
            eff_fee = min_fee
            if is_today and c_fee is not None and c_fee > min_fee:
                eff_fee = min(est_pend, round(c_fee, 8))
            eff_pct = (eff_fee / est_pend * 100.0) if est_pend > 0 else min_pct
            net = round(max(0.0, est_pend - eff_fee), 8)
        found_fee = round(eff_fee * MRC_FOUNDATION_SHARE, 8)
        staker_fee = round(max(0.0, eff_fee - found_fee), 8)
        work_days_lost = round(eff_fee / daily_grc, 2) if daily_grc > 0 else None
        return {
            "label": label,
            "wait_days": int(round(wait_days)),
            "age_days": round(t_days, 1),
            "eligible": eligible,
            "est_pending": est_pend,
            "min_fee_pct": round(min_pct, 2),
            "fee_pct": round(eff_pct, 2),
            "min_fee_grc": round(min_fee, 8),
            "fee_grc": round(eff_fee, 8),
            "foundation_fee": found_fee,
            "staker_fee": staker_fee,
            "net_grc": net,
            "keep_pct": round(max(0.0, 100.0 - eff_pct), 2),
            "work_days_lost": work_days_lost,
            "fee_pct_drop": 0.0,
            "saved_on_current_grc": 0.0,
            "is_today": is_today,
        }

    today = _eval_point("Now", 0, is_today=True)
    eligible_now = today["eligible"]
    days_until_eligible = 0.0 if eligible_now else round(max(0.0, MRC_MIN_INTERVAL_DAYS - age), 1)

    schedule = [today]
    seen_waits = {0}
    if not eligible_now:
        unlock_wait = max(1, int(-(-(MRC_MIN_INTERVAL_DAYS - age) // 1)))
        seen_waits.add(unlock_wait)
        schedule.append(_eval_point(f"+{unlock_wait}d (Unlock)", unlock_wait, is_today=False))

    for w in wait_horizons:
        wi = int(w)
        if wi <= 0 or wi in seen_waits:
            continue
        seen_waits.add(wi)
        schedule.append(_eval_point(f"+{wi}d", wi, is_today=False))
    schedule.sort(key=lambda r: r["wait_days"])

    # Baseline for wait-savings comparison: Today if eligible, else Day-14 Unlock (40%)
    baseline_pct = today["fee_pct"] if eligible_now else MRC_BASE_FEE_PCT
    for row in schedule:
        if not row["eligible"]:
            row["fee_pct_drop"] = 0.0
            row["saved_on_current_grc"] = 0.0
        else:
            drop = round(baseline_pct - row["fee_pct"], 2)
            row["fee_pct_drop"] = drop
            row["saved_on_current_grc"] = round(max(0.0, pend * (drop / 100.0)), 4)

    return {
        "pending_reward": round(pend, 8),
        "accrual_days": round(age, 1),
        "magnitude": round(mag, 2),
        "magnitude_unit": round(mag_u, 6),
        "daily_grc": daily_grc,
        "eligible_now": eligible_now,
        "days_until_eligible": days_until_eligible,
        "baseline_label": "Now" if eligible_now else "Day 14 Unlock",
        "today": today,
        "schedule": schedule,
    }


def get_mrc_info(node_cfg, detailed=False, cpid=None, low_height=None, high_height=None, timeout=12.0):
    """Fetch `getmrcinfo` (optionally bounded by `low_height`/`high_height` to avoid full V12 chain scans)."""
    params = []
    if low_height is not None or high_height is not None:
        params = [bool(detailed), str(cpid) if cpid is not None else ""]
        params.append(int(low_height) if low_height is not None else 0)
        if high_height is not None:
            params.append(int(high_height))
    elif cpid is not None:
        params = [bool(detailed), str(cpid)]
    elif detailed:
        params = [True]
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "getmrcinfo", params, timeout=timeout)
        info = normalize_mrc_info(raw)
        return info, ""
    except Exception as exc:
        return normalize_mrc_info(None), _safe_err(exc)


def fetch_recent_mrc_stats(node_cfg, cpid="", lookback_days=7, timeout=15.0):
    """Opt-in bounded `getmrcinfo` scan over only the last `lookback_days` (~960 blocks/day)."""
    days = max(1, min(30, int(lookback_days or 7)))
    try:
        tip = int(float(gridcoin_rpc.rpc_call(node_cfg, "getblockcount", [], timeout=8.0) or 0))
    except Exception as exc:
        return normalize_mrc_info(None), 0, _safe_err(exc)
    low_h = max(1, tip - days * 960)
    info, err = get_mrc_info(node_cfg, detailed=False, cpid=cpid, low_height=low_h, high_height=tip, timeout=timeout)
    return info, low_h, err


def _extract_last_payout_ts(txs_raw, mrc_raw, mag_d, now_ts=None):
    """Find the most recent research reward payout (stake or MRC) Unix timestamp & source label.

    Gridcoin's MRC 14-day timer and `40% * (14 / t)` fee decay measure `t` from the researcher's
    last reward payout (regular PoS+Research stake or previous MRC).
    """
    now = int(now_ts) if now_ts is not None else int(time.time())
    best_ts = 0
    best_src = ""

    def _consider(ts_val, src):
        nonlocal best_ts, best_src
        try:
            iv = int(float(ts_val))
        except (TypeError, ValueError):
            return
        if 1_300_000_000 <= iv <= now + 86400 and iv > best_ts:
            best_ts = iv
            best_src = src

    # 1. Wallet transactions (`listtransactions`): stakes (`generate`/`immature`) & MRC payouts
    for tx in (txs_raw if isinstance(txs_raw, list) else []):
        if not isinstance(tx, dict):
            continue
        cat = str(tx.get("category") or "").strip().lower()
        if cat == "orphan":
            continue
        conf = tx.get("confirmations")
        try:
            if conf is not None and int(conf) < 0:
                continue
        except (TypeError, ValueError):
            pass
        tx_ts = tx.get("blocktime") or tx.get("time") or tx.get("timereceived") or 0
        try:
            r_sub = float(tx.get("research_subsidy") or 0.0)
        except (TypeError, ValueError):
            r_sub = 0.0
        lbl_low = f"{tx.get('label') or ''} {tx.get('comment') or ''} {tx.get('txtype') or ''}".lower()
        if cat in ("generate", "immature"):
            _consider(tx_ts, "last wallet stake")
        elif r_sub > 0.0 or "mrc" in lbl_low:
            _consider(tx_ts, "last wallet MRC payout")

    # 2. Detailed `getmrcinfo true` records (if present)
    def _scan_mrc(obj, depth=0):
        if depth > 3:
            return
        if isinstance(obj, list):
            for it in obj:
                _scan_mrc(it, depth + 1)
        elif isinstance(obj, dict):
            for tk in ("timestamp", "block_time", "blocktime", "time"):
                if tk in obj and obj.get(tk):
                    _consider(obj[tk], "last MRC (getmrcinfo)")
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _scan_mrc(v, depth + 1)

    if isinstance(mrc_raw, (dict, list)):
        _scan_mrc(mrc_raw)

    # 3. `magnitude` RPC explicit last payment timestamp (if present)
    if isinstance(mag_d, dict):
        for k, v in mag_d.items():
            kl = str(k).lower()
            if ("last" in kl and ("time" in kl or "payment" in kl or "reward" in kl)) and v:
                _consider(v, "magnitude RPC")

    return best_ts, best_src


def fetch_mrc_dashboard(node_cfg, summary=None, timeout=10.0):
    """Fetch instant in-memory pending reward, magnitude & last stake/MRC time (zero chain scan, works locked!).

    IMPORTANT: Never calls unbounded `getmrcinfo` automatically because scanning from V12 to chain tip
    walks ~1.5M blocks on disk and can freeze low-RAM / HDD daemons.
    """
    calls = [
        ("getmininginfo", []),
        ("getstakinginfo", []),
        ("listtransactions", ["*", 250, 0, True]),
        ("magnitude", []),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, _safe_err(exc)

    mi_raw, _ = res.get(0, (None, None))
    si_raw, _ = res.get(1, (None, None))
    txs_raw, _ = res.get(2, (None, None))
    mag_raw, _ = res.get(3, (None, None))

    my_info = normalize_mrc_info(None)
    net_info = normalize_mrc_info(None)

    mi = mi_raw if isinstance(mi_raw, dict) else {}
    si = si_raw if isinstance(si_raw, dict) else {}
    if isinstance(mag_raw, list) and mag_raw and isinstance(mag_raw[0], dict):
        mag_d = mag_raw[0]
    elif isinstance(mag_raw, dict):
        mag_d = mag_raw
    else:
        mag_d = {}
    mag_ci = {str(k).strip().lower(): v for k, v in mag_d.items()}
    summ = summary if isinstance(summary, dict) else {}

    def _pick_positive(*vals):
        for v in vals:
            if v is not None and v != "":
                try:
                    fv = float(v)
                    if fv > 0.0:
                        return fv
                except (TypeError, ValueError):
                    continue
        return 0.0

    mag_u = _pick_positive(
        mag_ci.get("current magnitude unit"),
        mag_ci.get("magnitude unit"),
        mi.get("Magnitude Unit"),
        mi.get("magnitude_unit"),
        mi.get("current_magnitude_unit"),
    ) or 0.25
    mag_val = _pick_positive(
        mag_ci.get("magnitude (last superblock)"),
        mag_ci.get("current magnitude"),
        mag_ci.get("magnitude"),
        si.get("current_magnitude"),
        mi.get("current_magnitude"),
        si.get("magnitude"),
        mi.get("magnitude"),
        summ.get("magnitude"),
    )
    pending = _pick_positive(
        mag_ci.get("owed"),
        mag_ci.get("pending reward"),
        mag_ci.get("accrual"),
        si.get("BoincRewardPending"),
        mi.get("BoincRewardPending"),
        si.get("pending_reward"),
        mi.get("pending_reward"),
        mi.get("PendingReward"),
        si.get("research_subsidy"),
        summ.get("pending_reward"),
    )

    now = int(time.time())
    last_payout_ts, last_payout_src = _extract_last_payout_ts(txs_raw, None, mag_d, now_ts=now)
    last_payout_utc = gridcoin_rpc.fmt_timestamp(last_payout_ts) if last_payout_ts > 0 else ""

    accrual_days = 0.0
    accrual_source = ""
    if last_payout_ts > 0:
        days_from_ts = round(max(0.0, (now - last_payout_ts) / 86400.0), 1)
        if days_from_ts > 0.0:
            accrual_days = days_from_ts
            accrual_source = f"{last_payout_src} ({last_payout_utc})"
        else:
            last_payout_utc = ""
    if accrual_days <= 0.0:
        rpc_days = _pick_positive(
            mag_ci.get("accrual days"),
            mag_ci.get("accrual_days"),
            mi.get("accrual_days"),
        )
        if rpc_days > 0.0:
            accrual_days = round(rpc_days, 1)
            accrual_source = "magnitude RPC"
    if accrual_days <= 0.0 and pending > 0.0 and mag_val > 0.0 and mag_u > 0.0:
        accrual_days = round(pending / (mag_val * mag_u), 1)
        accrual_source = "estimated (pending / daily)"
    elif accrual_days <= 0.0:
        accrual_source = "default (enter days since last payout)"

    calc = compute_mrc_fee_schedule(
        pending_reward=pending,
        accrual_days=accrual_days,
        magnitude=mag_val,
        magnitude_unit=mag_u,
    )
    return {
        "wallet_mrc": my_info,
        "network_mrc": net_info,
        "wallet_mrc_err": "",
        "network_mrc_err": "",
        "last_payout_ts": last_payout_ts,
        "last_payout_utc": last_payout_utc,
        "last_payout_source": last_payout_src,
        "accrual_source": accrual_source,
        "calc": calc,
        "raw": {
            "getmininginfo": mi,
            "getstakinginfo": si,
            "magnitude": mag_d,
            "detected_last_payout": {"timestamp": last_payout_ts, "utc": last_payout_utc, "source": last_payout_src},
        },
    }, ""


def create_mrc_request(node_cfg, fee=None, dry_run=False, force=False, timeout=12.0):
    """Submit (or dry-run) a Manual Reward Claim via `createmrcrequest [dry_run] [force] [fee]`."""
    params = []
    if fee is not None and str(fee).strip() != "":
        try:
            fval = float(fee)
        except (TypeError, ValueError):
            return False, "MRC fee must be a valid number."
        if fval < 0:
            return False, "MRC fee cannot be negative."
        # Official Gridcoin 5.4/5.5 signature: createmrcrequest ( dry_run force fee )
        params = [bool(dry_run), bool(force), round(fval, 8)]
    elif force:
        params = [bool(dry_run), True]
    elif dry_run:
        params = [True]
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "createmrcrequest", params, timeout=timeout)
        return True, res
    except Exception as exc:
        return False, _safe_err(exc)


# ---------------------------------------------------------------------------
# Side-Staking (`listsidestakes` with `getstakinginfo` fallback)
# ---------------------------------------------------------------------------

def normalize_sidestakes(raw):
    """Normalize `listsidestakes` (list or dict) into a uniform list of dicts."""
    out = []

    def _add_entry(item, default_kind="Local"):
        if not isinstance(item, dict):
            return
        addr = str(item.get("address") or item.get("Address") or "").strip()
        if not addr:
            return
        alloc_raw = (
            item.get("allocation")
            if item.get("allocation") is not None
            else item.get("allocation_pct")
            if item.get("allocation_pct") is not None
            else item.get("percentage")
            if item.get("percentage") is not None
            else 0.0
        )
        try:
            alloc = float(alloc_raw)
        except (TypeError, ValueError):
            alloc = 0.0
        # Gridcoin stores allocations either as 0..100 or 0..1 fraction depending on RPC
        if 0.0 < alloc <= 1.0 and item.get("allocation") is not None and "pct" not in str(item):
            # Only upscale if explicitly fractional like 0.05; 1.0 could be 1% so only < 1.0
            if alloc < 1.0:
                alloc = round(alloc * 100.0, 4)
        mandatory = bool(item.get("mandatory")) or (
            str(item.get("type") or default_kind).strip().lower() == "mandatory"
        )
        status = str(item.get("status") or ("Active" if item.get("active", True) else "Inactive"))
        out.append({
            "address": addr,
            "allocation_pct": round(alloc, 4),
            "description": str(item.get("description") or item.get("label") or "").strip(),
            "status": status,
            "mandatory": mandatory,
            "kind": "Mandatory" if mandatory else "Local",
            "raw": item,
        })

    if isinstance(raw, list):
        for entry in raw:
            _add_entry(entry)
    elif isinstance(raw, dict):
        if "address" in raw or "Address" in raw:
            _add_entry(raw)
        else:
            for section_key, val in raw.items():
                kind = "Mandatory" if "mandat" in str(section_key).lower() else "Local"
                if isinstance(val, list):
                    for entry in val:
                        _add_entry(entry, default_kind=kind)
                elif isinstance(val, dict):
                    _add_entry(val, default_kind=kind)

    out.sort(key=lambda s: (0 if s["mandatory"] else 1, -s["allocation_pct"], s["address"]))
    return out


def get_sidestakes(node_cfg, timeout=8.0):
    """Fetch active local & mandatory sidestakes (`listsidestakes`, fallback `getstakinginfo`)."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listsidestakes", ["all"], timeout=timeout)
        return normalize_sidestakes(raw), ""
    except Exception:
        pass
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listsidestakes", [], timeout=timeout)
        return normalize_sidestakes(raw), ""
    except Exception as exc_list:
        try:
            si = gridcoin_rpc.rpc_call(node_cfg, "getstakinginfo", [], timeout=timeout)
            if isinstance(si, dict):
                ss = si.get("sidestaking") or si.get("sidestakes") or []
                if ss:
                    return normalize_sidestakes(ss), ""
                return [], ""
        except Exception:
            pass
        return [], _safe_err(exc_list)


# ---------------------------------------------------------------------------
# Peer Management (`addnode`, `disconnectnode`, `setban`, `listbanned`)
# ---------------------------------------------------------------------------

def add_peer_node(node_cfg, addr, command="onetry", timeout=8.0):
    """Invoke `addnode <addr> <add|remove|onetry>`."""
    target = str(addr or "").strip()
    if not target:
        return False, "Peer address (host or host:port) cannot be empty."
    cmd = str(command or "onetry").strip().lower()
    if cmd not in ("add", "remove", "onetry"):
        return False, f"Invalid addnode command: {cmd} (expected add, remove, or onetry)."
    try:
        gridcoin_rpc.rpc_call(node_cfg, "addnode", [target, cmd], timeout=timeout)
        verb = {"onetry": "Connection attempt sent to", "add": "Added persistent peer", "remove": "Removed peer"}[cmd]
        return True, f"{verb} {target}."
    except Exception as exc:
        return False, _safe_err(exc)


def disconnect_peer(node_cfg, addr_or_id, timeout=8.0):
    """Disconnect a connected peer via `disconnectnode` (by address string or peer ID)."""
    if addr_or_id is None or str(addr_or_id).strip() == "":
        return False, "Peer address or ID is required."
    if isinstance(addr_or_id, int):
        params = ["", addr_or_id]
        label = f"peer #{addr_or_id}"
    else:
        s = str(addr_or_id).strip()
        params = [s]
        label = s
    try:
        gridcoin_rpc.rpc_call(node_cfg, "disconnectnode", params, timeout=timeout)
        return True, f"Disconnected {label}."
    except Exception as exc:
        return False, _safe_err(exc)


def ban_peer(node_cfg, addr_or_subnet, duration_sec=86400, timeout=8.0):
    """Ban an IP or subnet via `setban <subnet> add <bantime>` (strips :port automatically)."""
    target = _strip_addr_port(addr_or_subnet)
    if not target:
        return False, "IP address or subnet cannot be empty."
    try:
        secs = max(60, int(duration_sec))
    except (TypeError, ValueError):
        return False, "Ban duration must be an integer (seconds)."
    try:
        gridcoin_rpc.rpc_call(node_cfg, "setban", [target, "add", secs], timeout=timeout)
        return True, f"Banned {target} for {gridcoin_rpc.fmt_duration(secs)}."
    except Exception as exc:
        return False, _safe_err(exc)


def unban_peer(node_cfg, subnet, timeout=8.0):
    """Remove an IP or subnet from the ban list via `setban <subnet> remove`."""
    target = _strip_addr_port(subnet)
    if not target:
        return False, "Subnet cannot be empty."
    try:
        gridcoin_rpc.rpc_call(node_cfg, "setban", [target, "remove"], timeout=timeout)
        return True, f"Unbanned {target}."
    except Exception as exc:
        return False, _safe_err(exc)


def list_banned_peers(node_cfg, timeout=8.0):
    """Return normalized `listbanned` list and optional error string."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listbanned", [], timeout=timeout)
    except Exception as exc:
        return [], _safe_err(exc)
    out = []
    for item in (raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        addr = str(item.get("address") or "").strip()
        if not addr:
            continue
        out.append({
            "address": addr,
            "banned_until": int(item.get("banned_until") or 0),
            "ban_created": int(item.get("ban_created") or 0),
            "ban_reason": str(item.get("ban_reason") or "manually added"),
            "raw": item,
        })
    return out, ""


# ---------------------------------------------------------------------------
# Graceful Daemon Shutdown (`stop`)
# ---------------------------------------------------------------------------

def stop_daemon(node_cfg, timeout=10.0):
    """Send graceful `stop` RPC to `gridcoinresearchd` and tear down its cached tunnel."""
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "stop", [], timeout=timeout)
    except Exception as exc:
        return False, _safe_err(exc)
    # Close tunnel cleanly since remote daemon is shutting down
    try:
        ssh_tunnel.close_all_tunnels()
    except Exception:
        pass
    msg = str(res).strip() if res else "Gridcoin server stopping."
    return True, msg
