"""Runs one Revit tool script through the pyRevit agent runtime and returns its `result` as a dict."""
import json
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "revit_tools"
PYREVIT_EXE = os.environ.get("PYREVIT_EXE", "pyrevit")
DEFAULT_TIMEOUT_S = int(os.environ.get("TOOL_TIMEOUT_S", "300"))
_PID = os.environ.get("REVIT_PID")  # set to pin a Revit process; otherwise the first responding one is used


def revit_pid():
    """Pinned pid, or the first Revit session that `pyrevit agent status` reports as responding."""
    global _PID
    if _PID:
        return _PID
    out = subprocess.run([PYREVIT_EXE, "agent", "status"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if " pid " in line and line.rstrip().endswith("responding") and "not responding" not in line:
            _PID = line.split(" pid ")[1].split(":")[0].strip()
            return _PID
    raise RuntimeError("no responding Revit session found (pyrevit agent status):\n" + out)


def _parse_record(text):
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON record in pyrevit output: " + text[:300])
    return json.loads(text[start:])


def run_tool(script, args=None, mode="query", title=None, timeout_s=None):
    """Execute revit_tools/<script>.py in Revit. Returns the tool's dict, or {"ok": False, "error": ...}."""
    timeout_s = timeout_s or DEFAULT_TIMEOUT_S
    try:
        pid = revit_pid()
    except RuntimeError as ex:
        return {"ok": False, "error": str(ex)}
    cmd = [
        PYREVIT_EXE, "agent", "run", str(TOOLS_DIR / (script + ".py")),
        "--mode=" + mode, "--engine=cpython", "--revit=" + pid,
        "--title=" + (title or "Agent tool: " + script),
        "--timeout=" + str(timeout_s),
        "--inputs=" + json.dumps(args or {}),
        "--workspace=" + str(TOOLS_DIR),
    ]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout_s + 60)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Revit did not answer within %d s" % timeout_s}
    try:
        rec = _parse_record(proc.stdout or proc.stderr)
    except Exception as ex:
        return {"ok": False, "error": "could not read pyrevit output: %s" % ex}
    elapsed = round(time.time() - t0, 1)
    if rec.get("status") != "ok":
        err = rec.get("error") or {}
        msg = "%s: %s" % (err.get("type", "Error"), (err.get("message") or "")[:400]) if err else str(rec.get("blocked") or rec)[:400]
        return {"ok": False, "error": msg, "elapsed_s": elapsed}
    res = rec.get("result")
    if not isinstance(res, dict):
        res = {"ok": True, "value": res}
    res.setdefault("ok", True)
    res["elapsed_s"] = elapsed
    if mode != "query":
        ch = rec.get("changes") or {}
        res["revit_decision"] = rec.get("decision")
        res["revit_changes"] = {k: ch.get(k) for k in ("added_count", "modified_count", "deleted_count")}
    return res
