# Details of one element: identity, bbox and its filled instance and type parameters.
import Autodesk.Revit.DB as DB
from _common import by_uid, family_name, type_of, level_name, bbox_m, param_text, EMPTY, ename


def filled(e, cap):
    out = {}
    for p in e.Parameters:
        if p.Definition is None:
            continue
        v = param_text(doc, p)
        if v != EMPTY and len(out) < cap:
            out[p.Definition.Name] = v[:80]
    return dict(sorted(out.items()))


def main():
    e = by_uid(doc, inputs["uid"])
    t = type_of(doc, e)
    return {"ok": True, "uid": e.UniqueId, "category": e.Category.Name if e.Category else None,
            "family": family_name(doc, e), "type": ename(t) if t is not None else None,
            "level": level_name(doc, e), "bbox_m": bbox_m(e),
            "instance_parameters": filled(e, 40), "type_parameters": filled(t, 40) if t is not None else {}}


try:
    result = main()
except Exception as ex:
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
