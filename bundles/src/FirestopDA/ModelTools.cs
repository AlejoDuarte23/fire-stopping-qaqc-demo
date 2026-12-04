using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json.Nodes;
using Autodesk.Revit.DB;
using static FirestopDA.Common;

namespace FirestopDA
{
    /// <summary>Generic QA/QC read tools: get_model_info, list_parameters, summarize_parameter, find_elements, get_element.</summary>
    internal static class ModelTools
    {
        public static JsonObject GetModelInfo(Document doc, JsonObject args)
        {
            var levels = new FilteredElementCollector(doc).OfClass(typeof(Level)).Cast<Level>()
                .Select(l => (name: l.Name, z: Math.Round(l.Elevation * FT, 2))).OrderBy(x => x.z)
                .Select(x => (JsonNode)new JsonObject { ["name"] = x.name, ["elevation_m"] = x.z }).ToArray();
            var counts = new Dictionary<string, int>();
            foreach (Element e in new FilteredElementCollector(doc).WhereElementIsNotElementType())
            {
                Category c = e.Category;
                if (c != null && c.CategoryType == CategoryType.Model && !c.Name.StartsWith("<"))
                    counts[c.Name] = counts.TryGetValue(c.Name, out int n) ? n + 1 : 1;
            }
            var top = new JsonObject();
            foreach (var kv in counts.OrderByDescending(kv => kv.Value).Take(30)) top[kv.Key] = kv.Value;
            return new JsonObject
            {
                ["ok"] = true, ["title"] = doc.Title, ["path"] = doc.PathName,
                ["revit_version"] = doc.Application.VersionNumber,
                ["levels"] = new JsonArray(levels), ["model_category_counts"] = top,
                ["units"] = "lengths in m or mm as named; Revit internal is feet",
            };
        }

        public static JsonObject ListParameters(Document doc, JsonObject args)
        {
            string cat = Req(args, "category");
            string scope = Str(args, "scope", "both");
            IList<Element> els = ElementsOf(doc, cat);
            var stats = new Dictionary<(string, string), (string storage, int n, int filled)>();

            void Add(Element e, string sc)
            {
                foreach (Parameter p in e.Parameters)
                {
                    if (p.Definition == null) continue;
                    var k = (p.Definition.Name, sc);
                    stats.TryGetValue(k, out var s);
                    bool filled = p.HasValue && (p.StorageType != StorageType.String || !string.IsNullOrEmpty(p.AsString()));
                    stats[k] = (p.StorageType.ToString(), s.n + 1, s.filled + (filled ? 1 : 0));
                }
            }

            var typesSeen = new HashSet<long>();
            foreach (Element e in els)
            {
                if (scope == "instance" || scope == "both") Add(e, "instance");
                if (scope == "type" || scope == "both")
                {
                    ElementType t = TypeOf(doc, e);
                    if (t != null && typesSeen.Add(t.Id.Value)) Add(t, "type");
                }
            }
            var rows = stats.OrderBy(kv => kv.Key.Item2).ThenBy(kv => kv.Key.Item1, StringComparer.Ordinal)
                .Select(kv => (JsonNode)new JsonObject
                {
                    ["name"] = kv.Key.Item1, ["scope"] = kv.Key.Item2, ["storage"] = kv.Value.storage,
                    ["filled_pct"] = (int)Math.Round(100.0 * kv.Value.filled / Math.Max(kv.Value.n, 1)),
                }).ToArray();
            return new JsonObject
            {
                ["ok"] = true, ["category"] = cat, ["elements"] = els.Count, ["types"] = typesSeen.Count,
                ["note"] = "type filled_pct is over distinct types", ["parameters"] = new JsonArray(rows),
            };
        }

        public static JsonObject SummarizeParameter(Document doc, JsonObject args)
        {
            string cat = Req(args, "category"), pname = Req(args, "parameter");
            string groupBy = Str(args, "group_by", "type");
            if (groupBy != "family" && groupBy != "type" && groupBy != "level")
                throw new ArgumentException("group_by must be family, type or level");
            var groups = new Dictionary<string, Dictionary<string, int>>();
            var scopes = new SortedSet<string>();
            foreach (Element e in ElementsOf(doc, cat))
            {
                string g = groupBy == "family" ? FamilyName(doc, e)
                    : groupBy == "type" ? $"{FamilyName(doc, e)} : {TypeOf(doc, e)?.Name ?? "?"}"
                    : LevelName(doc, e);
                var (v, sc) = Lookup(doc, e, pname);
                scopes.Add(sc);
                if (!groups.TryGetValue(g, out var d)) groups[g] = d = new Dictionary<string, int>();
                d[v] = d.TryGetValue(v, out int n) ? n + 1 : 1;
            }
            var rows = groups.Select(kv => (group: kv.Key, vals: kv.Value))
                .OrderBy(x => x.vals.Count > 1 ? 0 : 1).ThenBy(x => x.group, StringComparer.Ordinal).ToList();
            var outRows = rows.Take(150).Select(x =>
            {
                var vals = new JsonObject();
                foreach (var kv in x.vals) vals[kv.Key] = kv.Value;
                return (JsonNode)new JsonObject
                {
                    ["group"] = x.group, ["count"] = x.vals.Values.Sum(), ["values"] = vals, ["mixed"] = x.vals.Count > 1,
                };
            }).ToArray();
            return new JsonObject
            {
                ["ok"] = true, ["category"] = cat, ["parameter"] = pname, ["group_by"] = groupBy,
                ["parameter_scope"] = new JsonArray(scopes.Select(s => (JsonNode)s).ToArray()),
                ["groups"] = rows.Count, ["rows"] = new JsonArray(outRows), ["truncated"] = rows.Count > 150,
                ["note"] = "'<no such parameter>' = the element and its type do not have this parameter at all " +
                           "(missing attribute); '<empty>' = parameter exists but has no value",
            };
        }

