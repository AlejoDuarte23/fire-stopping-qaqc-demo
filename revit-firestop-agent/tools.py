"""Tool registry shared by harness.py and mcp_server.py.

Revit tools run a script in revit_tools/ through runner.run_tool; host tools run in plain Python here.
"""
import json
import time
from pathlib import Path

import runner

FINDING_CODES = ["missing_fire_rating", "rating_name_mismatch", "inconsistent_rating_in_group",
                 "penetration_needs_firestop", "penetration_ends_inside_host", "near_miss_within_tolerance",
                 "duplicate_element", "unrated_slab", "other"]

_CATEGORY = {"type": "string", "description": "Revit category display name, e.g. 'Walls', 'Floors', 'Pipes', 'Ducts'."}
_PAGING = {
    "limit": {"type": "integer", "description": "Max rows to return (default 50, max 200)."},
    "offset": {"type": "integer", "description": "Rows to skip, for paging."},
}


def _schema(props, required):
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


TOOLS = [
    {
        "name": "get_model_info",
        "description": "Overview of the open Revit model: title, levels with elevations (m), and element counts per "
                       "model category. Call first to orient yourself.",
        "input_schema": _schema({}, []),
        "script": "get_model_info", "mode": "query",
    },
    {
        "name": "list_parameters",
        "description": "Parameters available on a category, whether each is an instance or type parameter, its storage "
                       "type and how often it is filled (%). Use it to learn exact parameter names before filtering.",
        "input_schema": _schema({"category": _CATEGORY,
                                 "scope": {"type": "string", "enum": ["instance", "type", "both"],
                                           "description": "Which parameters to list (default both)."}},
                                ["category"]),
        "script": "list_parameters", "mode": "query",
    },
    {
        "name": "summarize_parameter",
        "description": "Value distribution of one parameter across a category, grouped by family, type or level. "
                       "Groups with more than one value are flagged mixed=true and listed first; '<empty>' means no "
                       "value. Best tool to spot missing or inconsistent attributes in a group.",
        "input_schema": _schema({"category": _CATEGORY,
                                 "parameter": {"type": "string", "description": "Exact parameter name, e.g. 'Fire Rating'."},
                                 "group_by": {"type": "string", "enum": ["family", "type", "level"],
                                              "description": "Grouping (default type)."}},
                                ["category", "parameter"]),
        "script": "summarize_parameter", "mode": "query",
    },
    {
        "name": "find_elements",
        "description": "Elements of a category matching ALL conditions, with chosen parameter values. Condition "
                       "parameters can also be 'Type' or 'Family'. Ops: eq, ne, contains, not_contains, empty, "
                       "not_empty, gt, lt (gt/lt compare the leading number). Returns uids for other tools.",
        "input_schema": _schema({
            "category": _CATEGORY,
            "where": {"type": "array", "description": "Conditions, all must hold.",
                      "items": _schema({"parameter": {"type": "string"},
                                        "op": {"type": "string", "enum": ["eq", "ne", "contains", "not_contains",
                                                                          "empty", "not_empty", "gt", "lt"]},
                                        "value": {"type": "string"}}, ["parameter", "op"])},
            "fields": {"type": "array", "items": {"type": "string"},
                       "description": "Parameter names to return per element."},
            **_PAGING}, ["category"]),
        "script": "find_elements", "mode": "query",
    },
    {
        "name": "get_element",
        "description": "Details of one element by uid: category, family, type, level, bounding box (m) and its "
                       "filled instance and type parameters.",
        "input_schema": _schema({"uid": {"type": "string", "description": "Element UniqueId."}}, ["uid"]),
        "script": "get_element", "mode": "query",
    },
    {
        "name": "find_penetrations",
        "description": "Finds where MEP runs (pipes, ducts) cross walls and floors, classifies each one and flags "
                       "duplicates. Geometry is deterministic; tolerance_mm sets how close a pipe surface must come to "
                       "a host face to count as a near miss (default 25). Each row has pen_id, host and MEP uids/types, "
                       "host_rating, size_mm, class (through | ends_inside | grazing | near_miss | parallel), "
                       "needs_firestop (yes = rated host; check = rating unknown, near miss, parallel or duplicate; "
                       "no = host not rated), clearance_mm (< 0 = enters the host), duplicate_of and reasons. "
                       "summary_all counts every class before filters. Use brief=true for compact rows.",
        "input_schema": _schema({
            "tolerance_mm": {"type": "number", "description": "Near-miss tolerance in mm (default 25)."},
            "host_categories": {"type": "array", "items": {"type": "string"},
                                "description": "Default ['Walls', 'Floors']."},
            "mep_categories": {"type": "array", "items": {"type": "string"},
                               "description": "Default ['Pipes', 'Ducts']."},
            "rated_only": {"type": "boolean", "description": "Only hosts whose Fire Rating starts with a number."},
            "classes": {"type": "array", "items": {"type": "string", "enum": [
                "through", "ends_inside", "grazing", "near_miss", "parallel"]}, "description": "Filter rows."},
            "needs_firestop": {"type": "array", "items": {"type": "string", "enum": ["yes", "check", "no"]},
                               "description": "Filter rows."},
            "host_uids": {"type": "array", "items": {"type": "string"}, "description": "Only these hosts."},
            "mep_uids": {"type": "array", "items": {"type": "string"}, "description": "Only these MEP elements."},
            "brief": {"type": "boolean", "description": "Compact rows (no geometry details)."},
            **_PAGING}, []),
        "script": "find_penetrations", "mode": "query",
    },
    {
        "name": "get_penetration",
        "description": "Full detail of one penetration (host_uid + mep_uid from find_penetrations): geometry row, "
                       "host function and layers, MEP system, material and comments, and the nearest other "
                       "penetration on the same host. Use it to decide ambiguous rows.",
        "input_schema": _schema({"host_uid": {"type": "string"}, "mep_uid": {"type": "string"},
                                 "tolerance_mm": {"type": "number", "description": "Default 25."}},
                                ["host_uid", "mep_uid"]),
        "script": "get_penetration", "mode": "query",
    },
    {
        "name": "record_finding",
        "description": "Record one QA/QC finding for the report. Call once per distinct issue (group related uids). "
                       "Codes: " + ", ".join(FINDING_CODES) + ".",
        "input_schema": _schema({
            "code": {"type": "string", "enum": FINDING_CODES},
            "uids": {"type": "array", "items": {"type": "string"}, "description": "Affected element uids."},
            "severity": {"type": "string", "enum": ["high", "medium", "low"]},
            "confidence": {"type": "number", "description": "0 to 1."},
            "reason": {"type": "string", "description": "One or two sentences with the evidence."}},
            ["code", "uids", "severity", "confidence", "reason"]),
        "host": "record_finding",
    },
    {
        "name": "list_findings",
        "description": "Findings recorded so far in this run.",
        "input_schema": _schema({}, []),
        "host": "list_findings",
    },
]

BY_NAME = {t["name"]: t for t in TOOLS}


class Session:
    """Holds per-run state (findings file) for host tools."""

    def __init__(self, run_dir):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.findings_path = self.run_dir / "findings.jsonl"

    def record_finding(self, args):
        f = dict(args, ts=time.strftime("%Y-%m-%dT%H:%M:%S"))
        with self.findings_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(f) + "\n")
        return {"ok": True, "recorded": len(self.list_findings({})["findings"])}

    def list_findings(self, _args):
        if not self.findings_path.exists():
            return {"ok": True, "findings": []}
        rows = [json.loads(l) for l in self.findings_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        return {"ok": True, "findings": rows}

    def call(self, name, args):
        tool = BY_NAME.get(name)
        if tool is None:
            return {"ok": False, "error": "unknown tool %s" % name}
        if "host" in tool:
            return getattr(self, tool["host"])(args or {})
        return runner.run_tool(tool["script"], args or {}, mode=tool["mode"])


def api_tools():
    """Tool definitions in Messages API shape (stable order and bytes, for prompt caching)."""
    return [{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]} for t in TOOLS]
