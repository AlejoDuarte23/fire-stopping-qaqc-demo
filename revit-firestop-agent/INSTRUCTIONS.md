# Revit fire-stopping agent toolkit — build instructions

Goal: a set of **atomic Revit tools** (executed inside Revit through the pyRevit agent runtime), exposed both as an
**MCP server** and to a **Claude Haiku harness** that calls them. The model is seeded with **known quirks**
(missing/contradictory attributes, near-miss geometry) recorded in a ground-truth file, so we can grade whether the
agent finds them. The agent only calls tools; all Revit API code lives in the tool scripts.

Project folder: `C:\Users\AlejandroDuarteVendr\Documents\revit-firestop-agent\`

```
revit-firestop-agent/
  INSTRUCTIONS.md          (this file)
  README.md                how to run tools, MCP server and harness
  requirements.txt         anthropic, mcp
  revit_tools/             one script per tool, run inside Revit (CPython 3.12 engine)
    _common.py             shared helpers (put the folder on --workspace)
    <tool_name>.py
  seed/plant_quirks.py     plants the quirks in the open model, writes ground_truth.json
  ground_truth.json        written by the seed run
  runner.py                run_tool(name, args) -> dict, wraps `pyrevit agent run`
  tools.py                 registry: name, description, JSON input schema, mode, script, host-only handler
  mcp_server.py            MCP server (stdio) exposing the registry
  harness.py               Claude Haiku agent loop over the same registry
  grade.py                 compares agent findings with ground_truth.json
  runs/                    transcripts + findings per harness run
  tests/smoke_test.py      calls every tool once directly (no LLM)
