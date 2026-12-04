import json
from typing import Any

import viktor as vkt

FINDINGS_KEY = "firestop/findings.json"
RATED_PENETRATIONS_KEY = "firestop/rated-penetrations.json"


def read_findings(model_urn: str, key: str = FINDINGS_KEY) -> list[dict[str, Any]]:
    try:
        file = vkt.Storage().get(key, scope="entity")
    except FileNotFoundError:
        return []
    snapshot = json.loads(file.getvalue_binary())
    return snapshot["findings"] if snapshot.get("model_urn") == model_urn else []


def read_review_findings(model_urn: str) -> list[dict[str, Any]]:
    penetrations = read_findings(model_urn, RATED_PENETRATIONS_KEY)
    penetration_keys = {(finding["code"], tuple(finding["uids"])) for finding in penetrations}
    other_findings = [
        finding for finding in read_findings(model_urn)
        if (finding["code"], tuple(sorted(finding["uids"]))) not in penetration_keys
    ]
    return penetrations + other_findings


def save_findings(model_urn: str, findings: list[dict[str, Any]], key: str = FINDINGS_KEY) -> None:
    write_json(key, {"model_urn": model_urn, "findings": findings})


def write_json(key: str, payload: dict[str, Any]) -> None:
    vkt.Storage().set(
        key,
        data=vkt.File.from_data(json.dumps(payload, allow_nan=False)),
        scope="entity",
    )
