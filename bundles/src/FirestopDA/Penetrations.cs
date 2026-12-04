using System;
using System.Collections.Generic;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using Autodesk.Revit.DB;
using static FirestopDA.Common;

namespace FirestopDA
{
    /// <summary>
    /// MEP penetrations of walls and floors. Port of revit-firestop-agent/revit_tools/_pen.py (rules pen-geom-1).
    /// - Host frame (u, v, n): n is the thickness axis (wall Orientation, or Z for floors); ranges come from the
    ///   host's solid vertices, so the wall location line does not matter.
    /// - through / ends_inside: MEP centreline intersected with the real host solid.
    /// - through_opening / ends_in_opening: centreline crosses the thickness zone without touching solid, and
    ///   in-plane probes find solid on 3 of 4 sides (opening, sleeve or void).
    /// - near_miss: no centreline hit, but a probe from the closest centreline point along n reaches the solid
    ///   within r + tolerance. clearance_mm = min |n - n_centre| - h - r (negative = enters the host).
    /// </summary>
    internal static class Penetrations
    {
        public const string RULES = "pen-geom-1";
        public const double PARALLEL_DEG = 75.0;
        public const double DUPLICATE_MM = 5.0;
        static readonly SolidCurveIntersectionOptions SCI = new SolidCurveIntersectionOptions();

        // ---------------------------------------------------------------- model wrappers
        internal sealed class Host
        {
            public Element E; public string Uid, Category, TypeName, Rating, Level, SkipReason;
            public ElementType Type;
            public List<Solid> Solids;
            public XYZ[] Axes;                    // u, v, n
            public double[] Lo = new double[3], Hi = new double[3];
            public double Nc, H;
            public XYZ BMin, BMax;
            public bool Ok;
            public double ThicknessMm => Math.Round(2 * H * MM_PER_FT, 1);

            public Host(Document doc, Element e)
            {
                E = e; Uid = e.UniqueId; Category = e.Category?.Name;
                Type = TypeOf(doc, e); TypeName = Type?.Name;
                Rating = Lookup(doc, e, "Fire Rating").text; Level = LevelName(doc, e);
                Solids = SolidsOf(e);
                Ok = Solids.Count > 0;
                if (!Ok) { SkipReason = "no solid geometry"; return; }
                if (e is Wall w)
                {
                    if (!((w.Location as LocationCurve)?.Curve is Line line)) { Ok = false; SkipReason = "curved wall"; return; }
                    XYZ u = new XYZ(line.Direction.X, line.Direction.Y, 0).Normalize();
                    Axes = new[] { u, XYZ.BasisZ, w.Orientation.Normalize() };
                }
                else Axes = new[] { XYZ.BasisX, XYZ.BasisY, XYZ.BasisZ };
                for (int k = 0; k < 3; k++) { Lo[k] = double.MaxValue; Hi[k] = double.MinValue; }
                double[] bmin = { double.MaxValue, double.MaxValue, double.MaxValue };
                double[] bmax = { double.MinValue, double.MinValue, double.MinValue };
                foreach (Solid s in Solids)
                    foreach (Edge edge in s.Edges)
                        foreach (XYZ p in edge.Tessellate())
                            for (int k = 0; k < 3; k++)
                            {
                                double c = p.DotProduct(Axes[k]);
                                Lo[k] = Math.Min(Lo[k], c); Hi[k] = Math.Max(Hi[k], c);
                                bmin[k] = Math.Min(bmin[k], p[k]); bmax[k] = Math.Max(bmax[k], p[k]);
                            }
                Nc = (Lo[2] + Hi[2]) / 2; H = (Hi[2] - Lo[2]) / 2;
                BMin = new XYZ(bmin[0], bmin[1], bmin[2]); BMax = new XYZ(bmax[0], bmax[1], bmax[2]);
            }
        }

        internal sealed class Mep
        {
            public Element E; public string Uid, Category, TypeName, SizeMm;
            public XYZ P0, P1, BMin, BMax;
            public double R, InsulationMm;

