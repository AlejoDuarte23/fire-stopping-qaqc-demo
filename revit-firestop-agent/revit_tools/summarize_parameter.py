# Value distribution of one parameter, grouped by family, type or level. Reveals inconsistent groups.
from _common import elements_of, family_name, type_of, level_name, lookup, ename


def main():
    cat, pname = inputs["category"], inputs["parameter"]
    group_by = inputs.get("group_by", "type")
    if group_by not in ("family", "type", "level"):
        raise ValueError("group_by must be family, type or level")
    groups, scopes = {}, set()
    for e in elements_of(doc, cat):
        if group_by == "family":
            g = family_name(doc, e)
        elif group_by == "type":
            t = type_of(doc, e)
            g = "%s : %s" % (family_name(doc, e), ename(t) if t is not None else "?")
        else:
            g = level_name(doc, e)
        v, sc = lookup(doc, e, pname)
        scopes.add(sc)
        d = groups.setdefault(g, {})
        d[v] = d.get(v, 0) + 1
    rows = [{"group": g, "count": sum(vals.values()), "values": vals, "mixed": len(vals) > 1}
            for g, vals in groups.items()]
    rows.sort(key=lambda r: (not r["mixed"], r["group"]))
    return {"ok": True, "category": cat, "parameter": pname, "group_by": group_by,
            "parameter_scope": sorted(scopes), "groups": len(rows), "rows": rows[:150],
            "truncated": len(rows) > 150,
            "note": ("'<no such parameter>' = the element and its type do not have this parameter at all (missing attribute); "
                     "'<empty>' = parameter exists but has no value")}


try:
    result = main()
except Exception as ex:
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
