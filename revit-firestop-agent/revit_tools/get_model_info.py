# Overview of the open model: title, levels, element counts per model category.
import Autodesk.Revit.DB as DB
from _common import FT, ename


def main():
    levels = sorted(((ename(l), round(l.Elevation * FT, 2)) for l in DB.FilteredElementCollector(doc).OfClass(DB.Level)),
                    key=lambda x: x[1])
    counts = {}
    for e in DB.FilteredElementCollector(doc).WhereElementIsNotElementType():
        c = e.Category
        if c is not None and c.CategoryType == DB.CategoryType.Model and not c.Name.startswith("<"):
            counts[c.Name] = counts.get(c.Name, 0) + 1
    top = dict(sorted(counts.items(), key=lambda kv: -kv[1])[:30])
    return {"ok": True, "title": doc.Title, "path": doc.PathName,
            "levels": [{"name": n, "elevation_m": z} for n, z in levels],
            "model_category_counts": top, "units": "lengths in m or mm as named; Revit internal is feet"}


try:
    result = main()
except Exception as ex:
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