            public Mep(Document doc, Element e, XYZ p0, XYZ p1)
            {
                E = e; Uid = e.UniqueId; Category = e.Category?.Name; TypeName = TypeOf(doc, e)?.Name;
                P0 = p0; P1 = p1;
                (R, SizeMm) = MepSize(e);
                Parameter ins = e.get_Parameter(BuiltInParameter.RBS_REFERENCE_INSULATION_THICKNESS);
                InsulationMm = ins != null && ins.HasValue ? Math.Round(ins.AsDouble() * MM_PER_FT, 1) : 0.0;
                BMin = new XYZ(Math.Min(p0.X, p1.X) - R, Math.Min(p0.Y, p1.Y) - R, Math.Min(p0.Z, p1.Z) - R);
                BMax = new XYZ(Math.Max(p0.X, p1.X) + R, Math.Max(p0.Y, p1.Y) + R, Math.Max(p0.Z, p1.Z) + R);
            }
        }

        static double? Dbl(Element e, BuiltInParameter bip)
        {
            Parameter p = e.get_Parameter(bip);
            return p != null && p.HasValue && p.AsDouble() > 0 ? p.AsDouble() : null;
        }

        static string Mm(double ft, int digits = 1) =>
            Math.Round(ft * MM_PER_FT, digits).ToString("0.###", System.Globalization.CultureInfo.InvariantCulture);

        /// <summary>(outer radius ft, size label mm). Pipes use outer diameter; rectangular ducts half the larger side.</summary>
        static (double, string) MepSize(Element e)
        {
            double? od = Dbl(e, BuiltInParameter.RBS_PIPE_OUTER_DIAMETER);
            if (od != null) return (od.Value / 2, Mm(od.Value));
            double? d = Dbl(e, BuiltInParameter.RBS_CURVE_DIAMETER_PARAM);
            if (d != null) return (d.Value / 2, Mm(d.Value));
            double? w = Dbl(e, BuiltInParameter.RBS_CURVE_WIDTH_PARAM), h = Dbl(e, BuiltInParameter.RBS_CURVE_HEIGHT_PARAM);
            if (w != null && h != null) return (Math.Max(w.Value, h.Value) / 2, Mm(w.Value, 0) + "x" + Mm(h.Value, 0));
            double? nd = Dbl(e, BuiltInParameter.RBS_PIPE_DIAMETER_PARAM);
            if (nd != null) return (nd.Value / 2, Mm(nd.Value));
            return (0.0, "?");
        }

        static List<Solid> SolidsOf(Element e)
        {
            var outp = new List<Solid>();
            void Walk(GeometryElement g)
            {
                foreach (GeometryObject o in g)
                {
                    if (o is Solid s) { if (s.Volume > 1e-9) outp.Add(s); }
                    else if (o is GeometryInstance gi) Walk(gi.GetInstanceGeometry());
                }
            }
            GeometryElement ge = e.get_Geometry(new Options { DetailLevel = ViewDetailLevel.Fine });
            if (ge != null) Walk(ge);
            return outp;
        }

        public static string PenId(string hostUid, string mepUid)
        {
            byte[] h = SHA1.HashData(Encoding.UTF8.GetBytes(hostUid + "|" + mepUid));
            return Convert.ToHexString(h).ToLowerInvariant().Substring(0, 10);
        }

        public static double RatingHours(string text)
        {
            Match m = Regex.Match(text ?? "", @"^\s*(\d+(?:\.\d+)?)\s*(min)?", RegexOptions.IgnoreCase);
            if (!m.Success) return 0;
            double v = double.Parse(m.Groups[1].Value, System.Globalization.CultureInfo.InvariantCulture);
            return m.Groups[2].Success ? v / 60 : v;
        }

        static string RatingStatus(string text) =>
            text == NO_PARAM ? "no_parameter" : text == EMPTY ? "blank" : RatingHours(text) > 0 ? "rated" : "not_rated";

