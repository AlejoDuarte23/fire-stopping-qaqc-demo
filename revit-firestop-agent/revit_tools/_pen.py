"""Penetration geometry shared by find_penetrations and get_penetration_context. Runs inside Revit (CPython).

Method (deterministic):
- Host frame (u, v, n): n is the thickness axis (wall Orientation, or Z for floors/roofs), u/v span the host plane.
  Ranges come from projecting the host's solid vertices, so the location-line setting does not matter.
- through / ends_inside: the MEP centreline is intersected with the real host solid (Solid.IntersectWithCurve).
  ends_inside when a centreline endpoint lies inside the solid.
- through_opening / ends_in_opening: the centreline crosses the host's thickness zone without touching the solid,
  and in-plane probes find solid on at least 3 of 4 sides (the pipe sits in an opening, sleeve or void).
- near_miss: no centreline hit, but the pipe surface comes within tolerance of a host face: a probe from the
  closest centreline point along n hits the solid within r + tolerance. clearance_mm < 0 means the surface grazes.
- clearance_mm = min |n - n_centre| - h - r  (h = half thickness, r = MEP outer radius). Negative when it enters.
"""
import hashlib
import math
import re

import Autodesk.Revit.DB as DB
from _common import FT, EMPTY, NO_PARAM, elements_of, lookup, type_of, level_name, ename

BIP = DB.BuiltInParameter
MM_PER_FT = FT * 1000.0
RULES = "pen-geom-1"


# ---------------------------------------------------------------- small vector helpers (tuples, feet)
def V(p):
    return (p.X, p.Y, p.Z)


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def norm(a):
    return math.sqrt(dot(a, a))


def unit(a):
    L = norm(a)
    return mul(a, 1.0 / L) if L > 1e-12 else a


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def XYZ(t):
    return DB.XYZ(t[0], t[1], t[2])


def pen_id(host_uid, mep_uid):
    return hashlib.sha1((host_uid + "|" + mep_uid).encode("utf-8")).hexdigest()[:10]


