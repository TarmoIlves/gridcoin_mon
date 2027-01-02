"""Pure on-chain Superblock Delta analysis ("What Changed Since Yesterday?").

Compares two superblocks (typically the latest vs previous superblock from
`superblocks [2, true]`) to explain:
- Whitelist <-> Greylist / Added / Removed project transitions
- Per-project Total RAC, CPID count, and `RAC / 1 Mag` competition shifts
- Why the user's CPID Magnitude & daily GRC changed (network competition vs own RAC)
- Top network CPID magnitude gainers and losers (when contract magnitudes are present)
"""

import re

from core import block_explorer
from core import gridcoin_rpc
from core.config_manager import redact_secrets


DELTA_SORT_KEYS = (
    ("comp_abs", "|RAC/1Mag Δ%|"),
    ("comp_desc", "Harder First (Δ%↓)"),
    ("comp_asc", "Easier First (Δ%↑)"),
    ("rac_pct", "|Total RAC Δ%|"),
    ("user_mag", "Your Magnitude"),
    ("name", "Project Name"),
)


def _norm_key(name):
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val, default=0):
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _extract_contract_parts(sb_raw):
    """Extract normalized projects map, greylist set/map, and magnitudes map from one superblock item."""
    if not isinstance(sb_raw, dict):
        return {"projects": {}, "greylist": {}, "magnitudes": {}, "version": 0}

    c_obj = (
        sb_raw.get("contract_contents")
        if isinstance(sb_raw.get("contract_contents"), dict)
        else (sb_raw.get("contract") if isinstance(sb_raw.get("contract"), dict) else None)
    )
    projs_raw = None
    if c_obj and isinstance(c_obj.get("projects"), dict):
        projs_raw = c_obj["projects"]
    elif isinstance(sb_raw.get("projects"), dict):
        projs_raw = sb_raw["projects"]

    greylist = {}
    gl_list = (c_obj.get("project_greylist_status") if c_obj else None) or sb_raw.get("project_greylist_status") or []
    if isinstance(gl_list, list):
        for item in gl_list:
            if isinstance(item, dict):
                pn = str(item.get("project") or item.get("project_name") or item.get("name") or "").strip()
                st = str(item.get("status") or "Greylisted").strip()
                if pn:
                    greylist[_norm_key(pn)] = (pn, st)
            elif isinstance(item, str) and item.strip():
                greylist[_norm_key(item)] = (item.strip(), "Greylisted")
    elif isinstance(gl_list, dict):
        for pn, st in gl_list.items():
            if str(pn).strip():
                greylist[_norm_key(pn)] = (str(pn).strip(), str(st or "Greylisted").strip())

    projects = {}
    if isinstance(projs_raw, dict):
        for pname, pval in projs_raw.items():
            k = _norm_key(pname)
            if not k:
                continue
            dval = pval if isinstance(pval, dict) else {}
            has_avg = any(x in dval for x in ("average_rac", "avg_rac", "Average RAC"))
            has_tot = any(x in dval for x in ("total_rac", "Total RAC", "team_rac"))
            avg_v = _safe_float(
                dval.get("average_rac") if "average_rac" in dval else (dval.get("avg_rac") or dval.get("Average RAC")),
                0.0,
            )
            if has_tot:
                tot_v = _safe_float(dval.get("total_rac") or dval.get("Total RAC") or dval.get("team_rac"), 0.0)
            elif has_avg and ("rac" in dval or "RAC" in dval):
                tot_v = _safe_float(dval.get("rac") if "rac" in dval else dval.get("RAC"), 0.0)
            else:
                tot_v = _safe_float(dval.get("rac") or dval.get("RAC"), 0.0)
            tc_v = _safe_float(dval.get("total_credit") or dval.get("Total Credit"), 0.0)
            cp = _safe_int(dval.get("cpid_count") or dval.get("researchers_count") or dval.get("cpids"), 0)
            if cp <= 0 and tot_v > 0 and avg_v > 0:
                cp = max(1, int(round(tot_v / avg_v)))
            projects[k] = {
                "key": k,
                "name": str(pname).strip(),
                "display_name": str(pname).replace("_", " ").strip(),
                "total_rac": round(tot_v, 1),
                "avg_rac": round(avg_v, 1),
                "cpid_count": cp,
                "total_credit": round(tc_v, 1),
                "is_greylisted": k in greylist,
                "greylist_status": greylist[k][1] if k in greylist else "",
            }

    # Include greylisted projects even if omitted from `projects` dict
    for gk, (gname, gst) in greylist.items():
        if gk not in projects:
            projects[gk] = {
                "key": gk,
                "name": gname,
                "display_name": gname.replace("_", " ").strip(),
                "total_rac": 0.0,
                "avg_rac": 0.0,
                "cpid_count": 0,
                "total_credit": 0.0,
                "is_greylisted": True,
                "greylist_status": gst,
            }

    mags_raw = (c_obj.get("magnitudes") if c_obj else None) or sb_raw.get("magnitudes")
    magnitudes = {}
    if isinstance(mags_raw, dict):
        for cid, mv in mags_raw.items():
            cs = str(cid or "").strip()
            if cs:
                magnitudes[cs] = round(_safe_float(mv, 0.0), 2)

    return {
        "projects": projects,
        "greylist": greylist,
        "magnitudes": magnitudes,
        "version": _safe_int((c_obj or {}).get("version"), 0),
    }


