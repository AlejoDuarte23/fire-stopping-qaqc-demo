"""Agent harness: Claude Haiku calls the atomic Revit tools in tools.py until the QA/QC task is done.

python harness.py                       # default fire-stopping QA/QC task
python harness.py --task "..." --max-turns 30
python harness.py --mock                # scripted tool calls, no LLM (tests the loop, logs and grading)
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import tools

ROOT = Path(__file__).resolve().parent
MODEL = "claude-haiku-5-5"
PRICE_PER_MTOK = {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125}

DEFAULT_TASK = ("Review the open model for fire-stopping QA/QC issues: missing or inconsistent fire ratings on walls "
                "and floors, and type names that contradict their Fire Rating value. Record every finding.")

SYSTEM = """You are a fire-stopping QA/QC reviewer working on an open Revit model through tools.

How to work:
- Orient first (get_model_info), then learn exact parameter names (list_parameters) before filtering.
- Check whole groups before single elements: summarize_parameter grouped by type or family shows missing values
  ('<empty>') and groups that mix values. Compare type names with their values (e.g. a type named '(2-hr)' must
  have Fire Rating '2 HR').
- Think about which assemblies should be rated even when the model leaves them blank: shaft and riser chase walls,
  stair and elevator cores, unit separation (party) walls, corridor walls, and structural floor slabs. Finishes
  (finish floors, roof finishes) and interior partitions inside one unit are normally not rated.
- Use find_elements to get the uids behind a suspicious group, and get_element only when you need detail.
- Record every distinct issue with record_finding: the right code, the affected uids (all of them for a group issue),
  severity, a confidence between 0 and 1, and a short reason that cites the evidence. Do not record guesses as
  certain; lower the confidence instead.