        // ---------------------------------------------------------------- geometry helpers
        static List<(XYZ p, XYZ q)> InsideSegments(List<Solid> solids, XYZ a, XYZ b)
        {
            var segs = new List<(XYZ, XYZ)>();
            if (a.DistanceTo(b) < 0.01) return segs;
            Line line = Line.CreateBound(a, b);
            foreach (Solid s in solids)
            {
                SolidCurveIntersection res;
                try { res = s.IntersectWithCurve(line, SCI); } catch { continue; }
                for (int i = 0; i < res.SegmentCount; i++)
                {
                    Curve c = res.GetCurveSegment(i);
                    segs.Add((c.GetEndPoint(0), c.GetEndPoint(1)));
                }
            }
            return segs;
        }

        static double? FirstHit(List<Solid> solids, XYZ a, XYZ d, double length)
        {
            var segs = InsideSegments(solids, a, a + d * length);
            if (segs.Count == 0) return null;
            return segs.Min(s => Math.Min(s.p.DistanceTo(a), s.q.DistanceTo(a)));
        }

        static bool BboxOverlap(Host h, Mep m, double pad)
        {
            for (int k = 0; k < 3; k++)
                if (h.BMin[k] - pad > m.BMax[k] || m.BMin[k] - pad > h.BMax[k]) return false;
            return true;
        }

        static bool Clip(double a0, double a1, double lo, double hi, ref double t0, ref double t1)
        {
            double da = a1 - a0;
            if (Math.Abs(da) < 1e-12) return lo <= a0 && a0 <= hi;
            double ta = (lo - a0) / da, tb = (hi - a0) / da;
            if (ta > tb) (ta, tb) = (tb, ta);
            t0 = Math.Max(t0, ta); t1 = Math.Min(t1, tb);
            return t0 <= t1;
        }

        static bool Surrounded(Host h, XYZ c, double r)
        {
            double reach = r + 2.0;  // ft, ~0.6 m beyond the pipe surface
            XYZ u = h.Axes[0], v = h.Axes[1];
            int hits = new[] { u, -u, v, -v }.Count(d => FirstHit(h.Solids, c, d, reach) != null);
            return hits >= 3;
        }

        static bool EndConnected(Element e, XYZ pt)
        {
            try
            {
                ConnectorSet cs = (e as MEPCurve)?.ConnectorManager?.Connectors;
                if (cs == null) return false;
                Connector best = null; double bd = double.MaxValue;
                foreach (Connector c in cs)
                {
                    double d = c.Origin.DistanceTo(pt);
                    if (d < bd) { bd = d; best = c; }
                }
                return best != null && best.IsConnected;
            }
            catch { return false; }
        }