```

---

## 1. Environment facts (verified — do not rediscover)

- Python on PATH: **3.10** (host side). Install deps with `python -m pip install anthropic mcp` (not installed yet).
- Revit 2027 is open with **`C:\Users\AlejandroDuarteVendr\Documents\fire-stoping-demo.rvt`**, process id **32596**.
  Other Revit processes (11488, 5472) are running and busy — never target them.
- **Never launch Revit, never open/close documents in the UI, never save the model.** The user saves.
- Run a script in Revit:
  ```
  pyrevit agent run <script.py> --mode=query|dry_run|modify --engine=cpython --revit=32596 \
      --title="<undo name>" --timeout=<s> --inputs="<json object>" --workspace=<folder>
  ```
  - `--inputs` JSON object is available in the script as the global `inputs` (dict).
  - `--workspace=<folder>` puts that folder on `sys.path` → use it for `revit_tools/_common.py`.
  - Globals available in the script: `DB` (Autodesk.Revit.DB), `doc`, `uidoc`, `app` (check with a tiny probe once).
  - The script must set a global `result` (JSON-serialisable). stdout is captured but `result` is the contract.
  - CLI prints a JSON record (sometimes after some text — parse from the first `{`). Fields used: `status`
    (`ok`/`error`), `decision` (`committed`/`rolled_back`), `error` {type,message,traceback}, `result`, `changes`
    (added/modified/deleted counts), `dialogs`, `blocked`.
  - On Windows pass `--inputs` via `subprocess.run([...list args...])` (no shell) so quoting is safe.
- Runtime quirks learned the hard way:
  - `query` mode: no transactions allowed. `dry_run`: runs and rolls back (great for previews). `modify`: commits.
  - If the script raises, the **whole run is rolled back**. If any transaction posts an *error* failure, the run can
    be rolled back → use **one transaction per element/step** plus an `IFailuresPreprocessor` that deletes warnings.
  - pythonnet interface implementations need **unique class names per run**:
    `type("Pre"+uuid4().hex[:8], (DB.IFailuresPreprocessor,), {"__namespace__": "vkt.x"+uuid4().hex[:8], "PreprocessFailures": fn})`
  - Blocked APIs: SaveAs, ExportImage, RevitLinkType.LoadFrom. Dialogs are auto-dismissed.
  - Element ids: `ElementId.Value` (Int64). Use `UniqueId` as the public id in all tool outputs.
  - Iterate over **id lists** and check `IsValidObject` after deletes.
  - Units: internal feet. Every output field carries its unit in the name (`_mm`, `_m`). 1 ft = 0.3048 m.
  - Reference scripts that already work (Revit API patterns, transactions, preprocessors) are in
    `C:\Users\ALEJAN~1\AppData\Local\Temp\claude\d951c94cac632d2a\2f000f4c-1359-417f-9476-18aaff4d98db\scratchpad\`
    (e.g. `trim_pass2.py`, `cap2.py`, `fire_rating_analysis.py`, `remove_floating.py`, `lights.py`).

## 2. Model facts

Block ≈ x -9..9 m, y -8..11 m, z -1.5..16.5 m (5 storeys of Snowdon Towers, cut out as a sub-model).
Only 3 views remain: `Fire Stopping Demo - Whole section`, `- L4 walls and slab`, `- Cold water riser L1 to L5`.

- Walls (basic): type names carry intent, e.g. `Core - Concrete 10"` / `18"` (Fire Rating 4 HR, elevator/stair core),
  `Party - 6 1/8" (2-hr)` (2 HR, unit separation), `Interior - 6 1/8" Partition (2-hr)`, `Interior - ... (NR)` (NR),
  `Chase - GWB & Metal Stud ...` (blank — riser chases, **should** be rated), `Exterior - ... Rainscreen` (2 HR or blank).
- Fire Rating is the built-in `FIRE_RATING` parameter, a **type** parameter for walls (instance lookup returns
  nothing → fall back to the type). Floors: structural slabs `NW Concrete on Metal Deck`, `Concrete 10`,
  `Cores - Mechanical Space` have no rating set; `Finish Floor - ...` and `Roof - ...` are finishes (never rated).
- MEP: pipes (Copper, PVC - DWV, ...), pipe fittings, ducts, duct fittings. ~950 pipes, ~240 ducts.
  The cold-water riser near (2.1, 4.0) m passes every slab.
- Rooms: only "Elevator" rooms exist → room adjacency is NOT usable for classification.

## 3. Tools (atomic)

Rules: one job per tool; outputs are compact JSON with `UniqueId`s; lists are paged (`limit` default 50, max 200,
`offset`) and return `total`; numbers rounded (mm integers, m to 2 dp); never dump full parameter lists unless asked.
Write tools take explicit uids, default `dry_run: true`, and report what would change. Every tool returns
`{"ok": true, ...}` or `{"ok": false, "error": "..."}` — errors must be readable by the model, never a raw traceback
only.

Generic QA/QC (category/family/type agnostic, so the agent can discover inconsistencies itself):

| tool | mode | inputs | returns |
|---|---|---|---|
| `get_model_info` | query | – | title, path, levels (name, elevation_m), counts per model category (top 30), unit note |
| `list_parameters` | query | `category`, `scope`: instance\|type\|both | params: name, storage_type, scope, filled_pct over elements |
| `summarize_parameter` | query | `category`, `parameter`, `group_by`: family\|type\|level | per group: element count and value counts (blank shown as `"<empty>"`) |
| `find_elements` | query | `category`, `where`: list of `{parameter, op, value}` (op: eq, ne, contains, not_contains, empty, not_empty, gt, lt), `fields` (param names to return), `limit`, `offset` | total + rows {uid, family, type, level, fields…} |
| `get_element` | query | `uid` | category, family, type, level, bbox_m, key instance+type params (filled ones only, max 40) |
| `select_elements` | query | `uids` | selects them in the Revit UI for a human (try `uidoc.Selection.SetElementIds`; if blocked return ok:false) |

Fire-stopping specific:

| tool | mode | inputs | returns |
|---|---|---|---|
| `find_penetrations` | query | `host_categories` (Walls, Floors), `mep_categories` (Pipes, Ducts), `tolerance_mm` (default 25), `rated_only` (bool), `limit`, `offset` | total + rows {pen_id, host_uid, host_type, host_rating, mep_uid, mep_category, mep_type, size_mm, point_m, hit_type, length_in_host_mm, clearance_mm, angle_deg} |
| `get_penetration` | query | `host_uid`, `mep_uid` | same row + host thickness_mm, host function, pipe material/system, insulation thickness if any, nearest other penetration distance_mm on the same host |

`hit_type` (deterministic geometry):
- walls (straight walls only; skip curved with a note): express the MEP centreline in the wall frame
  (u along location line, n normal, z). Pipe radius r = outer diameter/2 (ducts: half the larger side). Wall half
  thickness h. Inside the wall's u-range and z-range:
  - `through`: segment crosses from n < -h to n > h.
  - `ends_inside`: an endpoint has |n| < h (pipe stops inside the wall).
  - `near_miss`: no overlap but min(|n|) - h - r ≤ tolerance_mm (pipe surface within tolerance of a face) — includes
    pipes running parallel close to a face.
  - `clearance_mm` = min(|n|) - h - r (negative when it enters).
- floors: use the floor solid (`Solid.IntersectWithCurve`) for `through`; `ends_inside` when an endpoint is inside the
  solid z-range at an xy inside the solid; `near_miss` for vertical runs ending within tolerance above/below the slab.
- Only consider MEP **curves** (Pipe, Duct, FlexPipe…), not fittings.
- `pen_id` = first 10 hex chars of sha1(host_uid + "|" + mep_uid) — stable across runs.
- Performance: pre-filter with bounding boxes (a BoundingBoxIntersectsFilter per host or a plain bbox overlap check);
  target < 60 s for the whole model.

Host-only tools (no Revit, implemented in Python in `tools.py`):

| tool | inputs | effect |
|---|---|---|
| `record_finding` | `code` (enum below), `uids`, `severity` (high\|medium\|low), `confidence` (0-1), `reason` | appends to `runs/<run_id>/findings.jsonl` |
| `list_findings` | – | returns findings recorded so far in this run |

Finding codes: `missing_fire_rating`, `rating_name_mismatch`, `inconsistent_rating_in_group`, `penetration_needs_firestop`,
`penetration_ends_inside_host`, `near_miss_within_tolerance`, `duplicate_element`, `unrated_slab`, `other`.

Write tools (keep, but the harness must run them with `dry_run` unless `--allow-writes`):

| tool | mode | inputs |
|---|---|---|
| `set_parameter` | dry_run or modify | `uids`, `parameter`, `value`, `target`: instance\|type, `dry_run` (default true) |

## 4. Quirks to plant (`seed/plant_quirks.py`, one modify run, undo name "Plant QA quirks")

Each quirk is created in its **own transaction**, tagged with Comments = `QA-QUIRK:<id>` (instance Comments) so it can
be found and removed later, and written to `ground_truth.json` with: id, code (finding code above), uids, description,
expected_detection (which tool/rule should reveal it). Be idempotent: if elements tagged `QA-QUIRK:` already exist,
remove them first (and the duplicated types), then re-plant.

1. `Q1 missing rating in rated family`: duplicate type `Core - Concrete 10"` → `Core - Concrete 10" QA`, clear its
   Fire Rating, assign it to ONE existing core wall. (Other core walls stay 4 HR.) → `inconsistent_rating_in_group` /
   `missing_fire_rating`.
2. `Q2 name says 2-hr, parameter says 1 HR`: duplicate `Party - 6 1/8" (2-hr)` → `Party - 6 1/8" (2-hr) QA`, set
   Fire Rating `1 HR`, assign to one party wall. → `rating_name_mismatch`.
3. `Q3 rated partition with blank instance-level evidence`: duplicate an `Interior - ... (2-hr)` type, set Fire
   Rating to empty, assign to one wall → `rating_name_mismatch` (name says 2-hr, value empty).
4. `Q4 pipe ends inside rated wall`: new copper pipe (copy type/system from an existing Copper pipe) perpendicular to
   a 2 HR or 4 HR wall, ending at the wall centreline. → `penetration_ends_inside_host`.
5. `Q5 near miss within tolerance`: new pipe running parallel to a rated wall with its surface 15 mm from the face
   (for 2 m). Must be found with `tolerance_mm=25`, NOT with `tolerance_mm=10`. → `near_miss_within_tolerance`.
6. `Q6 near miss outside tolerance` (negative control): same but 60 mm from the face. Must NOT be reported at 25 mm.
   Ground truth marks it `expect_found: false`.
7. `Q7 duplicate pipe`: copy an existing pipe that goes through a rated wall onto itself (same location). →
   `duplicate_element` (two penetrations at the same point).
8. `Q8 true through-penetration in a riser chase wall`: chase walls are unrated (blank) but enclose the riser → the
   agent should flag `missing_fire_rating` on the chase type (already in the model; record existing uids, don't modify).
9. `Q9 unrated structural slab`: already true for `NW Concrete on Metal Deck` — record uids, don't modify. → `unrated_slab`.

Pipes created with `DB.Plumbing.Pipe.Create(doc, systemTypeId, pipeTypeId, levelId, p0, p1)`; set diameter
(`RBS_PIPE_DIAMETER_PARAM`) to 50 mm. Choose host walls programmatically (longest straight rated wall at L2–L4 with
free space on one side) and log what was chosen.

Also provide `seed/remove_quirks.py` that deletes everything tagged `QA-QUIRK:` and the `... QA` types.

## 5. MCP server (`mcp_server.py`)

Use the official `mcp` Python SDK (`from mcp.server.fastmcp import FastMCP`), stdio transport. Register every tool of
the registry with its description and schema (generate the functions from the registry, or write thin wrappers).
Config via env: `REVIT_PID` (default 32596), `PYREVIT_EXE` (default `pyrevit`), `TOOL_TIMEOUT_S`.
Document in README how to register it with Claude Code (`claude mcp add revit-firestop -- python <path>\mcp_server.py`)
and Claude Desktop (JSON config snippet). Don't register it yourself.

## 6. Harness (`harness.py`)

- Anthropic Python SDK, model **`claude-haiku-5-5`**, manual tool loop over `tools.py` (same registry as MCP — one
  source of truth). `output_config={"effort": "medium"}`, `max_tokens=16000`. Tool choice auto. Execute all
  `tool_use` blocks of one assistant turn and return all `tool_result` blocks in ONE user message; failed tools return
  `is_error: true` with the message. Check `stop_reason` (`refusal`, `max_tokens`) before running tools. Append the full
  `response.content` to history (thinking blocks must be passed back unchanged).
- Prompt caching: top-level `cache_control={"type": "ephemeral"}`; keep system prompt and tool list byte-stable.
- System prompt: the agent is a fire-stopping QA/QC reviewer; it must discover issues using the generic tools
  (not told where the quirks are), record each with `record_finding` (code, uids, confidence, reason), prefer checking
  whole groups (summarize by type/family) before single elements, use `tolerance_mm` deliberately and state it, and
  never call write tools unless the task says so. End with a short summary.
- CLI: `python harness.py --task "<text>" [--max-turns 40] [--allow-writes] [--model claude-haiku-5-5]`.
  Default task: "Review the open model for fire-stopping QA/QC issues: missing or inconsistent fire ratings and
  penetrations of rated walls/slabs (including near misses within 25 mm). Record every finding."
- Logs: `runs/<timestamp>/transcript.jsonl` (each request/response, tool calls, durations, token usage incl. cache
  reads), `findings.jsonl`, `summary.md`. Print a token/cost tally at the end (Haiku 5.5: $0.10 in / $0.50 out per
  1M tokens).
- Credentials: there is **no `ANTHROPIC_API_KEY` and no `ant` CLI on this machine**. Build everything; if no
  credential is available, the harness must exit with a clear message on how to set `ANTHROPIC_API_KEY`. Do not ask
  for or invent keys. Provide `--mock` that replays a scripted sequence of tool calls (no LLM) so the loop, logging and
  grading can be tested end-to-end without credentials.

## 7. Grading (`grade.py`)

`python grade.py runs/<run>` → for each ground-truth quirk: found / missed (match by code family + any overlapping
uid; for penetrations match host_uid+mep_uid); false positives = findings matching no quirk (report count, don't fail,
since the model has real issues too); negative controls (`expect_found: false`) reported → counted as tolerance errors.
Print precision-ish / recall table and write `grade.json`.

## 8. Test plan (do all of these and report results)

1. `tests/smoke_test.py`: call each read tool once against the open model, print compact results and timings.
2. Run `seed/plant_quirks.py` (modify). Then show via tools that each quirk is detectable:
   `summarize_parameter(Walls, Fire Rating, group_by=type)` reveals Q1–Q3; `find_penetrations(tolerance_mm=25)`
   returns Q4 (`ends_inside`), Q5 (`near_miss`), Q7 (duplicate point) and not Q6; with `tolerance_mm=10` Q5 disappears.
3. Start the MCP server and list its tools with an MCP client (`mcp` SDK `ClientSession` over stdio) and call
   `get_model_info` through it.
4. `python harness.py --mock` end-to-end, then `python grade.py` on that run.
5. If (and only if) a credential exists, one real Haiku run with the default task, then grade it.

## 9. Constraints

- Don't save, close or reopen the model; don't touch other Revit processes; don't create views other than none.
- Don't delete existing model elements (only things the seed script created).
- Keep every Revit run's timeout reasonable (≤ 300 s) and run them sequentially (one Revit, one queue).
- Report at the end: files created, tool list, smoke-test timings, which quirks were detectable, mock grade, anything
  that didn't work and why.

---

## Status (2026-12-03)

Built and tested: `runner.py` (auto-picks the responding Revit; pid changes when Revit restarts — currently 27820, not
32596), `revit_tools/_common.py` + 5 read tools (get_model_info, list_parameters, summarize_parameter, find_elements,
get_element), `tools.py` registry incl. record_finding/list_findings, `harness.py` (Haiku 5.5 loop + `--mock`),
`mcp_server.py` (mcp **2.x** low-level `Server(on_list_tools=..., on_call_tool=...)`, types from `mcp_types`;
FastMCP no longer exists in 2.x), `tests_mcp_client.py`. Mock run and MCP client test pass. A real Haiku run is
pending an `ANTHROPIC_API_KEY`.

Still to do from this spec: `find_penetrations`, `get_penetration`, `select_elements`, `set_parameter`,
`seed/plant_quirks.py` + `remove_quirks.py` + `ground_truth.json`, `grade.py`, `tests/smoke_test.py`.
Observed in the model: Floors have **no Fire Rating parameter at all** (`<no such parameter>`), chase wall types are
blank, core walls 4 HR.

### Update: penetration tools built (practical, not hyper-atomic)
- `find_penetrations` does detection + rule-based classification + duplicate flagging in one call (see
  `revit_tools/_pen.py` docstring). Extra inputs beyond the spec: `classes`, `needs_firestop`, `host_uids`,
  `mep_uids`, `brief`. Output adds `class`, `needs_firestop`, `reasons`, `open_end_inside`, `duplicate_of`,
  `summary_all`. Pipes running along a host (angle > 75 deg) are `parallel`; an end inside a host that is connected
  to a fitting counts as `through` (the run continues); only open ends are `ends_inside`.
- `get_penetration` = the spec's get_penetration / get_penetration_context.
- Baseline on the clean model (25 mm): 1168 rows: through 549, parallel 451, ends_inside 108, grazing 32,
  near_miss 28, duplicates 0. Rated hosts only: 122 rows, near_miss 4 at 25 mm and 2 at 10 mm. ~5 s.
- Still to do: select_elements, set_parameter, seed/plant_quirks.py + ground_truth.json, grade.py, smoke test.
