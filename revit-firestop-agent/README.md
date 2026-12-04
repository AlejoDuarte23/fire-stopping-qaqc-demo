# Revit fire-stopping agent toolkit

Atomic Revit QA/QC tools, run inside Revit through the pyRevit agent runtime, used by
a Claude Haiku harness (`harness.py`) and an MCP server (`mcp_server.py`) from one registry (`tools.py`).

## Setup
```powershell
python -m pip install -r requirements.txt
```
Revit must be open with the model, with pyRevit's agent host enabled (`pyrevit agent status`).
The runner uses the first *responding* Revit; pin one with `$env:REVIT_PID = '27820'`.

## Run the agent (Claude Haiku 5.5)
```powershell
$env:ANTHROPIC_API_KEY = '<your key>'
python harness.py
python harness.py --task "Check which wall types are missing a Fire Rating" --max-turns 20
python harness.py --mock      # no LLM: scripted tool calls, tests the loop and logging
```
Each run writes `runs/<timestamp>/transcript.jsonl`, `findings.jsonl` and `summary.md` (tokens and cost).

## Use the tools from any MCP client
```powershell
claude mcp add revit-firestop -- python C:\Users\AlejandroDuarteVendr\Documents\revit-firestop-agent\mcp_server.py
python tests_mcp_client.py    # smoke test over stdio
```

## Tools
| tool | what it does |
|---|---|
| get_model_info | title, levels, element counts per category |
| list_parameters | parameter names on a category, scope, % filled |
| summarize_parameter | value distribution grouped by family/type/level; flags mixed groups, `<empty>` and `<no such parameter>` |
| find_elements | filter by parameter conditions (also Type/Family), returns uids + fields, paged |
| get_element | one element's identity, bbox and filled parameters |
| find_penetrations | MEP/host crossings with class (through, ends_inside, grazing, near_miss, parallel), needs_firestop, clearance, duplicates; tolerance_mm (default 25); whole model in ~5 s |
| get_penetration | one penetration in detail: host layers and function, MEP system/material, nearest other penetration |
| record_finding / list_findings | the agent's findings for this run (host side, no Revit) |

Add a tool: write `revit_tools/<name>.py` (reads `inputs`, sets `result = {"ok": ...}`), add an entry in `tools.py`.
Next planned tools and the seeded QA quirks are specified in `INSTRUCTIONS.md`.