- Tools never change the model. Keep calls purposeful; prefer one well-filtered call over many small ones.
- When done, reply with a short summary: what you checked, what you found, and what a person should review."""


# ---------------------------------------------------------------- logging
class RunLog:
    def __init__(self, run_dir):
        self.path = Path(run_dir) / "transcript.jsonl"
        self.usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        self.tool_calls = 0

    def write(self, kind, **data):
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(kind=kind, ts=time.time(), **data), default=str) + "\n")

    def add_usage(self, u):
        self.usage["input"] += u.input_tokens or 0
        self.usage["output"] += u.output_tokens or 0
        self.usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        self.usage["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0

    def cost(self):
        return sum(self.usage[k] * PRICE_PER_MTOK[k] for k in self.usage) / 1e6


def short(obj, n=300):
    s = json.dumps(obj, default=str)
    return s if len(s) <= n else s[:n] + "..."


def run_tool(session, log, name, args):
    t0 = time.time()
    try:
        out = session.call(name, args)
    except Exception as ex:  # a tool bug must reach the model as an error, not crash the loop
        out = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
    log.tool_calls += 1
    log.write("tool", name=name, args=args, result=out, seconds=round(time.time() - t0, 2))
    print("  -> %-20s %s  (%.1fs)" % (name, short(args, 120), time.time() - t0))
    if not out.get("ok", True):
        print("     error: " + str(out.get("error"))[:200])
    return out


# ---------------------------------------------------------------- real agent loop
def agent_loop(task, run_dir, max_turns, model, effort):
    import anthropic

    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        print("No Anthropic credential found. Set one, e.g. in PowerShell:\n"
              "  $env:ANTHROPIC_API_KEY = '<your key>'\n"
              "or run with --mock to test the harness without the API.")
        sys.exit(2)

    client = anthropic.Anthropic()
    session = tools.Session(run_dir)
    log = RunLog(run_dir)
    api_tools = tools.api_tools()
    messages = [{"role": "user", "content": task}]
    log.write("start", task=task, model=model, effort=effort)
    final_text = ""

    for turn in range(1, max_turns + 1):
        try:
            resp = client.messages.create(
                model=model,
                max_tokens=16000,
                system=SYSTEM,
                tools=api_tools,
                messages=messages,
                output_config={"effort": effort},
                cache_control={"type": "ephemeral"},
            )
        except anthropic.AuthenticationError:
            print("The Anthropic credential was rejected. Check ANTHROPIC_API_KEY.")
            sys.exit(2)
        except anthropic.RateLimitError as ex:
            wait = int(ex.response.headers.get("retry-after", "20"))
            print("Rate limited, waiting %ds" % wait)
            time.sleep(wait)
            continue

        log.add_usage(resp.usage)
        log.write("response", turn=turn, stop_reason=resp.stop_reason,
                  content=[b.model_dump() for b in resp.content], usage=resp.usage.model_dump())
        # keep the full content (thinking blocks included) in history, unchanged
        messages.append({"role": "assistant", "content": resp.content})

        for b in resp.content:
            if b.type == "text" and b.text.strip():
                print("[turn %d] %s" % (turn, b.text.strip()[:500]))
                final_text = b.text

        if resp.stop_reason == "refusal":
            print("Model refused: %s" % resp.stop_details)
            break
        if resp.stop_reason == "max_tokens":
            messages.append({"role": "user", "content": "You hit the output limit. Continue, more briefly."})
            continue
        if resp.stop_reason != "tool_use":
            break

        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            out = run_tool(session, log, b.name, b.input)
            results.append({"type": "tool_result", "tool_use_id": b.id,
                            "content": json.dumps(out, default=str),
                            "is_error": not out.get("ok", True)})
        messages.append({"role": "user", "content": results})  # all results of one turn in one message
    else:
        print("Stopped after max turns (%d)." % max_turns)

    finish(run_dir, session, log, final_text)


# ---------------------------------------------------------------- mock loop (no LLM)
MOCK_SCRIPT = [
    ("get_model_info", {}),
    ("list_parameters", {"category": "Walls", "scope": "type"}),
    ("summarize_parameter", {"category": "Walls", "parameter": "Fire Rating", "group_by": "type"}),
    ("find_elements", {"category": "Walls", "where": [{"parameter": "Type", "op": "contains", "value": "Chase"},
                                                      {"parameter": "Fire Rating", "op": "empty"}],
                       "fields": ["Fire Rating"], "limit": 200}),
    ("summarize_parameter", {"category": "Floors", "parameter": "Fire Rating", "group_by": "type"}),
    ("find_elements", {"category": "Floors", "where": [{"parameter": "Type", "op": "contains", "value": "Concrete"}],
                       "fields": ["Fire Rating"], "limit": 200}),
]


def mock_loop(run_dir):
    session = tools.Session(run_dir)
    log = RunLog(run_dir)
    log.write("start", task="mock", model="mock")
    outs = [run_tool(session, log, n, a) for n, a in MOCK_SCRIPT]
    chase = [r["uid"] for r in outs[3].get("rows", [])]
    slabs = [r["uid"] for r in outs[5].get("rows", [])]
    if chase:
        run_tool(session, log, "record_finding", {
            "code": "missing_fire_rating", "uids": chase, "severity": "high", "confidence": 0.8,
            "reason": "Chase walls enclose MEP risers that pass every floor but have no Fire Rating (expected 2 HR shaft)."})
    if slabs:
        run_tool(session, log, "record_finding", {
            "code": "unrated_slab", "uids": slabs, "severity": "high", "confidence": 0.7,
            "reason": "Structural concrete slabs have no Fire Rating; floor assemblies separating storeys need one."})
    finish(run_dir, session, log, "Mock run: scripted calls only.")


def finish(run_dir, session, log, final_text):
    findings = session.list_findings({})["findings"]
    lines = ["# Run summary", "", "Tool calls: %d" % log.tool_calls,
             "Tokens: %s" % log.usage, "Estimated cost: $%.4f" % log.cost(), "",
             "## Findings (%d)" % len(findings)]
    for f in findings:
        lines.append("- **%s** (%s, conf %.2f) %d element(s): %s" % (
            f["code"], f["severity"], f["confidence"], len(f["uids"]), f["reason"]))
    lines += ["", "## Agent summary", "", final_text or "(none)"]
    (Path(run_dir) / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    log.write("end", findings=len(findings), usage=log.usage, cost_usd=log.cost())
    print("\n%d finding(s), %d tool call(s), tokens %s, ~$%.4f" % (len(findings), log.tool_calls, log.usage, log.cost()))
    print("Run folder: %s" % run_dir)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", default=DEFAULT_TASK)
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--mock", action="store_true", help="scripted tool calls, no LLM")
    a = ap.parse_args()
    run_dir = ROOT / "runs" / (time.strftime("%Y%m%d-%H%M%S") + ("-mock" if a.mock else ""))
    run_dir.mkdir(parents=True, exist_ok=True)
    if a.mock:
        mock_loop(run_dir)
    else:
        agent_loop(a.task, run_dir, a.max_turns, a.model, a.effort)


if __name__ == "__main__":
    main()
