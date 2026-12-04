"""Where the FirestopDA tools execute. Both backends run the same compiled C# toolkit (FirestopDA.dll) and take the same
task list, so an agent gets identical results locally and in the cloud.

- LocalBackend: the DLL inside the Revit session you have open (pyRevit agent host). About 1 s per batch, free.
- CloudBackend: an APS Design Automation work item on the model in OSS. About 45 s per batch, uses cloud credits.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DLL = ROOT.parent / "bundles" / "src" / "FirestopDA" / "bin" / "Release" / "FirestopDA.dll"
LOCAL_SCRIPT = ROOT / "tests" / "local_run.py"


class Backend:
    name = "base"

    def run(self, calls):
        """Run [{tool, args}, ...] in one batch. Returns result.json as a dict."""
        raise NotImplementedError


class LocalBackend(Backend):
    """Runs the built DLL in an open Revit through `pyrevit agent run` (read-only query mode)."""
    name = "local"

    def __init__(self, revit_pid=None, dll=DLL, timeout_s=600):
        if not Path(dll).exists():
            raise FileNotFoundError(f"{dll} missing. Run bundles/build_bundle.py from the repository root.")
        self.dll, self.timeout_s = Path(dll), timeout_s
        self.revit_pid = revit_pid or os.environ.get("REVIT_PID") or self._responding_pid()

    @staticmethod
    def _responding_pid():
        out = subprocess.run(["pyrevit", "agent", "status"], capture_output=True, text=True, timeout=60).stdout
        for line in out.splitlines():
            if " pid " in line and line.rstrip().endswith("responding") and "not responding" not in line:
                return re.search(r"pid (\d+)", line).group(1)
        raise RuntimeError("no responding Revit session found by `pyrevit agent status`")

    def run(self, calls):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "result.json"
            inputs = {"dll": str(self.dll), "save_to": str(out_file), "tasks": {"calls": calls}}
            cmd = ["pyrevit", "agent", "run", str(LOCAL_SCRIPT), "--mode=query", "--engine=cpython",
                   "--revit=%s" % self.revit_pid, "--title=FirestopDA agent", "--timeout=%d" % self.timeout_s,
                   "--inputs=" + json.dumps(inputs)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout_s + 60)
            if out_file.exists():
                return json.loads(out_file.read_text(encoding="utf-8"))
            text = proc.stdout + proc.stderr
            try:
                err = json.loads(text[text.index("{"):]).get("result", {}).get("error")
            except Exception:
                err = text[-1500:]
            return {"ok": False, "error": "local run failed: %s" % err}


class CloudBackend(Backend):
    """Runs each batch as one Design Automation work item. The bundle must be deployed and the model uploaded."""
    name = "cloud"

    def __init__(self, model_key=None, rvt_path=None):
        from firestop_da import FirestopDA
        self.da = FirestopDA()
        if rvt_path:
            self.da.upload_model(rvt_path)
        elif model_key:
            self.da.model_key = model_key
        else:
            raise ValueError("give model_key (already in the bucket) or rvt_path (to upload)")

    def run(self, calls):
        res = self.da.run(calls, validate=False)
        job = res.pop("_job", {})
        res["job"] = {k: job.get(k) for k in ("id", "status", "seconds")}
        return res


def make_backend(kind=None, **kw):
    kind = (kind or os.environ.get("FIRESTOP_BACKEND") or "local").lower()
    return CloudBackend(**kw) if kind == "cloud" else LocalBackend(**kw)