def _parse_explain_magnitude_map(explain_mag):
    """Map normalized project key -> `{name, user_rac, user_mag, all_rac}`."""
    out = {}
    if not isinstance(explain_mag, list):
        return out
    for item in explain_mag:
        if not isinstance(item, dict):
            continue
        pname = str(item.get("Project") or item.get("project") or item.get("Name") or "").strip()
        if not pname or pname.lower() in ("total", "totals", "summary"):
            continue
        k = _norm_key(pname)
        if not k:
            continue
        out[k] = {
            "name": pname,
            "user_rac": round(_safe_float(item.get("RAC") if "RAC" in item else item.get("rac"), 0.0), 1),
            "user_mag": round(
                _safe_float(item.get("Magnitude") if "Magnitude" in item else item.get("magnitude"), 0.0), 2
            ),
            "all_rac": round(
                _safe_float(item.get("All Project RAC") or item.get("all_project_rac") or item.get("Total RAC"), 0.0),
                1,
            ),
        }
    return out


def _active_project_count(projects_map, raw_total_projects=0):
    """Count active (non-greylisted) projects earning from the 115,000 Magnitude pool."""
    if projects_map:
        active = sum(1 for p in projects_map.values() if not p.get("is_greylisted"))
        if active > 0:
            return active
        return len(projects_map)
    return max(0, int(raw_total_projects or 0))


def sort_project_deltas(rows, sort_key="comp_abs", ascending=False):
    """Return a newly sorted copy of `project_deltas` rows."""
    key = str(sort_key or "comp_abs")
    items = list(rows or [])

    if key == "name":
        items.sort(key=lambda r: (r.get("display_name") or r.get("name") or "").lower(), reverse=not ascending)
        return items
    if key == "comp_desc":
        items.sort(
            key=lambda r: (
                0 if r.get("pct_rac_per_1_mag") is not None else 1,
                -(r.get("pct_rac_per_1_mag") or 0.0),
                (r.get("display_name") or "").lower(),
            )
        )
        return items
    if key == "comp_asc":
        items.sort(
            key=lambda r: (
                0 if r.get("pct_rac_per_1_mag") is not None else 1,
                (r.get("pct_rac_per_1_mag") or 0.0),
                (r.get("display_name") or "").lower(),
            )
        )
        return items
    if key == "rac_pct":
        items.sort(
            key=lambda r: (
                abs(r.get("pct_total_rac") or 0.0),
                abs(r.get("delta_total_rac") or 0.0),
            ),
            reverse=not ascending,
        )
        return items
    if key == "user_mag":
        items.sort(
            key=lambda r: (
                float(r.get("user_mag") or 0.0),
                abs(r.get("pct_rac_per_1_mag") or 0.0),
            ),
            reverse=not ascending,
        )
        return items

    # Default `comp_abs`: status changes & largest |RAC/1Mag Δ%| first
    items.sort(
        key=lambda r: (
            1 if r.get("status_changed") else 0,
            abs(r.get("pct_rac_per_1_mag") or 0.0),
            abs(r.get("pct_total_rac") or 0.0),
        ),
        reverse=not ascending,
    )
    return items


