"""Offline synthetic `--demo` mode engine (100% Python stdlib, zero network/SSH/disk I/O).

Produces realistic, leak-free Mainnet & Testnet Gridcoin node telemetry, blocks,
transactions, peers, BOINC research projects, polls, superblocks, UTXOs, charts,
Fleet overview, and clean debug.log entries for public screenshots & UI previews.
"""

import datetime
import math
import time

_DEMO_ACTIVE = False
_DEMO_START_TS = time.time()

DEMO_CPID_MAIN = "deadbeef00112233445566778899aabb"
DEMO_CPID_TEST = "cafebabe00112233445566778899ccdd"

_DEMO_ORGS = (
    "DemoNode~Linux",
    "GridLab-EU~Ryzen",
    "ScienceRig~EPYC",
    "SolarCrunch~ARM",
    "TestFleet~Debian",
)
_DEMO_CLIENTS = (
    "5.5.3.0-dev",
    "5.5.2.0-rc1",
    "5.5.0.0-unk",
    "5.5.3.1-dev",
)


def enable_demo_mode():
    global _DEMO_ACTIVE, _DEMO_START_TS
    _DEMO_ACTIVE = True
    _DEMO_START_TS = time.time()


def disable_demo_mode():
    global _DEMO_ACTIVE
    _DEMO_ACTIVE = False


def is_demo_mode():
    return bool(_DEMO_ACTIVE)


def _is_test_node(node_cfg):
    net = str((node_cfg or {}).get("network") or "mainnet").strip().lower()
    port = int((node_cfg or {}).get("rpc_port") or 15715)
    return net in ("test", "testnet") or port == 25715


def _is_investor_node(node_cfg):
    name = str((node_cfg or {}).get("name") or "").lower()
    host = str((node_cfg or {}).get("host") or "").strip()
    return (not _is_test_node(node_cfg)) and (host in ("127.0.0.1", "localhost") or "workstation" in name)


def get_demo_config():
    """Return a clean synthetic 3-node config (never touches user's real config.json)."""
    return {
        "nodes": [
            {
                "name": "Mainnet-Server",
                "host": "198.51.100.10",
                "rpc_port": 15715,
                "network": "mainnet",
                "ssh_user": "gridcoin",
                "ssh_port": 22,
                "ssh_jump": "",
                "data_dir": "",
                "rpc_user": "",
                "rpc_password": "",
            },
            {
                "name": "Workstation-Local",
                "host": "127.0.0.1",
                "rpc_port": 15715,
                "network": "mainnet",
                "ssh_user": "",
                "ssh_port": 22,
                "ssh_jump": "",
                "data_dir": "",
                "rpc_user": "",
                "rpc_password": "",
            },
            {
                "name": "Testnet-Lab",
                "host": "198.51.100.10",
                "rpc_port": 25715,
                "network": "testnet",
                "ssh_user": "gridcoin",
                "ssh_port": 22,
                "ssh_jump": "",
                "data_dir": "",
                "rpc_user": "",
                "rpc_password": "",
            },
        ],
        "refresh_interval": 10,
        "rpc_timeout": 6.0,
        "block_count": 25,
        "tx_count": 40,
        "log_lines": 8,
        "log_buffer_lines": 150,
        "ui_font_scale": 100,
        "log_font_size": 12,
        "remember_window_size": False,
        "minimize_to_tray": False,
        "window_width": 1440,
        "window_height": 840,
        "window_maximized": False,
        "check_daemon_updates": False,
        "dismissed_daemon_version": "",
        "alerts_desktop_notifications": False,
        "alert_fully_unlocked": True,
        "alert_beacon_expiring": True,
        "alert_new_stake": True,
        "alert_pending_research": True,
        "alert_pending_threshold": 500.0,
        "alert_zero_peers": True,
        "alert_node_offline": True,
        "alert_sync_stalled": True,
        "address_book": [
            {"label": "Cold Storage Vault", "address": "S6DemoColdVault0000000000000000001", "network": "mainnet", "notes": "Hardware backup"},
            {"label": "Science Pool Donation", "address": "S6DemoSciencePool00000000000000002", "network": "mainnet", "notes": "Monthly BOINC support"},
            {"label": "Testnet Faucet Return", "address": "mvDemoTestnetReturn000000000000003", "network": "testnet", "notes": "Testnet faucet"},
        ],
        "theme": {
            "preset": "Gridcoin",
            "bg_hex": "#160d29",
            "accent_hex": "#b08cff",
        },
    }


def _now_int():
    return int(time.time())


def _base_height(is_test):
    return 1_482_900 if is_test else 3_642_500


def _make_demo_block(height, is_test):
    now = _now_int()
    best = _base_height(is_test)
    h_int = max(0, int(height))
    delta = max(0, best - h_int)
    ts = now - delta * 90
    is_sb = (h_int > 0) and ((h_int % 960) == 0)
    bhash = f"{'99' if is_test else 'aa'}{h_int:062x}"
    prev_h = f"{'99' if is_test else 'aa'}{max(0, h_int - 1):062x}" if h_int > 0 else ""
    next_h = f"{'99' if is_test else 'aa'}{h_int + 1:062x}" if h_int < best else ""
    mag = round(140.0 + 18.0 * math.sin(h_int / 1400.0), 2) if not is_test else round(65.0 + 8.0 * math.cos(h_int / 1100.0), 2)
    diff = round(1.85 + 0.35 * math.sin(h_int / 2400.0), 4) if not is_test else round(0.42 + 0.12 * math.sin(h_int / 1800.0), 4)
    mag_unit = round(0.245 + 0.015 * math.cos(h_int / 3200.0), 5)
    por = round(18.0 + (h_int % 27) * 1.45, 4) if (h_int % 3 != 0) else 0.0
    pos = 10.0
    cpid = (DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN) if por > 0 else "INVESTOR"
    org = _DEMO_ORGS[h_int % len(_DEMO_ORGS)] if is_test else ""
    if is_test:
        cver = _DEMO_CLIENTS[h_int % len(_DEMO_CLIENTS)]
        blk_ver = 16 if (h_int % 5 != 0) else 15  # 80% Block v16 Prairie Dawn signaling on demo testnet
    else:
        _main_clients = ("5.5.0.0-unk", "5.5.0.0-unk", "5.5.0.0-unk", "5.4.9.0-unk", "5.5.0.0-unk", "5.4.8.0-unk")
        cver = _main_clients[h_int % len(_main_clients)]
        blk_ver = 15
    blk = {
        "hash": bhash,
        "previousblockhash": prev_h,
        "nextblockhash": next_h,
        "merkleroot": f"77{h_int:062x}",
        "bits": "1c0fffff",
        "nonce": 0,
        "confirmations": delta + 1,
        "size": 1840 if not is_sb else 48200,
        "height": h_int,
        "version": blk_ver,
        "mint": round(pos + por, 4),
        "time": ts,
        "difficulty": diff,
        "flags": "proof-of-stake proof-of-research" if por > 0 else "proof-of-stake",
        "tx": [f"cc{h_int:062x}", f"dd{h_int:062x}"] + ([f"ef{h_int:062x}"] if (h_int % 4 == 0) else []),
        "IsSuperBlock": is_sb,
        "claim": {
            "version": 4,
            "mining_id": cpid,
            "organization": org,
            "client_version": cver,
            "block_subsidy": pos,
            "research_subsidy": por,
            "magnitude": mag if por > 0 else 0.0,
            "magnitude_unit": mag_unit,
            "quorum_hash": f"ee{h_int:062x}" if is_sb else "0" * 64,
        },
    }
    return blk


