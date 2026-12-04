"""FirestopDA tools for the OpenAI Agents SDK (pip install openai-agents).

    from openai_agents.firestop_tools import ALL_TOOLS, FirestopContext
    agent = Agent[FirestopContext](name="Firestop QA", instructions=..., tools=ALL_TOOLS)
    await Runner.run(agent, "Review the model", context=FirestopContext(backend=LocalBackend()))

Each Revit tool maps 1:1 to a FirestopDA tool (see ../README.md). run_batch sends several calls in one job, which is
what you want on the cloud backend (one work item per batch). record_finding / list_findings keep the agent's
findings in the run context; nothing is written to the model. Schemas are strict (all fields required; optional
ones are nullable, so the model passes null to use the default).
"""
import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from agents import RunContextWrapper, function_tool

from .backends import Backend

MAX_CHARS = 20000          # keep tool output inside a sensible context budget


# ---------------------------------------------------------------- run context
@dataclass
class FirestopContext:
    """Local state for one agent run (never sent to the model)."""
    backend: Backend
    findings: list = field(default_factory=list)
    calls: list = field(default_factory=list)      # audit log: tool, args, ok, seconds, backend

    def execute(self, batch):
        t0 = time.time()
        out = self.backend.run(batch)
        results = out.get("results")
        for i, c in enumerate(batch):
            r = results[i] if results and i < len(results) else {}
            self.calls.append({"tool": c.get("tool"), "args": c.get("args", {}), "ok": r.get("ok", out.get("ok")),
                               "backend": self.backend.name})
        out["wall_seconds"] = round(time.time() - t0, 1)
        return out


def _clean(args: dict) -> dict:
    """Drop nulls so the toolkit applies its own defaults."""
    out = {}
    for k, v in args.items():
        if v is None:
            continue
        if isinstance(v, BaseModel):
            v = _clean(v.model_dump())
        elif isinstance(v, list):
            v = [_clean(x.model_dump()) if isinstance(x, BaseModel) else x for x in v]
        out[k] = v
    return out


def _dump(obj: Any) -> str:
    s = json.dumps(obj, default=str)
    if len(s) > MAX_CHARS:
        s = s[:MAX_CHARS] + ' ... [truncated: use limit/offset, brief=true or narrower filters]'
    return s


async def _one(ctx: RunContextWrapper[FirestopContext], tool: str, args: dict) -> str:
    out = await asyncio.to_thread(ctx.context.execute, [{"tool": tool, "args": _clean(args)}])
    if out.get("results"):
        r = out["results"][0]
        return _dump(r["result"])
    return _dump({"ok": False, "error": out.get("error", "no result")})


def _error_text(ctx: RunContextWrapper[Any], error: Exception) -> str:
    # our own tool errors are safe to show; they let the model correct its arguments
    msg = "Tool error: %s: %s" % (type(error).__name__, error)
    cause = error.__cause__
    if cause is not None:                       # e.g. the pydantic validation detail behind "Invalid JSON input"
        msg += " | " + " ".join(str(cause).split())[:600]
    return msg


TOOL_OPTS = dict(failure_error_function=_error_text)


# ---------------------------------------------------------------- argument models
Category = str
Op = Literal["eq", "ne", "contains", "not_contains", "empty", "not_empty", "gt", "lt"]
PenClass = Literal["through", "ends_inside", "grazing", "near_miss", "parallel"]
Need = Literal["yes", "check", "no"]
ToolName = Literal["get_model_info", "list_parameters", "summarize_parameter", "find_elements", "get_element",
                   "find_penetrations", "get_penetration"]


class Condition(BaseModel):
    parameter: str = Field(description="Parameter name, or 'Type' / 'Family'.")
    op: Op
    value: Optional[str] = Field(description="Comparison value; null for empty/not_empty.")


class BatchCall(BaseModel):
    tool: ToolName
    args_json: str = Field(description="Arguments of that tool as a JSON object string, e.g. "
                                       "'{\"category\": \"Walls\", \"parameter\": \"Fire Rating\"}'. Use '{}' for none.")