def compute_superblock_delta(sb_latest, sb_prev, explain_mag=None, magnitude_unit=0.25, cpid=""):
    """Pure-function diff between two superblocks (`sb_latest` newer, `sb_prev` older).

    Accepts raw entries from Gridcoin's `superblocks [N, true]` RPC.
    """
    norm_now = block_explorer._normalize_superblock_row(sb_latest) or {}
    norm_prev = block_explorer._normalize_superblock_row(sb_prev) or {}
    # Ensure chronological order if caller passed oldest first
    if norm_now.get("height", 0) < norm_prev.get("height", 0):
        sb_latest, sb_prev = sb_prev, sb_latest
        norm_now, norm_prev = norm_prev, norm_now

    mag_u = _safe_float(magnitude_unit, 0.25)
    if mag_u <= 0:
        mag_u = 0.25

    c_str = str(cpid or "").strip()
    valid_cpid = c_str if (c_str and c_str.upper() not in ("INVESTOR", "NONE", "-")) else ""

    c_now = _extract_contract_parts(sb_latest)
    c_prev = _extract_contract_parts(sb_prev)
    em_map = _parse_explain_magnitude_map(explain_mag)

    # Active project counts & per-project magnitude pool (115,000 / active_projects)
    act_now = _active_project_count(c_now["projects"], norm_now.get("total_projects", 0))
    act_prev = _active_project_count(c_prev["projects"], norm_prev.get("total_projects", 0))
    pool_now = round(115000.0 / float(act_now), 2) if act_now > 0 else 0.0
    pool_prev = round(115000.0 / float(act_prev), 2) if act_prev > 0 else 0.0
    pool_delta_pct = round(((pool_now - pool_prev) / pool_prev) * 100.0, 2) if (pool_now > 0 and pool_prev > 0) else 0.0

    interval_hours = None
    if norm_now.get("ts", 0) > 0 and norm_prev.get("ts", 0) > 0 and norm_now["ts"] >= norm_prev["ts"]:
        interval_hours = round((norm_now["ts"] - norm_prev["ts"]) / 3600.0, 2)
    interval_blocks = (
        (norm_now["height"] - norm_prev["height"])
        if (norm_now.get("height", 0) > 0 and norm_prev.get("height", 0) > 0)
        else None
    )

    # Resolve user magnitude in both superblocks (prefer RPC `magnitude`, fallback to contract `magnitudes`)
    user_mag_now = norm_now.get("user_magnitude")
    user_mag_prev = norm_prev.get("user_magnitude")
    if valid_cpid:
        if user_mag_now is None and valid_cpid in c_now["magnitudes"]:
            user_mag_now = c_now["magnitudes"][valid_cpid]
        if user_mag_prev is None and valid_cpid in c_prev["magnitudes"]:
            user_mag_prev = c_prev["magnitudes"][valid_cpid]

    all_keys = sorted(set(c_now["projects"].keys()) | set(c_prev["projects"].keys()))
    status_changes = []
    project_deltas = []

    for k in all_keys:
        pn = c_now["projects"].get(k)
        pp = c_prev["projects"].get(k)
        name = (pn or pp)["name"]
        dname = (pn or pp)["display_name"]

        st_prev = "Absent" if pp is None else ("Greylisted" if pp["is_greylisted"] else "Active")
        st_now = "Absent" if pn is None else ("Greylisted" if pn["is_greylisted"] else "Active")
        st_changed = st_prev != st_now

        if st_changed:
            if st_prev == "Active" and st_now == "Greylisted":
                kind, sev, lbl = "greylisted", "warn", "Active → Greylisted"
            elif st_prev == "Greylisted" and st_now == "Active":
                kind, sev, lbl = "restored", "ok", "Greylisted → Active"
            elif st_prev == "Absent" and st_now == "Active":
                kind, sev, lbl = "added", "ok", "Added (Active)"
            elif st_prev == "Absent" and st_now == "Greylisted":
                kind, sev, lbl = "added_grey", "warn", "Added (Greylisted)"
            elif st_now == "Absent":
                kind, sev, lbl = "removed", "err", f"{st_prev} → Removed"
            else:
                kind, sev, lbl = "changed", "muted", f"{st_prev} → {st_now}"
            status_changes.append({
                "key": k,
                "name": name,
                "display_name": dname,
                "from_status": st_prev,
                "to_status": st_now,
                "kind": kind,
                "severity": sev,
                "label": lbl,
                "detail": (pn or {}).get("greylist_status") or (pp or {}).get("greylist_status") or "",
            })

        rac_prev = pp["total_rac"] if pp else 0.0
        rac_now = pn["total_rac"] if pn else 0.0
        d_rac = round(rac_now - rac_prev, 1)
        pct_rac = round((d_rac / rac_prev) * 100.0, 2) if rac_prev > 0 else None

        avg_prev = pp["avg_rac"] if pp else 0.0
        avg_now = pn["avg_rac"] if pn else 0.0
        d_avg = round(avg_now - avg_prev, 1)
        pct_avg = round((d_avg / avg_prev) * 100.0, 2) if avg_prev > 0 else None

        cp_prev = pp["cpid_count"] if pp else 0
        cp_now = pn["cpid_count"] if pn else 0
        d_cp = (cp_now - cp_prev) if (cp_prev > 0 or cp_now > 0) else None

        r1m_prev = round(rac_prev / pool_prev, 1) if (st_prev == "Active" and rac_prev > 0 and pool_prev > 0) else 0.0
        r1m_now = round(rac_now / pool_now, 1) if (st_now == "Active" and rac_now > 0 and pool_now > 0) else 0.0
        d_r1m = round(r1m_now - r1m_prev, 1) if (r1m_prev > 0 and r1m_now > 0) else None
        pct_r1m = round(((r1m_now - r1m_prev) / r1m_prev) * 100.0, 2) if (r1m_prev > 0 and r1m_now > 0) else None

        em = em_map.get(k)
        u_mag = em["user_mag"] if em else 0.0
        u_rac = em["user_rac"] if em else 0.0

        # Estimate how much this project's competition/status shift moved user's magnitude (holding user RAC fixed)
        est_comp_mag_delta = None
        if u_mag > 0 or u_rac > 0:
            if st_prev == "Active" and st_now == "Active" and r1m_prev > 0 and r1m_now > 0:
                if u_rac > 0:
                    prev_implied = u_rac / r1m_prev
                    now_implied = u_rac / r1m_now
                    est_comp_mag_delta = round(now_implied - prev_implied, 2)
                elif u_mag > 0:
                    # mag_prev_equiv = u_mag * (r1m_now / r1m_prev)
                    est_comp_mag_delta = round(u_mag * (1.0 - (r1m_now / r1m_prev)), 2)
            elif st_prev == "Active" and st_now != "Active" and u_rac > 0 and r1m_prev > 0:
                est_comp_mag_delta = round(-(u_rac / r1m_prev), 2)
            elif st_prev != "Active" and st_now == "Active" and u_mag > 0:
                est_comp_mag_delta = round(u_mag, 2)

        project_deltas.append({
            "key": k,
            "name": name,
            "display_name": dname,
            "status_prev": st_prev,
            "status_now": st_now,
            "status_changed": st_changed,
            "total_rac_prev": rac_prev,
            "total_rac_now": rac_now,
            "delta_total_rac": d_rac,
            "pct_total_rac": pct_rac,
            "avg_rac_prev": avg_prev,
            "avg_rac_now": avg_now,
            "delta_avg_rac": d_avg,
            "pct_avg_rac": pct_avg,
            "cpids_prev": cp_prev,
            "cpids_now": cp_now,
            "delta_cpids": d_cp,
            "rac_per_1_mag_prev": r1m_prev,
            "rac_per_1_mag_now": r1m_now,
            "delta_rac_per_1_mag": d_r1m,
            "pct_rac_per_1_mag": pct_r1m,
            "user_mag": u_mag,
            "user_rac": u_rac,
            "user_grc_day": round(u_mag * mag_u, 2),
            "est_comp_mag_delta": est_comp_mag_delta,
        })

    project_deltas = sort_project_deltas(project_deltas, "comp_abs", ascending=False)

    # Top competition shifts (only active-to-active projects with valid pct_rac_per_1_mag)
    with_comp = [r for r in project_deltas if r.get("pct_rac_per_1_mag") is not None]
    harder = sorted((r for r in with_comp if r["pct_rac_per_1_mag"] > 0), key=lambda r: -r["pct_rac_per_1_mag"])[:3]
    easier = sorted((r for r in with_comp if r["pct_rac_per_1_mag"] < 0), key=lambda r: r["pct_rac_per_1_mag"])[:3]
    biggest_shift = max(with_comp, key=lambda r: abs(r["pct_rac_per_1_mag"]), default=None)

    # User CPID daily breakdown ("Why did my magnitude change?")
    user_projects = [
        r for r in project_deltas
        if (r["user_mag"] > 0 or r["user_rac"] > 0)
    ]
    user_projects.sort(key=lambda r: (-r["user_mag"], -abs(r.get("est_comp_mag_delta") or 0.0), r["display_name"].lower()))

    comp_impacts = [r["est_comp_mag_delta"] for r in user_projects if r.get("est_comp_mag_delta") is not None]
    est_net_comp_delta = round(sum(comp_impacts), 2) if comp_impacts else None

    user_mag_delta = None
    if user_mag_now is not None and user_mag_prev is not None:
        user_mag_delta = round(user_mag_now - user_mag_prev, 2)

    est_own_rac_delta = None
    if user_mag_delta is not None and est_net_comp_delta is not None:
        est_own_rac_delta = round(user_mag_delta - est_net_comp_delta, 2)

    grc_day_now = round(user_mag_now * mag_u, 2) if user_mag_now is not None else None
    grc_day_prev = round(user_mag_prev * mag_u, 2) if user_mag_prev is not None else None
    grc_day_delta = round(user_mag_delta * mag_u, 2) if user_mag_delta is not None else None

    explanation_text = _build_user_explanation(
        valid_cpid=valid_cpid,
        user_mag_now=user_mag_now,
        user_mag_prev=user_mag_prev,
        user_mag_delta=user_mag_delta,
        grc_day_delta=grc_day_delta,
        est_net_comp_delta=est_net_comp_delta,
        est_own_rac_delta=est_own_rac_delta,
        pool_delta_pct=pool_delta_pct,
        status_changes=status_changes,
        user_projects=user_projects,
    )

    # Top network CPID movers (when both superblocks contain contract magnitudes)
    top_gainers = []
    top_losers = []
    if c_now["magnitudes"] and c_prev["magnitudes"]:
        movers = []
        for cid in set(c_now["magnitudes"].keys()) | set(c_prev["magnitudes"].keys()):
            mn = c_now["magnitudes"].get(cid, 0.0)
            mp = c_prev["magnitudes"].get(cid, 0.0)
            dm = round(mn - mp, 2)
            if abs(dm) >= 0.05:
                movers.append({
                    "cpid": cid,
                    "mag_prev": mp,
                    "mag_now": mn,
                    "delta_mag": dm,
                    "delta_grc_day": round(dm * mag_u, 2),
                    "is_user": bool(valid_cpid and cid.lower() == valid_cpid.lower()),
                })
        top_gainers = sorted((m for m in movers if m["delta_mag"] > 0), key=lambda m: (-m["delta_mag"], m["cpid"]))[:10]
        top_losers = sorted((m for m in movers if m["delta_mag"] < 0), key=lambda m: (m["delta_mag"], m["cpid"]))[:10]

    beacons_now = norm_now.get("active_beacons", 0)
    beacons_prev = norm_prev.get("active_beacons", 0)
    cpids_now = norm_now.get("total_cpids", 0)
    cpids_prev = norm_prev.get("total_cpids", 0)

    return {
        "available": bool(norm_now.get("height") and norm_prev.get("height")),
        "has_contracts": bool(c_now["projects"] or c_prev["projects"]),
        "cpid": valid_cpid,
        "magnitude_unit": mag_u,
        "latest": {
            "height": norm_now.get("height", 0),
            "date": norm_now.get("date", "-"),
            "ts": norm_now.get("ts", 0),
            "hash": norm_now.get("hash", ""),
            "active_beacons": beacons_now,
            "total_cpids": cpids_now,
            "total_magnitude": norm_now.get("total_magnitude", 0.0),
            "active_projects": act_now,
            "project_mag_pool": pool_now,
        },
        "prev": {
            "height": norm_prev.get("height", 0),
            "date": norm_prev.get("date", "-"),
            "ts": norm_prev.get("ts", 0),
            "hash": norm_prev.get("hash", ""),
            "active_beacons": beacons_prev,
            "total_cpids": cpids_prev,
            "total_magnitude": norm_prev.get("total_magnitude", 0.0),
            "active_projects": act_prev,
            "project_mag_pool": pool_prev,
        },
        "interval_hours": interval_hours,
        "interval_blocks": interval_blocks,
        "beacons_delta": (beacons_now - beacons_prev) if (beacons_now or beacons_prev) else None,
        "cpids_delta": (cpids_now - cpids_prev) if (cpids_now or cpids_prev) else None,
        "active_projects_delta": act_now - act_prev,
        "pool_delta_pct": pool_delta_pct,
        "status_changes": status_changes,
        "project_deltas": project_deltas,
        "biggest_harder": harder,
        "biggest_easier": easier,
        "biggest_shift": biggest_shift,
        "user": {
            "cpid": valid_cpid,
            "mag_prev": user_mag_prev,
            "mag_now": user_mag_now,
            "mag_delta": user_mag_delta,
            "grc_day_prev": grc_day_prev,
            "grc_day_now": grc_day_now,
            "grc_day_delta": grc_day_delta,
            "est_network_comp_delta": est_net_comp_delta,
            "est_own_rac_delta": est_own_rac_delta,
            "projects": user_projects,
            "explanation": explanation_text,
        },
        "top_gainers": top_gainers,
        "top_losers": top_losers,
    }


