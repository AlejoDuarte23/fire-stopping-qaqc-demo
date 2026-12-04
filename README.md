![Fire Stopping Agent penetration review with a wall and pipe highlighted in the Revit viewer](images/penetration-review.png)

![Fire Stopping Agent near-miss comparison at 25 mm and 10 mm with a saved pair highlighted](images/near-miss-review.png)

# Fire-stopping QA/QC demo package

The VIKTOR inspection app, the Revit model, and the Autodesk Platform Services (APS) Design Automation bundle.

## Contents

| folder / file | what |
|---|---|
| `model/fire-stoping-demo.rvt` | Revit 2027 demo model, cut from the Snowdon Towers sample. Capped at 16.5 m, cleaned (3 views), purged. Read-only tools never change it. |
| `revit-firestop-agent/` | Local harness. Atomic read-only tools run in the open Revit through `pyrevit agent run`, exposed to a Claude Haiku harness (`harness.py`), an MCP server (`mcp_server.py`), a command-line caller (`tool.py`) and a Claude Code subagent definition (`.claude/agents/firestop-qa.md`). `INSTRUCTIONS.md` holds the full spec and the planned test quirks. |
| [`notebooks/`](notebooks/) | Jupyter walkthrough, small APS download test, and example tool requests |
| [`bundles/`](bundles/) | Revit 2027 C# source, manifest files, build script, and upload-ready bundle ZIP |
| [`viktor-app/`](viktor-app/) | VIKTOR chat, Findings table, APS Viewer, and app tests |

## Tools (same seven in every flavour)

`get_model_info`, `list_parameters`, `summarize_parameter`, `find_elements`, `get_element`, `find_penetrations`,
`get_penetration`. Host-side extras are `record_finding`, `list_findings`, and `run_batch` (cloud).

## Baseline results on this model

- Walls: 56 rated (48 × 2 HR, 8 × 4 HR), 138 NR, 80 blank (67 of them chase / riser walls).
- Floors: no Fire Rating parameter at all on any of the 64 floors.
- Penetrations at 25 mm tolerance: 1,168 found (549 through, 451 parallel, 108 open ends inside a host, 32 grazing,
  28 near miss); 65 need firestopping and 495 need a check.
- Rated hosts only: 4 near misses at 25 mm, 2 at 10 mm (2 depend on tolerance).
- The C# and Python versions give identical rows.

## Not included (on purpose)

- Put `APS_CLIENT_ID`, `APS_SECRET`, and `OPENAI_API_KEY` in `viktor-app/.env`.
- Python virtual environments, build output (`bin/`, `obj/`), and Revit backup files (`*.0001.rvt`).

## Quick start

- **Local:** open the model in Revit 2027 with the pyRevit agent host, then run
  `python revit-firestop-agent/tool.py runs/demo find_penetrations '{"brief": true}'`.
- **Cloud:** follow the [VIKTOR app setup](viktor-app/README.md) or open the [Jupyter walkthrough](notebooks/firestop_qa_automation.ipynb).
- **OpenAI agent:** see the [Agents SDK tools](viktor-app/openai_agents/README.md).