        // ---------------------------------------------------------------- detection
        static JsonObject Detect(Host host, Mep mep, double tolFt)
        {
            double reach = mep.R + tolFt;
            if (!BboxOverlap(host, mep, tolFt)) return null;
            XYZ a = mep.P0, b = mep.P1;
            double L = a.DistanceTo(b);
            if (L < 1e-6) return null;
            XYZ d = (b - a) / L, n = host.Axes[2];
            double angle = Math.Acos(Math.Min(1.0, Math.Abs(d.DotProduct(n)))) * 180 / Math.PI;
            double t0 = 0, t1 = 1;
            for (int k = 0; k < 2; k++)
                if (!Clip(a.DotProduct(host.Axes[k]), b.DotProduct(host.Axes[k]), host.Lo[k] - mep.R, host.Hi[k] + mep.R, ref t0, ref t1))
                    return null;
            double na = a.DotProduct(n) - host.Nc, nb = b.DotProduct(n) - host.Nc;
            double n0 = na + t0 * (nb - na), n1 = na + t1 * (nb - na);
            double m, tm;
            if (n0 * n1 <= 0)
            {
                m = 0;
                tm = (n0 != 0 || n1 != 0) ? t0 + (t1 - t0) * (Math.Abs(n0) / (Math.Abs(n0) + Math.Abs(n1))) : t0;
            }
            else if (Math.Abs(n0) < Math.Abs(n1)) { m = Math.Abs(n0); tm = t0; }
            else { m = Math.Abs(n1); tm = t1; }
            double clearance = m - host.H - mep.R;
            if (clearance > tolFt) return null;

            var segs = InsideSegments(host.Solids, a, b);
            double insideLen = segs.Sum(s => s.p.DistanceTo(s.q));
            XYZ point;
            string hit;
            bool? openEnd = null;
            if (segs.Count > 0)
            {
                var endsIn = new[] { a, b }.Where(e => segs.Any(s => Math.Min(e.DistanceTo(s.p), e.DistanceTo(s.q)) < 0.003)).ToList();
                hit = endsIn.Count > 0 ? "ends_inside" : "through";
                if (endsIn.Count > 0) openEnd = endsIn.Any(e => !EndConnected(mep.E, e));
                var longest = segs.OrderByDescending(s => s.p.DistanceTo(s.q)).First();
                point = (longest.p + longest.q) / 2;
            }
            else if (m < host.H)
            {
                XYZ c = a + (b - a) * tm;
                if (!Surrounded(host, c, mep.R)) return null;
                bool crosses = (na + host.H) * (nb + host.H) < 0 || (na - host.H) * (nb - host.H) < 0;
                bool bothOut = Math.Abs(na) > host.H && Math.Abs(nb) > host.H;
                hit = crosses && bothOut ? "through_opening" : "ends_in_opening";
                point = c;
            }
            else
            {
                XYZ c = a + (b - a) * tm;
                XYZ toward = n * (c.DotProduct(n) - host.Nc > 0 ? -1.0 : 1.0);
                double? dist = FirstHit(host.Solids, c, toward, reach + 0.01);
                if (dist == null) return null;
                clearance = dist.Value - mep.R;
                if (clearance > tolFt) return null;
                hit = "near_miss";
                point = c;
            }
            var row = new JsonObject
            {
                ["pen_id"] = PenId(host.Uid, mep.Uid),
                ["host_uid"] = host.Uid, ["host_category"] = host.Category, ["host_type"] = host.TypeName,
                ["host_rating"] = host.Rating, ["host_rating_status"] = RatingStatus(host.Rating),
                ["host_thickness_mm"] = host.ThicknessMm, ["host_level"] = host.Level,
                ["mep_uid"] = mep.Uid, ["mep_category"] = mep.Category, ["mep_type"] = mep.TypeName,
                ["size_mm"] = mep.SizeMm, ["insulation_mm"] = mep.InsulationMm,
                ["point_m"] = new JsonArray(Math.Round(point.X * FT, 3), Math.Round(point.Y * FT, 3), Math.Round(point.Z * FT, 3)),
                ["hit_type"] = hit,
                ["length_in_host_mm"] = Math.Round(insideLen * MM_PER_FT, 1),
                ["clearance_mm"] = Math.Round(clearance * MM_PER_FT, 1),
                ["angle_deg"] = Math.Round(angle, 1),
            };
            if (openEnd != null) row["open_end_inside"] = openEnd.Value;
            return row;
        }