def _build_user_explanation(
    valid_cpid,
    user_mag_now,
    user_mag_prev,
    user_mag_delta,
    grc_day_delta,
    est_net_comp_delta,
    est_own_rac_delta,
    pool_delta_pct,
    status_changes,
    user_projects,
):
    if not valid_cpid and user_mag_now is None and not user_projects:
        return "Investor / non-research wallet (no active CPID). Showing network-wide superblock & project competition shifts."
    if user_mag_delta is None:
        if user_projects and est_net_comp_delta is not None:
            return (
                f"Estimated network competition impact on your active projects: {est_net_comp_delta:+.2f} Mag "
                "(total CPID history unavailable for one of these superblocks)."
            )
        return "CPID magnitude comparison unavailable for these two superblocks."

    verb = "rose" if user_mag_delta > 0.005 else ("fell" if user_mag_delta < -0.005 else "held steady at")
    grc_part = f" ({grc_day_delta:+.2f} GRC/day)" if grc_day_delta is not None else ""
    if abs(user_mag_delta) < 0.005:
        head = f"Your Magnitude {verb} {user_mag_now:.2f}."
    else:
        head = f"Your Magnitude {verb} {user_mag_delta:+.2f}{grc_part} ({user_mag_prev:.2f} → {user_mag_now:.2f})."

    notes = []
    if est_net_comp_delta is not None and est_own_rac_delta is not None:
        notes.append(
            f"Network competition & project-pool shifts account for ~{est_net_comp_delta:+.2f} Mag, "
            f"while your own BOINC RAC change contributed ~{est_own_rac_delta:+.2f} Mag."
        )
    if abs(pool_delta_pct) >= 0.1:
        notes.append(f"Active project pool shifted {pool_delta_pct:+.1f}% per project.")
    affected_grey = [p["display_name"] for p in user_projects if p.get("status_changed")]
    if affected_grey:
        notes.append(f"Status transition on your project(s): {', '.join(affected_grey)}.")
    elif status_changes:
        notes.append(f"{len(status_changes)} network project status transition(s) occurred in this superblock.")
    return " ".join([head] + notes)


