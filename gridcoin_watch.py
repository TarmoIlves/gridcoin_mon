#!/usr/bin/env python3
"""Interactive Terminal TUI entrypoint (`gridcoin-watch`) for Gridcoin Monitor."""

import sys
import termios
import threading
import time
import tty

from cli.terminal_box import get_terminal_size, read_key
from cli.terminal_charts import run_btop_charts
from cli.terminal_dialogs import (
    prompt_add_peer,
    prompt_address_book,
    prompt_backup_wallet,
    prompt_banned_peers,
    prompt_beacon_status,
    prompt_block_explorer,
    prompt_chain_feed,
    prompt_conf_editor,
    prompt_create_poll,
    prompt_export_transactions,
    prompt_log_search,
    prompt_mrc_claim,
    prompt_mempool,
    prompt_network_health,
    prompt_peer_action,
    prompt_poll_vote,
    prompt_project_inspector,
    prompt_receive_addresses,
    prompt_rpc_console,
    prompt_send_grc,
    prompt_settings,
    prompt_sign_verify,
    prompt_ssh_secret,
    prompt_stop_daemon,
    prompt_superblock_analysis,
    prompt_utxo_health,
    prompt_wallet_security,
    prompt_wallet_unlock,
    show_daemon_info,
    show_detail_inspector,
    show_help_view,
    show_sidestakes,
)
from cli.terminal_views import TABS, build_dashboard
from core import alerts, config_manager, daemon_update, fleet_poller, gridcoin_rpc, ssh_remote, ssh_tunnel
from core.themes import PRESET_THEMES


class _RawTerminal:
    def __init__(self):
        self._fd = sys.stdin.fileno() if sys.stdin.isatty() else None
        self._old = None

    def enter(self):
        if self._fd is None:
            return
        self._old = termios.tcgetattr(self._fd)
        tty.setcbreak(self._fd)
        # Alternate screen, hide cursor, enable SGR mouse
        sys.stdout.write("\033[?1049h\033[?25l\033[?1000h\033[?1006h")
        sys.stdout.flush()

    def leave(self):
        if self._fd is None or self._old is None:
            return
        sys.stdout.write("\033[?1006l\033[?1000l\033[?25h\033[?1049l")
        sys.stdout.flush()
        termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old)
        self._old = None