        static readonly string[] OPS = { "eq", "ne", "contains", "not_contains", "empty", "not_empty", "gt", "lt" };

        static double? LeadingNumber(string s)
        {
            string first = (s ?? "").Trim().Split(' ')[0].Replace(",", "");
            return double.TryParse(first, NumberStyles.Float, CultureInfo.InvariantCulture, out double d) ? d : null;
        }

        static bool Test(string v, string op, string reference)
        {
            string r = (reference ?? "").ToLowerInvariant(), lv = v.ToLowerInvariant();
            switch (op)
            {
                case "empty": return v == EMPTY || v == NO_PARAM;
                case "not_empty": return v != EMPTY && v != NO_PARAM;
                case "eq": return lv == r;
                case "ne": return lv != r;
                case "contains": return lv.Contains(r);
                case "not_contains": return !lv.Contains(r);
            }
            double? a = LeadingNumber(v), b = LeadingNumber(reference);
            if (a == null || b == null) return false;
            return op == "gt" ? a > b : a < b;
        }

        public static JsonObject FindElements(Document doc, JsonObject args)
        {
            string cat = Req(args, "category");
            var where = new List<(string p, string op, string val)>();
            if (args["where"] is JsonArray wa)
                foreach (JsonObject w in wa.OfType<JsonObject>())
                {
                    string op = Str(w, "op");
                    if (!OPS.Contains(op)) throw new ArgumentException("op must be one of " + string.Join(", ", OPS));
                    where.Add((Req(w, "parameter"), op, Str(w, "value")));
                }
            List<string> fields = StrList(args, "fields");
            var rows = new List<JsonNode>();
            foreach (Element e in ElementsOf(doc, cat))
            {
                bool ok = true;
                foreach (var w in where)
                {
                    string pl = w.p.ToLowerInvariant();
                    string v = pl == "type" || pl == "type name" ? TypeName(doc, e)
                        : pl == "family" ? FamilyName(doc, e)
                        : Lookup(doc, e, w.p).text;
                    if (!Test(v, w.op, w.val)) { ok = false; break; }
                }
                if (!ok) continue;
                var r = new JsonObject
                {
                    ["uid"] = e.UniqueId, ["family"] = FamilyName(doc, e), ["type"] = TypeName(doc, e),
                    ["level"] = LevelName(doc, e),
                };
                foreach (string f in fields) r[f] = Lookup(doc, e, f).text;
                rows.Add(r);
            }
            JsonObject outp = Page(rows, args);
            outp["ok"] = true;
            outp["category"] = cat;
            return outp;
        }

        static JsonObject Filled(Document doc, Element e, int cap)
        {
            var d = new SortedDictionary<string, string>(StringComparer.Ordinal);
            foreach (Parameter p in e.Parameters)
            {
                if (p.Definition == null) continue;
                string v = ParamText(doc, p);
                if (v != EMPTY && d.Count < cap) d[p.Definition.Name] = v.Length > 80 ? v.Substring(0, 80) : v;
            }
            var o = new JsonObject();
            foreach (var kv in d) o[kv.Key] = kv.Value;
            return o;
        }

        public static JsonObject GetElement(Document doc, JsonObject args)
        {
            Element e = ByUid(doc, Req(args, "uid"));
            ElementType t = TypeOf(doc, e);
            return new JsonObject
            {
                ["ok"] = true, ["uid"] = e.UniqueId, ["category"] = e.Category?.Name, ["family"] = FamilyName(doc, e),
                ["type"] = t?.Name, ["level"] = LevelName(doc, e), ["bbox_m"] = BboxM(e),
                ["instance_parameters"] = Filled(doc, e, 40),
                ["type_parameters"] = t != null ? Filled(doc, t, 40) : new JsonObject(),
            };
        }
    }
}