def fetch_superblock_delta(node_cfg, cpid="", lookback=2, timeout=16.0):
    """Fetch the latest two superblocks with full contracts (`superblocks [N, true]`) and compute delta."""
    lb = max(2, min(10, _safe_int(lookback, 2)))
    c_str = str(cpid or "").strip()
    valid_cpid = c_str if (c_str and c_str.upper() not in ("INVESTOR", "NONE", "-")) else ""

    sb_params = [lb, True, valid_cpid] if valid_cpid else [lb, True]
    em_params = [valid_cpid] if valid_cpid else []
    calls = [
        ("superblocks", sb_params),
        ("explainmagnitude", em_params),
        ("getmininginfo", []),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    sb_list, err_sb = res.get(0, (None, None))
    em_raw, _ = res.get(1, (None, None))
    mi_raw, _ = res.get(2, (None, None))

    if err_sb or not isinstance(sb_list, list) or len(sb_list) < 2:
        if isinstance(sb_list, list) and len(sb_list) < 2:
            return None, "Need at least 2 superblocks to compute a daily delta."
        return None, redact_secrets(str(err_sb or "Daemon did not return superblocks contract data."))

    if not valid_cpid and isinstance(mi_raw, dict):
        found = str(mi_raw.get("CPID") or mi_raw.get("cpid") or "").strip()
        if found and found.upper() not in ("INVESTOR", "NONE", "-"):
            valid_cpid = found
            # Refresh CPID magnitude if contract didn't include magnitudes map
            c0 = _extract_contract_parts(sb_list[0])
            if valid_cpid not in c0["magnitudes"]:
                try:
                    sb_cpid = gridcoin_rpc.rpc_call(node_cfg, "superblocks", [lb, True, valid_cpid], timeout=timeout)
                    if isinstance(sb_cpid, list) and len(sb_cpid) >= 2:
                        sb_list = sb_cpid
                except Exception:
                    pass

    mag_u = block_explorer._extract_mag_unit(mi_raw)
    # Sort newest-first by height so index 0 and 1 are guaranteed latest vs previous
    ordered = sorted(
        (x for x in sb_list if isinstance(x, dict)),
        key=lambda x: _safe_int(x.get("height") or x.get("block_height"), 0),
        reverse=True,
    )
    if len(ordered) < 2:
        return None, "Need at least 2 valid superblocks to compute a daily delta."

    data = compute_superblock_delta(
        ordered[0],
        ordered[1],
        explain_mag=em_raw if isinstance(em_raw, list) else [],
        magnitude_unit=mag_u,
        cpid=valid_cpid,
    )
    return data, ""