# ---------------------------------------------------------------- Revit tools (read-only)
@function_tool(**TOOL_OPTS)
async def get_model_info(ctx: RunContextWrapper[FirestopContext]) -> str:
    """Overview of the Revit model: title, Revit version, levels with elevations (m) and element counts per model
    category. Call this first to orient yourself."""
    return await _one(ctx, "get_model_info", {})


@function_tool(**TOOL_OPTS)
async def list_parameters(ctx: RunContextWrapper[FirestopContext], category: Category,
                          scope: Optional[Literal["instance", "type", "both"]]) -> str:
    """Parameters available on a category, with instance/type scope, storage type and how often each is filled (%).
    Use it to learn exact parameter names before filtering.

    Args:
        category: Revit category display name, e.g. 'Walls', 'Floors', 'Pipes', 'Ducts'.
        scope: Which parameters to list; null means both.
    """
    return await _one(ctx, "list_parameters", {"category": category, "scope": scope})


@function_tool(**TOOL_OPTS)
async def summarize_parameter(ctx: RunContextWrapper[FirestopContext], category: Category, parameter: str,
                              group_by: Optional[Literal["family", "type", "level"]]) -> str:
    """Value distribution of one parameter across a category, grouped by family, type or level. Groups with more than
    one value are flagged mixed=true and listed first. '<empty>' = parameter exists but is blank; '<no such parameter>'
    = the elements do not have it at all (missing attribute). Best tool for missing or inconsistent attributes.

    Args:
        category: Revit category display name, e.g. 'Walls'.
        parameter: Exact parameter name, e.g. 'Fire Rating'.
        group_by: Grouping; null means type.
    """
    return await _one(ctx, "summarize_parameter", {"category": category, "parameter": parameter, "group_by": group_by})


@function_tool(**TOOL_OPTS)
async def find_elements(ctx: RunContextWrapper[FirestopContext], category: Category, where: list[Condition],
                        fields: list[str], limit: Optional[int], offset: Optional[int]) -> str:
    """Elements of a category matching ALL conditions, with chosen parameter values. Returns uids for other tools.
    gt/lt compare the leading number of the value.

    Args:
        category: Revit category display name.
        where: Conditions that must all hold (empty list = all elements).
        fields: Parameter names to return per element (may be empty).
        limit: Max rows (default 50, max 200).
        offset: Rows to skip, for paging.
    """
    return await _one(ctx, "find_elements", {"category": category, "where": where, "fields": fields,
                                             "limit": limit, "offset": offset})


@function_tool(**TOOL_OPTS)
async def get_element(ctx: RunContextWrapper[FirestopContext], uid: str) -> str:
    """Details of one element by UniqueId: category, family, type, level, bounding box (m) and its filled instance and
    type parameters.

    Args:
        uid: Element UniqueId.
    """
    return await _one(ctx, "get_element", {"uid": uid})


@function_tool(**TOOL_OPTS)
async def find_penetrations(ctx: RunContextWrapper[FirestopContext], tolerance_mm: Optional[float],
                            rated_only: Optional[bool], classes: Optional[list[PenClass]],
                            needs_firestop: Optional[list[Need]], host_uids: Optional[list[str]],
                            mep_uids: Optional[list[str]], brief: Optional[bool], limit: Optional[int],
                            offset: Optional[int]) -> str:
    """Where pipes and ducts cross walls and floors, classified and with duplicates flagged. class: through,
    ends_inside (open pipe end inside a host), grazing (surface cuts in, centreline misses), near_miss (surface within
    tolerance of a face), parallel (runs along the host). needs_firestop: yes (rated host), check (rating unknown, near
    miss, parallel or duplicate), no (host not rated). clearance_mm < 0 means the pipe enters the host. summary_all
    counts everything before filters. Rerun with a smaller tolerance_mm to see which near misses depend on it.

    Args:
        tolerance_mm: Near-miss tolerance in mm; null means 25.
        rated_only: Only hosts whose Fire Rating starts with a number.
        classes: Only these classes; null for all.
        needs_firestop: Only these verdicts; null for all.
        host_uids: Only these walls/floors; null for all.
        mep_uids: Only these pipes/ducts; null for all.
        brief: Compact rows (recommended for lists).
        limit: Max rows (default 50, max 200).
        offset: Rows to skip, for paging.
    """
    return await _one(ctx, "find_penetrations", {
        "tolerance_mm": tolerance_mm, "rated_only": rated_only, "classes": classes, "needs_firestop": needs_firestop,
        "host_uids": host_uids, "mep_uids": mep_uids, "brief": brief, "limit": limit, "offset": offset})


