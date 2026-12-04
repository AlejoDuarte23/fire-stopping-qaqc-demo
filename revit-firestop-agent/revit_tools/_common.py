"""Helpers shared by the Revit tool scripts (on sys.path through --workspace). Runs inside Revit (CPython)."""
import Autodesk.Revit.DB as DB

FT = 0.3048
EMPTY = "<empty>"
NO_PARAM = "<no such parameter>"


def ename(x):
    """Element name that also works in IronPython, where ElementType.Name can raise AttributeError."""
    if x is None:
        return None
    try:
        return x.Name
    except AttributeError:
        return DB.Element.Name.GetValue(x)


def category_by_name(doc, name):
    """Find a model category by its display name (case-insensitive), e.g. 'Walls', 'Pipes'."""
    want = name.strip().lower()
    for c in doc.Settings.Categories:
        if c.Name.lower() == want:
            return c
    raise ValueError("unknown category '%s'" % name)


def elements_of(doc, category_name):
    cat = category_by_name(doc, category_name)
    return list(DB.FilteredElementCollector(doc).OfCategoryId(cat.Id).WhereElementIsNotElementType())


def type_of(doc, e):
    tid = e.GetTypeId()
    return doc.GetElement(tid) if tid is not None and tid.Value > 0 else None


def family_name(doc, e):
    t = type_of(doc, e)
    if t is not None:
        try:
            return t.FamilyName
        except Exception:
            pass
    return e.Category.Name if e.Category else "?"


def level_name(doc, e):
    lid = getattr(e, "LevelId", None)
    if lid is None or lid.Value <= 0:
        p = e.get_Parameter(DB.BuiltInParameter.WALL_BASE_CONSTRAINT) or e.get_Parameter(DB.BuiltInParameter.FAMILY_LEVEL_PARAM) \
            or e.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM)
        lid = p.AsElementId() if p is not None else None
    lv = doc.GetElement(lid) if lid is not None and lid.Value > 0 else None
    return ename(lv) if lv is not None else EMPTY


def param_text(doc, p):
    if p is None or not p.HasValue:
        return EMPTY
    st = p.StorageType
    if st == DB.StorageType.String:
        s = p.AsString()
        return s if s else EMPTY
    if st == DB.StorageType.ElementId:
        eid = p.AsElementId()
        el = doc.GetElement(eid) if eid.Value > 0 else None
        return ename(el) if el is not None else EMPTY
    vs = p.AsValueString()
    if vs:
        return vs
    return str(p.AsInteger() if st == DB.StorageType.Integer else round(p.AsDouble(), 4))


def lookup(doc, e, name):
    """Value of a parameter by name: instance first, then type. Returns (text, scope) with scope instance|type|missing."""
    p = e.LookupParameter(name)
    if p is not None:
        return param_text(doc, p), "instance"
    t = type_of(doc, e)
    if t is not None:
        p = t.LookupParameter(name)
        if p is not None:
            return param_text(doc, p), "type"
    return NO_PARAM, "missing"


def bbox_m(e):
    b = e.get_BoundingBox(None)
    if b is None:
        return None
    return [round(v * FT, 2) for v in (b.Min.X, b.Min.Y, b.Min.Z, b.Max.X, b.Max.Y, b.Max.Z)]


def by_uid(doc, uid):
    e = doc.GetElement(uid)
    if e is None:
        raise ValueError("no element with uid %s" % uid)
    return e


def page(rows, inputs, default=50, cap=200):
    limit = max(1, min(int(inputs.get("limit", default)), cap))
    offset = max(0, int(inputs.get("offset", 0)))
    return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset:offset + limit]}