def _attach_demo_decoded_txs(blk, is_test):
    """Replace txid strings with realistic decoded Gridcoin transactions & contracts for `txinfo=True`."""
    out = dict(blk)
    h_int = int(blk.get("height") or 0)
    bhash = blk.get("hash") or ""
    ts = int(blk.get("time") or _now_int())
    addr = "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001"
    dest = "mvDemoTestnetReturn000000000000003" if is_test else "S6DemoSciencePool00000000000000002"
    txids = list(blk.get("tx") or [])
    decoded = []
    for idx, tid in enumerate(txids):
        if not isinstance(tid, str):
            decoded.append(tid)
            continue
        if idx == 0:
            decoded.append({
                "txid": tid,
                "version": 2,
                "time": ts,
                "size": 248,
                "blockhash": bhash,
                "confirmations": int(blk.get("confirmations") or 1),
                "vin": [{"coinbase": f"03{h_int:06x}"}],
                "vout": [{"n": 0, "value": 0.0, "scriptPubKey": {"type": "nonstandard"}}],
                "contracts": [],
            })
        elif idx == 1:
            contracts = []
            if blk.get("IsSuperBlock"):
                contracts.append({
                    "type": "superblock",
                    "action": "add",
                    "body": {"height": h_int, "projects": 7 if is_test else 14},
                })
            elif (h_int % 5) == 0:
                contracts.append({
                    "type": "beacon",
                    "action": "add",
                    "body": {"cpid": DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN, "address": addr},
                })
            decoded.append({
                "txid": tid,
                "version": 3 if contracts else 2,
                "time": ts,
                "size": 412,
                "blockhash": bhash,
                "confirmations": int(blk.get("confirmations") or 1),
                "vin": [{"txid": f"ab{h_int % 14:062x}", "vout": 0}],
                "vout": [
                    {"n": 0, "value": 0.0, "scriptPubKey": {"type": "nonstandard"}},
                    {"n": 1, "value": round(1000.0 + float(blk.get("mint") or 10.0), 4), "scriptPubKey": {"type": "pubkey", "addresses": [addr]}},
                ],
                "contracts": contracts,
            })
        else:
            contracts = []
            rem = h_int % 36
            if rem == 0:
                contracts.append({
                    "type": "mrc",
                    "action": "add",
                    "body": {
                        "cpid": DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN,
                        "research_subsidy": 412.5,
                        "fee": 57.75,
                    },
                })
            elif rem == 4:
                contracts.append({
                    "type": "beacon",
                    "action": "add",
                    "body": {"cpid": f"{'77' if is_test else '55'}{h_int % 90:030x}", "address": dest},
                })
            elif rem == 8:
                contracts.append({
                    "type": "vote",
                    "action": "add",
                    "body": {"title": "Whitelist Project Renewal: MilkyWay@home", "value": "Yes"},
                })
            elif rem == 12:
                contracts.append({
                    "type": "poll",
                    "action": "add",
                    "body": {"title": "Should Gridcoin update the MRC fee schedule?"},
                })
            elif rem == 16:
                contracts.append({
                    "type": "protocol",
                    "action": "add",
                    "body": {"key": "magnitudeunit", "value": "25000/100000"},
                })
            elif rem == 20:
                contracts.append({
                    "type": "project",
                    "action": "add",
                    "body": {"name": "Einstein@Home", "status": "active"},
                })
            decoded.append({
                "txid": tid,
                "version": 3 if contracts else 2,
                "time": ts,
                "size": 296,
                "blockhash": bhash,
                "confirmations": int(blk.get("confirmations") or 1),
                "vin": [{"txid": f"ab{(h_int + 1) % 14:062x}", "vout": 1}],
                "vout": [
                    {"n": 0, "value": 250.0, "scriptPubKey": {"type": "pubkeyhash", "addresses": [dest]}},
                    {"n": 1, "value": 749.999, "scriptPubKey": {"type": "pubkeyhash", "addresses": [addr]}},
                ],
                "contracts": contracts,
            })
    out["tx"] = decoded
    return out


