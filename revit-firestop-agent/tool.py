"""Command-line tool caller, so a Claude Code subagent can use the tools without an API key or MCP registration.

python tool.py --list                               # tool names, descriptions and input schemas
python tool.py <run_dir> <tool_name> '<json args>'  # call one tool; prints the JSON result
python tool.py <run_dir> <tool_name> @args.json     # args from a file (avoids shell quoting)
python tool.py <run_dir> --summary                  # write summary.md for the run

Every call is appended to <run_dir>/transcript.jsonl; record_finding writes <run_dir>/findings.jsonl.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tools  # noqa: E402


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "--list":
        print(json.dumps(tools.api_tools(), indent=1))
        return 0
    run_dir = Path(argv[0])
    session = tools.Session(run_dir)
    if len(argv) > 1 and argv[1] == "--summary":
        return summary(run_dir, session)
    if len(argv) < 2:
        print(__doc__)
        return 2
    name = argv[1]
    raw = argv[2] if len(argv) > 2 else "{}"
    if raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    try:
        args = json.loads(raw)
    except ValueError as ex:
        print(json.dumps({"ok": False, "error": "arguments are not valid JSON: %s" % ex}))
        return 1
    t0 = time.time()
    try:
        out = session.call(name, args)
    except Exception as ex:
        out = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "tool", "ts": time.time(), "name": name, "args": args,
                             "seconds": round(time.time() - t0, 2), "result": out}, default=str) + "\n")
    print(json.dumps(out, default=str))
    return 0 if out.get("ok", True) else 1


def summary(run_dir, session):
    findings = session.list_findings({})["findings"]
    calls = 0
    tp = run_dir / "transcript.jsonl"
    if tp.exists():
        calls = sum(1 for l in tp.read_text(encoding="utf-8").splitlines() if '"kind": "tool"' in l)
    lines = ["# Run summary", "", "Tool calls: %d" % calls, "", "## Findings (%d)" % len(findings)]
    for f in findings:
        lines.append("- **%s** (%s, conf %.2f) %d element(s): %s" % (
            f["code"], f["severity"], float(f["confidence"]), len(f["uids"]), f["reason"]))
    (run_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