        /// <summary>Rule-based verdict: class, needs_firestop (yes/no/check) and reasons.</summary>
        static void Classify(JsonObject r)
        {
            string hit = (string)r["hit_type"], status = (string)r["host_rating_status"];
            double angle = (double)r["angle_deg"], clr = (double)r["clearance_mm"];
            var reasons = new List<string>();
            string cls;
            if (hit != "near_miss" && angle > PARALLEL_DEG)
            {
                cls = "parallel";
                reasons.Add($"runs along the host, e.g. in a wall cavity (angle {angle:0} deg to its normal)");
            }
            else if (hit == "through" || hit == "through_opening")
            {
                cls = "through";
                if (hit == "through_opening") reasons.Add("passes an opening or sleeve in the host");
            }
            else if (hit == "ends_inside" && r["open_end_inside"] is JsonNode oe && !(bool)oe)
            {
                cls = "through";
                reasons.Add("segment ends at a connected fitting inside the host; the run continues through it");
            }
            else if (hit == "ends_inside" || hit == "ends_in_opening")
            {
                cls = "ends_inside";
                reasons.Add("open MEP end inside the host (membrane penetration or modelling error)");
            }
            else
            {
                cls = clr < 0 ? "grazing" : "near_miss";
                reasons.Add($"pipe surface {(clr < 0 ? "cuts into" : "is clear of")} the host face by {Math.Abs(clr):0} mm");
            }
            string need;
            if (status == "rated")
            {
                reasons.Add($"host is rated {r["host_rating"]}");
                need = cls == "through" || cls == "ends_inside" || cls == "grazing" ? "yes" : "check";
            }
            else if (status == "blank" || status == "no_parameter")
            {
                reasons.Add($"host rating unknown ({r["host_rating"]})");
                need = "check";
            }
            else
            {
                reasons.Add($"host is not rated ({r["host_rating"]})");
                need = "no";
            }
            if (r["duplicate_of"] != null)
            {
                reasons.Add($"same point and size as {r["duplicate_of"]}: likely duplicate MEP element");
                need = "check";
            }
            r["class"] = cls;
            r["needs_firestop"] = need;
            r["reasons"] = new JsonArray(reasons.Select(s => (JsonNode)s).ToArray());
        }

        static double PointDistMm(JsonObject a, JsonObject b)
        {
            var pa = (JsonArray)a["point_m"]; var pb = (JsonArray)b["point_m"];
            double s = 0;
            for (int k = 0; k < 3; k++) { double d = (double)pa[k] - (double)pb[k]; s += d * d; }
            return Math.Sqrt(s) * 1000;
        }

        static void MarkDuplicates(List<JsonObject> rows)
        {
            foreach (var group in rows.GroupBy(r => (string)r["host_uid"]))
            {
                var g = group.ToList();
                for (int i = 0; i < g.Count; i++)
                    for (int j = 0; j < i; j++)
                    {
                        JsonObject a = g[i], b = g[j];
                        if (PointDistMm(a, b) < DUPLICATE_MM && (string)a["size_mm"] == (string)b["size_mm"]
                            && (string)a["mep_uid"] != (string)b["mep_uid"])
                        {
                            a["duplicate_of"] = (string)b["pen_id"];
                            if (b["duplicate_of"] == null) b["duplicate_of"] = (string)a["pen_id"];
                        }
                    }
            }
        }

        static List<JsonObject> Scan(List<Host> hosts, List<Mep> meps, double tolFt)
        {
            var rows = new List<JsonObject>();
            foreach (Host h in hosts)
                foreach (Mep m in meps)
                {
                    JsonObject r = Detect(h, m, tolFt);
                    if (r != null) rows.Add(r);
                }
            MarkDuplicates(rows);
            rows.ForEach(Classify);
            return rows;
        }

        // ---------------------------------------------------------------- collection
        static (List<Host>, JsonObject) CollectHosts(Document doc, List<string> cats, bool ratedOnly, HashSet<string> uids)
        {
            var hosts = new List<Host>();
            var skipped = new Dictionary<string, int>();
            void Skip(string why) => skipped[why] = skipped.TryGetValue(why, out int n) ? n + 1 : 1;
            foreach (string cat in cats)
                foreach (Element e in ElementsOf(doc, cat))
                {
                    if (uids != null && !uids.Contains(e.UniqueId)) continue;
                    if (TypeOf(doc, e) is WallType wt && wt.Kind == WallKind.Curtain) { Skip("curtain wall"); continue; }
                    if (ratedOnly && RatingHours(Lookup(doc, e, "Fire Rating").text) <= 0) continue;
                    var h = new Host(doc, e);
                    if (!h.Ok) { Skip(h.SkipReason); continue; }
                    hosts.Add(h);
                }
            return (hosts, ToJson(skipped));
        }

