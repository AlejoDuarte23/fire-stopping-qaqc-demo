"""A fire-stopping QA/QC agent on the OpenAI Agents SDK, using the FirestopDA tools.

    python -m openai_agents.agent                         # local backend: the Revit session you have open
    python -m openai_agents.agent --backend cloud --model-key fire-stoping-demo.rvt
    python -m openai_agents.agent --backend cloud --rvt ../model/fire-stoping-demo.rvt

Needs OPENAI_API_KEY (in .env or the environment). Optional OPENAI_MODEL; otherwise the SDK default model is used.
Writes runs/agent-<time>/ with findings.json, calls.json and summary.md.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv                                   # noqa: E402

from agents import Agent, Runner                                 # noqa: E402

from openai_agents.backends import make_backend                  # noqa: E402
from openai_agents.firestop_tools import ALL_TOOLS, FirestopContext   # noqa: E402

INSTRUCTIONS = """You are a fire-stopping QA/QC reviewer working on a Revit model through read-only tools.

How to work:
- Orient first (get_model_info), learn exact parameter names (list_parameters) before filtering.
- Check groups before single elements: summarize_parameter grouped by type shows blank ('<empty>'), missing
  ('<no such parameter>') and mixed values. A type named '(2-hr)' must have Fire Rating '2 HR'.
- Think about assemblies that should be rated even if blank: shaft/riser chase walls, stair and elevator cores, unit
  separation (party) walls, corridor walls, structural slabs. Finishes and partitions inside one unit are normally not.
- Penetrations: find_penetrations with brief=true; read summary_all; review needs_firestop=yes, then 'check' rows
  (ends_inside, grazing/near_miss, duplicate_of, hosts you think should be rated). Compare tolerance_mm 25 vs 10 to see
  which near misses depend on tolerance. Use get_penetration only for ambiguous rows.
- {batching}
- Record every distinct issue with record_finding (copy uids from results, never invent them; lower confidence for
  judgement calls). When done, reply with a short summary: what you checked, what you found, what a person should
  review."""

BATCH_HINT = {
    "local": "Tool calls are cheap (about 1 s); call tools directly.",
    "cloud": "Every call is a cloud job of about 45 s: put independent calls into ONE run_batch call.",
}

DEFAULT_TASK = ("Review the model for fire-stopping QA/QC issues: missing or inconsistent fire ratings on walls and "
                "floors, type names that contradict their rating, and penetrations of rated assemblies (including "
                "near misses within 25 mm). Record every finding.")


def build_agent(backend_name, model=None):
    kw = {"model": model} if model else {}
    return Agent[FirestopContext](
        name="Firestop QA reviewer",
        instructions=INSTRUCTIONS.format(batching=BATCH_HINT.get(backend_name, BATCH_HINT["local"])),
        tools=ALL_TOOLS,
        **kw,
    )


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["local", "cloud"], default=None)
    ap.add_argument("--model-key", help="cloud: model already in the OSS bucket")
    ap.add_argument("--rvt", help="cloud: upload this model first")
    ap.add_argument("--task", default=DEFAULT_TASK)
    ap.add_argument("--max-turns", type=int, default=40)
    a = ap.parse_args()

    load_dotenv(ROOT / ".env")
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit("Set OPENAI_API_KEY (in %s or the environment)." % (ROOT / ".env"))
    kw = {}
    if (a.backend or os.environ.get("FIRESTOP_BACKEND")) == "cloud":
        kw = {"model_key": a.model_key, "rvt_path": a.rvt}
    backend = make_backend(a.backend, **kw)
    ctx = FirestopContext(backend=backend)
    agent = build_agent(backend.name, os.environ.get("OPENAI_MODEL"))

    t0 = time.time()
    result = await Runner.run(agent, a.task, context=ctx, max_turns=a.max_turns)
    run_dir = ROOT / "runs" / ("agent-" + time.strftime("%Y%m%d-%H%M%S"))
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "findings.json").write_text(json.dumps(ctx.findings, indent=1), encoding="utf-8")
    (run_dir / "calls.json").write_text(json.dumps(ctx.calls, indent=1, default=str), encoding="utf-8")
    lines = ["# Agent run (%s backend, %.0f s, %d tool calls)" % (backend.name, time.time() - t0, len(ctx.calls)), "",
             "## Findings (%d)" % len(ctx.findings)]
    lines += ["- **%s** (%s, conf %.2f) %d element(s): %s" % (f["code"], f["severity"], f["confidence"],
                                                             len(f["uids"]), f["reason"]) for f in ctx.findings]
    lines += ["", "## Agent summary", "", str(result.final_output)]
    (run_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print("\nRun folder:", run_dir)


if __name__ == "__main__":
    asyncio.run(main())
