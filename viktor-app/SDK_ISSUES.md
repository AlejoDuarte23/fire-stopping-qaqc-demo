# aps-automation-sdk: issues found while building FirestopDA

Checked against PyPI `aps-automation-sdk` 0.1.2 (default `pip install`) and repo `main` (0.2.0rc2), 2026-12-03.

| # | Issue | Effect | Suggested fix | Workaround here |
|---|---|---|---|---|
| 1 | `__init__.py` always imports `ssa.py`, which does `import jwt`, but `pyjwt` is only in the optional `[ssa]` extra | `pip install aps-automation-sdk` then `import aps_automation_sdk` raises `ModuleNotFoundError: jwt` | Make `pyjwt[crypto]` a core dependency, or import `ssa` lazily | `uv pip install pyjwt cryptography` |
| 2 | The README on `main` documents `get_engine_queue_stats` and `WorkItemPollEvent.approximate_queue_position`, which only exist in 0.2.0rc1/rc2 (pre-releases) | Code that follows the README fails on 0.1.2 with `AttributeError` | Mark them "0.2.0+" in the README, or publish 0.2.0 | `getattr(event, "approximate_queue_position", None)` in the notebook |
| 3 | `get_signed_s3_download` puts `objectKey` into the URL unencoded (its own annotation says "URL-encoded"), and `ActivityOutputParameter.download_to()` passes the raw key | An output whose key contains `/` (e.g. `results/x.json`) uploads fine but downloads with a 404 (verified: raw key 404, `quote(key, safe="")` 200) | `urllib.parse.quote(objectKey, safe="")` in the OSS helpers | Result keys without `/` |
| 4 | `delete_activity` / `delete_appbundle` call `raise_for_status()` on 404 | "Replace if it exists" redeploys fail on the first deploy | Treat 404 as deleted, or add `missing_ok=True` | `FirestopDA.delete()` ignores 404 |
| 5 | `Activity.deploy()` always creates the activity plus alias `version=1`; there is no update path (AppBundle has `publish_appbundle_update`) | Redeploying an existing activity fails with 409 unless it is deleted first | Add `Activity.update()` / `publish_activity_update` (new version + move alias) | Delete, then recreate |
| 6 | `requires-python >=3.11` | On Python 3.10 pip only says "No matching distribution found" | State the Python version in the README install section | Python 3.12 venv |
| 7 | `ActivityJsonParameter` builds a `data:` URL with no size check | Large inline JSON fails at the Design Automation API with an unclear error | Check the size and point to the OSS-upload pattern (Revit_03 example) | Size check in `FirestopDA.run()` |
| 8 | Minor: `create_activity` reports errors with `print`, not in the exception; typo `dowload_from_signed_url`; `DA_BASE_URL` / `AUTH_URL` / `get_nickname` duplicated in `core.py`, `utils.py`, `acc.py`; region hard-coded to `us-east`; `get_signed_s3_download` annotated `-> None` but returns a dict | Harder debugging, no EMEA region choice | Clean up; make the region configurable | – |
