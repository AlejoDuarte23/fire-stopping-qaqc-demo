# FirestopDA tools for the OpenAI Agents SDK

Tool definitions for the [OpenAI Agents SDK](https://developers.openai.com/api/docs/guides/agents/sdk)
(`pip install openai-agents`, tested with 0.26.2). They wrap the FirestopDA toolkit, so an OpenAI agent can review a
Revit model for fire-stopping issues, either in the Revit session you have open or in the cloud through APS Design
Automation.

| file | what |
|---|---|
| `firestop_tools.py` | `@function_tool` definitions with strict JSON schemas, the run context (`FirestopContext`), `ALL_TOOLS` |
| `backends.py` | `LocalBackend` (built DLL in the open Revit through pyRevit, ~1 s, free) and `CloudBackend` (one Design Automation work item per batch, ~45 s) |
| `agent.py` | ready-made QA reviewer agent and CLI; writes `runs/agent-*/findings.json`, `calls.json`, `summary.md` |

## Tools

| tool | backend call | notes |
|---|---|---|
| get_model_info | yes | orient first |
| list_parameters | yes | exact parameter names |
| summarize_parameter | yes | `<empty>` vs `<no such parameter>`, mixed groups first |
| find_elements | yes | `where` is a list of `{parameter, op, value}` (typed `Condition` model) |
| get_element | yes | one element by UniqueId |
| find_penetrations | yes | class, needs_firestop, clearance_mm, duplicate_of; tolerance_mm |
| get_penetration | yes | host layers, MEP system, nearest neighbour |
| run_batch | one job for all calls | use it on the cloud backend; `args_json` per call |
| record_finding / list_findings | no (run context) | uids must come from tool results |

Schema notes (strict mode): every parameter is required. Optional ones are nullable, so the model passes `null` and the
toolkit applies its default. Tool errors from the toolkit (bad uid, unknown category) come back as text the model can
act on, through a custom `failure_error_function` (the SDK default hides the message). Outputs are capped at 20 000
characters with a hint to page or filter.

## Use in your own agent

```python
from agents import Agent, Runner
from openai_agents.firestop_tools import ALL_TOOLS, FirestopContext
from openai_agents.backends import LocalBackend, CloudBackend

ctx = FirestopContext(backend=LocalBackend())                          # or CloudBackend(model_key="fire-stoping-demo.rvt")
agent = Agent[FirestopContext](name="Firestop QA", instructions="...", tools=ALL_TOOLS)
result = await Runner.run(agent, "Review the model", context=ctx, max_turns=40)
print(result.final_output, ctx.findings)
```

## Ready-made agent

Needs `OPENAI_API_KEY` in `../.env` or the environment. `OPENAI_MODEL` is optional; without it the SDK default is
used.

```powershell
.venv\Scripts\python.exe -m openai_agents.agent                                    # local: Revit 2027 open with the model
.venv\Scripts\python.exe -m openai_agents.agent --backend cloud --model-key fire-stoping-demo.rvt
```

The cloud backend needs the bundle deployed (`firestop_da.py deploy`) and the model in the bucket (uploads are kept
24 h). Its instructions tell the agent to batch calls with `run_batch`, because every cloud job costs about 45 s.

## Tested (2026-12-03)

- All 10 tools build valid strict schemas.
- Through the SDK's own `on_invoke_tool` with a stand-in backend:
  - null arguments are dropped;
  - `run_batch` passes calls through and reports bad `args_json`;
  - invalid enums and missing arguments are rejected;
  - `record_finding` refuses an empty uid list and clamps confidence.
- Cloud backend, one real work item through `run_batch`:
  - `get_model_info`, `find_elements` and `find_penetrations` returned the same results as the earlier runs;
  - the bad uid in the same batch came back as its own error;
  - 45 s in total.
- Not tested:
  - a full LLM-driven run, because there is no `OPENAI_API_KEY` on this machine;
  - the local backend through these wrappers, because Revit was closed. The same DLL path was tested earlier with
    `tests/local_run.py`.