@function_tool(**TOOL_OPTS)
async def get_penetration(ctx: RunContextWrapper[FirestopContext], host_uid: str, mep_uid: str,
                          tolerance_mm: Optional[float]) -> str:
    """Full detail of one penetration: geometry, host function and layers, MEP system, material and comments, and the
    nearest other penetration on the same host. Use it to decide ambiguous rows from find_penetrations.

    Args:
        host_uid: Wall or floor UniqueId (from find_penetrations).
        mep_uid: Pipe or duct UniqueId (from find_penetrations).
        tolerance_mm: Near-miss tolerance in mm; null means 25.
    """
    return await _one(ctx, "get_penetration", {"host_uid": host_uid, "mep_uid": mep_uid, "tolerance_mm": tolerance_mm})


@function_tool(**TOOL_OPTS)
async def run_batch(ctx: RunContextWrapper[FirestopContext], calls: list[BatchCall]) -> str:
    """Run several Revit tool calls in ONE job and get all results together. On the cloud backend every job costs
    about 45 s, so batch independent calls here instead of calling tools one by one. Max 50 calls.

    Args:
        calls: Tool calls in order; each has the tool name and its arguments as a JSON object string.
    """
    batch = []
    for c in calls:
        try:
            args = json.loads(c.args_json or "{}")
        except ValueError as ex:
            return _dump({"ok": False, "error": "args_json for %s is not valid JSON: %s" % (c.tool, ex)})
        batch.append({"tool": c.tool, "args": args})
    out = await asyncio.to_thread(ctx.context.execute, batch)
    return _dump({"ok": out.get("ok"), "failed": out.get("failed"), "job": out.get("job"),
                  "results": [{"tool": r["tool"], "ok": r["ok"], "result": r["result"]} for r in out.get("results", [])],
                  **({"error": out["error"]} if out.get("error") else {})})


# ---------------------------------------------------------------- findings (host side, no Revit)
FindingCode = Literal["missing_fire_rating", "rating_name_mismatch", "inconsistent_rating_in_group",
                      "penetration_needs_firestop", "penetration_ends_inside_host", "near_miss_within_tolerance",
                      "duplicate_element", "unrated_slab", "other"]


@function_tool(**TOOL_OPTS)
def record_finding(ctx: RunContextWrapper[FirestopContext], code: FindingCode, uids: list[str],
                   severity: Literal["high", "medium", "low"], confidence: float, reason: str) -> str:
    """Record one QA/QC finding for the report. Call once per distinct issue and group related uids. For a
    penetration finding pass both the host uid and the MEP uid. Lower the confidence for judgement calls such as near
    misses or assemblies you think should be rated.

    Args:
        code: Finding code.
        uids: Affected element UniqueIds (copy them from tool results; never invent them).
        severity: high, medium or low.
        confidence: 0 to 1.
        reason: One or two sentences citing the evidence.
    """
    if not uids:
        return "Not recorded: uids is empty."
    ctx.context.findings.append({"code": code, "uids": uids, "severity": severity,
                                 "confidence": max(0.0, min(1.0, confidence)), "reason": reason,
                                 "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return "Recorded finding #%d (%s, %d element(s))." % (len(ctx.context.findings), code, len(uids))


@function_tool(**TOOL_OPTS)
def list_findings(ctx: RunContextWrapper[FirestopContext]) -> str:
    """Findings recorded so far in this run."""
    return _dump(ctx.context.findings)


REVIT_TOOLS = [get_model_info, list_parameters, summarize_parameter, find_elements, get_element,
               find_penetrations, get_penetration]
ALL_TOOLS = REVIT_TOOLS + [run_batch, record_finding, list_findings]
