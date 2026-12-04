# Filter elements of a category by parameter conditions and return chosen fields.
from _common import elements_of, family_name, type_of, level_name, lookup, page, EMPTY, NO_PARAM, ename

OPS = ("eq", "ne", "contains", "not_contains", "empty", "not_empty", "gt", "lt")


def num(s):
    try:
        return float(str(s).split()[0].replace(",", ""))
    except Exception:
        return None


def test(v, op, ref):
    if op == "empty":
        return v in (EMPTY, NO_PARAM)
    if op == "not_empty":
        return v not in (EMPTY, NO_PARAM)
    if op == "eq":
        return v.lower() == str(ref).lower()
    if op == "ne":
        return v.lower() != str(ref).lower()
    if op == "contains":
        return str(ref).lower() in v.lower()
    if op == "not_contains":
        return str(ref).lower() not in v.lower()
    a, b = num(v), num(ref)
    if a is None or b is None:
        return False
    return a > b if op == "gt" else a < b


def main():
    cat = inputs["category"]
    where = inputs.get("where", []) or []
    fields = inputs.get("fields", []) or []
    for w in where:
        if w.get("op") not in OPS:
            raise ValueError("op must be one of %s" % ", ".join(OPS))
    rows = []
    for e in elements_of(doc, cat):
        ok = True
        for w in where:
            if w["parameter"].lower() in ("type", "type name"):
                t = type_of(doc, e); v = ename(t) if t is not None else EMPTY
            elif w["parameter"].lower() == "family":
                v = family_name(doc, e)
            else:
                v = lookup(doc, e, w["parameter"])[0]
            if not test(v, w["op"], w.get("value")):
                ok = False
                break
        if not ok:
            continue
        t = type_of(doc, e)
        r = {"uid": e.UniqueId, "family": family_name(doc, e), "type": ename(t) if t is not None else EMPTY,
             "level": level_name(doc, e)}
        for f in fields:
            r[f] = lookup(doc, e, f)[0]
        rows.append(r)
    out = page(rows, inputs)
    out.update({"ok": True, "category": cat})
    return out


try:
    result = main()
except Exception as ex:
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
