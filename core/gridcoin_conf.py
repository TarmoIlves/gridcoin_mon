"""Section-aware gridcoinresearch.conf editor & concurrent addnode health checker (zero pip deps).

Features:
  - Curated Gridcoin daemon options with descriptions across 5 categories
    (Research & BOINC, Staking & Wallet, Network & Addnodes, RPC & Security, Logging & Perf).
  - Lossless INI parsing & merging that preserves all comments, blank lines,
    unknown keys, and separate [main] / [test] sections.
  - Local atomic 0600 save with .bak backup, plus hardened remote load/save
    via `ssh_remote.run_remote_python` (piped over stdin, never via remote argv).
  - Concurrent addnode reachability probe (DNS + TCP P2P port RTT + live daemon
    `getpeerinfo` cross-reference), dead-node pruning, list import, and live RPC apply.
"""

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import socket
import tempfile
import time

from core import config_manager, demo_data, gridcoin_rpc, node_ops, ssh_remote

MAINNET_P2P_PORT = 32749
TESTNET_P2P_PORT = 32748

# Category definitions (ordered tabs)
CONF_CATEGORIES = (
    ("research", "🔬 Research & BOINC", "BOINC CPID, email, organization tag, and side-staking"),
    ("staking", "⚡ Staking & Wallet", "Proof-of-Stake tuning, coin thresholds, and reserve balance"),
    ("network", "🌐 Network & Addnodes", "P2P connections, proxy, and live addnode health checker"),
    ("rpc", "🔐 RPC & Security", "Local JSON-RPC listener, binding, and credentials"),
    ("logging", "📋 Logging & Perf", "Debug logging, cache sizing, and startup verification"),
)

