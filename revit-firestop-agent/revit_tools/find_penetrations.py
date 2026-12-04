# Find MEP penetrations of walls/floors, classify each one and flag duplicates. Read-only.
import time

from _common import FT
from _pen import collect_hosts, collect_meps, scan, RULES, PARALLEL_DEG, DUPLICATE_MM

ORDER = {"through": 0, "ends_inside": 1, "grazing": 2, "near_miss": 3, "parallel": 4}


def main():
    t0 = time.time()
    tol_mm = float(inputs.get("tolerance_mm", 25))
    host_cats = inputs.get("host_categories") or ["Walls", "Floors"]
    mep_cats = inputs.get("mep_categories") or ["Pipes", "Ducts"]
    hosts, h_skip = collect_hosts(doc, host_cats, bool(inputs.get("rated_only", False)),
                                  set(inputs["host_uids"]) if inputs.get("host_uids") else None)
    meps, m_skip = collect_meps(doc, mep_cats, set(inputs["mep_uids"]) if inputs.get("mep_uids") else None)
    rows = scan(hosts, meps, tol_mm / 1000.0 / FT)

    summary = {"by_class": {}, "by_needs_firestop": {}, "duplicates": 0}
    for r in rows:
        summary["by_class"][r["class"]] = summary["by_class"].get(r["class"], 0) + 1
        summary["by_needs_firestop"][r["needs_firestop"]] = summary["by_needs_firestop"].get(r["needs_firestop"], 0) + 1
        summary["duplicates"] += 1 if r.get("duplicate_of") else 0

    want_cls = set(inputs.get("classes") or [])
    want_need = set(inputs.get("needs_firestop") or [])
    if want_cls:
        rows = [r for r in rows if r["class"] in want_cls]
    if want_need:
        rows = [r for r in rows if r["needs_firestop"] in want_need]
    rows.sort(key=lambda r: (ORDER.get(r["class"], 9), r["clearance_mm"]))

    limit = max(1, min(int(inputs.get("limit", 50)), 200))
    offset = max(0, int(inputs.get("offset", 0)))
    brief = bool(inputs.get("brief", False))
    keep = ("pen_id", "host_uid", "host_type", "host_rating", "mep_uid", "mep_type", "size_mm", "class",
            "needs_firestop", "clearance_mm", "duplicate_of")
    page = rows[offset:offset + limit]
    if brief:
        page = [{k: r[k] for k in keep if k in r} for r in page]
    return {"ok": True, "tolerance_mm": tol_mm, "hosts_scanned": len(hosts), "mep_scanned": len(meps),
            "skipped": {"hosts": h_skip, "mep": m_skip}, "summary_all": summary,
            "total": len(rows), "offset": offset, "limit": limit, "rows": page,
            "rules": {"version": RULES, "parallel_deg": PARALLEL_DEG, "duplicate_mm": DUPLICATE_MM,
                      "near_miss": "pipe surface within tolerance_mm of a host face; clearance < 0 = grazing"},
            "seconds": round(time.time() - t0, 1)}


try:
    result = main()
except Exception as ex:
    import traceback
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex), "trace": traceback.format_exc()[-800:]}
