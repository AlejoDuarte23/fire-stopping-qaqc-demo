# FirestopDA: fire-stopping QA/QC on APS Design Automation

A Revit add-in bundle for the Autodesk Automation API (Design Automation for Revit). An agent, script or
VIKTOR app sends **`tasks.json`** (which tools to run, with which arguments) and gets **`result.json`** back.
The job is read-only: the model is never changed or saved.

The seven tools are a C# port of the pyRevit tools in `../revit-firestop-agent/revit_tools`. Tested in Revit 2027 on
`fire-stoping-demo.rvt`, the penetration rows match the Python version exactly. `find_penetrations` takes about 0.4 s
for the whole model, against about 5 s in Python.

## Contract

`tasks.json` (sent inline in the work item, max ~50 KB, max 50 calls):

```json
{"calls": [
  {"tool": "summarize_parameter", "args": {"category": "Walls", "parameter": "Fire Rating"}},
  {"tool": "find_penetrations",   "args": {"rated_only": true, "tolerance_mm": 25, "brief": true}}
]}
```

A single `{"tool": ..., "args": ...}` also works. An empty task list runs `get_model_info`.

`result.json`:

```json
{"ok": true, "toolkit": "FirestopDA 0.1.0", "model": {"title": "...", "revit_version": "2027"},
 "calls": 2, "failed": 0, "seconds": 0.6,
 "results": [{"tool": "...", "args": {...}, "ok": true, "seconds": 0.07, "result": {...}}]}
```

A failing call (unknown tool, bad argument) gets `ok: false` with an error. The other calls still run.

| tool | args | returns |
|---|---|---|
| get_model_info | – | title, Revit version, levels, element counts per category |
| list_parameters | category, scope (instance/type/both) | parameter names, scope, storage, filled % |
| summarize_parameter | category, parameter, group_by (family/type/level) | value counts per group, mixed groups first; `<empty>` vs `<no such parameter>` |
| find_elements | category, where [{parameter, op, value}], fields, limit, offset | matching uids + fields |
| get_element | uid | identity, bbox, filled instance/type parameters |
| find_penetrations | tolerance_mm (25), host_categories, mep_categories, rated_only, classes, needs_firestop, host_uids, mep_uids, brief, limit, offset | rows with pen_id, class (through, ends_inside, grazing, near_miss, parallel), needs_firestop (yes/check/no), clearance_mm, duplicate_of, reasons; summary_all |
| get_penetration | host_uid, mep_uid, tolerance_mm | row + host layers/function, MEP system/material, nearest other penetration |

## Layout

| path | what |
|---|---|
| `../bundles/src/FirestopDA/` | C# add-in and Revit tools |
| `../bundles/manifests/` | `PackageContents.xml` and `FirestopDA.addin` |
| `../bundles/build_bundle.py` | Builds the DLL and writes `../bundles/FirestopDA.bundle.zip` |
| `firestop_da.py` | client on `aps-automation-sdk`: deploy, upload model, run jobs, download results |
| `../notebooks/firestop_qa_automation.ipynb` | Step-by-step test notebook |
| `../notebooks/tasks_example.json` | Sample task list |
| `openai_agents/` | tool definitions for the OpenAI Agents SDK (local or cloud backend) and a ready-made QA agent |
| `SDK_ISSUES.md` | issues found in `aps-automation-sdk` 0.1.2 |
| `tests/local_run.py` | runs the built DLL inside an open Revit through pyRevit, same entry point as the cloud job |
| `.env` | `APS_CLIENT_ID`, `APS_SECRET` (git-ignored) |

## Use

Use the project's own Python 3.12 environment. The SDK needs Python 3.11 or newer, and it also needs `pyjwt`,
which its package metadata does not declare.

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt ipykernel
.venv\Scripts\python.exe ..\bundles\build_bundle.py
.venv\Scripts\python.exe firestop_da.py deploy
.venv\Scripts\python.exe firestop_da.py run ..\model\fire-stoping-demo.rvt ..\notebooks\tasks_example.json
```

Or open `../notebooks/firestop_qa_automation.ipynb` with the kernel **Python (revit-firestop-da)**.

## Fire Stopping Agent in VIKTOR

The VIKTOR Simple app connects GPT-6 Luna to the existing APS `FirestopQA+prod` activity and
`fire-stoping-demo.rvt` in the demo bucket. It uses the 3D SVF2 translation of the same model.

Set `APS_CLIENT_ID`, `APS_SECRET`, `OPENAI_API_KEY`, and `OPENAI_MODEL=gpt-6-luna` in a private
project `.env`. For a separate installation, use a private `.env` beside `app.py`.
Set `APS_MODEL_BUCKET` and `APS_MODEL_KEY` to select another stored model that has a 3D SVF2 translation.
Run `python viewer_model.py` to submit the translation or check its current status.

Create or open an **Inspection**. Use its chat to ask for a fire-rating or penetration review.
For a full inspection list, ask the agent to review all pipes and ducts that pass through or end inside
rated walls or floors and need fire-stopping. The agent saves every matching pair.
Refresh **Findings** for the complete saved table.
The chat shows each tool name when the call starts and finishes.
Refresh **Model** after the agent records findings. Select **Highlight** to locate the elements for a finding.
The Viewer fades the rest of the model. It shows hosts in orange and pipes or ducts in cyan.
Select **Clear highlight** to restore the full model.
Each inspection stores its batches and findings. Each element reference includes its Revit UniqueId
and its Viewer database ID when APS supplies one.

On a Linux VIKTOR development host, run `viktor-cli install`, `viktor-cli test`, and
`viktor-cli start` from this directory after the `fire-stopping-agent` app is registered.
Set `FIRESTOP_LIVE_TEST=1` when you run the tests to check one real APS work item and the resulting GPT-6 Luna findings.

## Test locally first (no cloud cost)

With the model open in Revit 2027 and pyRevit's agent host enabled:

```powershell
pyrevit agent run tests\local_run.py --mode=query --engine=cpython --inputs='{"dll": "C:\...\src\FirestopDA\bin\Release\FirestopDA.dll", "tasks": {"calls": [{"tool": "get_model_info"}]}}'
```

The DLL loads from bytes into a collectible load context, so you can rebuild without restarting Revit.

## Notes

- Engine `Autodesk.Revit+2027` (checked: available to this APS app). For another Revit version, change `RevitYear` and
  `TargetFramework` in the csproj, `SeriesMin/SeriesMax` in `PackageContents.xml`, and `ENGINE` in `firestop_da.py`.
- Each job costs a queue wait plus a model open, so batch the tool calls. For an agent, run the cheap interactive
  loop locally (pyRevit) and use Design Automation for batch or headless runs, e.g. on every model version in ACC.
- Models and results go into a private transient OSS bucket (`firestop-<client id>`, deleted after 24 h).