# Curated single-value option schema:
#   key: canonical key written to gridcoinresearch.conf
#   cat: category id from CONF_CATEGORIES
#   label: human-readable label
#   kind: "bool" | "int" | "float" | "str" | "secret" | "choice"
#   default: display hint when unset
#   placeholder: example value
#   choices: optional tuple for kind == "choice"
#   desc: clear explanation shown in GTK 4 & TUI
CONF_OPTIONS = (
    # Research & BOINC
    {
        "key": "email",
        "cat": "research",
        "label": "BOINC Email / Mode",
        "kind": "str",
        "default": "",
        "placeholder": "you@example.com  (or 'investor')",
        "desc": "BOINC project email used to match your CPID, or 'investor' for staking-only mode.",
    },
    {
        "key": "boincdatadir",
        "cat": "research",
        "label": "BOINC Data Directory",
        "kind": "str",
        "default": "",
        "placeholder": "/var/lib/boinc-client/",
        "desc": "Custom path to BOINC's client_state.xml directory (trailing slash recommended).",
    },
    {
        "key": "PrimaryCPID",
        "cat": "research",
        "label": "Primary CPID Override",
        "kind": "str",
        "default": "",
        "placeholder": "Auto-detected from BOINC",
        "desc": "Optional manual 32-hex CPID override (leave blank to auto-detect from BOINC).",
    },
    {
        "key": "org",
        "cat": "research",
        "label": "Organization Tag (org)",
        "kind": "str",
        "default": "",
        "placeholder": "e.g. MyNode~AMD",
        "desc": "Optional staker label written into minted blocks (widely used on Testnet to identify nodes).",
    },
    {
        "key": "enablesidestaking",
        "cat": "research",
        "label": "Enable Side-Staking",
        "kind": "bool",
        "default": "0",
        "placeholder": "",
        "desc": "Automatically split a percentage of minted rewards to the sidestake addresses below.",
    },
    # Staking & Wallet
    {
        "key": "staking",
        "cat": "staking",
        "label": "Enable Proof-of-Stake",
        "kind": "bool",
        "default": "1",
        "placeholder": "",
        "desc": "Enable staking/minting on this node (set to 0 to disable staking completely).",
    },
    {
        "key": "stakeefficiency",
        "cat": "staking",
        "label": "Stake Efficiency (%)",
        "kind": "float",
        "default": "75",
        "placeholder": "75 - 99",
        "desc": "Target staking efficiency % balancing UTXO size vs. 16-hour cooldown (default 75).",
    },
    {
        "key": "stakethreshold",
        "cat": "staking",
        "label": "Min UTXO Size to Stake (GRC)",
        "kind": "float",
        "default": "",
        "placeholder": "e.g. 50",
        "desc": "Ignore UTXOs smaller than this GRC amount during staking (reduces CPU overhead on dust).",
    },
    {
        "key": "minstakevalue",
        "cat": "staking",
        "label": "Min Stake Split Value (GRC)",
        "kind": "float",
        "default": "",
        "placeholder": "e.g. 800",
        "desc": "Minimum UTXO value in GRC before a staked output splits into two separate outputs.",
    },
    {
        "key": "reservebalance",
        "cat": "staking",
        "label": "Reserve Balance (GRC)",
        "kind": "float",
        "default": "0",
        "placeholder": "0",
        "desc": "Keep this amount of GRC excluded from staking so it always stays immediately spendable.",
    },
    {
        "key": "disablewallet",
        "cat": "staking",
        "label": "Disable Wallet",
        "kind": "bool",
        "default": "0",
        "placeholder": "",
        "desc": "Run daemon without loading wallet.dat (relay/explorer node only; cannot stake or send).",
    },
    # Network & Addnodes (addnode list handled separately in Network tab)
    {
        "key": "listen",
        "cat": "network",
        "label": "Accept Inbound P2P Connections",
        "kind": "bool",
        "default": "1",
        "placeholder": "",
        "desc": "Listen on P2P port (32749 mainnet / 32748 testnet) for incoming peers.",
    },
    {
        "key": "maxconnections",
        "cat": "network",
        "label": "Max Total Connections",
        "kind": "int",
        "default": "125",
        "placeholder": "125",
        "desc": "Maximum total inbound + outbound P2P peer connections.",
    },
    {
        "key": "maxoutboundconnections",
        "cat": "network",
        "label": "Max Outbound Connections",
        "kind": "int",
        "default": "8",
        "placeholder": "8",
        "desc": "Maximum outbound P2P connections initiated by this node.",
    },
    {
        "key": "proxy",
        "cat": "network",
        "label": "SOCKS5 Proxy",
        "kind": "str",
        "default": "",
        "placeholder": "127.0.0.1:9050",
        "desc": "Optional SOCKS5 proxy (host:port) for outbound P2P traffic (e.g. Tor).",
    },
    {
        "key": "onlynet",
        "cat": "network",
        "label": "Restrict Network (onlynet)",
        "kind": "choice",
        "choices": ("", "ipv4", "ipv6", "onion"),
        "default": "",
        "placeholder": "",
        "desc": "Restrict P2P networking strictly to one transport (blank = allow all).",
    },
    # RPC & Security
    {
        "key": "server",
        "cat": "rpc",
        "label": "Enable JSON-RPC Server",
        "kind": "bool",
        "default": "1",
        "placeholder": "",
        "desc": "Required (1) for Gridcoin Monitor and gridcoinresearchd CLI commands.",
    },
    {
        "key": "rpcport",
        "cat": "rpc",
        "label": "JSON-RPC Port",
        "kind": "int",
        "default": "15715",
        "placeholder": "15715 (mainnet) / 25715 (testnet)",
        "desc": "TCP port for JSON-RPC requests (default 15715 mainnet, 25715 testnet).",
    },
    {
        "key": "rpcbind",
        "cat": "rpc",
        "label": "RPC Bind Interface",
        "kind": "str",
        "default": "127.0.0.1",
        "placeholder": "127.0.0.1",
        "desc": "Keep set to 127.0.0.1 so RPC is never exposed plaintext on LAN/WAN (use SSH tunnel).",
    },
    {
        "key": "rpcallowip",
        "cat": "rpc",
        "label": "RPC Allowed IP",
        "kind": "str",
        "default": "127.0.0.1",
        "placeholder": "127.0.0.1",
        "desc": "Allowed client IP for JSON-RPC (keep 127.0.0.1 for Variant B SSH tunnel security).",
    },
    {
        "key": "rpcuser",
        "cat": "rpc",
        "label": "Static RPC Username",
        "kind": "str",
        "default": "",
        "placeholder": "Leave blank to use .cookie",
        "desc": "Optional static RPC username (leave blank to use automatic .cookie auth).",
    },
    {
        "key": "rpcpassword",
        "cat": "rpc",
        "label": "Static RPC Password",
        "kind": "secret",
        "default": "",
        "placeholder": "Leave blank to use .cookie",
        "desc": "Optional static RPC password (masked; never logged; leave blank for .cookie auth).",
    },
    # Logging & Performance
    {
        "key": "debug",
        "cat": "logging",
        "label": "Debug Log Categories",
        "kind": "str",
        "default": "",
        "placeholder": "e.g. stake,net,superblock or 0",
        "desc": "Enable extra logging categories in debug.log (blank or 0 for normal logging).",
    },
    {
        "key": "shrinkdebugfile",
        "cat": "logging",
        "label": "Shrink debug.log on Startup",
        "kind": "bool",
        "default": "1",
        "placeholder": "",
        "desc": "Automatically truncate debug.log on startup to avoid unbounded disk growth.",
    },
    {
        "key": "dbcache",
        "cat": "logging",
        "label": "Database Cache (MiB)",
        "kind": "int",
        "default": "",
        "placeholder": "e.g. 300",
        "desc": "LevelDB block/UTXO cache size in MiB (higher values speed up syncing).",
    },
    {
        "key": "par",
        "cat": "logging",
        "label": "Script Verify Threads",
        "kind": "int",
        "default": "0",
        "placeholder": "0 (auto)",
        "desc": "Number of script verification threads (0 = automatic based on CPU cores).",
    },
    {
        "key": "checkblocks",
        "cat": "logging",
        "label": "Startup Check Blocks",
        "kind": "int",
        "default": "288",
        "placeholder": "288",
        "desc": "How many recent blocks to verify at daemon startup (0 = check all).",
    },
    {
        "key": "checklevel",
        "cat": "logging",
        "label": "Startup Check Level",
        "kind": "choice",
        "choices": ("", "0", "1", "2", "3", "4"),
        "default": "",
        "placeholder": "",
        "desc": "Thoroughness of startup block database verification (0=minimal .. 4=strict).",
    },
)

_OPTION_BY_LOW = {opt["key"].lower(): opt for opt in CONF_OPTIONS}
_MULTI_KEYS_LOW = {"addnode", "sidestake"}

