"""Non-blocking Gridcoin daemon (gridcoinresearchd) version parser & release update checker.

Compares the connected daemon's version against the latest official release on
gridcoin-community/Gridcoin-Research, distinguishing Leisure vs MANDATORY upgrades
and gracefully handling source-compiled / testnet dev builds without false alarms.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.request

from core.version import APP_VERSION, create_ssl_context

GRIDCOIN_REPO_SLUG = "gridcoin-community/Gridcoin-Research"
GRIDCOIN_RELEASES_URL = f"https://github.com/{GRIDCOIN_REPO_SLUG}/releases"
GRIDCOIN_LATEST_API_URL = f"https://api.github.com/repos/{GRIDCOIN_REPO_SLUG}/releases/latest"
CACHE_TTL_SECONDS = 12 * 3600

_CACHE_LOCK = threading.Lock()
_RELEASE_CACHE = {"ts": 0.0, "data": None}

_VER_TUPLE_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?")
_DEV_HINT_RE = re.compile(r"(?:-dirty\b|\bdev\b|\brc\d*\b|\bbeta\b|\balpha\b)", re.IGNORECASE)
_MANDATORY_RE = re.compile(r"\bmandatory\b|\bhard[\s-]*fork\b|\bconsensus\s+change", re.IGNORECASE)
_LEISURE_RE = re.compile(r"\bleisure\b", re.IGNORECASE)


def parse_daemon_version(subversion="", numeric_version=None):
    """Extract comparable version tuple, clean string, and dev-build flag from daemon metadata."""
    raw_sub = str(subversion or "").strip().strip("/")
    raw_ver = str(numeric_version or "").strip().strip("/")
    combined = raw_sub or raw_ver
    is_dev = bool(_DEV_HINT_RE.search(f"{raw_sub} {raw_ver}"))

    for candidate in (raw_sub, raw_ver):
        if not candidate:
            continue
        m = _VER_TUPLE_RE.search(candidate)
        if m:
            parts = tuple(int(g or 0) for g in m.groups())
            ver_str = ".".join(str(x) for x in parts)
            return {
                "tuple": parts,
                "version_str": ver_str,
                "is_dev_build": is_dev,
                "raw": candidate,
            }

    # Fallback: numeric client version (e.g. 5050000 -> 5.5.0.0)
    try:
        nv = int(numeric_version)
        if nv >= 1000000:
            maj = nv // 1000000
            minor = (nv % 1000000) // 10000
            rev = (nv % 10000) // 100
            build = nv % 100
            parts = (maj, minor, rev, build)
            return {
                "tuple": parts,
                "version_str": f"{maj}.{minor}.{rev}.{build}",
                "is_dev_build": is_dev,
                "raw": combined or str(nv),
            }
    except (TypeError, ValueError):
        pass

    return {
        "tuple": None,
        "version_str": combined or "Unknown",
        "is_dev_build": is_dev,
        "raw": combined,
    }


def classify_release_urgency(tag_name="", release_name="", body=""):
    """Classify an official Gridcoin release as 'mandatory' or 'leisure'."""
    header = f"{tag_name or ''} {release_name or ''}"
    if _MANDATORY_RE.search(header):
        return "mandatory"
    if _LEISURE_RE.search(header):
        return "leisure"
    first_chunk = (body or "")[:1200]
    if _MANDATORY_RE.search(first_chunk):
        return "mandatory"
    return "leisure"


def fetch_latest_gridcoin_release(force=False, timeout=6.0):
    """Fetch and cache the latest official Gridcoin-Research release metadata from GitHub."""
    now = time.time()
    with _CACHE_LOCK:
        cached = _RELEASE_CACHE.get("data")
        age = now - float(_RELEASE_CACHE.get("ts") or 0.0)
        if not force and cached is not None and age < CACHE_TTL_SECONDS:
            return dict(cached)

    req = urllib.request.Request(
        GRIDCOIN_LATEST_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"gridcoin_mon/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=float(timeout), context=create_ssl_context()) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError) as exc:
        return {"ok": False, "error": str(exc), "url": GRIDCOIN_RELEASES_URL}

    tag = str(payload.get("tag_name") or "").strip()
    name = str(payload.get("name") or tag).strip()
    body = str(payload.get("body") or "")
    html_url = str(payload.get("html_url") or GRIDCOIN_RELEASES_URL).strip()
    published = str(payload.get("published_at") or "").strip()
    parsed = parse_daemon_version(tag)
    urgency = classify_release_urgency(tag, name, body)

    data = {
        "ok": True,
        "tag_name": tag,
        "name": name,
        "version_str": parsed["version_str"],
        "version_tuple": parsed["tuple"],
        "urgency": urgency,
        "published_at": published,
        "url": html_url,
        "error": "",
    }
    with _CACHE_LOCK:
        _RELEASE_CACHE["ts"] = now
        _RELEASE_CACHE["data"] = dict(data)
    return data


def compare_daemon_to_release(summary, release_info):
    """Compare connected daemon summary against fetched Gridcoin release info.

    Returns dict with keys:
      status: 'up_to_date' | 'leisure_update' | 'mandatory_update' | 'dev_build' | 'unknown'
      update_available: bool
      urgency: 'mandatory' | 'leisure' | ''
      running_version, latest_version, release_name, release_url, summary_line
    """
    s = summary if isinstance(summary, dict) else {}
    running = parse_daemon_version(s.get("subversion") or "", s.get("version"))
    chain = str(s.get("chain") or "main").lower()
    is_testnet = (chain == "test") or bool(s.get("is_testnet"))

    rel = release_info if isinstance(release_info, dict) else {}
    latest_str = rel.get("version_str") or ""
    latest_tup = rel.get("version_tuple")
    rel_url = rel.get("url") or GRIDCOIN_RELEASES_URL
    rel_name = rel.get("name") or latest_str
    urgency = rel.get("urgency") or "leisure"

    if is_testnet or running["is_dev_build"]:
        tag = "Testnet / Source build" if is_testnet else "Development / Source build"
        extra = f" (latest mainnet: v{latest_str})" if latest_str else ""
        return {
            "status": "dev_build",
            "update_available": False,
            "urgency": "",
            "running_version": running["version_str"],
            "latest_version": latest_str,
            "release_name": rel_name,
            "release_url": rel_url,
            "summary_line": f"{tag} — {running['raw'] or running['version_str']}{extra}",
        }

    if not rel.get("ok") or not latest_tup or not running["tuple"]:
        err = rel.get("error") or ""
        return {
            "status": "unknown",
            "update_available": False,
            "urgency": "",
            "running_version": running["version_str"],
            "latest_version": latest_str,
            "release_name": rel_name,
            "release_url": rel_url,
            "summary_line": f"Running v{running['version_str']}" + (f" (update check unavailable: {err})" if err else ""),
        }

    if latest_tup > running["tuple"]:
        if urgency == "mandatory":
            return {
                "status": "mandatory_update",
                "update_available": True,
                "urgency": "mandatory",
                "running_version": running["version_str"],
                "latest_version": latest_str,
                "release_name": rel_name,
                "release_url": rel_url,
                "summary_line": f"MANDATORY Gridcoin daemon upgrade: v{latest_str} available (running v{running['version_str']})",
            }
        return {
            "status": "leisure_update",
            "update_available": True,
            "urgency": "leisure",
            "running_version": running["version_str"],
            "latest_version": latest_str,
            "release_name": rel_name,
            "release_url": rel_url,
            "summary_line": f"Gridcoin daemon update available (leisure): v{latest_str} (running v{running['version_str']})",
        }

    if running["tuple"] > latest_tup:
        return {
            "status": "dev_build",
            "update_available": False,
            "urgency": "",
            "running_version": running["version_str"],
            "latest_version": latest_str,
            "release_name": rel_name,
            "release_url": rel_url,
            "summary_line": f"Ahead of release — running v{running['version_str']} (latest release: v{latest_str})",
        }

    return {
        "status": "up_to_date",
        "update_available": False,
        "urgency": "",
        "running_version": running["version_str"],
        "latest_version": latest_str,
        "release_name": rel_name,
        "release_url": rel_url,
        "summary_line": f"Up to date (v{running['version_str']})",
    }
