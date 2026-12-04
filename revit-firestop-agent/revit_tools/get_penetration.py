# Full context for one host/MEP penetration: geometry row, host layers and function, MEP system and material,
# and the nearest other penetration on the same host. Read-only.
import Autodesk.Revit.DB as DB
from _common import FT, by_uid, lookup, param_text, EMPTY, ename
from _pen import Host, collect_meps, scan, norm, sub, MM_PER_FT

BIP = DB.BuiltInParameter


def layers(doc, t):
    try:
        cs = t.GetCompoundStructure()
    except Exception:
        return None
    if cs is None:
        return None
    out = []
    for l in cs.GetLayers():
        mat = doc.GetElement(l.MaterialId) if l.MaterialId.Value > 0 else None
        out.append({"function": str(l.Function), "material": ename(mat) if mat else None,
                    "width_mm": round(l.Width * MM_PER_FT, 1)})
    return out


def bip_text(doc, e, bip):
    p = e.get_Parameter(bip)
    return param_text(doc, p) if p is not None else EMPTY


def main():
    tol_mm = float(inputs.get("tolerance_mm", 25))
    host_e = by_uid(doc, inputs["host_uid"])
    mep_e = by_uid(doc, inputs["mep_uid"])
    host = Host(doc, host_e)
    if not host.ok:
        return {"ok": False, "error": "host has no usable solid (%s)" % getattr(host, "skip_reason", "no geometry")}
    meps, _ = collect_meps(doc, [mep_e.Category.Name, "Pipes", "Ducts"] if mep_e.Category.Name not in ("Pipes", "Ducts")
                           else ["Pipes", "Ducts"])
    rows = scan([host], meps, tol_mm / 1000.0 / FT)
    mine = [r for r in rows if r["mep_uid"] == mep_e.UniqueId]
    if not mine:
        return {"ok": True, "found": False, "tolerance_mm": tol_mm,
                "note": "no penetration or near miss within tolerance for this pair"}
    r = mine[0]
    others = [o for o in rows if o["mep_uid"] != mep_e.UniqueId]
    nearest = None
    if others:
        o = min(others, key=lambda o: norm(sub(o["point_m"], r["point_m"])))
        nearest = {"pen_id": o["pen_id"], "mep_uid": o["mep_uid"], "class": o["class"],
                   "distance_mm": round(norm(sub(o["point_m"], r["point_m"])) * 1000.0)}
    t = host.type
    r.update({
        "found": True, "ok": True, "tolerance_mm": tol_mm,
        "host": {"function": bip_text(doc, t, BIP.FUNCTION_PARAM) if t is not None else EMPTY,
                 "structural": lookup(doc, host_e, "Structural")[0],
                 "layers": layers(doc, t) if t is not None else None},
        "mep": {"system": bip_text(doc, mep_e, BIP.RBS_SYSTEM_NAME_PARAM),
                "system_classification": bip_text(doc, mep_e, BIP.RBS_SYSTEM_CLASSIFICATION_PARAM),
                "material": lookup(doc, mep_e, "Material")[0],
                "level": lookup(doc, mep_e, "Reference Level")[0],
                "comments": lookup(doc, mep_e, "Comments")[0]},
        "other_penetrations_on_host": len(others),
        "nearest_other_penetration": nearest,
    })
    return r


try:
    result = main()
except Exception as ex:
    import traceback
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex), "trace": traceback.format_exc()[-800:]}
