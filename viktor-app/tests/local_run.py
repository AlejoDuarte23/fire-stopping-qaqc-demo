# pyRevit agent script (CPython): runs the BUILT FirestopDA.dll inside the open Revit, through the same
# ToolRunner.RunJson entry point the Design Automation job uses. Read-only.
#   pyrevit agent run tests/local_run.py --mode=query --engine=cpython --inputs='{"dll": "...", "tasks": {...}}'
# The DLL is loaded from bytes into a fresh collectible AssemblyLoadContext, so it can be rebuilt without
# restarting Revit and never locks the file. RevitAPI resolves from Revit's own (default) context.
import json
import clr
clr.AddReference("System.Runtime.Loader")
from System import Guid
from System.IO import File, MemoryStream
from System.Runtime.Loader import AssemblyLoadContext


def main():
    alc = AssemblyLoadContext("FirestopDA-test-" + str(Guid.NewGuid()), True)
    asm = alc.LoadFromStream(MemoryStream(File.ReadAllBytes(inputs["dll"])))
    runner = asm.GetType("FirestopDA.ToolRunner")
    text = runner.GetMethod("RunJson").Invoke(None, [doc, json.dumps(inputs.get("tasks", {}))])
    out = json.loads(str(text))
    if inputs.get("save_to"):
        with open(inputs["save_to"], "w", encoding="utf-8") as fh:
            fh.write(str(text))
    alc.Unload()
    return out


try:
    result = main()
except Exception as ex:
    import traceback
    result = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex), "trace": traceback.format_exc()[-1500:]}
