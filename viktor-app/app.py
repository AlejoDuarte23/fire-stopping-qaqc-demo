import json
from pathlib import Path
from typing import Any

import requests
import viktor as vkt
from aps_automation_sdk.utils import get_token

from firestop_da import credentials
from review_agent import stream_review
from review_storage import read_review_findings
from viewer_model import ModelNotReady, ViewerModel, viewer_access_token

VIEWER_TEMPLATE = Path(__file__).with_name("viewer.html")
HEADERS = ["Severity", "Finding", "Penetration ID", "Confidence (%)", "Revit elements", "Viewer IDs"]


class Parametrization(vkt.Parametrization):
    title = vkt.Text(
        "# Fire Stopping Agent\n\n"
        "Review fire ratings and service penetrations in the Revit model. "
        "Save items for inspection in the Findings table and locate them in the 3D viewer."
    )
    chat = vkt.Chat(
        " ",
        method="review_model",
        placeholder="Ask about the model",
        flex=100,
    )


class Controller(vkt.Controller):
    label = "Inspection"
    parametrization = Parametrization

    def review_model(self, params, **kwargs) -> vkt.ChatResult | None:
        conversation = params.chat
        if not conversation:
            return None
        try:
            stream = stream_review(conversation.get_messages())
        except (RuntimeError, requests.RequestException) as error:
            message = str(error) if isinstance(error, RuntimeError) else "The app could not connect to APS."
            raise vkt.UserError(message) from None
        return vkt.ChatResult(conversation, stream)

    @vkt.WebView("Model", duration_guess=2, update_label="Refresh model")
    def model_view(self, params, **kwargs) -> vkt.WebResult:
        try:
            model = ViewerModel.configured()
            findings = read_review_findings(model.urn)
            view = model.view(get_token(*credentials()))
            return vkt.WebResult(html=viewer_html({
                "urn": model.urn,
                "view_guid": view.viewer_guid,
                "token": viewer_access_token(),
                "findings": findings,
            }))
        except ModelNotReady as error:
            message = str(error)
        except requests.HTTPError as error:
            message = f"APS could not open the model (HTTP {error.response.status_code})."
        except requests.RequestException:
            message = "The app could not connect to APS."
        except RuntimeError as error:
            message = str(error)
        return vkt.WebResult(html=viewer_html({"error": message, "findings": []}))

    @vkt.TableView("Findings", duration_guess=1, update_label="Refresh findings")
    def findings_view(self, params, **kwargs) -> vkt.TableResult:
        try:
            model = ViewerModel.configured()
        except RuntimeError as error:
            raise vkt.UserError(str(error)) from None
        rows = [
            [
                finding["severity"],
                finding["reason"],
                finding.get("penetration_id", ""),
                round(finding["confidence"] * 100) if finding["confidence"] is not None else "",
                len(finding["elements"]),
                sum(element["db_id"] is not None for element in finding["elements"]),
            ]
            for finding in read_review_findings(model.urn)
        ]
        if not rows:
            rows = [["", "No findings saved", "", "", "", ""]]
        return vkt.TableResult(rows, column_headers=HEADERS)


def viewer_html(data: dict[str, Any]) -> str:
    payload = json.dumps(data, allow_nan=False).replace("<", "\\u003c")
    return VIEWER_TEMPLATE.read_text(encoding="utf-8").replace("__VIEWER_DATA__", payload)
