# Parameters available on a category, with scope and how often they are filled.
import Autodesk.Revit.DB as DB
from _common import elements_of, type_of


def main():
    cat = inputs["category"]
    scope = inputs.get("scope", "both")
    els = elements_of(doc, cat)
    if not els:
        return {"ok": True, "category": cat, "elements": 0, "parameters": []}
    stats = {}

    def add(e, sc):
        for p in e.Parameters:
            d = p.Definition
            if d is None:
                continue
            k = (d.Name, sc)
            s = stats.setdefault(k, [str(p.StorageType), 0, 0])
            s[1] += 1
            filled = p.HasValue and (p.StorageType != DB.StorageType.String or bool(p.AsString()))
            s[2] += 1 if filled else 0

    types_seen = set()
    for e in els:
        if scope in ("instance", "both"):
            add(e, "instance")
        if scope in ("type", "both"):
            t = type_of(doc, e)
            if t is not None and t.Id.Value not in types_seen:
                types_seen.add(t.Id.Value)
                add(t, "type")
    rows = [{"name": n, "scope": sc, "storage": v[0], "filled_pct": round(100.0 * v[2] / max(v[1], 1))}
            for (n, sc), v in stats.items()]
    rows.sort(key=lambda r: (r["scope"], r["name"]))
    return {"ok": True, "category": cat, "elements": len(els), "types": len(types_seen),
            "note": "type filled_pct is over distinct types", "parameters": rows}


try:
    result = main()
except Exception as ex:
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
