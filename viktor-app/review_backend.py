from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import requests

from firestop_da import FirestopDA
from review_storage import write_json
from viewer_model import ElementRole, ModelNotReady, ModelView, ViewerModel, assign_viewer_ids, element_roles, load_app_environment

MAX_CALLS_PER_JOB = 50
PENETRATION_PAGE_SIZE = 200


class ReviewBackend:
    name = "cloud"

    def __init__(self, model: ViewerModel) -> None:
        load_app_environment()
        self.model = model
        self.da = FirestopDA()
        self.da.bucket = model.bucket
        self.da.model_key = model.key
        self.viewer_ids: dict[str, int | None] = {}
        self.element_roles: dict[str, ElementRole | None] = {}
        self.view: ModelView | None = None

    def run(self, calls: list[dict[str, Any]]) -> dict[str, Any]:
        if not 1 <= len(calls) <= MAX_CALLS_PER_JOB:
            return {"ok": False, "error": f"Send between 1 and {MAX_CALLS_PER_JOB} Revit tool calls per work item."}
        try:
            with TemporaryDirectory(prefix="firestop-result-") as folder:
                result = self.da.run(calls, save_to=Path(folder) / "result.json", max_wait=180)
        except requests.HTTPError as error:
            return {"ok": False, "error": f"APS work item request failed (HTTP {error.response.status_code})."}
        except requests.RequestException:
            return {"ok": False, "error": "Could not connect to APS Design Automation."}
        except (RuntimeError, TimeoutError, ValueError) as error:
            return {"ok": False, "error": str(error)}

        job = result.pop("_job", {})
        result["job"] = {key: job.get(key) for key in ("id", "status", "seconds")}
        tool_results = result.get("results", [])
        add_parameter_totals(tool_results)
        roles = element_roles(tool_results)
        for uid, role in roles.items():
            self.element_roles[uid] = role or self.element_roles.get(uid)
        if roles:
            self.resolve_viewer_ids(set(roles))
            assign_viewer_ids(tool_results, self.viewer_ids)
            result["viewer"] = {"model_urn": self.model.urn, "view_guid": self.view.viewer_guid if self.view else None}
        if job.get("id"):
            write_json(f"firestop/batches/{job['id']}.json", result)
        return result

    def rated_penetrations(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
        page_size = PENETRATION_PAGE_SIZE
        pages = self._rated_penetration_pages(range(0, 1))
        total = pages[0].get("total")
        if type(total) is not int or total < 0:
            raise ValueError("APS did not return the number of matching penetrations.")

        batch_size = page_size * MAX_CALLS_PER_JOB
        for start in range(page_size, total, batch_size):
            pages.extend(self._rated_penetration_pages(range(start, min(start + batch_size, total), page_size)))

        rows: list[dict[str, Any]] = []
        for page in pages:
            page_rows = page.get("rows")
            if (
                page.get("total") != total
                or page.get("offset") != len(rows)
                or not isinstance(page_rows, list)
                or len(page_rows) != min(page_size, total - len(rows))
            ):
                raise ValueError("APS returned an incomplete penetration list. Run the review again.")
            rows.extend(page_rows)
        return rows, pages[0].get("skipped", {})

    def _rated_penetration_pages(self, offsets: range) -> list[dict[str, Any]]:
        result = self.run([
            {"tool": "find_penetrations", "args": {
                "rated_only": True,
                "classes": ["through", "ends_inside"],
                "needs_firestop": ["yes"],
                "brief": True,
                "limit": PENETRATION_PAGE_SIZE,
                "offset": offset,
            }}
            for offset in offsets
        ])
        entries = result.get("results", [])
        if not result.get("ok") or len(entries) != len(offsets) or not all(entry["ok"] for entry in entries):
            raise RuntimeError(result.get("error") or "APS could not retrieve every penetration page.")
        return [entry["result"] for entry in entries]

    def resolve_viewer_ids(self, uids: set[str]) -> None:
        missing = uids.difference(self.viewer_ids)
        if not missing:
            return
        try:
            if self.view is None:
                self.view = self.model.view(self.da.token)
            matched = self.model.resolve_ids(self.da.token, self.view.metadata_guid, missing)
        except (ModelNotReady, requests.RequestException):
            return
        self.viewer_ids.update((uid, matched.get(uid)) for uid in missing)


def add_parameter_totals(tool_results: list[dict[str, Any]]) -> None:
    for entry in tool_results:
        if entry.get("tool") != "summarize_parameter" or not entry.get("ok"):
            continue
        summary = entry["result"]
        rows = summary.get("rows", [])
        if summary.get("truncated") or summary.get("groups") != len(rows):
            continue
        counts: Counter[str] = Counter()
        for row in rows:
            counts.update(row["values"])
        entry["result"] = {"elements_total": sum(counts.values()), "value_totals": dict(counts), **summary}
