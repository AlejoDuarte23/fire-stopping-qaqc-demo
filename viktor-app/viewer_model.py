import base64
import os
import re
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Iterator
from typing import Any, Literal

import requests
from aps_automation_sdk.utils import AUTH_URL, get_token
from dotenv import load_dotenv

from firestop_da import credentials

ROOT = Path(__file__).resolve().parent
MODEL_KEY = "fire-stoping-demo.rvt"
DERIVATIVE_URL = "https://developer.api.autodesk.com/modelderivative/v2/designdata"
UID_PATTERN = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}-[0-9a-f]{8,16}", re.I)
UID_FIELDS = ("uid", "host_uid", "mep_uid")
ElementRole = Literal["host", "penetrant"]
ROLE_BY_FIELD: dict[str, ElementRole] = {"host_uid": "host", "mep_uid": "penetrant"}
ROLE_BY_CATEGORY: dict[str, ElementRole] = {
    "walls": "host",
    "floors": "host",
    "pipes": "penetrant",
    "ducts": "penetrant",
}


def load_app_environment() -> None:
    env_file = ROOT / ".env"
    load_dotenv(env_file if env_file.is_file() else ROOT.parent / ".env")


class ModelNotReady(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelView:
    viewer_guid: str
    metadata_guid: str


@dataclass(frozen=True)
class ViewerModel:
    bucket: str
    key: str

    @classmethod
    def configured(cls) -> "ViewerModel":
        load_app_environment()
        client_id, _ = credentials()
        return cls(
            bucket=os.getenv("APS_MODEL_BUCKET") or f"firestop-{client_id.lower()}"[:60],
            key=os.getenv("APS_MODEL_KEY") or MODEL_KEY,
        )

    @property
    def urn(self) -> str:
        object_id = f"urn:adsk.objects:os.object:{self.bucket}/{self.key}"
        return base64.urlsafe_b64encode(object_id.encode()).decode().rstrip("=")

    def manifest(self, token: str) -> dict[str, Any] | None:
        response = requests.get(
            f"{DERIVATIVE_URL}/{self.urn}/manifest",
            headers=derivative_headers(token),
            timeout=30,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json() if response.status_code == 200 else {"status": "inprogress"}

    def request_translation(self, token: str) -> str:
        manifest = self.manifest(token)
        if manifest and manifest.get("status") in {"pending", "inprogress", "success"}:
            return str(manifest["status"])
        if manifest:
            raise ModelNotReady("The existing model translation failed. Check its APS manifest.")
        response = requests.post(
            f"{DERIVATIVE_URL}/job",
            headers=derivative_headers(token),
            json={
                "input": {"urn": self.urn},
                "output": {
                    "destination": {"region": "US"},
                    "formats": [{"type": "svf2", "views": ["3d"]}],
                },
            },
            timeout=30,
        )
        response.raise_for_status()
        return "submitted"

    def view(self, token: str) -> ModelView:
        manifest = self.manifest(token)
        if manifest is None:
            raise ModelNotReady("The APS model has no translation.")
        if manifest.get("status") != "success":
            raise ModelNotReady(f"The APS model translation status is {manifest.get('status', 'unknown')}.")
        for derivative in manifest.get("derivatives", []):
            if derivative.get("outputType") == "svf2":
                for view in derivative.get("children", []):
                    if view.get("type") != "geometry" or view.get("role") != "3d":
                        continue
                    for resource in view.get("children", []):
                        if resource.get("role") == "graphics" and resource.get("guid"):
                            return ModelView(view["guid"], resource["guid"])
        raise ModelNotReady("The APS translation has no 3D SVF2 view.")

    def resolve_ids(self, token: str, view_guid: str, uids: set[str]) -> dict[str, int]:
        ids = sorted(uids)
        mapped = {}
        for start in range(0, len(ids), 40):
            chunk = ids[start:start + 40]
            response = requests.post(
                f"{DERIVATIVE_URL}/{self.urn}/metadata/{view_guid}/properties:query",
                headers=derivative_headers(token),
                json={
                    "query": {"$in": ["externalId", *chunk]},
                    "fields": ["objectid", "externalId"],
                    "pagination": {"offset": 0, "limit": 100},
                },
                timeout=30,
            )
            if response.status_code == 202:
                raise ModelNotReady("APS is preparing the model element IDs. Try again in a moment.")
            response.raise_for_status()
            for row in response.json()["data"]["collection"]:
                if isinstance(row.get("externalId"), str) and isinstance(row.get("objectid"), int):
                    mapped[row["externalId"].lower()] = row["objectid"]
        return mapped


def derivative_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "region": "US"}


def viewer_access_token() -> dict[str, str | int]:
    load_app_environment()
    client_id, secret = credentials()
    response = requests.post(
        AUTH_URL,
        auth=(client_id, secret),
        data={"grant_type": "client_credentials", "scope": "viewables:read"},
        timeout=15,
    )
    response.raise_for_status()
    payload = response.json()
    return {"access_token": payload["access_token"], "expires_in": int(payload["expires_in"])}


def element_roles(value: object) -> dict[str, ElementRole | None]:
    roles: dict[str, ElementRole | None] = {}
    for uid, role in _iter_element_roles(value):
        roles[uid] = role or roles.get(uid)
    return roles


def _iter_element_roles(
    value: object, category_role: ElementRole | None = None
) -> Iterator[tuple[str, ElementRole | None]]:
    if isinstance(value, list):
        for item in value:
            yield from _iter_element_roles(item, category_role)
    elif isinstance(value, dict):
        category = value.get("category")
        if isinstance(category, str):
            category_role = ROLE_BY_CATEGORY.get(category.casefold())
        for field in UID_FIELDS:
            uid = value.get(field)
            if isinstance(uid, str) and UID_PATTERN.fullmatch(uid):
                yield uid.lower(), ROLE_BY_FIELD.get(field, category_role)
        for item in value.values():
            yield from _iter_element_roles(item, category_role)


def assign_viewer_ids(value: object, viewer_ids: dict[str, int | None]) -> None:
    if isinstance(value, list):
        for item in value:
            assign_viewer_ids(item, viewer_ids)
    elif isinstance(value, dict):
        for item in value.values():
            assign_viewer_ids(item, viewer_ids)
        references = {
            key: viewer_ids.get(value[key].lower())
            for key in UID_FIELDS
            if isinstance(value.get(key), str) and UID_PATTERN.fullmatch(value[key])
        }
        if references:
            value["viewer_db_ids"] = references


if __name__ == "__main__":
    model = ViewerModel.configured()
    print(model.request_translation(get_token(*credentials())))
