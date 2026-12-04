"""Run the FirestopDA toolkit as an APS Design Automation job: JSON in (tool calls), JSON out (results).

Built on viktor-platform/aps-automation-sdk. Credentials come from .env (APS_CLIENT_ID, APS_SECRET).

    from firestop_da import FirestopDA
    da = FirestopDA()                       # token + nickname
    da.deploy()                             # once per bundle change: app bundle + activity
    da.upload_model("model.rvt")            # once per model version
    result = da.run([{"tool": "find_penetrations", "args": {"rated_only": True}}])

CLI:
    python firestop_da.py engines
    python firestop_da.py deploy
    python firestop_da.py run model.rvt tasks.json [result.json]
"""
import json
import logging
import math
import os
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import requests
from dotenv import load_dotenv
from pydantic import SecretStr

from aps_automation_sdk.classes import (Activity, ActivityInputParameter, ActivityJsonParameter,
                                        ActivityOutputParameter, AppBundle, WorkItem)
from aps_automation_sdk.core import OSS_V2_BASE_URL
from aps_automation_sdk.utils import DA_BASE_URL, delete_activity, delete_appbundle, get_nickname, get_token

ROOT = Path(__file__).resolve().parent
ENGINE = "Autodesk.Revit+2027"          # must match the model's Revit version and the bundle build
BUNDLE_ID = "FirestopDA"
ACTIVITY_ID = "FirestopQA"
ALIAS = "prod"
BUNDLE_ZIP = ROOT.parent / "bundles" / "FirestopDA.bundle.zip"
TOOLS = ["get_model_info", "list_parameters", "summarize_parameter", "find_elements", "get_element",
         "find_penetrations", "get_penetration"]
RESULT_DOWNLOAD_RETRY_DELAYS = (5, 15, 30)
APS_CAPACITY_MESSAGE = "API request capacity exceeded."


class SignedModelInput(ActivityInputParameter):
    download_url: SecretStr

    def work_item_arg(self, _token: str) -> dict[str, dict[str, str]]:
        return {self.name: {"verb": "get", "url": self.download_url.get_secret_value()}}


def credentials():
    load_dotenv(ROOT / ".env")
    cid = os.getenv("APS_CLIENT_ID") or os.getenv("CLIENT_ID")
    secret = os.getenv("APS_SECRET") or os.getenv("APS_CLIENT_SECRET") or os.getenv("CLIENT_SECRET")
    if not cid or not secret:
        raise RuntimeError("Set APS_CLIENT_ID and APS_SECRET in %s" % (ROOT / ".env"))
    return cid, secret