def main():
    if "--demo" in sys.argv[1:]:
        from core import demo_data
        demo_data.enable_demo_mode()

    if not sys.stdin.isatty():
        sys.stderr.write("gridcoin-watch requires an interactive terminal (TTY).\n")
        return 1

    cfg = config_manager.load_config()
    node_idx = 0
    tab_idx = 0
    sel_idx = 0
    log_filter_idx = 0
    log_query = ""
    polls_show_finished = False
    fleet_sort_idx = 0
    fleet_sort_rev = False
    toast = ""
    toast_until = 0.0

    state_lock = threading.Lock()
    state = {
        "snap": None,
        "fleet": None,
        "err": "",
        "auth_req": False,
        "polling": False,
        "poll_seq": 0,
        "last_poll": 0.0,
        "release_info": None,
        "rel_checking": False,
    }
    prompted_ssh = set()
    alert_tracker = alerts.AlertTracker()
    last_alert_seq = -1
    active_alerts = []

    def trigger_daemon_release_check():
        if not cfg.get("check_daemon_updates", True):
            return
        with state_lock:
            if state["rel_checking"] or state["release_info"] is not None:
                return
            state["rel_checking"] = True

        def _rel_worker():
            rel = daemon_update.fetch_latest_gridcoin_release(force=False, timeout=6.0)
            with state_lock:
                if rel and rel.get("ok"):
                    state["release_info"] = rel
                state["rel_checking"] = False

        threading.Thread(target=_rel_worker, name="gridcoin-tui-upd", daemon=True).start()

    def active_node():
        nodes = cfg.get("nodes") or [config_manager.default_node()]
        idx = max(0, min(node_idx, len(nodes) - 1))
        return nodes[idx], idx

    def trigger_poll(force=False):
        with state_lock:
            if state["polling"] and not force:
                return
            state["polling"] = True
            state["poll_seq"] += 1
            seq = state["poll_seq"]

        node, _ = active_node()
        n_copy = dict(node)
        tab_key = TABS[tab_idx][0]
        b_cnt = int(cfg.get("block_count", 25))
        t_cnt = int(cfg.get("tx_count", 40))
        l_buf = int(cfg.get("log_buffer_lines", 150))
        fetch_l = int(cfg.get("log_lines", 8)) > 0
        polls_fin = bool(polls_show_finished)
        tout = float(cfg.get("rpc_timeout", 6.0))
        cfg_copy = dict(cfg)
        cfg_copy["nodes"] = [dict(n) for n in (cfg.get("nodes") or [])]

        def _worker():
            snap = None
            fleet_d = None
            err = ""
            auth_req = False
            if tab_key == "fleet":
                try:
                    fleet_d = fleet_poller.poll_fleet(cfg_copy, timeout=tout)
                except Exception:
                    fleet_d = None
            try:
                snap = gridcoin_rpc.poll_node_snapshot(
                    n_copy,
                    block_count=b_cnt,
                    tx_count=t_cnt,
                    log_buffer_lines=l_buf,
                    fetch_log=fetch_l,
                    active_tab="blocks" if tab_key == "fleet" else tab_key,
                    polls_show_finished=polls_fin,
                    timeout=tout,
                )
                if snap and not snap.get("online", True):
                    err = snap.get("error") or "Unable to connect"
            except PermissionError as exc:
                err = str(exc)
                auth_req = True
            except Exception as exc:
                err = str(exc)
            with state_lock:
                if state["poll_seq"] == seq:
                    state["snap"] = snap
                    if fleet_d is not None:
                        state["fleet"] = fleet_d
                    state["err"] = err
                    state["auth_req"] = auth_req
                    state["polling"] = False
                    state["last_poll"] = time.monotonic()

        threading.Thread(target=_worker, name="gridcoin-tui-poll", daemon=True).start()

    term = _RawTerminal()
    try:
        term.enter()
        trigger_poll()
        last_frame = ""

        while True:
            now = time.monotonic()
            interval = max(2, int(cfg.get("refresh_interval", 10)))
            with state_lock:
                snap = state["snap"]
                fleet_d = state["fleet"]
                err = state["err"]
                auth_req = state["auth_req"]
                last_poll = state["last_poll"]
                polling = state["polling"]
                rel_info = state["release_info"]
                cur_seq = state["poll_seq"]

            if not polling and (now - last_poll) >= interval:
                trigger_poll()
            if snap and snap.get("online") and cfg.get("check_daemon_updates", True) and rel_info is None:
                trigger_daemon_release_check()

            daemon_upd = None
            if snap and snap.get("online") and rel_info and cfg.get("check_daemon_updates", True):
                daemon_upd = daemon_update.compare_daemon_to_release(snap.get("summary", {}), rel_info)

            if not polling and cur_seq > 0 and cur_seq != last_alert_seq:
                last_alert_seq = cur_seq
                node_cur, _ = active_node()
                is_on = bool(snap and snap.get("online", True) and not err)
                active_alerts, new_notifs = alert_tracker.evaluate(
                    node_cur,
                    cfg,
                    online=is_on,
                    summary=(snap or {}).get("summary") if is_on else None,
                    txs=((snap or {}).get("all_transactions") or (snap or {}).get("transactions")) if is_on else None,
                    daemon_update_info=daemon_upd,
                )
                for n in new_notifs:
                    if n.get("id") == "new_stake":
                        toast, toast_until = n.get("body", "New stake earned!")[:40], time.monotonic() + 5.0

            if auth_req:
                node, _ = active_node()
                h_key = (
                    ssh_remote.strip_host_port(node.get("host")),
                    node.get("ssh_user") or "",
                    int(node.get("ssh_port") or 22),
                )
                if h_key not in prompted_ssh:
                    prompted_ssh.add(h_key)
                    term.leave()
                    sec = prompt_ssh_secret(node)
                    term.enter()
                    last_frame = ""
                    if sec:
                        ssh_remote.set_session_secret(node.get("host"), node.get("ssh_user"), node.get("ssh_port", 22), sec)
                        trigger_poll()

            if toast and now >= toast_until:
                toast = ""

            tw, th = get_terminal_size()
            frame = build_dashboard(
                cfg,
                node_idx,
                tab_idx,
                sel_idx,
                snap,
                err_msg=err,
                auth_required=auth_req,
                log_filter=gridcoin_rpc.LOG_FILTER_MODES[log_filter_idx],
                log_query=log_query,
                polls_show_finished=polls_show_finished,
                daemon_update_info=daemon_upd,
                safety_alerts=active_alerts,
                fleet_data=fleet_d,
                fleet_sort_key=fleet_poller.FLEET_SORT_MODES[fleet_sort_idx][0],
                fleet_sort_rev=fleet_sort_rev,
                status_toast=toast,
                term_width=tw,
                term_height=th,
            )
            if frame != last_frame:
                sys.stdout.write("\033[H\033[2J" + frame)
                sys.stdout.flush()
                last_frame = frame

            action = read_key(timeout=0.15)
            if not action:
                continue

            if action == "QUIT":
                break
            elif action == "REFRESH":
                toast, toast_until = "Refreshing...", time.monotonic() + 1.5
                trigger_poll()
            elif action == "TAB_0":
                tab_idx, sel_idx = 0, 0
                trigger_poll(force=True)
            elif action == "TAB_1":
                tab_idx, sel_idx = 1, 0
                trigger_poll(force=True)
            elif action == "TAB_2":
                tab_idx, sel_idx = 2, 0
                trigger_poll(force=True)
            elif action == "TAB_3":
                tab_idx, sel_idx = 3, 0
                trigger_poll(force=True)
            elif action == "TAB_4":
                tab_idx, sel_idx = 4, 0
                trigger_poll(force=True)
            elif action == "TAB_5":
                tab_idx, sel_idx = 5, 0
                trigger_poll(force=True)
            elif action == "SORT_NEXT":
                if TABS[tab_idx][0] == "fleet":
                    fleet_sort_idx = (fleet_sort_idx + 1) % len(fleet_poller.FLEET_SORT_MODES)
                    skey, slbl = fleet_poller.FLEET_SORT_MODES[fleet_sort_idx]
                    fleet_sort_rev = skey in ("blocks", "peers", "balance", "magnitude")
                    toast, toast_until = f"Fleet sort: {slbl}", time.monotonic() + 2.0
            elif action == "SORT_REV":
                if TABS[tab_idx][0] == "fleet":
                    fleet_sort_rev = not fleet_sort_rev
            elif action == "POLL_TOGGLE_FINISHED":
                if TABS[tab_idx][0] == "polls":
                    polls_show_finished = not polls_show_finished
                    sel_idx = 0
                    trigger_poll(force=True)
            elif action == "POLL_VOTE":
                if TABS[tab_idx][0] == "polls":
                    items = (snap or {}).get("polls", [])
                    if items and 0 <= sel_idx < len(items):
                        node, _ = active_node()
                        term.leave()
                        msg = prompt_poll_vote(node, items[sel_idx], (snap or {}).get("summary", {}))
                        term.enter()
                        last_frame = ""
                        if msg:
                            toast, toast_until = msg[:40], time.monotonic() + 3.0
                            trigger_poll()
            elif action == "PREV_NODE":
                nodes = cfg.get("nodes") or []
                if len(nodes) > 1:
                    node_idx = (node_idx - 1) % len(nodes)
                    sel_idx = 0
                    trigger_poll()
            elif action == "NEXT_NODE":
                nodes = cfg.get("nodes") or []
                if len(nodes) > 1:
                    node_idx = (node_idx + 1) % len(nodes)
                    sel_idx = 0
                    trigger_poll()
            elif action == "ROW_UP":
                sel_idx = max(0, sel_idx - 1)
            elif action == "ROW_DOWN":
                tkey = TABS[tab_idx][0]
                if tkey == "fleet":
                    items = (fleet_d or {}).get("entries", [])
                elif tkey == "research":
                    items = (snap or {}).get("research", {}).get("projects", [])
                else:
                    items = (snap or {}).get(tkey, [])
                if items:
                    sel_idx = min(len(items) - 1, sel_idx + 1)
            elif action == "CYCLE_LOG_FILTER":
                log_filter_idx = (log_filter_idx + 1) % len(gridcoin_rpc.LOG_FILTER_MODES)
            elif action == "CYCLE_THEME":
                names = list(PRESET_THEMES.keys())
                cur = cfg.get("theme", {}).get("preset", "Xed Cobalt")
                nxt = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
                cfg["theme"] = {"preset": nxt, **PRESET_THEMES[nxt]}
                config_manager.save_config(cfg)
                toast, toast_until = f"Theme: {nxt}", time.monotonic() + 2.5
            elif action == "LOG_SEARCH":
                term.leave()
                log_query = prompt_log_search(log_query)
                term.enter()
                last_frame = ""
            elif action == "SSH_AUTH":
                node, _ = active_node()
                if not ssh_remote.is_local_host(node.get("host")):
                    term.leave()
                    sec = prompt_ssh_secret(node)
                    term.enter()
                    last_frame = ""
                    if sec:
                        ssh_remote.set_session_secret(node.get("host"), node.get("ssh_user"), node.get("ssh_port", 22), sec)
                        trigger_poll()
            elif action == "INSPECT":
                tkey = TABS[tab_idx][0]
                if tkey == "fleet":
                    entries = fleet_poller.sort_fleet_entries(
                        (fleet_d or {}).get("entries", []),
                        sort_key=fleet_poller.FLEET_SORT_MODES[fleet_sort_idx][0],
                        reverse=fleet_sort_rev,
                    )
                    if entries and 0 <= sel_idx < len(entries):
                        chosen = entries[sel_idx]
                        node_idx = int(chosen["index"])
                        tab_idx = 0
                        sel_idx = 0
                        toast, toast_until = f"Switched to {chosen.get('name', 'Node')}", time.monotonic() + 2.0
                        trigger_poll(force=True)
                    continue
                items = (snap or {}).get("research", {}).get("projects", []) if tkey == "research" else (snap or {}).get(tkey, [])
                if items and 0 <= sel_idx < len(items):
                    it = items[sel_idx]
                    if tkey == "polls":
                        node, _ = active_node()
                        term.leave()
                        msg = prompt_poll_vote(node, it, (snap or {}).get("summary", {}))
                        term.enter()
                        last_frame = ""
                        if msg:
                            toast, toast_until = msg[:40], time.monotonic() + 3.0
                            trigger_poll()
                        continue
                    node, _ = active_node()
                    is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                    if tkey == "blocks":
                        term.leave()
                        prompt_block_explorer(
                            node,
                            initial_block=it,
                            is_testnet=is_test,
                            summary=(snap or {}).get("summary", {}),
                        )
                        term.enter()
                        last_frame = ""
                        continue
                    if tkey == "research":
                        mag_u = float(((snap or {}).get("summary") or {}).get("magnitude_unit") or 0.25)
                        term.leave()
                        prompt_project_inspector(
                            node,
                            project_name=it.get("name") or it.get("display_name") or "",
                            magnitude_unit=mag_u,
                            is_testnet=is_test,
                        )
                        term.enter()
                        last_frame = ""
                        continue
                    title = (
                        f"Transaction {it.get('txid_short', '')}" if tkey == "transactions"
                        else f"Peer {it.get('addr', '')}" if tkey == "peers"
                        else f"Project {it.get('display_name', '')}"
                    )
                    term.leave()
                    msg = show_detail_inspector(
                        title,
                        it,
                        cfg=cfg if tkey == "transactions" else None,
                        is_testnet=is_test,
                        node_cfg=node if tkey == "transactions" else None,
                    )
                    term.enter()
                    last_frame = ""
                    if msg:
                        toast, toast_until = msg[:40], time.monotonic() + 3.0
            elif action == "WALLET_UNLOCK":
                node, _ = active_node()
                term.leave()
                msg = prompt_wallet_unlock(node, (snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "WALLET_RECEIVE":
                node, _ = active_node()
                term.leave()
                prompt_receive_addresses(node)
                term.enter()
                last_frame = ""
            elif action == "WALLET_SEND":
                node, _ = active_node()
                term.leave()
                msg = prompt_send_grc(node, (snap or {}).get("summary", {}), cfg=cfg)
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "ADDRESS_BOOK":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                msg = prompt_address_book(cfg, node_cfg=node, is_testnet=is_test)
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
            elif action == "WALLET_SECURITY":
                node, _ = active_node()
                term.leave()
                msg = prompt_wallet_security(node, (snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "SIGN_VERIFY":
                node, _ = active_node()
                term.leave()
                msg = prompt_sign_verify(node, (snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
            elif action == "UTXO_HEALTH":
                node, _ = active_node()
                term.leave()
                msg = prompt_utxo_health(node, (snap or {}).get("summary", {}), cfg=cfg)
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "CREATE_POLL":
                node, _ = active_node()
                term.leave()
                msg = prompt_create_poll(node, (snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "STATISTICS":
                node, _ = active_node()
                run_btop_charts(node, cfg=cfg, summary=(snap or {}).get("summary", {}))
                last_frame = ""
            elif action == "BLOCK_LOOKUP":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                prompt_block_explorer(node, is_testnet=is_test, summary=(snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
            elif action == "SUPERBLOCK_ANALYSIS":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                prompt_superblock_analysis(node, summary=(snap or {}).get("summary", {}), is_testnet=is_test)
                term.enter()
                last_frame = ""
            elif action == "MEMPOOL":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                prompt_mempool(node, is_testnet=is_test)
                term.enter()
                last_frame = ""
            elif action == "NETWORK_HEALTH":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                prompt_network_health(node, is_testnet=is_test, summary=(snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
            elif action == "CHAIN_FEED":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                prompt_chain_feed(node, is_testnet=is_test, summary=(snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
            elif action == "WALLET_BEACON":
                node, _ = active_node()
                term.leave()
                msg = prompt_beacon_status(node)
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "WALLET_BACKUP":
                node, _ = active_node()
                term.leave()
                msg = prompt_backup_wallet(node)
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
            elif action == "RPC_CONSOLE":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                prompt_rpc_console(node, is_testnet=is_test)
                term.enter()
                last_frame = ""
                trigger_poll()
            elif action == "CONF_EDITOR":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                msg = prompt_conf_editor(node, is_testnet=is_test)
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
            elif action == "DAEMON_INFO":
                node, _ = active_node()
                term.leave()
                new_rel = show_daemon_info(node, release_info=rel_info)
                term.enter()
                last_frame = ""
                if isinstance(new_rel, dict) and new_rel.get("ok"):
                    with state_lock:
                        state["release_info"] = new_rel
            elif action == "EXPORT_TXS":
                if TABS[tab_idx][0] == "transactions":
                    node, _ = active_node()
                    tx_list = (snap or {}).get("all_transactions") or (snap or {}).get("transactions") or []
                    chain = ((snap or {}).get("summary") or {}).get("chain") or node.get("network") or "main"
                    term.leave()
                    msg = prompt_export_transactions(
                        tx_list, (snap or {}).get("earnings"), node_name=node.get("name", "node"), chain=chain
                    )
                    term.enter()
                    last_frame = ""
                    if msg:
                        toast, toast_until = msg[:40], time.monotonic() + 3.0
            elif action == "MRC_CLAIM":
                node, _ = active_node()
                term.leave()
                msg = prompt_mrc_claim(node, (snap or {}).get("summary", {}))
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "SIDESTAKES":
                node, _ = active_node()
                term.leave()
                show_sidestakes(node)
                term.enter()
                last_frame = ""
            elif action == "PEER_ADD":
                if TABS[tab_idx][0] == "peers":
                    node, _ = active_node()
                    term.leave()
                    msg = prompt_add_peer(node)
                    term.enter()
                    last_frame = ""
                    if msg:
                        toast, toast_until = msg[:40], time.monotonic() + 3.0
                        trigger_poll()
            elif action in ("PEER_DISCONNECT", "PEER_BAN"):
                if TABS[tab_idx][0] == "peers":
                    peers = (snap or {}).get("peers", [])
                    if peers and 0 <= sel_idx < len(peers):
                        node, _ = active_node()
                        term.leave()
                        msg = prompt_peer_action(
                            node, peers[sel_idx], action="ban" if action == "PEER_BAN" else "disconnect"
                        )
                        term.enter()
                        last_frame = ""
                        if msg:
                            toast, toast_until = msg[:40], time.monotonic() + 3.0
                            trigger_poll()
            elif action == "PEER_BANNED":
                if TABS[tab_idx][0] == "peers":
                    node, _ = active_node()
                    term.leave()
                    prompt_banned_peers(node)
                    term.enter()
                    last_frame = ""
                    trigger_poll()
            elif action == "STOP_DAEMON":
                node, _ = active_node()
                is_test = bool(((snap or {}).get("summary") or {}).get("is_testnet")) or node.get("network") == "testnet"
                term.leave()
                msg = prompt_stop_daemon(node, is_testnet=is_test)
                term.enter()
                last_frame = ""
                if msg:
                    toast, toast_until = msg[:40], time.monotonic() + 3.0
                    trigger_poll()
            elif action == "HELP":
                term.leave()
                show_help_view()
                term.enter()
                last_frame = ""
            elif action == "SETTINGS":
                term.leave()
                changed = prompt_settings(cfg)
                term.enter()
                last_frame = ""
                if changed:
                    prompted_ssh.clear()
                    gridcoin_rpc.clear_caches()
                    ssh_tunnel.close_all_tunnels()
                    sel_idx = 0
                    trigger_poll()
    finally:
        term.leave()
        gridcoin_rpc.clear_caches()
        ssh_tunnel.close_all_tunnels()
        ssh_remote.close_all_sockets()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
