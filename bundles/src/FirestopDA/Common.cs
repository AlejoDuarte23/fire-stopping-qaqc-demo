using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using Autodesk.Revit.DB;

namespace FirestopDA
{
    /// <summary>Helpers shared by all tools. Same behaviour as revit-firestop-agent/revit_tools/_common.py.</summary>
    internal static class Common
    {
        public const double FT = 0.3048;            // m per ft
        public const double MM_PER_FT = 304.8;
        public const string EMPTY = "<empty>";
        public const string NO_PARAM = "<no such parameter>";

        public static Category CategoryByName(Document doc, string name)
        {
            string want = (name ?? "").Trim();
            foreach (Category c in doc.Settings.Categories)
                if (string.Equals(c.Name, want, StringComparison.OrdinalIgnoreCase))
                    return c;
            throw new ArgumentException($"unknown category '{name}'");
        }

        public static IList<Element> ElementsOf(Document doc, string category) =>
            new FilteredElementCollector(doc).OfCategoryId(CategoryByName(doc, category).Id)
                .WhereElementIsNotElementType().ToElements();

        public static ElementType TypeOf(Document doc, Element e)
        {
            ElementId id = e.GetTypeId();
            return id != null && id.Value > 0 ? doc.GetElement(id) as ElementType : null;
        }

        public static string TypeName(Document doc, Element e) => TypeOf(doc, e)?.Name ?? EMPTY;

        public static string FamilyName(Document doc, Element e)
        {
            ElementType t = TypeOf(doc, e);
            if (t != null && !string.IsNullOrEmpty(t.FamilyName)) return t.FamilyName;
            return e.Category?.Name ?? "?";
        }

        public static string LevelName(Document doc, Element e)
        {
            ElementId lid = e.LevelId;
            if (lid == null || lid.Value <= 0)
            {
                Parameter p = e.get_Parameter(BuiltInParameter.WALL_BASE_CONSTRAINT)
                              ?? e.get_Parameter(BuiltInParameter.FAMILY_LEVEL_PARAM)
                              ?? e.get_Parameter(BuiltInParameter.RBS_START_LEVEL_PARAM);
                lid = p?.AsElementId();
            }
            Element lv = lid != null && lid.Value > 0 ? doc.GetElement(lid) : null;
            return lv?.Name ?? EMPTY;
        }

        public static string ParamText(Document doc, Parameter p)
        {
            if (p == null || !p.HasValue) return EMPTY;
            switch (p.StorageType)
            {
                case StorageType.String:
                    string s = p.AsString();
                    return string.IsNullOrEmpty(s) ? EMPTY : s;
                case StorageType.ElementId:
                    ElementId id = p.AsElementId();
                    Element el = id.Value > 0 ? doc.GetElement(id) : null;
                    return el?.Name ?? EMPTY;
            }
            string vs = p.AsValueString();
            if (!string.IsNullOrEmpty(vs)) return vs;
            return p.StorageType == StorageType.Integer
                ? p.AsInteger().ToString()
                : Math.Round(p.AsDouble(), 4).ToString(System.Globalization.CultureInfo.InvariantCulture);
        }

        /// <summary>Parameter value by name: instance first, then type. scope is instance | type | missing.</summary>
        public static (string text, string scope) Lookup(Document doc, Element e, string name)
        {
            Parameter p = e.LookupParameter(name);
            if (p != null) return (ParamText(doc, p), "instance");
            ElementType t = TypeOf(doc, e);
            p = t?.LookupParameter(name);
            if (p != null) return (ParamText(doc, p), "type");
            return (NO_PARAM, "missing");
        }

        public static JsonArray BboxM(Element e)
        {
            BoundingBoxXYZ b = e.get_BoundingBox(null);
            if (b == null) return null;
            return new JsonArray(new[] { b.Min.X, b.Min.Y, b.Min.Z, b.Max.X, b.Max.Y, b.Max.Z }
                .Select(v => (JsonNode)Math.Round(v * FT, 2)).ToArray());
        }

        public static Element ByUid(Document doc, string uid) =>
            doc.GetElement(uid) ?? throw new ArgumentException($"no element with uid {uid}");

        public static JsonObject Page(List<JsonNode> rows, JsonObject args, int def = 50, int cap = 200)
        {
            int limit = Math.Max(1, Math.Min(Int(args, "limit", def), cap));
            int offset = Math.Max(0, Int(args, "offset", 0));
            var page = new JsonArray(rows.Skip(offset).Take(limit).Select(r => r?.DeepClone()).ToArray());
            return new JsonObject { ["total"] = rows.Count, ["offset"] = offset, ["limit"] = limit, ["rows"] = page };
        }

        // ---------------------------------------------------------------- argument helpers
        public static string Str(JsonObject a, string key, string def = null) =>
            a.TryGetPropertyValue(key, out JsonNode n) && n != null ? n.ToString() : def;

        public static string Req(JsonObject a, string key) =>
            Str(a, key) ?? throw new ArgumentException($"missing required argument '{key}'");

        public static int Int(JsonObject a, string key, int def) =>
            a.TryGetPropertyValue(key, out JsonNode n) && n != null ? (int)Math.Round(Num(n)) : def;

        public static double Dbl(JsonObject a, string key, double def) =>
            a.TryGetPropertyValue(key, out JsonNode n) && n != null ? Num(n) : def;

        public static bool Bool(JsonObject a, string key, bool def = false) =>
            a.TryGetPropertyValue(key, out JsonNode n) && n != null ? n.GetValue<bool>() : def;

        public static List<string> StrList(JsonObject a, string key) =>
            a.TryGetPropertyValue(key, out JsonNode n) && n is JsonArray arr
                ? arr.Where(x => x != null).Select(x => x.ToString()).ToList()
                : new List<string>();

        static double Num(JsonNode n)
        {
            if (n is JsonValue v && v.TryGetValue(out double d)) return d;
            return double.Parse(n.ToString(), System.Globalization.CultureInfo.InvariantCulture);
        }
    }
}