def _demo_transactions(node_cfg):
    now = _now_int()
    is_test = _is_test_node(node_cfg)
    is_inv = _is_investor_node(node_cfg)
    best = _base_height(is_test)
    addr_own = "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001"
    txs = []
    # Build 26 days of realistic confirmed stakes + 2 transfers (oldest first as listtransactions returns)
    for idx in range(25, -1, -1):
        age_sec = idx * 86400 + (idx % 5) * 3200 + 1800
        ts = now - age_sec
        blk_h = max(100, best - age_sec // 90)
        bhash = f"{'99' if is_test else 'aa'}{blk_h:062x}"
        confs = max(1, best - blk_h + 1)
        pos = 10.0
        por = 0.0 if is_inv else round(24.0 + 11.0 * math.sin(idx * 0.45) + (idx % 4) * 3.2, 4)
        amt = round(pos + por, 4)
        txs.append({
            "account": "",
            "address": addr_own,
            "category": "generate",
            "generated": True,
            "amount": amt,
            "confirmations": confs,
            "blockhash": bhash,
            "txid": f"11{blk_h:062x}",
            "time": ts,
            "timereceived": ts,
            "label": "PoS + Research" if por > 0 else "PoS Stake",
        })
        if idx in (12, 4):
            txs.append({
                "account": "",
                "address": "mvDemoTestnetReturn000000000000003" if is_test else "S6DemoSciencePool00000000000000002",
                "category": "send",
                "amount": -250.0 if not is_test else -500.0,
                "fee": -0.0001,
                "confirmations": confs,
                "blockhash": bhash,
                "txid": f"22{blk_h:062x}",
                "time": ts + 1200,
                "timereceived": ts + 1200,
                "label": "",
            })
        if idx == 8:
            txs.append({
                "account": "",
                "address": addr_own,
                "category": "receive",
                "amount": 1500.0,
                "confirmations": confs,
                "blockhash": bhash,
                "txid": f"33{blk_h:062x}",
                "time": ts + 2400,
                "timereceived": ts + 2400,
                "label": "Cold Storage Vault",
            })
    return txs


def _demo_utxos(node_cfg):
    is_test = _is_test_node(node_cfg)
    addr = "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001"
    specs = [
        (4.25, 2400), (8.70, 1800), (45.0, 3100), (82.5, 920),
        (320.0, 1500), (640.0, 480), (890.0, 2200),
        (2450.0, 4200), (3120.0, 3500), (4200.0, 310),
        (4850.0, 5100), (7600.0, 6200), (11200.0, 8100), (12840.0, 9400),
    ]
    out = []
    for i, (amt, conf) in enumerate(specs):
        out.append({
            "txid": f"ab{i:062x}",
            "vout": i % 2,
            "address": addr,
            "amount": amt * (2.0 if is_test else 1.0),
            "confirmations": conf,
            "spendable": True,
        })
    return out


def _demo_peers(is_test):
    now = _now_int()
    best = _base_height(is_test)
    rows = []
    for i in range(1, 11):
        sub = f"/Halford:{_DEMO_CLIENTS[i % len(_DEMO_CLIENTS)]}/" if is_test else "/Halford:5.5.0.0/"
        rows.append({
            "id": i,
            "addr": f"198.51.100.{20 + i}:{32748 if is_test else 32749}",
            "inbound": (i % 3 == 0),
            "subver": sub,
            "version": 180331,
            "pingtime": round(0.018 + (i % 5) * 0.024, 4),
            "synced_blocks": best,
            "startingheight": best - i * 12,
            "bytessent": 12_400_000 + i * 3_100_000,
            "bytesrecv": 48_900_000 + i * 5_400_000,
            "conntime": now - (3600 * (i + 2)),
            "banscore": 0,
        })
    return rows


def _demo_superblocks(lookback, cpid, is_test, display_contract=False):
    now = _now_int()
    best = _base_height(is_test)
    latest_sb = (best // 960) * 960
    n = max(2, min(int(lookback or 30), 120))
    base_mag = 68.0 if is_test else 142.5
    base_ca = _demo_contract_average(is_test)["contract"] if display_contract else None
    base_projs = base_ca["projects"] if base_ca else None
    base_mags = base_ca["magnitudes"] if base_ca else None
    rows = []
    ts_cur = now - 21400
    for i in range(n):
        # Realistic slight variance in superblock interval (~23.4h - 25.1h, one 29.2h late SB at i==5)
        step_sec = 105120 if i == 5 else int(86400 + 2100 * math.sin(i * 1.1))
        if i > 0:
            ts_cur -= step_sec
        h = max(960, latest_sb - i * 960)
        dstr = datetime.datetime.fromtimestamp(ts_cur, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        entry = {
            "height": str(h),
            "block": f"{'99' if is_test else 'aa'}{h:062x}",
            "date": dstr,
            "wallet_version": "5.5.3.0-dev" if is_test else "5.5.0.0",
            "total_cpids": (4120 - i * 3) if not is_test else (184 - i % 4),
            "active_beacons": (1240 + int(18 * math.sin(i / 4.0))) if not is_test else (62 + i % 5),
            "inactive_beacons": 120,
            "total_magnitude": 115000.0,
            "average_magnitude": 92.4,
            "total_projects": 7 if is_test else 14,
        }
        if cpid:
            # Gentle realistic upward trend over lookback window
            mag_val = max(10.0, base_mag - i * 0.65 + 4.5 * math.sin(i * 0.4))
            entry["magnitude"] = round(mag_val, 2)
        if display_contract and base_projs:
            c_projs = {}
            for p_idx, (pk, pv) in enumerate(base_projs.items()):
                # Smooth realistic RAC & participant drift over lookback window (oldest -> newest)
                drift = 1.0 - i * (0.0022 if p_idx % 2 == 0 else -0.0014)
                wave = 0.045 * math.sin(i * 0.35 + p_idx * 1.1)
                factor = max(0.55, drift + wave)
                avg_factor = max(0.60, drift * 0.99 + 0.03 * math.cos(i * 0.28 + p_idx))
                c_projs[pk] = {
                    "average_rac": round(pv["average_rac"] * avg_factor, 1),
                    "rac": round(pv["rac"] * factor, 1),
                    "total_credit": round(max(1.0, pv["total_credit"] - i * pv["rac"] * 0.85), 1),
                }
            # Show realistic whitelist <-> greylist transitions between latest (i==0) and previous (i==1) SB
            if i == 0:
                gl_list = [{"project": "rosetta@home", "status": "Automatically Greylisted"}]
            elif i == 1:
                gl_list = [{"project": "SiDock@home", "status": "Automatically Greylisted"}]
            else:
                gl_list = [{"project": "rosetta@home", "status": "Automatically Greylisted"}]
            c_mags = {}
            if base_mags:
                for m_idx, (mcid, mval) in enumerate(base_mags.items()):
                    if m_idx == 0:
                        mv = max(10.0, base_mag - i * 0.65 + 4.5 * math.sin(i * 0.4))
                    else:
                        step_m = (0.018 if m_idx % 3 == 0 else (-0.015 if m_idx % 3 == 1 else 0.006)) * i
                        mv = max(1.0, mval * (1.0 - step_m + 0.02 * math.sin(i + m_idx)))
                    c_mags[mcid] = round(mv, 2)
            entry["contract_contents"] = {
                "version": 3,
                "projects": c_projs,
                "magnitudes": c_mags,
                "project_greylist_status": gl_list,
            }
        rows.append(entry)
    return rows


def _demo_convergence_report(is_test):
    now = _now_int()
    dt_str = datetime.datetime.fromtimestamp(now - 95, tz=datetime.timezone.utc).strftime("%m/%d/%y %H:%M:%S UTC")
    cnt = 4 if is_test else 6
    prefix = "mvDemoScraper" if is_test else "S6DemoScraper"
    inc = [f"{prefix}{i:02d}{'0' * 19}" for i in range(1, cnt + 1)]
    conv_projs = [
        "MilkyWay@home",
        "Einstein@Home",
        "World_Community_Grid",
        "Rosetta@home",
        "Asteroids@home",
        "PrimeGrid",
    ]
    return {
        "superblock_well_formed": True,
        "convergence_timestamp": now - 95,
        "convergence_datetime": dt_str,
        "excluded_projects": ["ExampleOfflineProject"] if not is_test else [],
        "greylisted_projects": [
            {"project_name": "Rosetta@home", "status": "Automatically Greylisted"},
        ],
        "included_scrapers": inc,
        "excluded_scrapers": [],
        "scrapers_not_publishing": [],
        "converged_projects": conv_projs,
    }


def _demo_list_manifests(is_test):
    now = _now_int()
    cnt = 4 if is_test else 6
    prefix = "mvDemoScraper" if is_test else "S6DemoScraper"
    shared_content = "77a7f8de70112799713f717d70083fc27f36c843fd2364956ad3f26d1ecb47e6"
    out = {}
    for i in range(1, cnt + 1):
        addr = f"{prefix}{i:02d}{'0' * 19}"
        dt_s = datetime.datetime.fromtimestamp(now - 95 - i * 18, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        out[f"aa{i:062x}"] = {
            "scraper (manifest) address": addr,
            "manifest datetime": dt_s,
            "manifest content hash": shared_content,
        }
    return out


def _demo_contract_average(is_test):
    """Emit the exact real Gridcoin 5.4/5.5 nested `currentcontractaverage` schema."""
    scale = 0.25 if is_test else 1.0
    user_cpid = DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN
    user_mag = 68.0 if is_test else 142.5

    projects = {
        "milkyway@home": {
            "average_rac": round(162400.0 * scale, 1),
            "rac": round(58464000.0 * scale, 1),
            "total_credit": round(192_400_000_000.0 * scale, 1),
        },
        "einstein@home": {
            "average_rac": round(637250.0 * scale, 1),
            "rac": round(520633250.0 * scale, 1),
            "total_credit": round(379_875_000_000.0 * scale, 1),
        },
        "World_Community_Grid": {
            "average_rac": round(94200.0 * scale, 1),
            "rac": round(70273200.0 * scale, 1),
            "total_credit": round(215_900_000_000.0 * scale, 1),
        },
        "Amicable_Numbers": {
            "average_rac": round(251300.0 * scale, 1),
            "rac": round(144748800.0 * scale, 1),
            "total_credit": round(327_968_000_000.0 * scale, 1),
        },
        "asteroids@home": {
            "average_rac": round(112600.0 * scale, 1),
            "rac": round(26123200.0 * scale, 1),
            "total_credit": round(98_450_000_000.0 * scale, 1),
        },
        "nfs@home": {
            "average_rac": round(68500.0 * scale, 1),
            "rac": round(15344000.0 * scale, 1),
            "total_credit": round(41_200_000_000.0 * scale, 1),
        },
        "SiDock@home": {
            "average_rac": round(32400.0 * scale, 1),
            "rac": round(5961600.0 * scale, 1),
            "total_credit": round(18_700_000_000.0 * scale, 1),
        },
        "rosetta@home": {
            "average_rac": round(41300.0 * scale, 1),
            "rac": round(11894400.0 * scale, 1),
            "total_credit": round(62_300_000_000.0 * scale, 1),
        },
    }

    all_cpid_credits = [
        {"project": "milkyway@home", "all_cpid_total_credit": round(812_000_000_000.0 * scale, 1)},
        {"project": "einstein@home", "all_cpid_total_credit": round(2_450_000_000_000.0 * scale, 1)},
        {"project": "World_Community_Grid", "all_cpid_total_credit": round(1_680_000_000_000.0 * scale, 1)},
        {"project": "Amicable_Numbers", "all_cpid_total_credit": round(1_156_537_000_000.0 * scale, 1)},
        {"project": "asteroids@home", "all_cpid_total_credit": round(520_000_000_000.0 * scale, 1)},
        {"project": "nfs@home", "all_cpid_total_credit": round(240_000_000_000.0 * scale, 1)},
        {"project": "SiDock@home", "all_cpid_total_credit": round(96_000_000_000.0 * scale, 1)},
        {"project": "rosetta@home", "all_cpid_total_credit": round(710_000_000_000.0 * scale, 1)},
    ]

    # Realistic power-law magnitude distribution across 60 synthetic CPIDs + demo user's CPID
    magnitudes = {user_cpid: user_mag}
    top_vals = [
        4914.0, 4714.0, 2468.0, 1989.0, 1978.0, 1040.0, 974.0, 973.0, 971.0, 927.0,
        900.0, 855.0, 766.0, 590.0, 573.0, 526.0, 459.0, 398.0, 392.0, 320.0,
        306.0, 293.0, 275.0, 263.0, 260.0, 222.0, 212.0, 211.0, 205.0, 199.0,
        193.0, 170.0, 164.0, 159.0, 154.0, 139.0, 137.0, 129.0, 116.0, 115.0,
        114.0, 108.0, 100.0, 99.0, 98.0, 97.0, 94.0, 92.0, 87.0, 80.0,
        75.0, 72.0, 66.0, 63.0, 58.0, 48.0, 40.0, 32.0, 24.0, 14.0,
    ]
    for i, mv in enumerate(top_vals, 1):
        cid = f"{'77' if is_test else '55'}{i:030x}"
        magnitudes[cid] = round(mv * (0.45 if is_test else 1.0), 2)

    avg_m = sum(magnitudes.values()) / float(len(magnitudes))
    return {
        "contract": {
            "version": 3,
            "magnitudes": magnitudes,
            "projects": projects,
            "beacons": [],
            "project_greylist_status": [
                {"project": "rosetta@home", "status": "Automatically Greylisted"},
            ],
            "project_all_cpid_total_credits": all_cpid_credits,
        },
        "beacon_count": 78 if is_test else 1352,
        "avg_mag": round(avg_m, 4),
        "beacon_participant_count": len(magnitudes),
        "superblock_valid": True,
        "quorum_hash": "306bb0af8f4bd9e5217d6062837eac6bc3266926e4980f03039d775946197193",
        "size": 8420 if is_test else 21433,
    }


def _demo_mempool_tx_map(is_test):
    """Return synthetic unconfirmed decoded transactions (MRC, Beacon, Vote, Transfer)."""
    now = _now_int()
    cpid = DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN
    other_cpid = "7a4e91c0b3d5821f6e2049a8c1d73e55"
    addr_me = "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001"
    addr_peer = "mvDemoPeerAddr00000000000000000009" if is_test else "S6DemoPeerAddr00000000000000000009"
    tid_mrc = ("9a" + ("01" * 31)) if not is_test else ("9b" + ("01" * 31))
    tid_bcn = ("9a" + ("02" * 31)) if not is_test else ("9b" + ("02" * 31))
    tid_vot = ("9a" + ("03" * 31)) if not is_test else ("9b" + ("03" * 31))
    tid_tx = ("9a" + ("04" * 31)) if not is_test else ("9b" + ("04" * 31))
    return {
        tid_mrc: {
            "txid": tid_mrc,
            "version": 2,
            "size": 612,
            "time": now - 24,
            "confirmations": 0,
            "vin": [{"txid": "11" * 32, "vout": 0}],
            "vout": [
                {"value": 722.85, "n": 0, "scriptPubKey": {"addresses": [addr_me]}},
                {"value": 149.55, "n": 1, "scriptPubKey": {"addresses": ["S6GridcoinFoundation00000000000001"]}},
            ],
            "contracts": [
                {
                    "type": "mrc",
                    "action": "add",
                    "body": {"cpid": cpid, "research_subsidy": 872.40, "fee": 149.55},
                }
            ],
        },
        tid_bcn: {
            "txid": tid_bcn,
            "version": 2,
            "size": 524,
            "time": now - 68,
            "confirmations": 0,
            "vin": [{"txid": "22" * 32, "vout": 1}],
            "vout": [{"value": 0.0001, "n": 0, "scriptPubKey": {"addresses": [addr_peer]}}],
            "contracts": [
                {
                    "type": "beacon",
                    "action": "add",
                    "body": {"cpid": other_cpid, "address": addr_peer},
                }
            ],
        },
        tid_vot: {
            "txid": tid_vot,
            "version": 2,
            "size": 438,
            "time": now - 145,
            "confirmations": 0,
            "vin": [{"txid": "33" * 32, "vout": 0}],
            "vout": [{"value": 0.0001, "n": 0, "scriptPubKey": {"addresses": [addr_peer]}}],
            "contracts": [
                {
                    "type": "vote",
                    "action": "add",
                    "body": {"poll_txid": "demo-poll-001", "responses": ["Yes"]},
                }
            ],
        },
        tid_tx: {
            "txid": tid_tx,
            "version": 2,
            "size": 258,
            "time": now - 210,
            "confirmations": 0,
            "vin": [{"txid": "44" * 32, "vout": 0}],
            "vout": [
                {"value": 250.0, "n": 0, "scriptPubKey": {"addresses": [addr_peer]}},
                {"value": 749.999, "n": 1, "scriptPubKey": {"addresses": [addr_me]}},
            ],
            "contracts": [],
        },
    }


def _demo_raw_mempool(is_test):
    """Return synthetic verbose `getrawmempool true` map matching Gridcoin 5.4/5.5 schema."""
    now = _now_int()
    best = _base_height(is_test)
    p = "9b" if is_test else "9a"
    cpid = DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN
    other_cpid = "7a4e91c0b3d5821f6e2049a8c1d73e55"
    return {
        f"{p}{'01' * 31}": {"size": 612, "fee": 0.001, "mrc_fee": 149.55, "mrc_cpid": cpid, "feerate": 0.001634, "time": now - 24, "height": best, "contract_types": ["mrc"], "unbroadcast": False},
        f"{p}{'02' * 31}": {"size": 524, "fee": 0.0011, "beacon_cpid": other_cpid, "feerate": 0.002099, "time": now - 68, "height": best, "contract_types": ["beacon"], "unbroadcast": False},
        f"{p}{'03' * 31}": {"size": 438, "fee": 0.001, "feerate": 0.002283, "time": now - 145, "height": best, "contract_types": ["vote"], "unbroadcast": False},
        f"{p}{'04' * 31}": {"size": 258, "fee": 0.001, "feerate": 0.003875, "time": now - 210, "height": best, "contract_types": [], "unbroadcast": False},
    }


def demo_rpc_call(node_cfg, method, params=None):
    """Return synthetic JSON-RPC result for `(method, params)` without touching network."""
    p = list(params or [])
    m = str(method or "").strip()
    is_test = _is_test_node(node_cfg)
    is_inv = _is_investor_node(node_cfg)
    now = _now_int()
    best = _base_height(is_test)
    cpid = "INVESTOR" if is_inv else (DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN)
    mag = 0.0 if is_inv else (68.0 if is_test else 142.5)
    mag_unit = 0.25 if not is_test else 0.30
    bal = 95_400.0 if is_test else (12_840.25 if is_inv else 48_250.75)

    if m == "getblockchaininfo":
        return {
            "chain": "test" if is_test else "main",
            "blocks": best,
            "headers": best,
            "bestblockhash": f"{'99' if is_test else 'aa'}{best:062x}",
            "difficulty": 0.44 if is_test else 1.92,
            "verificationprogress": 1.0,
            "initialblockdownload": False,
            "warnings": "",
        }
    if m == "getinfo":
        return {
            "version": "v5.5.3.0-dev" if is_test else "v5.5.3.0",
            "protocolversion": 180333 if is_test else 180332,
            "blocks": best,
            "moneysupply": 52_400_000.0 if is_test else 471_250_000.0,
            "connections": 12 if is_test else 24,
            "difficulty": {"proof-of-stake": 0.44 if is_test else 15.2},
            "testnet": is_test,
            "errors": "",
        }
    if m == "getwalletinfo":
        return {
            "walletversion": 60000,
            "balance": bal,
            "stake": 0.0,
            "unconfirmed_balance": 0.0,
            "immature_balance": 0.0,
            "txcount": 412,
            "keypoolsize": 1000,
            "paytxfee": 0.0001,
            "unlocked_until": now + 86_400_000,
            "unlock_scope": "staking_only",
            "staking": True,
        }
    if m == "getstakinginfo":
        return {
            "enabled": True,
            "staking": True,
            "staking_only": True,
            "difficulty": 0.44 if is_test else 1.92,
            "stakeweight": {"valuesum": bal * 0.92},
            "netstakingGRCvalue": 18_500_000.0 if not is_test else 2_400_000.0,
            "expectedtime": 28800 if not is_inv else 72000,
            "pending_reward": 0.0 if is_inv else (184.60 if not is_test else 412.80),
            "CPID": cpid,
            "researcher_status": "Investor" if is_inv else "Active",
        }
    if m == "getnetworkinfo":
        return {
            "version": 180331,
            "subversion": "/Halford:5.5.3.0-dev/" if is_test else "/Halford:5.5.0.0/",
            "protocolversion": 180331,
            "timeoffset": 0,
            "connections": 10,
            "paytxfee": 0.0001,
            "warnings": "",
        }
    if m == "getmininginfo":
        return {
            "blocks": best,
            "difficulty": 0.44 if is_test else 1.92,
            "CPID": cpid,
            "current_magnitude": mag,
            "Magnitude Unit": mag_unit,
            "pending_reward": 0.0 if is_inv else (184.60 if not is_test else 412.80),
        }
    if m == "beaconstatus":
        req_cpid = str(p[0]).strip() if (p and str(p[0]).strip()) else cpid
        if is_inv and not (p and str(p[0]).strip()):
            return {"status": "Investor", "active": []}
        return {
            "active": [{
                "cpid": req_cpid,
                "address": "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001",
                "age": 42 * 86400,
                "timestamp": now - 42 * 86400,
                "expiration": now + 138 * 86400,
                "renewable": False,
                "status": "active",
            }],
            "pending": [],
        }
    if m == "uptime":
        return 1_248_900
    if m == "getclockstats":
        return {
            "time_quorum": True,
            "peer_median": 0,
            "offset": 0,
            "blocks_seen": 14820,
            "lead_over_16": 0,
            "lead_over_32": 0,
            "lead_over_48": 0,
            "lead_over_128": 0,
        }
    if m == "getblockhash":
        h = int(p[0]) if p else best
        return f"{'99' if is_test else 'aa'}{h:062x}"
    if m == "getblock":
        bh = str(p[0]) if p else ""
        txinfo = bool(p[1]) if len(p) >= 2 else False
        # Only match synthetic block hashes (aa... / 99... / ee...); reject non-block hashes so TxID fallback works!
        if len(bh) == 64 and bh[:2].lower() in ("aa", "99", "ee"):
            try:
                h = int(bh[2:], 16)
            except ValueError:
                raise RuntimeError("Block not found")
            blk = _make_demo_block(h, is_test)
            if txinfo:
                blk = _attach_demo_decoded_txs(blk, is_test)
            return blk
        raise RuntimeError("Block not found")
    if m == "getblockbynumber":
        h = int(p[0]) if p else best
        txinfo = bool(p[1]) if len(p) >= 2 else False
        blk = _make_demo_block(h, is_test)
        if txinfo:
            blk = _attach_demo_decoded_txs(blk, is_test)
        return blk
    if m == "getrawtransaction":
        tid = str(p[0] or "").strip().lower() if p else ""
        if tid in _demo_mempool_tx_map(is_test):
            return _demo_mempool_tx_map(is_test)[tid]
        if len(tid) == 64 and tid[:2] in ("11", "cc", "dd", "ef"):
            try:
                h = int(tid[2:], 16)
            except ValueError:
                h = best
            blk = _attach_demo_decoded_txs(_make_demo_block(h, is_test), is_test)
            for tx in blk["tx"]:
                if isinstance(tx, dict) and tx.get("txid", "").lower() == tid:
                    return tx
            tx0 = dict(blk["tx"][0])
            tx0["txid"] = tid
            return tx0
        raise RuntimeError("No information available about transaction")
    if m == "listtransactions":
        txs = _demo_transactions(node_cfg)
        limit = int(p[1]) if len(p) >= 2 else 40
        return txs[-limit:]
    if m == "listunspent":
        return _demo_utxos(node_cfg)
    if m == "getpeerinfo":
        return _demo_peers(is_test)
    if m == "versionreport":
        lb = max(10, int(p[0])) if p else 100
        if is_test:
            c1 = int(round(lb * 0.72))
            c2 = int(round(lb * 0.20))
            c3 = max(0, lb - c1 - c2)
            return [
                {"version": "v5.5.3.0-dev", "count": c1, "percent": round(100.0 * c1 / lb, 1)},
                {"version": "v5.5.3.5", "count": c2, "percent": round(100.0 * c2 / lb, 1)},
                {"version": "v5.5.2.0", "count": c3, "percent": round(100.0 * c3 / lb, 1)},
            ]
        c1 = int(round(lb * 0.68))
        c2 = int(round(lb * 0.18))
        c3 = int(round(lb * 0.08))
        c4 = max(0, lb - c1 - c2 - c3)
        return [
            {"version": "v5.5.3.0", "count": c1, "percent": round(100.0 * c1 / lb, 1)},
            {"version": "v5.5.1.0", "count": c2, "percent": round(100.0 * c2 / lb, 1)},
            {"version": "v5.5.3.5", "count": c3, "percent": round(100.0 * c3 / lb, 1)},
            {"version": "v5.5.2.0", "count": c4, "percent": round(100.0 * c4 / lb, 1)},
        ]
    if m == "getcheckpoint":
        cp_h = 2_400_000 if is_test else 3_200_000
        pfx = "99" if is_test else "aa"
        return {
            "synccheckpoint": f"{pfx}{cp_h:062x}",
            "height": cp_h,
            "timestamp": "2024-03-19 07:13:52 UTC",
        }
    if m == "getblockstats":
        mode = int(p[0]) if p else 1
        lb = max(10, int(p[1])) if len(p) >= 2 else 960
        blks = min(lb, best) if mode == 1 else max(10, lb)
        span_h = round(blks * 92.4 / 3600.0, 4)
        pos_tot = round(blks * (10.0 if is_test else 76.2), 4)
        res_tot = round(blks * (22.5 if is_test else 126.8), 4)
        mint_tot = round(pos_tot + res_tot, 4)
        boinc_blks = int(round(blks * 0.83))
        empty_blks = int(round(blks * 0.67))
        return {
            "general": {
                "blocks": blks,
                "first_height": max(1, best - blks + 1),
                "last_height": best,
                "time_span_hour": span_h,
                "min_blocksizek": 0.42,
                "max_blocksizek": 48.2,
                "min_posdiff": 0.31 if is_test else 8.1,
                "max_posdiff": 0.64 if is_test else 23.4,
            },
            "counts": {
                "block": blks,
                "empty_block": empty_blks,
                "transaction": int(round(blks * 0.42)),
                "proof_of_stake": blks,
                "boincreward": boinc_blks,
                "super": 1 if blks >= 960 else 0,
            },
            "totals": {
                "block": blks,
                "research": res_tot,
                "interest": pos_tot,
                "mint": mint_tot,
                "fees": round(blks * 0.0005, 4),
                "blocksizek": round(blks * 0.82, 2),
                "posdiff": round(blks * (0.45 if is_test else 15.2), 3),
            },
            "averages": {
                "research": round(res_tot / max(1, boinc_blks), 4),
                "interest": round(pos_tot / max(1, blks), 4),
                "mint": round(mint_tot / max(1, blks), 4),
                "fees": 0.0005,
                "spacing_sec": 92.4,
                "block_per_day": round(86400.0 / 92.4, 2),
                "transaction": 1.28,
                "blocksizek": 0.82,
                "posdiff": 0.45 if is_test else 15.2,
            },
            "versions": {"v5.5.3.0": 0.68, "v5.5.1.0": 0.18, "v5.5.3.5": 0.08, "v5.5.2.0": 0.06},
            "cpids": {
                (DEMO_CPID_TEST if is_test else DEMO_CPID_MAIN): 0.19,
                "NONCRUNCHER": 0.17,
                ("77" if is_test else "55") + "0" * 29 + "1": 0.12,
                ("77" if is_test else "55") + "0" * 29 + "2": 0.09,
                ("77" if is_test else "55") + "0" * 29 + "3": 0.06,
            },
            "orgs": {"": 1.0},
        }
    if m == "superblockage":
        return {
            "Superblock Age": 21400,
            "Superblock Timestamp": datetime.datetime.fromtimestamp(now - 21400, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "Superblock Block Number": (best // 960) * 960,
            "Pending Superblock Height": ((best // 960) + 1) * 960,
        }
    if m == "explainmagnitude":
        if is_inv and not (p and str(p[0]).strip()):
            return []
        scale = 0.48 if is_test else 1.0
        return [
            {"project": "MilkyWay@home", "rac": round(185400.0 * scale, 1), "magnitude": round(48.5 * scale, 2)},
            {"project": "Einstein@Home", "rac": round(142200.0 * scale, 1), "magnitude": round(39.0 * scale, 2)},
            {"project": "World Community Grid", "rac": round(96800.0 * scale, 1), "magnitude": round(28.0 * scale, 2)},
            {"project": "NFS@Home", "rac": round(64100.0 * scale, 1), "magnitude": round(16.5 * scale, 2)},
            {"project": "Asteroids@home", "rac": round(41500.0 * scale, 1), "magnitude": round(10.5 * scale, 2)},
            {"project": "Total", "rac": round(530000.0 * scale, 1), "magnitude": round(142.5 * scale, 2)},
        ]
    if m == "listprojects":
        return {
            "Amicable_Numbers": {
                "version": 4,
                "display_name": "Amicable Numbers",
                "url": "https://sech.me/boinc/Amicable/@",
                "base_url": "https://sech.me/boinc/Amicable/",
                "display_url": "https://sech.me/boinc/Amicable/",
                "stats_url": "https://sech.me/boinc/Amicable/stats/",
                "gdpr_controls": False,
                "requires_external_adapter": False,
                "time": "2026-12-01 22:03:40 UTC",
                "status": "Active by Greylist Override",
            },
            "milkyway@home": {
                "version": 4,
                "display_name": "MilkyWay@home",
                "url": "https://milkyway.cs.rpi.edu/milkyway/@",
                "base_url": "https://milkyway.cs.rpi.edu/milkyway/",
                "display_url": "https://milkyway.cs.rpi.edu/milkyway/",
                "stats_url": "https://milkyway.cs.rpi.edu/milkyway/stats/",
                "gdpr_controls": False,
                "requires_external_adapter": False,
                "time": "2026-05-31 22:05:59 UTC",
                "status": "Active by Greylist Override",
            },
            "einstein@home": {
                "version": 4,
                "display_name": "Einstein@Home",
                "url": "https://einstein.phys.uwm.edu/@",
                "base_url": "https://einstein.phys.uwm.edu/",
                "display_url": "https://einstein.phys.uwm.edu/",
                "stats_url": "https://einstein.phys.uwm.edu/stats/",
                "gdpr_controls": True,
                "requires_external_adapter": False,
                "time": "2026-05-31 22:01:09 UTC",
                "status": "Active by Greylist Override",
            },
            "World_Community_Grid": {
                "version": 4,
                "display_name": "World Community Grid",
                "url": "https://www.worldcommunitygrid.org/boinc/@",
                "base_url": "https://www.worldcommunitygrid.org/boinc/",
                "display_url": "https://www.worldcommunitygrid.org/",
                "stats_url": "https://www.worldcommunitygrid.org/boinc/stats/",
                "gdpr_controls": True,
                "requires_external_adapter": False,
                "time": "2026-08-07 10:02:01 UTC",
                "status": "Active by Greylist Override",
            },
            "nfs@home": {
                "version": 4,
                "display_name": "NFS@Home",
                "url": "https://escatter11.fullerton.edu/nfs/@",
                "base_url": "https://escatter11.fullerton.edu/nfs/",
                "display_url": "https://escatter11.fullerton.edu/nfs/",
                "stats_url": "https://escatter11.fullerton.edu/nfs/stats/",
                "gdpr_controls": False,
                "requires_external_adapter": False,
                "time": "2026-05-31 22:06:55 UTC",
                "status": "Active by Greylist Override",
            },
            "asteroids@home": {
                "version": 4,
                "display_name": "Asteroids@home",
                "url": "https://asteroidsathome.net/boinc/@",
                "base_url": "https://asteroidsathome.net/boinc/",
                "display_url": "https://asteroidsathome.net/boinc/",
                "stats_url": "https://asteroidsathome.net/boinc/stats/",
                "gdpr_controls": False,
                "requires_external_adapter": False,
                "time": "2026-11-11 14:00:40 UTC",
                "status": "Active by Greylist Override",
            },
            "SiDock@home": {
                "version": 4,
                "display_name": "SiDock@home",
                "url": "https://www.sidock.si/sidock/@",
                "base_url": "https://www.sidock.si/sidock/",
                "display_url": "https://www.sidock.si/sidock/",
                "stats_url": "https://www.sidock.si/sidock/stats/",
                "gdpr_controls": False,
                "requires_external_adapter": False,
                "time": "2026-11-17 14:00:17 UTC",
                "status": "Active by Greylist Override",
            },
        }
    if m == "getmrcinfo":
        req_cpid = str(p[1]).strip() if len(p) >= 2 else ""
        if req_cpid == "*":
            return {
                "total_mrcs_paid": 842,
                "total_mrcs_fee_boosted": 19,
                "mrc_total_research_rewards": 2_418_640.52000000,
                "mrc_total_foundation_fees": 214_820.14560000,
                "mrc_total_staker_fees": 53_705.03640000,
                "mrc_total_net_paid_to_researchers": 2_150_115.33800000,
                "mrc_total_calculated_minimum_fees": 267_910.18200000,
                "mrc_total_fee_boost": 615.00000000,
            }
        if is_inv and not req_cpid:
            return {"error": "Investor mode"}
        return {
            "total_mrcs_paid": 6,
            "total_mrcs_fee_boosted": 0,
            "mrc_total_research_rewards": 12_480.25000000 if not is_test else 28_920.50000000,
            "mrc_total_foundation_fees": 1_372.82750000 if not is_test else 3_181.25500000,
            "mrc_total_staker_fees": 343.20687500 if not is_test else 795.31375000,
            "mrc_total_net_paid_to_researchers": 10_764.21562500 if not is_test else 24_943.93125000,
            "mrc_total_calculated_minimum_fees": 1_716.03437500 if not is_test else 3_976.56875000,
            "mrc_total_fee_boost": 0.0,
        }
    if m == "beaconreport":
        now = _now_int()
        pfx = "m" if is_test else "S"
        out = [
            {
                "cpid": cpid,
                "address": "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001",
                "timestamp": now - 42 * 86400,
                "hash": f"{cpid}{cpid}",
                "prev_beacon_hash": "0" * 64,
                "status": 2,
                "status_text": "Active",
            }
        ]
        # Deterministic realistic network beacons (active, pending, recent & expiring <=30d)
        b58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
        for idx in range(1, 45):
            c_hex = f"{(idx * 2654435761) & 0xffffffff:08x}{(idx * 1013904223) & 0xffffffff:08x}{(idx * 1664525) & 0xffffffff:08x}{idx:08x}"
            addr_body = "".join(b58[(idx * 7 + j * 13) % len(b58)] for j in range(33))
            if idx <= 3:
                age_d = idx * 1
                st_c, st_t = 1, "Pending"
            elif idx <= 9:
                age_d = 154 + (idx - 3) * 4  # 158..178d -> Expiring within 30d
                st_c, st_t = 2, "Active"
            elif idx <= 16:
                age_d = 3 + (idx - 9) * 3  # Recent 6..24d
                st_c, st_t = 2, "Active"
            else:
                age_d = 45 + (idx * 17) % 420
                st_c, st_t = 2, "Active"
            out.append({
                "cpid": c_hex,
                "address": f"{pfx}{addr_body}",
                "timestamp": now - age_d * 86400,
                "hash": f"{idx:064x}",
                "prev_beacon_hash": f"{idx + 1000:064x}",
                "status": st_c,
                "status_text": st_t,
            })
        return out
    if m == "listprotocolentries":
        return {
            "current_protocol_entries": [
                {
                    "protocol_entry_key": "ALLOW_NONSCRAPER_NODE_STATS_DOWNLOAD",
                    "protocol_entry_value": "false",
                    "current_protocol_entry_tx_hash": "90282b58f9dfa2163171ddca0a6b0f2bcc381a46750fc9461663104bcb2bba0a",
                    "previous_protocol_entry_tx_hash": "8b5177c991abe98184753ab143793346f1ae575b813f4ec40d9637a6f5c6d89b",
                    "protocol_entry_timestamp": 1689331707,
                    "protocol_entry_time": "2023-07-14 10:48:27 UTC",
                    "protocol_entry_status": "Active",
                },
                {
                    "protocol_entry_key": "EXTERNAL_ADAPTER_PROJECTS",
                    "protocol_entry_value": "folding@home",
                    "current_protocol_entry_tx_hash": "e7941efbb1027387a859e0735c9114470a2a0b4c9abc0490d7b59ebab470b068",
                    "previous_protocol_entry_tx_hash": "3348ed93f440b90ccc6993c40b998e1b74c025233163b9374542789dae3dfa1d",
                    "protocol_entry_timestamp": 1704864027,
                    "protocol_entry_time": "2024-01-10 05:20:27 UTC",
                    "protocol_entry_status": "Active",
                },
                {
                    "protocol_entry_key": "REQUIRE_TEAM_WHITELIST_MEMBERSHIP",
                    "protocol_entry_value": "false",
                    "current_protocol_entry_tx_hash": "cdcfb01965b3b88e313e71ccf98dfcbba3821ebf04a8cdd31e9ff0888d1aa94b",
                    "previous_protocol_entry_tx_hash": "c1e7d087c71aa1097640b5378026f184ebb350f740ffa47c1d1fa3b8520f30d3",
                    "protocol_entry_timestamp": 1704863756,
                    "protocol_entry_time": "2024-01-10 05:15:56 UTC",
                    "protocol_entry_status": "Active",
                },
                {
                    "protocol_entry_key": "SCRAPER_MISBEHAVING_NODE_BANSCORE",
                    "protocol_entry_value": "20",
                    "current_protocol_entry_tx_hash": "d9df7ae822080b2d45fc29a1fd9f99671fabbe8a26c364a25654f7bc181fbfd1",
                    "previous_protocol_entry_tx_hash": "e0030e3e647496f2c29b6ba25fd1a78c524668f800ad97b3b2d22b2fb972abd9",
                    "protocol_entry_timestamp": 1704863846,
                    "protocol_entry_time": "2024-01-10 05:17:26 UTC",
                    "protocol_entry_status": "Active",
                },
                {
                    "protocol_entry_key": "TEAM_WHITELIST",
                    "protocol_entry_value": "Gridcoin<>The Final Front Ear<>GPU Users Group<>UK BOINC Team<>Rechenkraft.net<>Pesulappu",
                    "current_protocol_entry_tx_hash": "863aeffa25a89b0bb8973b0ebadbce57da2b1d1003279a122461242ef2c9cd8b",
                    "previous_protocol_entry_tx_hash": "cea5a8ccdb1800893b372365a5f4257d0d7d6eefe4cc5be6b20c617e45aa08e7",
                    "protocol_entry_timestamp": 1704864066,
                    "protocol_entry_time": "2024-01-10 05:21:06 UTC",
                    "protocol_entry_status": "Active",
                },
                {
                    "protocol_entry_key": "blockreward1",
                    "protocol_entry_value": "7629373193",
                    "current_protocol_entry_tx_hash": "6c578ee5f26887528e1ff19ea1b1fd5f0955813a7b5a3e2d47fce5d9c98639a3",
                    "previous_protocol_entry_tx_hash": "null",
                    "protocol_entry_timestamp": 1780288863,
                    "protocol_entry_time": "2026-06-01 04:41:03 UTC",
                    "protocol_entry_status": "Active",
                },
                {
                    "protocol_entry_key": "magnitudeunit",
                    "protocol_entry_value": "103050/100000",
                    "current_protocol_entry_tx_hash": "a343a7de035314a697697a41754963945fd0af0160f4caa277212f2f258ec69e",
                    "previous_protocol_entry_tx_hash": "null",
                    "protocol_entry_timestamp": 1780288865,
                    "protocol_entry_time": "2026-06-01 04:41:05 UTC",
                    "protocol_entry_status": "Active",
                },
                {
                    "protocol_entry_key": "magnitudeweightfactor",
                    "protocol_entry_value": "618034/1000000",
                    "current_protocol_entry_tx_hash": "136cb7578c1c81a7cbc130d7fb8f38c242ab68db0b121cd0daae4f89a94ede03",
                    "previous_protocol_entry_tx_hash": "null",
                    "protocol_entry_timestamp": 1780288898,
                    "protocol_entry_time": "2026-06-01 04:41:38 UTC",
                    "protocol_entry_status": "Active",
                },
            ]
        }
    if m == "listsidestakes":
        return [
            {"address": "S6DemoSciencePool00000000000000002", "allocation": 5.0, "description": "BOINC Science Fund", "status": "Active"},
        ]
    if m == "magnitude":
        if is_inv:
            raise RuntimeError("No data for non-cruncher.")
        return {
            "CPID": cpid,
            "Magnitude (Last Superblock)": mag,
            "Current Magnitude Unit": mag_unit,
            "Owed": 872.40 if not is_test else 1948.60,
            "Accrual Days": 24.5,
            "Expected Earnings (Daily)": round(mag * mag_unit, 4),
            "Expected Earnings (14 days)": round(mag * mag_unit * 14.0, 4),
            "Lifetime Research Paid": 28_450.50 if not is_test else 64_120.0,
            "Lifetime Magnitude Average": round(mag * 0.94, 2),
            "Lifetime Payments": 318,
        }
    if m == "superblocks":
        lookback = int(p[0]) if p else 14
        disp_contract = bool(p[1]) if len(p) >= 2 else False
        req_cpid = str(p[2]) if len(p) >= 3 else ""
        return _demo_superblocks(lookback, req_cpid, is_test, display_contract=disp_contract)
    if m == "convergencereport":
        return _demo_convergence_report(is_test)
    if m == "listmanifests":
        return _demo_list_manifests(is_test)
    if m == "currentcontractaverage":
        return _demo_contract_average(is_test)
    if m == "getblockcount":
        return best
    if m == "listpolls":
        inc_fin = bool(p[0]) if p else False
        polls = [
            {
                "id": "demo-poll-001",
                "title": "Whitelist Project Renewal: MilkyWay@home",
                "question": "Should MilkyWay@home remain whitelisted for the next cycle?",
                "poll_type": "Project",
                "weight_type": "Magnitude + Balance",
                "response_type": "Yes/No/Abstain",
                "expiration": "2027-01-15 18:00:00",
                "expired": False,
                "votes": 148,
                "url": "https://gridcoin.us",
                "choices": [{"id": 0, "label": "Yes"}, {"id": 1, "label": "No"}, {"id": 2, "label": "Abstain"}],
            },
            {
                "id": "demo-poll-002",
                "title": "Community Science Outreach Grant Q1",
                "question": "Approve 50,000 GRC foundation funding for university BOINC outreach?",
                "poll_type": "Outreach",
                "weight_type": "Magnitude + Balance",
                "response_type": "Yes/No/Abstain",
                "expiration": "2027-01-22 12:00:00",
                "expired": False,
                "votes": 94,
                "url": "https://gridcoin.us",
                "choices": [{"id": 0, "label": "Yes"}, {"id": 1, "label": "No"}, {"id": 2, "label": "Abstain"}],
            },
        ]
        if inc_fin:
            polls.append({
                "id": "demo-poll-000",
                "title": "Prairie Dawn Protocol Feature Signal",
                "question": "Support block v16 post-quantum signature roadmap?",
                "poll_type": "Development",
                "weight_type": "Magnitude + Balance",
                "response_type": "Yes/No/Abstain",
                "expiration": "2026-12-10 00:00:00",
                "expired": True,
                "votes": 312,
                "url": "https://gridcoin.us",
                "choices": [{"id": 0, "label": "Yes"}, {"id": 1, "label": "No"}, {"id": 2, "label": "Abstain"}],
            })
        return polls
    if m == "getpollresults":
        pid = str(p[0] or "") if p else ""
        if pid == "demo-poll-000":
            return {
                "poll_title": "Prairie Dawn Protocol Feature Signal",
                "poll_expired": True,
                "poll_results_validated": True,
                "vote_percent_avw": 34.8,
                "votes": 312,
                "top_choice": "Yes",
                "responses": [
                    {"id": 0, "choice": "Yes", "votes": 248, "weight": 8420000.0},
                    {"id": 1, "choice": "No", "votes": 39, "weight": 1120000.0},
                    {"id": 2, "choice": "Abstain", "votes": 25, "weight": 460000.0},
                ],
                "total_weight": 10000000.0,
            }
        if pid == "demo-poll-002":
            return {
                "poll_title": "Community Science Outreach Grant Q1",
                "poll_expired": False,
                "poll_results_validated": False,
                "vote_percent_avw": 13.4,
                "votes": 94,
                "top_choice": "Yes",
                "responses": [
                    {"id": 0, "choice": "Yes", "votes": 62, "weight": 3400000.0},
                    {"id": 1, "choice": "No", "votes": 21, "weight": 1150000.0},
                    {"id": 2, "choice": "Abstain", "votes": 11, "weight": 450000.0},
                ],
                "total_weight": 5000000.0,
            }
        return {
            "poll_title": "Whitelist Project Renewal: MilkyWay@home",
            "poll_expired": False,
            "poll_results_validated": True,
            "vote_percent_avw": 26.5,
            "votes": 148,
            "top_choice": "Yes",
            "responses": [
                {"id": 0, "choice": "Yes", "votes": 118, "weight": 6850000.0},
                {"id": 1, "choice": "No", "votes": 18, "weight": 920000.0},
                {"id": 2, "choice": "Abstain", "votes": 12, "weight": 410000.0},
            ],
            "total_weight": 8180000.0,
        }
    if m == "listaddressgroupings":
        addr = "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001"
        return [
            [
                [addr, round(bal * 0.72, 4), "Primary Staking"],
                [f"{addr[:-1]}3", round(bal * 0.14, 4)],
            ],
            [
                [f"{addr[:-1]}2", round(bal * 0.14, 4), "BOINC Rewards"],
                [f"{addr[:-1]}4", 0.0, "Archive Receive"],
            ],
        ]
    if m == "listreceivedbyaddress":
        addr = "mvDemoTestWallet000000000000000001" if is_test else "S6DemoMainWallet000000000000000001"
        return [
            {"address": addr, "label": "Primary Staking", "amount": bal, "confirmations": 1200},
            {"address": f"{addr[:-1]}2", "label": "BOINC Rewards", "amount": 4200.0, "confirmations": 640},
        ]
    if m == "validateaddress":
        a = str(p[0]) if p else ""
        return {"isvalid": len(a) >= 24, "address": a, "ismine": a.startswith(("S6DemoMain", "mvDemoTest"))}
    if m == "getnettotals":
        elapsed = max(1.0, time.time() - _DEMO_START_TS)
        # Smooth organic RX/TX movement so Live Net Traffic chart animates cleanly in --demo
        rx = int(1_420_000_000 + elapsed * (18_000 + 9_500 * math.sin(elapsed * 0.5)))
        tx = int(580_000_000 + elapsed * (6_400 + 3_200 * math.cos(elapsed * 0.4)))
        return {"totalbytesrecv": rx, "totalbytessent": tx, "timemillis": int(time.time() * 1000)}
    if m == "listbanned":
        return []
    if m == "getmempoolinfo":
        return {
            "size": 4,
            "bytes": 2180,
            "usage": 14800,
            "maxmempool": 300_000_000,
            "mempoolminfee": 0.0001,
        }
    if m == "getrawmempool":
        verbose = bool(p[0]) if p else False
        mp = _demo_raw_mempool(is_test)
        return mp if verbose else list(mp.keys())

    # Mutating / admin RPCs are safely blocked in demo mode
    raise RuntimeError("Demo mode: read-only simulation (no live daemon modified).")


def demo_rpc_batch(node_cfg, calls):
    out = {}
    for i, (method, params) in enumerate(calls):
        try:
            out[i] = (demo_rpc_call(node_cfg, method, params), None)
        except Exception as exc:
            out[i] = (None, str(exc))
    return out


def demo_log_entries(node_cfg):
    """Return clean, synthetic debug.log entries with zero private data."""
    now = _now_int()
    is_test = _is_test_node(node_cfg)
    best = _base_height(is_test)
    net_lbl = "testnet" if is_test else "mainnet"
    raw_lines = [
        (300, "info", f"Gridcoin Monitor --demo simulation active ({net_lbl}, zero network I/O)"),
        (240, "ok", f"Connected to 10 P2P peers on {net_lbl}; network clock quorum active"),
        (195, "info", f"Superblock {(best // 960) * 960:,} verified (14 whitelisted BOINC projects)"),
        (150, "ok", f"Proof-of-Stake kernel active; wallet unlocked for staking only"),
        (110, "info", f"UpdateTip: new best=aa{best - 2:012x}... height={best - 2:,} tx=4"),
        (65, "warn", "Peer 198.51.100.28:32749 high latency (182 ms), keeping healthy outbound peers"),
        (30, "ok", f"StakeMiner: eligible weight confirmed; monitoring height {best - 1:,}"),
        (5, "ok", f"UpdateTip: new best=aa{best:012x}... height={best:,} progress=1.000000"),
    ]
    entries = []
    for ago, sev, body in raw_lines:
        ts = datetime.datetime.fromtimestamp(now - ago, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entries.append({"time": ts, "severity": sev, "body": body, "raw": f"{ts} {body}"})
    return entries