        static (List<Mep>, JsonObject) CollectMeps(Document doc, List<string> cats, HashSet<string> uids)
        {
            var meps = new List<Mep>();
            var skipped = new Dictionary<string, int>();
            foreach (string cat in cats)
                foreach (Element e in ElementsOf(doc, cat))
                {
                    if (uids != null && !uids.Contains(e.UniqueId)) continue;
                    if (!((e.Location as LocationCurve)?.Curve is Line line) || !line.IsBound)
                    {
                        const string why = "not a straight MEP curve";
                        skipped[why] = skipped.TryGetValue(why, out int n) ? n + 1 : 1;
                        continue;
                    }
                    meps.Add(new Mep(doc, e, line.GetEndPoint(0), line.GetEndPoint(1)));
                }
            return (meps, ToJson(skipped));
        }

        static JsonObject ToJson(Dictionary<string, int> d)
        {
            var o = new JsonObject();
            foreach (var kv in d) o[kv.Key] = kv.Value;
            return o;
        }

        static readonly Dictionary<string, int> ORDER = new()
        {
            ["through"] = 0, ["ends_inside"] = 1, ["grazing"] = 2, ["near_miss"] = 3, ["parallel"] = 4,
        };

        // ---------------------------------------------------------------- tools
        public static JsonObject FindPenetrations(Document doc, JsonObject args)
        {
            var sw = System.Diagnostics.Stopwatch.StartNew();
            double tolMm = Common.Dbl(args, "tolerance_mm", 25);
            var hostCats = StrList(args, "host_categories"); if (hostCats.Count == 0) hostCats = new() { "Walls", "Floors" };
            var mepCats = StrList(args, "mep_categories"); if (mepCats.Count == 0) mepCats = new() { "Pipes", "Ducts" };
            var hostUids = StrList(args, "host_uids"); var mepUids = StrList(args, "mep_uids");
            var (hosts, hSkip) = CollectHosts(doc, hostCats, Bool(args, "rated_only"), hostUids.Count > 0 ? hostUids.ToHashSet() : null);
            var (meps, mSkip) = CollectMeps(doc, mepCats, mepUids.Count > 0 ? mepUids.ToHashSet() : null);
            List<JsonObject> rows = Scan(hosts, meps, tolMm / 1000 / FT);

            var byClass = new Dictionary<string, int>(); var byNeed = new Dictionary<string, int>();
            int dups = 0;
            foreach (var r in rows)
            {
                string c = (string)r["class"], nd = (string)r["needs_firestop"];
                byClass[c] = byClass.TryGetValue(c, out int x) ? x + 1 : 1;
                byNeed[nd] = byNeed.TryGetValue(nd, out int y) ? y + 1 : 1;
                if (r["duplicate_of"] != null) dups++;
            }
            var wantCls = StrList(args, "classes"); var wantNeed = StrList(args, "needs_firestop");
            if (wantCls.Count > 0) rows = rows.Where(r => wantCls.Contains((string)r["class"])).ToList();
            if (wantNeed.Count > 0) rows = rows.Where(r => wantNeed.Contains((string)r["needs_firestop"])).ToList();
            rows = rows.OrderBy(r => ORDER.TryGetValue((string)r["class"], out int o) ? o : 9)
                       .ThenBy(r => (double)r["clearance_mm"]).ToList();

            string[] keep = { "pen_id", "host_uid", "host_type", "host_rating", "mep_uid", "mep_type", "size_mm", "class",
                              "needs_firestop", "clearance_mm", "duplicate_of" };
            bool brief = Bool(args, "brief");
            var nodes = rows.Select(r =>
            {
                if (!brief) return (JsonNode)r;
                var b = new JsonObject();
                foreach (string k in keep) if (r[k] != null) b[k] = r[k].DeepClone();
                return b;
            }).ToList();
            JsonObject outp = Page(nodes, args);
            outp["ok"] = true;
            outp["tolerance_mm"] = tolMm;
            outp["hosts_scanned"] = hosts.Count;
            outp["mep_scanned"] = meps.Count;
            outp["skipped"] = new JsonObject { ["hosts"] = hSkip, ["mep"] = mSkip };
            outp["summary_all"] = new JsonObject { ["by_class"] = ToJson(byClass), ["by_needs_firestop"] = ToJson(byNeed), ["duplicates"] = dups };
            outp["rules"] = new JsonObject
            {
                ["version"] = RULES, ["parallel_deg"] = PARALLEL_DEG, ["duplicate_mm"] = DUPLICATE_MM,
                ["near_miss"] = "pipe surface within tolerance_mm of a host face; clearance < 0 = grazing",
            };
            outp["seconds"] = Math.Round(sw.Elapsed.TotalSeconds, 1);
            return outp;
        }

