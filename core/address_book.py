"""Local Address Book persistence and lookup helpers (stored in config.json).

Post-Quantum guardrail: Never hardcode ECDSA address length limits; delegate
address validation to the daemon's `validateaddress` RPC when verifying entries.
"""

from core import config_manager


def _norm_network(net):
    s = str(net or "any").strip().lower()
    if s in ("test", "testnet"):
        return "testnet"
    if s in ("main", "mainnet"):
        return "mainnet"
    return "any"


def normalize_entries(raw):
    """Sanitize raw address_book list from config.json."""
    out = []
    seen = set()
    for item in (raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        addr = str(item.get("address") or "").strip()
        if not addr or addr in seen:
            continue
        seen.add(addr)
        out.append({
            "label": str(item.get("label") or "").strip() or addr[:12],
            "address": addr,
            "network": _norm_network(item.get("network")),
            "note": str(item.get("note") or "").strip(),
        })
    out.sort(key=lambda e: (e["label"].lower(), e["address"]))
    return out


def list_contacts(cfg, is_testnet=None):
    """Return address book entries, optionally filtered for mainnet or testnet."""
    entries = normalize_entries((cfg or {}).get("address_book"))
    if is_testnet is None:
        return entries
    want = "testnet" if is_testnet else "mainnet"
    return [e for e in entries if e["network"] in ("any", want)]


def upsert_contact(cfg, label, address, network="any", note=""):
    """Add or update a contact by address and save config.json atomically (0600)."""
    addr = str(address or "").strip()
    lbl = str(label or "").strip()
    if not addr:
        return False, "Address cannot be empty."
    if not lbl:
        return False, "Label cannot be empty."
    entries = normalize_entries((cfg or {}).get("address_book"))
    net = _norm_network(network)
    nt = str(note or "").strip()
    updated = False
    for e in entries:
        if e["address"] == addr:
            e["label"] = lbl
            e["network"] = net
            e["note"] = nt
            updated = True
            break
    if not updated:
        entries.append({"label": lbl, "address": addr, "network": net, "note": nt})
    entries.sort(key=lambda e: (e["label"].lower(), e["address"]))
    cfg["address_book"] = entries
    config_manager.save_config(cfg)
    return True, ("Updated contact." if updated else "Added contact.")


def delete_contact(cfg, address):
    """Remove a contact by address and save config.json."""
    addr = str(address or "").strip()
    entries = normalize_entries((cfg or {}).get("address_book"))
    kept = [e for e in entries if e["address"] != addr]
    if len(kept) == len(entries):
        return False, "Contact not found."
    cfg["address_book"] = kept
    config_manager.save_config(cfg)
    return True, "Contact removed."


def build_label_map(cfg):
    """Return {address: label} lookup dict for fast transaction enrichment."""
    return {e["address"]: e["label"] for e in normalize_entries((cfg or {}).get("address_book"))}


def enrich_transactions_with_labels(txs, cfg):
    """Fill missing transaction labels using local Address Book entries (returns new list)."""
    lmap = build_label_map(cfg)
    if not lmap:
        return list(txs or [])
    out = []
    for tx in (txs or []):
        if not isinstance(tx, dict):
            continue
        addr = tx.get("address") or ""
        if addr and not tx.get("label") and addr in lmap:
            copy = dict(tx)
            copy["label"] = lmap[addr]
            out.append(copy)
        else:
            out.append(tx)
    return out