_DEMO_CONF_TEXT = """# Gridcoin Research daemon configuration (--demo simulation)
server=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
listen=1
maxconnections=64
shrinkdebugfile=1

[main]
email=researcher@example.org
boincdatadir=/var/lib/boinc-client/
staking=1
stakeefficiency=85
reservebalance=0
enablesidestaking=1
sidestake=S6DemoSideStakeAddress00000000001,10,Gridcoin Foundation
addnode=node.gridcoin.us
addnode=seed.gridcoin.network:32749
addnode=grc-eu1.example.net
addnode=old-dead-node.invalid
addnode=198.51.100.99:32749

[test]
email=researcher@example.org
org=DemoNode~AMD
staking=1
rpcport=25715
addnode=testnet-seed.gridcoin.network:32748
addnode=dead-testnet-peer.invalid:32748
"""


def default_p2p_port(network="mainnet"):
    return TESTNET_P2P_PORT if str(network or "").strip().lower() in ("test", "testnet") else MAINNET_P2P_PORT


def _chmod_safe(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def normalize_bool_str(val):
    s = str(val if val is not None else "").strip().lower()
    if s in ("1", "true", "yes", "on"):
        return "1"
    if s in ("0", "false", "no", "off"):
        return "0"
    return ""


def _section_matches_network(sec_name, want_test):
    s = (sec_name or "").strip().lower()
    if want_test:
        return s in ("test", "testnet")
    return s in ("main", "mainnet")


def detect_target_section(raw_text, network="mainnet", conf_path=""):
    """Determine which INI section ('', 'main', 'test', 'testnet') edits should target."""
    want_test = str(network or "").strip().lower() in ("test", "testnet")
    seen_sections = []
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            sn = s[1:-1].strip().lower()
            if sn and sn not in seen_sections:
                seen_sections.append(sn)

    if want_test:
        for cand in ("test", "testnet"):
            if cand in seen_sections:
                return cand
        # If editing a shared root gridcoinresearch.conf (not inside a testnet/ dir) that has [main], use [test]
        parent_name = os.path.basename(os.path.dirname((conf_path or "").rstrip("/\\"))).lower()
        if "main" in seen_sections or (conf_path and parent_name != "testnet"):
            return "test"
        return ""
    for cand in ("main", "mainnet"):
        if cand in seen_sections:
            return cand
    return ""


def parse_conf_for_editor(raw_text, network="mainnet", conf_path=""):
    """Parse gridcoinresearch.conf into curated values, addnodes, sidestakes, and section metadata."""
    want_test = str(network or "").strip().lower() in ("test", "testnet")
    target_sec = detect_target_section(raw_text, network=network, conf_path=conf_path)

    global_single = {}
    sec_single = {}
    global_addnodes = []
    sec_addnodes = []
    global_sidestakes = []
    sec_sidestakes = []
    extra_opts = []

    cur_sec = ""
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            cur_sec = s[1:-1].strip().lower()
            continue
        if "=" not in s:
            continue
        raw_k, raw_v = s.split("=", 1)
        k_clean = raw_k.strip()
        k_low = k_clean.lower()
        v_clean = raw_v.strip()

        in_global = (cur_sec == "")
        in_target = (cur_sec == target_sec) if target_sec else in_global
        if not in_global and not in_target:
            continue

        if k_low == "addnode":
            if v_clean:
                if in_target and target_sec:
                    if v_clean not in sec_addnodes:
                        sec_addnodes.append(v_clean)
                elif in_global:
                    if v_clean not in global_addnodes:
                        global_addnodes.append(v_clean)
            continue

        if k_low == "sidestake":
            if v_clean:
                if in_target and target_sec:
                    if v_clean not in sec_sidestakes:
                        sec_sidestakes.append(v_clean)
                elif in_global:
                    if v_clean not in global_sidestakes:
                        global_sidestakes.append(v_clean)
            continue

        opt = _OPTION_BY_LOW.get(k_low)
        if opt is not None:
            canon = opt["key"]
            if opt["kind"] == "bool":
                v_clean = normalize_bool_str(v_clean)
            if in_target and target_sec:
                sec_single[canon] = v_clean
            elif in_global:
                global_single[canon] = v_clean
        elif in_target:
            extra_opts.append((k_clean, v_clean))

    merged_values = {}
    inherited = set()
    for opt in CONF_OPTIONS:
        ck = opt["key"]
        if ck in sec_single:
            merged_values[ck] = sec_single[ck]
        elif ck in global_single:
            merged_values[ck] = global_single[ck]
            if target_sec:
                inherited.add(ck)
        else:
            merged_values[ck] = ""

    # Combine addnodes/sidestakes: target section entries plus global ones (deduped)
    addnodes = list(sec_addnodes) if target_sec else list(global_addnodes)
    if target_sec:
        for item in global_addnodes:
            if item not in addnodes:
                addnodes.append(item)

    sidestakes = list(sec_sidestakes) if target_sec else list(global_sidestakes)
    if target_sec:
        for item in global_sidestakes:
            if item not in sidestakes:
                sidestakes.append(item)

    return {
        "values": merged_values,
        "inherited_global": inherited,
        "addnodes": addnodes,
        "sidestakes": sidestakes,
        "extra_options": extra_opts,
        "target_section": target_sec,
        "network": "testnet" if want_test else "mainnet",
    }


def _validate_conf_value(key, val):
    s = str(val if val is not None else "")
    if any(ch in s for ch in ("\x00", "\r", "\n")):
        raise ValueError(f"Option '{key}' contains invalid newline or control characters")
    return s.strip()


def merge_conf_text(
    original_text,
    values,
    addnodes=None,
    sidestakes=None,
    network="mainnet",
    conf_path="",
    target_section=None,
):
    """Merge edited curated values, addnodes, and sidestakes into gridcoinresearch.conf losslessly.

    Preserves all comments, blank lines, unknown options, and unrelated INI sections.
    """
    orig = original_text or ""
    t_sec = detect_target_section(orig, network=network, conf_path=conf_path) if target_section is None else str(target_section).strip().lower()

    # Validate & normalize requested single-value updates
    desired_single = {}
    for opt in CONF_OPTIONS:
        ck = opt["key"]
        if ck not in (values or {}):
            continue
        raw_v = _validate_conf_value(ck, values.get(ck, ""))
        if opt["kind"] == "bool":
            raw_v = normalize_bool_str(raw_v)
        elif opt["kind"] == "int" and raw_v:
            try:
                int(raw_v)
            except ValueError:
                raise ValueError(f"{opt['label']} ({ck}) must be an integer")
        elif opt["kind"] == "float" and raw_v:
            try:
                float(raw_v)
            except ValueError:
                raise ValueError(f"{opt['label']} ({ck}) must be a number")
        elif opt["kind"] == "choice" and raw_v and raw_v not in opt.get("choices", ()):
            raise ValueError(f"{opt['label']} ({ck}) must be one of: {', '.join(c or '(blank)' for c in opt['choices'])}")
        desired_single[ck.lower()] = (ck, raw_v)

    clean_addnodes = []
    if addnodes is not None:
        for item in addnodes:
            v = _validate_conf_value("addnode", item)
            if v and v not in clean_addnodes:
                clean_addnodes.append(v)

    clean_sidestakes = []
    if sidestakes is not None:
        for item in sidestakes:
            v = _validate_conf_value("sidestake", item)
            if v and v not in clean_sidestakes:
                clean_sidestakes.append(v)

    # Track global values when editing a named section so we don't duplicate unchanged global keys
    parsed_orig = parse_conf_for_editor(orig, network=network, conf_path=conf_path)
    orig_global_same = set()
    if t_sec:
        for ck in parsed_orig["inherited_global"]:
            kl = ck.lower()
            if kl in desired_single and desired_single[kl][1] == parsed_orig["values"].get(ck, ""):
                orig_global_same.add(kl)

    lines = orig.splitlines()
    out_lines = []
    cur_sec = ""
    target_section_found = (t_sec == "")
    written_single = set()
    insert_multi_idx = None

    def _flush_pending_into(buf):
        """Append any newly set curated keys + addnodes + sidestakes before leaving target section."""
        nonlocal insert_multi_idx
        extras = []
        for kl, (ck, val) in desired_single.items():
            if kl in written_single or kl in orig_global_same:
                continue
            if val != "":
                extras.append(f"{ck}={val}")
                written_single.add(kl)
        if sidestakes is not None:
            for ss in clean_sidestakes:
                extras.append(f"sidestake={ss}")
        if addnodes is not None:
            for an in clean_addnodes:
                extras.append(f"addnode={an}")
        if not extras:
            return
        if insert_multi_idx is not None and 0 <= insert_multi_idx <= len(buf):
            buf[insert_multi_idx:insert_multi_idx] = extras
        else:
            # Trim trailing blank lines inside section before appending so formatting stays clean
            trailing_blanks = []
            while buf and buf[-1].strip() == "":
                trailing_blanks.append(buf.pop())
            buf.extend(extras)
            buf.extend(reversed(trailing_blanks))
        insert_multi_idx = None

    flushed_target = False

    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if cur_sec == t_sec and target_section_found and not flushed_target:
                _flush_pending_into(out_lines)
                flushed_target = True
            cur_sec = s[1:-1].strip().lower()
            if cur_sec == t_sec:
                target_section_found = True
            out_lines.append(line)
            continue

        if cur_sec != t_sec or not s or s.startswith("#") or s.startswith(";") or "=" not in s:
            out_lines.append(line)
            continue

        raw_k, _raw_v = s.split("=", 1)
        kl = raw_k.strip().lower()

        if kl == "addnode" and addnodes is not None:
            if insert_multi_idx is None:
                insert_multi_idx = len(out_lines)
            continue

        if kl == "sidestake" and sidestakes is not None:
            if insert_multi_idx is None:
                insert_multi_idx = len(out_lines)
            continue

        if kl in desired_single:
            ck, new_val = desired_single[kl]
            written_single.add(kl)
            if new_val != "":
                out_lines.append(f"{ck}={new_val}")
            # If new_val == "", omit line to unset key cleanly
            continue

        out_lines.append(line)

    if cur_sec == t_sec and target_section_found and not flushed_target:
        _flush_pending_into(out_lines)
        flushed_target = True

    if not target_section_found and t_sec:
        # Target section did not exist yet; append it cleanly at EOF if anything needs writing
        pending_check = any(
            val != "" and kl not in orig_global_same
            for kl, (_ck, val) in desired_single.items()
        ) or bool(clean_addnodes) or bool(clean_sidestakes)
        if pending_check:
            if out_lines and out_lines[-1].strip() != "":
                out_lines.append("")
            out_lines.append(f"[{t_sec}]")
            _flush_pending_into(out_lines)

    # Also drop any global addnode/sidestake duplicates that user explicitly removed when editing a named section
    if t_sec and (addnodes is not None or sidestakes is not None):
        cleaned = []
        c_sec = ""
        for ln in out_lines:
            st = ln.strip()
            if st.startswith("[") and st.endswith("]"):
                c_sec = st[1:-1].strip().lower()
                cleaned.append(ln)
                continue
            if c_sec == "" and "=" in st and not st.startswith(("#", ";")):
                rk, rv = st.split("=", 1)
                rkl = rk.strip().lower()
                rv_s = rv.strip()
                if rkl == "addnode" and addnodes is not None and rv_s not in clean_addnodes:
                    continue
                if rkl == "sidestake" and sidestakes is not None and rv_s not in clean_sidestakes:
                    continue
            cleaned.append(ln)
        out_lines = cleaned

    text = "\n".join(out_lines).rstrip("\n")
    return (text + "\n") if text else ""


def resolve_local_conf_path(node_cfg):
    """Find the active local gridcoinresearch.conf path (existing or default target)."""
    net = str(node_cfg.get("network") or "mainnet").strip().lower()
    want_test = net in ("test", "testnet")
    dirs = gridcoin_rpc.resolve_local_data_dir_candidates(node_cfg)
    candidates = [os.path.join(d, "gridcoinresearch.conf") for d in dirs]
    if want_test:
        parent_conf = os.path.join(gridcoin_rpc.default_local_data_dir("mainnet"), "gridcoinresearch.conf")
        if parent_conf not in candidates:
            candidates.append(parent_conf)
    for cp in candidates:
        if os.path.isfile(cp):
            return cp, True
    # Default target when file doesn't exist yet
    return candidates[0], False


_REMOTE_CONF_READ_SCRIPT = """import json, os, sys
cfg = json.loads({payload!r})
network = (cfg.get("network") or "mainnet").strip().lower()
want_test = network in ("test", "testnet")
custom_dir = (cfg.get("data_dir") or "").strip()

if custom_dir:
    c_exp = os.path.expanduser(custom_dir)
    if want_test and os.path.basename(c_exp.rstrip("/")).lower() != "testnet":
        candidates = [os.path.join(c_exp, "testnet", "gridcoinresearch.conf"), os.path.join(c_exp, "gridcoinresearch.conf")]
    else:
        candidates = [os.path.join(c_exp, "gridcoinresearch.conf")]
        if want_test:
            candidates.append(os.path.join(os.path.dirname(c_exp.rstrip("/")), "gridcoinresearch.conf"))
else:
    root_dir = os.path.expanduser("~/.GridcoinResearch")
    if want_test:
        candidates = [os.path.join(root_dir, "testnet", "gridcoinresearch.conf"), os.path.join(root_dir, "gridcoinresearch.conf")]
    else:
        candidates = [os.path.join(root_dir, "gridcoinresearch.conf")]

chosen = candidates[0]
exists = False
content = ""
for cp in candidates:
    if os.path.isfile(cp):
        chosen = cp
        exists = True
        with open(cp, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        break

sys.stdout.write(json.dumps({{"path": chosen, "exists": exists, "content": content}}))
"""

_REMOTE_CONF_WRITE_SCRIPT = """import base64, json, os, shutil, sys, tempfile
cfg = json.loads({payload!r})
target = os.path.expanduser(cfg["path"])
raw_bytes = base64.b64decode(cfg["content_b64"].encode("ascii"))
parent = os.path.dirname(os.path.abspath(target))
os.makedirs(parent, mode=0o700, exist_ok=True)
backup_path = ""
if os.path.isfile(target):
    backup_path = target + ".bak"
    shutil.copy2(target, backup_path)
    try:
        os.chmod(backup_path, 0o600)
    except OSError:
        pass
fd, tmp_path = tempfile.mkstemp(prefix=".grc_conf_", suffix=".tmp", dir=parent)
try:
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    with os.fdopen(fd, "wb") as f:
        f.write(raw_bytes)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
except Exception:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass
    raise
sys.stdout.write(json.dumps({{"ok": True, "path": target, "backup": backup_path}}))
"""


def load_gridcoin_conf(node_cfg, timeout=8.0):
    """Load gridcoinresearch.conf locally or over hardened SSH stdin pipe.

    Returns (result_dict, error_str_or_None).
    """
    net = str((node_cfg or {}).get("network") or "mainnet").strip().lower()
    if demo_data.is_demo_mode():
        conf_path = "~/.GridcoinResearch/gridcoinresearch.conf (demo)"
        parsed = parse_conf_for_editor(_DEMO_CONF_TEXT, network=net, conf_path=conf_path)
        return {
            "path": conf_path,
            "exists": True,
            "is_remote": False,
            "is_demo": True,
            "raw_text": _DEMO_CONF_TEXT,
            "parsed": parsed,
        }, None

    if ssh_remote.is_local_host((node_cfg or {}).get("host")):
        conf_path, exists = resolve_local_conf_path(node_cfg or {})
        raw_text = ""
        if exists:
            try:
                with open(conf_path, "r", encoding="utf-8", errors="replace") as f:
                    raw_text = f.read()
            except OSError as exc:
                return None, f"Failed to read {conf_path}: {exc}"
        parsed = parse_conf_for_editor(raw_text, network=net, conf_path=conf_path)
        return {
            "path": conf_path,
            "exists": exists,
            "is_remote": False,
            "is_demo": False,
            "raw_text": raw_text,
            "parsed": parsed,
        }, None

    payload = json.dumps({
        "network": net,
        "data_dir": (node_cfg or {}).get("data_dir", ""),
    })
    try:
        out = ssh_remote.run_remote_python(
            node_cfg.get("host"),
            _REMOTE_CONF_READ_SCRIPT.format(payload=payload),
            ssh_user=node_cfg.get("ssh_user"),
            ssh_port=node_cfg.get("ssh_port", 22),
            ssh_jump=node_cfg.get("ssh_jump"),
            timeout=timeout,
        )
        data = json.loads(out or "{}")
    except Exception as exc:
        return None, str(exc)

    conf_path = str(data.get("path") or "~/.GridcoinResearch/gridcoinresearch.conf")
    raw_text = str(data.get("content") or "")
    parsed = parse_conf_for_editor(raw_text, network=net, conf_path=conf_path)
    return {
        "path": conf_path,
        "exists": bool(data.get("exists")),
        "is_remote": True,
        "is_demo": False,
        "raw_text": raw_text,
        "parsed": parsed,
    }, None


def save_gridcoin_conf(node_cfg, conf_path, new_text, timeout=10.0):
    """Atomically write gridcoinresearch.conf (0600 + .bak backup) locally or over SSH stdin."""
    if demo_data.is_demo_mode():
        return False, "Demo mode is read-only — gridcoinresearch.conf was not modified on disk."

    if "\x00" in (new_text or ""):
        return False, "Configuration text contains invalid NUL characters"

    clean_path = (conf_path or "").strip()
    if not clean_path:
        return False, "Target configuration file path is empty"

    raw_bytes = (new_text or "").encode("utf-8")

    if ssh_remote.is_local_host((node_cfg or {}).get("host")):
        target = os.path.expanduser(clean_path)
        parent = os.path.dirname(os.path.abspath(target))
        try:
            config_manager.ensure_private_dir(parent, secure=True)
            backup_path = ""
            if os.path.isfile(target):
                backup_path = target + ".bak"
                with open(target, "rb") as src, open(backup_path, "wb") as dst:
                    dst.write(src.read())
                _chmod_safe(backup_path, 0o600)
            fd, tmp_path = tempfile.mkstemp(prefix=".grc_conf_", suffix=".tmp", dir=parent)
            try:
                _chmod_safe(tmp_path, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(raw_bytes)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                os.replace(tmp_path, target)
                _chmod_safe(target, 0o600)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            bak_note = f" (backup: {os.path.basename(backup_path)})" if backup_path else ""
            return True, f"Saved {target}{bak_note}. Restart gridcoinresearchd to apply changes."
        except OSError as exc:
            return False, f"Failed to save {target}: {exc}"

    payload = json.dumps({
        "path": clean_path,
        "content_b64": base64.b64encode(raw_bytes).decode("ascii"),
    })
    try:
        out = ssh_remote.run_remote_python(
            node_cfg.get("host"),
            _REMOTE_CONF_WRITE_SCRIPT.format(payload=payload),
            ssh_user=node_cfg.get("ssh_user"),
            ssh_port=node_cfg.get("ssh_port", 22),
            ssh_jump=node_cfg.get("ssh_jump"),
            timeout=timeout,
        )
        res = json.loads(out or "{}")
    except Exception as exc:
        return False, str(exc)

    if res.get("ok"):
        bak = res.get("backup")
        bak_note = f" (backup: {os.path.basename(bak)})" if bak else ""
        return True, f"Saved remote {res.get('path', clean_path)}{bak_note}. Restart gridcoinresearchd to apply changes."
    return False, "Remote save failed"


# ---- Addnode Parser, Concurrent Health Probe & Live RPC Apply ----

_ADDNODE_LINE_RE = re.compile(r"^\s*(?:addnode\s*=\s*)?([^\s#;,]+)", re.IGNORECASE)


def parse_addnode_host_port(entry, network="mainnet"):
    """Parse 'host', 'host:port', '[ipv6]', or '[ipv6]:port' into (host, port, normalized_str)."""
    s = (entry or "").strip()
    if s.lower().startswith("addnode="):
        s = s.split("=", 1)[1].strip()
    def_port = default_p2p_port(network)
    if not s:
        return "", def_port, ""
    if s.startswith("["):
        end_br = s.find("]")
        if end_br != -1:
            h = s[1:end_br].strip()
            rest = s[end_br + 1:].strip()
            if rest.startswith(":") and rest[1:].isdigit():
                p = int(rest[1:])
                return h, p, f"[{h}]:{p}"
            return h, def_port, f"[{h}]"
    if s.count(":") == 1:
        hp, pp = s.rsplit(":", 1)
        if hp and pp.isdigit():
            p = int(pp)
            return hp.strip(), p, f"{hp.strip()}:{p}"
    return s, def_port, s


def parse_addnode_candidates(raw_text):
    """Extract deduplicated addnode host[:port] entries from pasted config/forum text."""
    out = []
    seen = set()
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue
        # Strip inline comment
        for cch in ("#", ";"):
            if cch in s:
                s = s.split(cch, 1)[0].strip()
        if not s:
            continue
        if s.lower().startswith("addnode="):
            s = s.split("=", 1)[1].strip()
        # Allow comma or whitespace separated tokens on a single line
        for tok in re.split(r"[\s,]+", s):
            cand = tok.strip()
            if not cand:
                continue
            if cand.lower().startswith("addnode="):
                cand = cand.split("=", 1)[1].strip()
            if not cand or "=" in cand or cand.startswith("[") and cand.endswith("]"):
                continue
            if len(cand) > 255 or any(ord(ch) < 32 for ch in cand):
                continue
            low = cand.lower()
            if low not in seen:
                seen.add(low)
                out.append(cand)
    return out


def _collect_live_daemon_peers(node_cfg):
    """Fetch currently connected peers from gridcoinresearchd for addnode cross-referencing."""
    peer_map = {}  # lower ip/host -> {subver, ping_ms, startingheight}
    if not node_cfg or demo_data.is_demo_mode():
        return peer_map
    try:
        peers = gridcoin_rpc.rpc_call(node_cfg, "getpeerinfo", [], timeout=4.0)
    except Exception:
        peers = []
    if isinstance(peers, list):
        for p in peers:
            if not isinstance(p, dict):
                continue
            addr = str(p.get("addr") or "").strip()
            ip_only = ssh_remote.strip_host_port(addr).lower()
            info = {
                "addr": addr,
                "subver": str(p.get("subver") or "").strip().strip("/"),
                "ping_ms": round(float(p.get("pingtime") or 0.0) * 1000.0, 1) if p.get("pingtime") is not None else None,
                "height": int(p.get("startingheight") or 0),
            }
            if addr:
                peer_map[addr.lower()] = info
            if ip_only:
                peer_map[ip_only] = info
    return peer_map


def _probe_single_addnode(entry, network="mainnet", peer_map=None, timeout=2.5):
    host, port, norm = parse_addnode_host_port(entry, network=network)
    if not host:
        return {
            "entry": entry,
            "host": "",
            "port": port,
            "status": "dead",
            "online": False,
            "connected": False,
            "rtt_ms": None,
            "resolved_ip": "",
            "subver": "",
            "reason": "Empty host",
        }
    if not (1 <= int(port) <= 65535):
        return {
            "entry": norm,
            "host": host,
            "port": port,
            "status": "dead",
            "online": False,
            "connected": False,
            "rtt_ms": None,
            "resolved_ip": "",
            "subver": "",
            "reason": f"Invalid port {port}",
        }

    pmap = peer_map or {}
    t0 = time.monotonic()
    try:
        infos = socket.getaddrinfo(host, int(port), type=socket.SOCK_STREAM)
    except socket.gaierror:
        return {
            "entry": norm,
            "host": host,
            "port": int(port),
            "status": "dead",
            "online": False,
            "connected": False,
            "rtt_ms": None,
            "resolved_ip": "",
            "subver": "",
            "reason": "DNS failed",
        }
    except OSError as exc:
        return {
            "entry": norm,
            "host": host,
            "port": int(port),
            "status": "dead",
            "online": False,
            "connected": False,
            "rtt_ms": None,
            "resolved_ip": "",
            "subver": "",
            "reason": str(exc)[:40],
        }

    resolved_ips = []
    for fam, _st, _proto, _cn, sockaddr in infos:
        ip_s = str(sockaddr[0])
        if ip_s not in resolved_ips:
            resolved_ips.append(ip_s)

    # Check if already connected in daemon's getpeerinfo (port-aware so dual-port hosts never false-match)
    has_explicit_port = (":" in norm and not norm.startswith("[")) or ("]:" in norm)
    matched_peer = pmap.get(norm.lower())
    if matched_peer is None:
        for ip_s in resolved_ips:
            ip_l = ip_s.lower()
            matched_peer = pmap.get(f"{ip_l}:{port}") or pmap.get(f"[{ip_l}]:{port}")
            if matched_peer is not None:
                break
    if matched_peer is None and not has_explicit_port:
        matched_peer = pmap.get(host.lower())
        if matched_peer is None:
            for ip_s in resolved_ips:
                cand = pmap.get(ip_s.lower())
                if cand is not None:
                    matched_peer = cand
                    break

    last_err = "Timeout"
    connected_tcp = False
    rtt_ms = None
    best_ip = resolved_ips[0] if resolved_ips else ""

    for fam, stype, proto, _cn, sockaddr in infos[:3]:
        s = None
        try:
            s = socket.socket(fam, stype, proto)
            s.settimeout(float(timeout))
            tc0 = time.monotonic()
            s.connect(sockaddr)
            rtt_ms = round((time.monotonic() - tc0) * 1000.0, 1)
            best_ip = str(sockaddr[0])
            connected_tcp = True
            break
        except socket.timeout:
            last_err = "Timeout"
        except ConnectionRefusedError:
            last_err = "Port closed"
        except OSError as exc:
            last_err = getattr(exc, "strerror", None) or "Unreachable"
        finally:
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    if matched_peer is not None:
        return {
            "entry": norm,
            "host": host,
            "port": int(port),
            "status": "connected",
            "online": True,
            "connected": True,
            "rtt_ms": rtt_ms if rtt_ms is not None else matched_peer.get("ping_ms"),
            "resolved_ip": best_ip,
            "subver": matched_peer.get("subver", ""),
            "reason": f"Connected ({matched_peer['subver']})" if matched_peer.get("subver") else "Connected",
        }

    if connected_tcp:
        return {
            "entry": norm,
            "host": host,
            "port": int(port),
            "status": "online",
            "online": True,
            "connected": False,
            "rtt_ms": rtt_ms if rtt_ms is not None else round((time.monotonic() - t0) * 1000.0, 1),
            "resolved_ip": best_ip,
            "subver": "",
            "reason": f"Online ({rtt_ms:.0f} ms)" if rtt_ms is not None else "Online",
        }

    return {
        "entry": norm,
        "host": host,
        "port": int(port),
        "status": "dead",
        "online": False,
        "connected": False,
        "rtt_ms": None,
        "resolved_ip": best_ip,
        "subver": "",
        "reason": str(last_err)[:36],
    }


def _demo_probe_addnode(entry, network="mainnet"):
    host, port, norm = parse_addnode_host_port(entry, network=network)
    low = (host or "").lower()
    if any(tok in low for tok in ("dead", "invalid", "offline", ".99")):
        reason = "DNS failed" if "invalid" in low else "Timeout"
        return {
            "entry": norm,
            "host": host,
            "port": int(port),
            "status": "dead",
            "online": False,
            "connected": False,
            "rtt_ms": None,
            "resolved_ip": "" if "invalid" in low else "198.51.100.99",
            "subver": "",
            "reason": reason,
        }
    if "seed" in low or "node.gridcoin" in low:
        return {
            "entry": norm,
            "host": host,
            "port": int(port),
            "status": "connected",
            "online": True,
            "connected": True,
            "rtt_ms": 34.0 if "node" in low else 52.0,
            "resolved_ip": "198.51.100.21",
            "subver": "Halford:5.5.0.0",
            "reason": "Connected (Halford:5.5.0.0)",
        }
    return {
        "entry": norm,
        "host": host,
        "port": int(port),
        "status": "online",
        "online": True,
        "connected": False,
        "rtt_ms": 68.0,
        "resolved_ip": "198.51.100.44",
        "subver": "",
        "reason": "Online (68 ms)",
    }


def probe_addnodes(entries, node_cfg=None, network="mainnet", timeout=2.5, max_workers=16):
    """Concurrently check addnode reachability (DNS + TCP P2P port + live daemon peer cross-ref).

    Returns (results_list_in_order, summary_dict).
    """
    items = [e.strip() for e in (entries or []) if str(e or "").strip()]
    if not items:
        return [], {"total": 0, "online": 0, "connected": 0, "dead": 0}

    if demo_data.is_demo_mode():
        results = [_demo_probe_addnode(e, network=network) for e in items]
    else:
        peer_map = _collect_live_daemon_peers(node_cfg)
        workers = max(1, min(int(max_workers or 16), len(items)))
        results = [None] * len(items)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            fut_map = {
                pool.submit(_probe_single_addnode, entry, network, peer_map, timeout): idx
                for idx, entry in enumerate(items)
            }
            for fut in as_completed(fut_map):
                idx = fut_map[fut]
                try:
                    results[idx] = fut.result()
                except Exception as exc:
                    h, p, n = parse_addnode_host_port(items[idx], network=network)
                    results[idx] = {
                        "entry": n or items[idx],
                        "host": h,
                        "port": p,
                        "status": "dead",
                        "online": False,
                        "connected": False,
                        "rtt_ms": None,
                        "resolved_ip": "",
                        "subver": "",
                        "reason": str(exc)[:36],
                    }

    connected_c = sum(1 for r in results if r.get("connected"))
    online_c = sum(1 for r in results if r.get("online"))
    dead_c = len(results) - online_c
    return results, {
        "total": len(results),
        "online": online_c,
        "connected": connected_c,
        "dead": dead_c,
    }


def apply_live_addnodes(node_cfg, entries):
    """Send live `addnode <host> add` RPC calls for entries so daemon connects without restart."""
    if demo_data.is_demo_mode():
        return False, "Demo mode is read-only — live addnode RPC is simulated."
    clean = [str(e).strip() for e in (entries or []) if str(e or "").strip()]
    if not clean:
        return False, "No addnodes to apply"
    ok_c = 0
    already_c = 0
    errs = []
    for entry in clean:
        ok, msg = node_ops.manage_peer(node_cfg, entry, "add")
        if ok:
            ok_c += 1
        elif "already added" in (msg or "").lower():
            already_c += 1
        else:
            errs.append(f"{entry}: {msg}")
    if errs and ok_c == 0 and already_c == 0:
        return False, f"Failed to add nodes: {errs[0]}"
    parts = [f"{ok_c} added"]
    if already_c:
        parts.append(f"{already_c} already active")
    if errs:
        parts.append(f"{len(errs)} failed")
    return True, f"Live addnode RPC: {', '.join(parts)}"