        static JsonArray Layers(Document doc, ElementType t)
        {
            CompoundStructure cs = (t as HostObjAttributes)?.GetCompoundStructure();
            if (cs == null) return null;
            var arr = new JsonArray();
            foreach (CompoundStructureLayer l in cs.GetLayers())
            {
                Element mat = l.MaterialId.Value > 0 ? doc.GetElement(l.MaterialId) : null;
                arr.Add(new JsonObject
                {
                    ["function"] = l.Function.ToString(), ["material"] = mat?.Name,
                    ["width_mm"] = Math.Round(l.Width * MM_PER_FT, 1),
                });
            }
            return arr;
        }

        static string BipText(Document doc, Element e, BuiltInParameter bip)
        {
            Parameter p = e?.get_Parameter(bip);
            return p != null ? ParamText(doc, p) : EMPTY;
        }

        public static JsonObject GetPenetration(Document doc, JsonObject args)
        {
            double tolMm = Common.Dbl(args, "tolerance_mm", 25);
            Element hostE = ByUid(doc, Req(args, "host_uid"));
            Element mepE = ByUid(doc, Req(args, "mep_uid"));
            var host = new Host(doc, hostE);
            if (!host.Ok) return new JsonObject { ["ok"] = false, ["error"] = $"host has no usable solid ({host.SkipReason})" };
            var cats = new List<string> { "Pipes", "Ducts" };
            if (mepE.Category != null && !cats.Contains(mepE.Category.Name)) cats.Insert(0, mepE.Category.Name);
            var (meps, _) = CollectMeps(doc, cats, null);
            var rows = Scan(new List<Host> { host }, meps, tolMm / 1000 / FT);
            JsonObject r = rows.FirstOrDefault(x => (string)x["mep_uid"] == mepE.UniqueId);
            if (r == null)
                return new JsonObject
                {
                    ["ok"] = true, ["found"] = false, ["tolerance_mm"] = tolMm,
                    ["note"] = "no penetration or near miss within tolerance for this pair",
                };
            var others = rows.Where(x => (string)x["mep_uid"] != mepE.UniqueId).ToList();
            JsonObject nearest = null;
            if (others.Count > 0)
            {
                JsonObject o = others.OrderBy(x => PointDistMm(x, r)).First();
                nearest = new JsonObject
                {
                    ["pen_id"] = (string)o["pen_id"], ["mep_uid"] = (string)o["mep_uid"], ["class"] = (string)o["class"],
                    ["distance_mm"] = Math.Round(PointDistMm(o, r)),
                };
            }
            ElementType t = host.Type;
            r["ok"] = true;
            r["found"] = true;
            r["tolerance_mm"] = tolMm;
            r["host"] = new JsonObject
            {
                ["function"] = t != null ? BipText(doc, t, BuiltInParameter.FUNCTION_PARAM) : EMPTY,
                ["structural"] = Lookup(doc, hostE, "Structural").text,
                ["layers"] = t != null ? Layers(doc, t) : null,
            };
            r["mep"] = new JsonObject
            {
                ["system"] = BipText(doc, mepE, BuiltInParameter.RBS_SYSTEM_NAME_PARAM),
                ["system_classification"] = BipText(doc, mepE, BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM),
                ["material"] = Lookup(doc, mepE, "Material").text,
                ["level"] = Lookup(doc, mepE, "Reference Level").text,
                ["comments"] = Lookup(doc, mepE, "Comments").text,
            };
            r["other_penetrations_on_host"] = others.Count;
            r["nearest_other_penetration"] = nearest;
            return r;
        }
    }
}