class FirestopDA:
    def __init__(self, engine=ENGINE):
        cid, secret = credentials()
        self.engine = engine
        self.token = get_token(client_id=cid, client_secret=secret)
        self.nickname = get_nickname(self.token)
        # one private, transient (24 h) OSS bucket per APS app for models and results
        self.bucket = ("firestop-" + cid.lower())[:60]
        self.model_key = None

    # ---------------------------------------------------------------- parameters (shared by activity and work items)
    def _params(self, result_key="result.json"):
        rvt = ActivityInputParameter(
            name="rvtFile", localName="input.rvt", verb="get", description="Revit model to check",
            required=True, is_engine_input=True, bucketKey=self.bucket, objectKey=self.model_key or "input.rvt")
        tasks = ActivityJsonParameter(
            name="tasks", localName="tasks.json", verb="get", description="Tool calls to run (JSON)", required=True)
        result = ActivityOutputParameter(
            name="result", localName="result.json", verb="put", description="Tool results (JSON)",
            bucketKey=self.bucket, objectKey=result_key)
        return rvt, tasks, result

    @property
    def activity_alias(self):
        return "%s.%s+%s" % (self.nickname, ACTIVITY_ID, ALIAS)

    # ---------------------------------------------------------------- setup
    def engines(self, product="Revit"):
        """Design Automation engines available to this app (e.g. Autodesk.Revit+2027)."""
        out, url = [], DA_BASE_URL + "/engines"
        while url:
            r = requests.get(url, headers={"Authorization": "Bearer " + self.token}, timeout=30)
            r.raise_for_status()
            j = r.json()
            out += j.get("data", [])
            url = (DA_BASE_URL + "/engines?page=" + j["paginationToken"]) if j.get("paginationToken") else None
        return sorted(e for e in out if product.lower() in e.lower())

    def deploy(self, zip_path=BUNDLE_ZIP, replace=True):
        """Upload the app bundle and create the activity. replace=True deletes earlier versions first."""
        if not Path(zip_path).exists():
            raise FileNotFoundError("%s missing: run python build_bundle.py" % zip_path)
        if replace:
            self.delete()
        bundle = AppBundle(appBundleId=BUNDLE_ID, engine=self.engine, alias=ALIAS, zip_path=str(zip_path),
                           description="Read-only fire-stopping QA/QC toolkit (tasks.json -> result.json)")
        version = bundle.deploy(self.token)
        activity = Activity(id=ACTIVITY_ID, parameters=list(self._params()), engine=self.engine,
                            appbundle_full_name="%s.%s+%s" % (self.nickname, BUNDLE_ID, ALIAS),
                            description="Run FirestopDA tools on a Revit model; JSON in, JSON out", alias=ALIAS)
        activity.set_revit_command_line()
        activity.deploy(token=self.token)
        return {"appbundle": "%s.%s+%s" % (self.nickname, BUNDLE_ID, ALIAS), "bundle_version": version,
                "activity": self.activity_alias, "engine": self.engine}

    def delete(self):
        """Remove the activity and app bundle from this APS app. Missing ones (404) are fine."""
        out = {}
        for name, fn, ident in (("activity", delete_activity, ACTIVITY_ID), ("appbundle", delete_appbundle, BUNDLE_ID)):
            try:
                out[name] = fn(ident, self.token)
            except requests.HTTPError as ex:
                if ex.response is None or ex.response.status_code != 404:
                    raise
                out[name] = "not found"
        return out

    def upload_model(self, rvt_path, key=None):
        """Upload a Revit model to the bucket; later run() calls use it until another model is uploaded."""
        self.model_key = key or Path(rvt_path).name.replace(" ", "_")
        rvt, _, _ = self._params()
        rvt.upload_file_to_oss(file_path=str(rvt_path), token=self.token)
        return self.model_key

    # ---------------------------------------------------------------- jobs
    def _sign_model_input(self, parameter: ActivityInputParameter, max_wait: int) -> SignedModelInput:
        bucket, key = (quote(value, safe="") for value in parameter.oss_keys())
        expires_in_minutes = min(60, max(2, math.ceil(max_wait / 60) + 1))
        response = requests.get(
            f"{OSS_V2_BASE_URL}/buckets/{bucket}/objects/{key}/signeds3download",
            headers={"Authorization": f"Bearer {self.token}"},
            params={"minutesExpiration": expires_in_minutes},
            timeout=30,
        )
        if response.status_code == 403 and APS_CAPACITY_MESSAGE in response.text:
            raise RuntimeError(f"Autodesk blocked access to the Revit model. {APS_CAPACITY_MESSAGE}")
        response.raise_for_status()
        signed = response.json()
        url = signed.get("url")
        if signed.get("status") != "complete" or not isinstance(url, str) or not url.startswith("https://"):
            raise RuntimeError("Autodesk did not return a download link for the Revit model.")
        return SignedModelInput(**parameter.model_dump(), download_url=SecretStr(url))

    def run(self, calls, max_wait=900, interval=10, on_event=None, save_to=None, validate=True):
        """Run tool calls ([{tool, args}, ...]) on the uploaded model. Returns result.json as a dict, plus a _job entry.
        validate=False sends unknown tool names to the job (to test the add-in's own error handling)."""
        if not self.model_key:
            raise RuntimeError("upload_model() first")
        bad = [c.get("tool") for c in calls if c.get("tool") not in TOOLS]
        if bad and validate:
            raise ValueError("unknown tools %s; available: %s" % (bad, ", ".join(TOOLS)))
        run_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        rvt, tasks, result = self._params(result_key="result-%s.json" % run_id)  # no "/": SDK download_to does not URL-encode keys
        tasks.set_content({"calls": calls})
        if len(json.dumps(tasks.content)) > 50000:
            raise ValueError("tasks.json too large for an inline work item argument (keep it under ~50 KB)")
        model_input = self._sign_model_input(rvt, max_wait)
        t0 = time.time()
        status = WorkItem(parameters=[model_input, tasks, result], activity_full_alias=self.activity_alias).execute(
            token=self.token, max_wait=max_wait, interval=interval, on_event=on_event)
        job = {"id": status.get("id"), "status": status.get("status"), "seconds": round(time.time() - t0),
               "report_url": status.get("reportUrl"), "stats": status.get("stats")}
        if status.get("status") != "success":
            error = f"APS work item status: {status.get('status')}."
            if status.get("status") == "failedDownload" and job["report_url"]:
                try:
                    report = requests.get(job["report_url"], timeout=15)
                    if report.ok and APS_CAPACITY_MESSAGE in report.text:
                        error = f"Autodesk blocked download of the Revit model. {APS_CAPACITY_MESSAGE}"
                except requests.RequestException:
                    pass
            return {"ok": False, "error": error, "_job": job}
        local = Path(save_to) if save_to else ROOT / "runs" / (run_id + ".json")
        local.parent.mkdir(parents=True, exist_ok=True)
        for delay in (*RESULT_DOWNLOAD_RETRY_DELAYS, None):
            try:
                result.download_to(output_path=str(local), token=self.token)
                break
            except requests.HTTPError as error:
                response = error.response
                if response is None or response.status_code not in (403, 404):
                    raise
                if delay is None:
                    if response.status_code == 403 and APS_CAPACITY_MESSAGE in response.text:
                        raise RuntimeError(
                            f"Revit completed the job, but Autodesk blocked the result download. {APS_CAPACITY_MESSAGE}"
                        ) from None
                    raise
                logging.getLogger(__name__).warning(
                    "APS result download returned HTTP %s. Retrying in %s seconds.",
                    response.status_code,
                    delay,
                )
                time.sleep(delay)
        out = json.loads(local.read_text(encoding="utf-8"))
        out["_job"] = dict(job, result_file=str(local))
        return out


def report_log(result):
    """Text of the Design Automation report (engine log) for a run() result."""
    url = (result.get("_job") or {}).get("report_url")
    return requests.get(url, timeout=60).text if url else ""


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    da = FirestopDA()
    if argv[0] == "engines":
        print("\n".join(da.engines()))
    elif argv[0] == "deploy":
        print(json.dumps(da.deploy(), indent=1))
    elif argv[0] == "run" and len(argv) >= 3:
        da.upload_model(argv[1])
        tasks = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        calls = tasks["calls"] if isinstance(tasks, dict) and "calls" in tasks else tasks
        out = da.run(calls, save_to=argv[3] if len(argv) > 3 else None)
        print(json.dumps({k: v for k, v in out.items() if k != "results"}, indent=1))
        for r in out.get("results", []):
            print("%-20s ok=%s %.2fs" % (r["tool"], r["ok"], r["seconds"]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