def rating_hours(text):
    """'2 HR' -> 2, '45 min' -> 0.75, 'NR' / '<empty>' -> 0."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(min)?", text or "", re.I)
    if not m:
        return 0.0
    v = float(m.group(1))
    return v / 60.0 if m.group(2) else v


def rating_status(text):
    if text == NO_PARAM:
        return "no_parameter"
    if text == EMPTY:
        return "blank"
    return "rated" if rating_hours(text) > 0 else "not_rated"


# ---------------------------------------------------------------- geometry
def solids_of(e):
    opt = DB.Options()
    opt.DetailLevel = DB.ViewDetailLevel.Fine
    out = []

    def walk(geo):
        for o in geo:
            name = o.GetType().Name
            if name == "Solid":
                if o.Volume > 1e-9:
                    out.append(o)
            elif name == "GeometryInstance":
                walk(o.GetInstanceGeometry())

    g = e.get_Geometry(opt)
    if g is not None:
        walk(g)
    return out


_SCI = DB.SolidCurveIntersectionOptions()


def inside_segments(solids, a, b):
    """Parts of segment a-b (tuples, ft) inside the solids, as (p, q) tuples."""
    if norm(sub(b, a)) < 0.01:
        return []
    line = DB.Line.CreateBound(XYZ(a), XYZ(b))
    segs = []
    for s in solids:
        try:
            res = s.IntersectWithCurve(line, _SCI)
        except Exception:
            continue
        for i in range(res.SegmentCount):
            c = res.GetCurveSegment(i)
            segs.append((V(c.GetEndPoint(0)), V(c.GetEndPoint(1))))
    return segs


def first_hit(solids, a, d, length):
    """Distance from a along unit d to the first solid entry within length, else None."""
    segs = inside_segments(solids, a, add(a, mul(d, length)))
    if not segs:
        return None
    return min(min(norm(sub(p, a)), norm(sub(q, a))) for p, q in segs)


class Host(object):
    def __init__(self, doc, e):
        self.e = e
        self.uid = e.UniqueId
        self.category = e.Category.Name
        t = type_of(doc, e)
        self.type_name = ename(t) if t is not None else None
        self.type = t
        self.rating = lookup(doc, e, "Fire Rating")[0]
        self.level = level_name(doc, e)
        self.solids = solids_of(e)
        self.ok = bool(self.solids)
        if not self.ok:
            return
        if self.category == "Walls":
            crv = e.Location.Curve
            d = V(crv.Direction) if crv.GetType().Name == "Line" else None
            if d is None:
                self.ok = False
                self.skip_reason = "curved wall"
                return
            u = unit((d[0], d[1], 0.0))
            n = unit(V(e.Orientation))
            self.axes = (u, (0.0, 0.0, 1.0), n)
        else:
            self.axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        lo = [1e18] * 3
        hi = [-1e18] * 3
        bmin = [1e18] * 3
        bmax = [-1e18] * 3
        for s in self.solids:
            for edge in s.Edges:
                for p in edge.Tessellate():
                    pt = V(p)
                    for k in range(3):
                        c = dot(pt, self.axes[k])
                        lo[k] = min(lo[k], c)
                        hi[k] = max(hi[k], c)
                        bmin[k] = min(bmin[k], pt[k])
                        bmax[k] = max(bmax[k], pt[k])
        self.lo, self.hi = lo, hi
        self.nc = (lo[2] + hi[2]) / 2.0
        self.h = (hi[2] - lo[2]) / 2.0
        self.bbox = (bmin, bmax)

    @property
    def thickness_mm(self):
        return round(2 * self.h * MM_PER_FT, 1)


class Mep(object):
    def __init__(self, doc, e, p0, p1):
        self.e = e
        self.uid = e.UniqueId
        self.category = e.Category.Name
        t = type_of(doc, e)
        self.type_name = ename(t) if t is not None else None
        self.p0, self.p1 = p0, p1
        self.r, self.size_mm = mep_size(e)
        ins = e.get_Parameter(BIP.RBS_REFERENCE_INSULATION_THICKNESS)
        self.insulation_mm = round(ins.AsDouble() * MM_PER_FT, 1) if ins is not None and ins.HasValue else 0.0
        self.bbox = ([min(p0[k], p1[k]) - self.r for k in range(3)], [max(p0[k], p1[k]) + self.r for k in range(3)])


def _dbl(e, bip):
    p = e.get_Parameter(bip)
    return p.AsDouble() if p is not None and p.HasValue and p.AsDouble() > 0 else None


def mep_size(e):
    """(outer radius ft, size label mm). Pipes use outer diameter; rectangular ducts half the larger side."""
    od = _dbl(e, BIP.RBS_PIPE_OUTER_DIAMETER)
    if od:
        return od / 2.0, "%g" % round(od * MM_PER_FT, 1)
    d = _dbl(e, BIP.RBS_CURVE_DIAMETER_PARAM)
    if d:
        return d / 2.0, "%g" % round(d * MM_PER_FT, 1)
    w, h = _dbl(e, BIP.RBS_CURVE_WIDTH_PARAM), _dbl(e, BIP.RBS_CURVE_HEIGHT_PARAM)
    if w and h:
        return max(w, h) / 2.0, "%gx%g" % (round(w * MM_PER_FT), round(h * MM_PER_FT))
    nd = _dbl(e, BIP.RBS_PIPE_DIAMETER_PARAM)
    if nd:
        return nd / 2.0, "%g" % round(nd * MM_PER_FT, 1)
    return 0.0, "?"


# ---------------------------------------------------------------- collection
def collect_hosts(doc, categories, rated_only=False, uids=None):
    hosts, skipped = [], {}
    for cat in categories:
        for e in elements_of(doc, cat):
            if uids and e.UniqueId not in uids:
                continue
            t = type_of(doc, e)
            try:
                if t is not None and str(t.Kind) == "Curtain":
                    skipped["curtain wall"] = skipped.get("curtain wall", 0) + 1
                    continue
            except Exception:
                pass
            if rated_only and rating_hours(lookup(doc, e, "Fire Rating")[0]) <= 0:
                continue
            h = Host(doc, e)
            if not h.ok:
                why = getattr(h, "skip_reason", "no solid geometry")
                skipped[why] = skipped.get(why, 0) + 1
                continue
            hosts.append(h)
    return hosts, skipped


def collect_meps(doc, categories, uids=None):
    meps, skipped = [], {}
    for cat in categories:
        for e in elements_of(doc, cat):
            if uids and e.UniqueId not in uids:
                continue
            crv = getattr(e.Location, "Curve", None)
            if crv is None or not crv.IsBound or crv.GetType().Name != "Line":
                skipped["not a straight MEP curve"] = skipped.get("not a straight MEP curve", 0) + 1
                continue
            meps.append(Mep(doc, e, V(crv.GetEndPoint(0)), V(crv.GetEndPoint(1))))
    return meps, skipped


def _bbox_overlap(a, b, pad):
    return all(a[0][k] - pad <= b[1][k] and b[0][k] - pad <= a[1][k] for k in range(3))


def _clip(a0, a1, lo, hi, t0, t1):
    """Restrict [t0, t1] to where the linear function a0 + t (a1 - a0) lies in [lo, hi]."""
    da = a1 - a0
    if abs(da) < 1e-12:
        return (t0, t1) if lo <= a0 <= hi else None
    ta, tb = (lo - a0) / da, (hi - a0) / da
    if ta > tb:
        ta, tb = tb, ta
    t0, t1 = max(t0, ta), min(t1, tb)
    return (t0, t1) if t0 <= t1 else None


def _surrounded(host, c, r):
    """In-plane probes from c: solid on at least 3 of the 4 sides means c sits in an opening of the host."""
    reach = r + 2.0  # ft (~0.6 m beyond the pipe surface)
    u, v = host.axes[0], host.axes[1]
    hits = sum(1 for d in (u, mul(u, -1), v, mul(v, -1)) if first_hit(host.solids, c, d, reach) is not None)
    return hits >= 3


# ---------------------------------------------------------------- detection
def detect(host, mep, tol_ft):
    """One host / MEP pair -> row dict or None."""
    reach = mep.r + tol_ft
    if not _bbox_overlap(host.bbox, mep.bbox, tol_ft):
        return None
    a, b = mep.p0, mep.p1
    L = norm(sub(b, a))
    if L < 1e-6:
        return None
    d = mul(sub(b, a), 1.0 / L)
    u, v, n = host.axes
    angle = math.degrees(math.acos(min(1.0, abs(dot(d, n)))))
    # t-interval where the centreline is over the host's in-plane extent (expanded by the pipe radius)
    iv = (0.0, 1.0)
    for k in (0, 1):
        iv = _clip(dot(a, host.axes[k]), dot(b, host.axes[k]), host.lo[k] - mep.r, host.hi[k] + mep.r, *iv) if iv else None
    if iv is None:
        return None
    na, nb = dot(a, n) - host.nc, dot(b, n) - host.nc
    n0, n1 = na + iv[0] * (nb - na), na + iv[1] * (nb - na)
    if n0 * n1 <= 0:
        m, tm = 0.0, (iv[0] + (iv[1] - iv[0]) * (abs(n0) / (abs(n0) + abs(n1)))) if (n0 or n1) else iv[0]
    else:
        m, tm = (abs(n0), iv[0]) if abs(n0) < abs(n1) else (abs(n1), iv[1])
    clearance = m - host.h - mep.r
    if clearance > tol_ft:
        return None

    segs = inside_segments(host.solids, a, b)
    inside_len = sum(norm(sub(q, p)) for p, q in segs)
    point = None
    open_end = None
    if segs:
        ends_in = [e for e in (a, b) if any(min(norm(sub(e, p)), norm(sub(e, q))) < 0.003 for p, q in segs)]
        hit = "ends_inside" if ends_in else "through"
        if ends_in:
            open_end = any(not end_connected(mep.e, e) for e in ends_in)
        p, q = max(segs, key=lambda s: norm(sub(s[1], s[0])))
        point = mul(add(p, q), 0.5)
    elif m < host.h:
        # centreline enters the thickness zone without touching solid: opening, sleeve, notch or outside the outline
        c = add(a, mul(sub(b, a), tm))
        if not _surrounded(host, c, mep.r):
            return None
        crosses = (na + host.h) * (nb + host.h) < 0 or (na - host.h) * (nb - host.h) < 0
        both_out = abs(na) > host.h and abs(nb) > host.h
        hit = "through_opening" if crosses and both_out else "ends_in_opening"
        point = c
    else:
        c = add(a, mul(sub(b, a), tm))
        toward = mul(n, -1.0 if dot(c, n) - host.nc > 0 else 1.0)
        dist = first_hit(host.solids, c, toward, reach + 0.01)
        if dist is None:
            return None
        clearance = dist - mep.r
        if clearance > tol_ft:
            return None
        hit = "near_miss"
        point = c
    r = row(host, mep, hit, point, inside_len, clearance, angle)
    if open_end is not None:
        r["open_end_inside"] = open_end
    return r


def end_connected(e, pt):
    """True when the MEP connector at end point pt is connected to another element (fitting, pipe, equipment)."""
    try:
        best = None
        for c in e.ConnectorManager.Connectors:
            d = norm(sub(V(c.Origin), pt))
            if best is None or d < best[0]:
                best = (d, c)
        return best is not None and best[1].IsConnected
    except Exception:
        return False


def row(host, mep, hit, point, inside_len, clearance, angle):
    return {
        "pen_id": pen_id(host.uid, mep.uid),
        "host_uid": host.uid, "host_category": host.category, "host_type": host.type_name,
        "host_rating": host.rating, "host_rating_status": rating_status(host.rating),
        "host_thickness_mm": host.thickness_mm, "host_level": host.level,
        "mep_uid": mep.uid, "mep_category": mep.category, "mep_type": mep.type_name,
        "size_mm": mep.size_mm, "insulation_mm": mep.insulation_mm,
        "point_m": [round(c * FT, 3) for c in point],
        "hit_type": hit,
        "length_in_host_mm": round(inside_len * MM_PER_FT, 1),
        "clearance_mm": round(clearance * MM_PER_FT, 1),
        "angle_deg": round(angle, 1),
    }


PARALLEL_DEG = 75.0   # MEP within 15 deg of the host plane runs along it, not through it
DUPLICATE_MM = 5.0    # same host, same size, points closer than this -> duplicate MEP element


def classify(r):
    """Rule-based verdict added to each row: class, needs_firestop (yes/no/check) and reasons."""
    hit, status = r["hit_type"], r["host_rating_status"]
    reasons = []
    if hit != "near_miss" and r["angle_deg"] > PARALLEL_DEG:
        cls = "parallel"
        reasons.append("runs along the host, e.g. in a wall cavity (angle %.0f deg to its normal)" % r["angle_deg"])
    elif hit in ("through", "through_opening"):
        cls = "through"
        if hit == "through_opening":
            reasons.append("passes an opening or sleeve in the host")
    elif hit == "ends_inside" and not r.get("open_end_inside", True):
        cls = "through"
        reasons.append("segment ends at a connected fitting inside the host; the run continues through it")
    elif hit in ("ends_inside", "ends_in_opening"):
        cls = "ends_inside"
        reasons.append("open MEP end inside the host (membrane penetration or modelling error)")
    else:
        cls = "grazing" if r["clearance_mm"] < 0 else "near_miss"
        reasons.append("pipe surface %s the host face by %.0f mm" % (
            "cuts into" if r["clearance_mm"] < 0 else "is clear of", abs(r["clearance_mm"])))
    if status == "rated":
        reasons.append("host is rated %s" % r["host_rating"])
        need = "yes" if cls in ("through", "ends_inside", "grazing") else "check"
    elif status in ("blank", "no_parameter"):
        reasons.append("host rating unknown (%s)" % r["host_rating"])
        need = "check"
    else:
        reasons.append("host is not rated (%s)" % r["host_rating"])
        need = "no"
    if r.get("duplicate_of"):
        reasons.append("same point and size as %s: likely duplicate MEP element" % r["duplicate_of"])
        need = "check"
    r.update({"class": cls, "needs_firestop": need, "reasons": reasons})
    return r


def mark_duplicates(rows):
    by_host = {}
    for r in rows:
        by_host.setdefault(r["host_uid"], []).append(r)
    for group in by_host.values():
        for i, a in enumerate(group):
            for b in group[:i]:
                dist = norm(sub(a["point_m"], b["point_m"])) * 1000.0
                if dist < DUPLICATE_MM and a["size_mm"] == b["size_mm"] and a["mep_uid"] != b["mep_uid"]:
                    a["duplicate_of"] = b["pen_id"]
                    b.setdefault("duplicate_of", a["pen_id"])


def scan(hosts, meps, tol_ft):
    rows = []
    for h in hosts:
        for m in meps:
            r = detect(h, m, tol_ft)
            if r is not None:
                rows.append(r)
    mark_duplicates(rows)
    return [classify(r) for r in rows]
