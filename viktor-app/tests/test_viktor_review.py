import asyncio
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests
import viktor as vkt
from agents import Agent, RawResponsesStreamEvent, RunItemStreamEvent, ToolCallItem, ToolCallOutputItem
from agents.tool_context import ToolContext
from openai.types.responses import ResponseTextDeltaEvent
from viktor.testing import mock_Storage, mock_View

from app import Controller, viewer_html
from firestop_da import APS_CAPACITY_MESSAGE, FirestopDA
from openai_agents.firestop_tools import get_model_info
from review_agent import ReviewContext, _review_chunks, _sync_chunks, review_rated_penetrations, stream_review
from review_backend import ReviewBackend, add_parameter_totals
from review_storage import RATED_PENETRATIONS_KEY, read_findings, read_review_findings
from viewer_model import ModelView, ViewerModel, assign_viewer_ids, element_roles

WALL_ID = "12345678-1234-1234-1234-123456789012-00001234"
PIPE_ID = "12345678-1234-1234-1234-123456789012-00005678"
MODEL = ViewerModel("test-model-bucket", "example.rvt")


class TestApsWorkItem(unittest.TestCase):
    @patch("firestop_da.time.sleep")
    @patch("firestop_da.ActivityOutputParameter.download_to", autospec=True)
    @patch("firestop_da.WorkItem.execute", autospec=True)
    @patch("firestop_da.requests.get")
    def test_capacity_error_retries_the_completed_result_without_resubmitting(self, sign, execute, download, sleep):
        model_url = "https://example.invalid/model.rvt?signature=temporary"
        sign.return_value.status_code = 200
        sign.return_value.json.return_value = {"status": "complete", "url": model_url}
        execute.return_value = {"id": "fresh-review", "status": "success"}
        denied = Mock(status_code=403, text=APS_CAPACITY_MESSAGE)

        def download_result(_parameter, *, output_path: str, token: str) -> None:
            if download.call_count == 1:
                raise requests.HTTPError(response=denied)
            Path(output_path).write_text('{"ok": true}', encoding="utf-8")

        download.side_effect = download_result
        client = FirestopDA.__new__(FirestopDA)
        client.bucket, client.model_key = MODEL.bucket, MODEL.key
        client.nickname = "firestop-test"
        client.token = "test-token"
        with TemporaryDirectory(prefix="firestop-retry-test-") as folder:
            result = client.run([{"tool": "get_model_info", "args": {}}], save_to=Path(folder) / "result.json")

        self.assertTrue(result["ok"])
        self.assertEqual(result["_job"]["id"], "fresh-review")
        self.assertEqual(execute.call_count, 1)
        arguments = execute.call_args.args[0].build_arguments(client.token)
        self.assertEqual(arguments["rvtFile"], {"verb": "get", "url": model_url})
        self.assertEqual(download.call_count, 2)
        self.assertIs(download.call_args_list[0].args[0], download.call_args_list[1].args[0])
        sleep.assert_called_once_with(5)


class TestViewerResults(unittest.TestCase):
    def test_penetration_links_keep_both_revit_ids(self):
        row = {"host_uid": WALL_ID, "mep_uid": PIPE_ID, "duplicate_of": "another penetration"}
        result = {"rows": [row]}
        self.assertEqual(element_roles(result), {WALL_ID: "host", PIPE_ID: "penetrant"})
        assign_viewer_ids(result, {WALL_ID: 27})
        self.assertEqual(row["viewer_db_ids"], {"host_uid": 27, "mep_uid": None})
        self.assertEqual(row["mep_uid"], PIPE_ID)

    def test_wall_role_is_inherited_from_query_category(self):
        result = {"category": "Walls", "rows": [{"uid": WALL_ID}]}
        self.assertEqual(element_roles(result), {WALL_ID: "host"})

    def test_unclassified_result_does_not_erase_role_evidence(self):
        rows = [{"host_uid": WALL_ID}, {"uid": WALL_ID}]
        self.assertEqual(element_roles(rows), {WALL_ID: "host"})

    def test_selects_matching_viewer_and_metadata_nodes(self):
        manifest = {"status": "success", "derivatives": [{"outputType": "svf2", "children": [
            {"role": "3d", "type": "geometry", "guid": "geometry",
             "children": [{"role": "graphics", "guid": "metadata"}]},
        ]}]}
        with patch.object(ViewerModel, "manifest", return_value=manifest):
            self.assertEqual(MODEL.view("test-token"), ModelView("geometry", "metadata"))

    def test_script_delimiters_in_finding_are_escaped(self):
        markup = viewer_html({"findings": [{"reason": "</script><p>Finding</p>"}]})
        self.assertNotIn("</script><p>Finding</p>", markup)
        self.assertIn(r"\u003c/script>", markup)

    @mock_Storage(get=[vkt.File.from_data(json.dumps({"model_urn": "other-model", "findings": [{}]}))])
    def test_findings_from_another_model_are_hidden(self):
        self.assertEqual(read_findings(MODEL.urn), [])

    @mock_View(Controller)
    @patch("app.ViewerModel.configured", return_value=MODEL)
    @patch("app.read_review_findings", return_value=[{
        "severity": "medium", "reason": "Review penetration", "confidence": 0.75,
        "elements": [{"db_id": 27}, {"db_id": None}],
    }])
    def test_findings_table_renders_saved_row(self, _read, _model):
        result = Controller().findings_view(params={})
        self.assertIsInstance(result, vkt.TableResult)


class TestChatStream(unittest.TestCase):
    def test_intro_and_tool_aliases_stream_before_the_final_answer(self):
        agent = Agent(name="Streaming test", tools=[get_model_info])
        call = ToolCallItem(agent=agent, raw_item={"name": "get_model_info", "call_id": "tool-1"})
        output = ToolCallOutputItem(agent=agent, raw_item={"call_id": "tool-1"}, output="internal tool data")
        delta = ResponseTextDeltaEvent(
            type="response.output_text.delta",
            content_index=0,
            delta="The model uses Revit 2027.",
            item_id="message-1",
            logprobs=[],
            output_index=0,
            sequence_number=1,
        )

        class Result:
            is_complete = True

            async def stream_events(self):
                yield RawResponsesStreamEvent(data=delta.model_copy(update={
                    "delta": "I’ll check the model version.",
                    "item_id": "message-intro",
                    "sequence_number": 0,
                }))
                yield RunItemStreamEvent(name="tool_called", item=call)
                yield RunItemStreamEvent(name="tool_output", item=output)
                yield RawResponsesStreamEvent(data=delta)

        with patch("review_agent.Runner.run_streamed", return_value=Result()):
            stream = _sync_chunks(_review_chunks(agent, [], None))
            self.assertEqual(next(stream), "I’ll check the model version.")
            self.assertEqual(next(stream).strip(), "> **Running** Model overview")
            self.assertEqual(next(stream).strip(), "> **Finished** Model overview")
            self.assertEqual(list(stream), ["The model uses Revit 2027."])


class TestParameterTotals(unittest.TestCase):
    def test_complete_summary_adds_totals_without_changing_rows(self):
        rows = [{"values": {"2 HR": 5, "<empty>": 2}}, {"values": {"2 HR": 3, "NR": 10}}]
        summary = {"groups": 2, "truncated": False, "rows": rows}
        entry = {"tool": "summarize_parameter", "ok": True, "result": summary}
        add_parameter_totals([entry])
        self.assertEqual(entry["result"]["elements_total"], 20)
        self.assertEqual(entry["result"]["value_totals"], {"2 HR": 8, "<empty>": 2, "NR": 10})
        self.assertEqual(entry["result"]["rows"], summary["rows"])

    def test_truncated_summary_keeps_the_partially_returned_groups(self):
        summary = {"groups": 2, "truncated": True, "rows": [{"values": {"2 HR": 5}}]}
        entry = {"tool": "summarize_parameter", "ok": True, "result": summary}
        add_parameter_totals([entry])
        self.assertEqual(entry["result"], summary)


class TestPenetrationPages(unittest.TestCase):
    def test_review_retrieves_the_second_page(self):
        first = {"total": 201, "offset": 0, "rows": [{"pen_id": index} for index in range(200)]}
        second = {"total": 201, "offset": 200, "rows": [{"pen_id": 200}]}
        backend = ReviewBackend.__new__(ReviewBackend)
        with patch.object(backend, "run", side_effect=[
            {"ok": True, "results": [{"ok": True, "result": first}]},
            {"ok": True, "results": [{"ok": True, "result": second}]},
        ]) as run:
            rows, _ = backend.rated_penetrations()
        self.assertEqual([row["pen_id"] for row in rows], list(range(201)))
        self.assertEqual(
            [call.args[0][0]["args"]["offset"] for call in run.call_args_list],
            [0, 200],
        )

    def test_full_review_saves_one_highlightable_finding_per_pair(self):
        rows = [
            {
                "pen_id": f"penetration-{index}",
                "class": "through" if index < 55 else "ends_inside",
                "needs_firestop": "yes",
                "host_uid": WALL_ID,
                "mep_uid": f"{PIPE_ID.rsplit('-', 1)[0]}-{index:08x}",
                "host_type": "Rated wall",
                "host_rating": "2 HR",
                "mep_type": "Pipe",
                "viewer_db_ids": {"host_uid": 27, "mep_uid": 100 + index},
            }
            for index in range(65)
        ]
        backend = Mock(spec=ReviewBackend)
        backend.model = MODEL
        backend.rated_penetrations.return_value = (rows, {})
        context = ToolContext(
            context=ReviewContext(backend=backend),
            tool_name=review_rated_penetrations.name,
            tool_call_id="full-penetration-review",
            tool_arguments="{}",
        )
        files: dict[str, vkt.File] = {}
        with patch("review_storage.vkt.Storage") as storage:
            storage.return_value.get.side_effect = lambda key, *, scope: read_test_file(files, key)
            storage.return_value.set.side_effect = lambda key, *, data, scope: files.__setitem__(key, data)
            result = json.loads(asyncio.run(review_rated_penetrations.on_invoke_tool(context, "{}")))
            findings = read_review_findings(MODEL.urn)
        self.assertEqual(result["by_class"], {"through": 55, "ends_inside": 10})
        self.assertEqual(result["saved"], 65)
        self.assertEqual(result["pairs_with_viewer_ids"], 65)
        self.assertEqual(len(findings), 65)
        self.assertEqual(
            [[(element["role"], element["db_id"]) for element in finding["elements"]] for finding in findings],
            [[("host", 27), ("penetrant", 100 + index)] for index in range(65)],
        )
        self.assertEqual(storage.return_value.set.call_count, 1)


@unittest.skipUnless(os.getenv("FIRESTOP_LIVE_TEST") == "1", "Enable for a live OpenAI and APS test.")
class TestLiveReview(unittest.TestCase):
    @mock_View(Controller)
    def test_one_batch_populates_both_views(self):
        files = {}
        with patch("review_storage.vkt.Storage") as storage:
            storage.return_value.get.side_effect = lambda key, *, scope: read_test_file(files, key)
            storage.return_value.set.side_effect = lambda key, *, data, scope: files.__setitem__(key, data)
            answer = "".join(stream_review([{"role": "user", "content": (
                "Give me the full inspection list of pipes and ducts flagged for fire-stopping that go through "
                "or end inside rated walls or floors. Save every pair in Findings so I can view them in 3D."
            )}]))
            self.assertTrue(answer)
            batch_keys = [key for key in files if key.startswith("firestop/batches/")]
            self.assertEqual(len(batch_keys), 1, answer)
            batch = json.loads(files[batch_keys[0]].getvalue_binary())
            self.assertEqual(batch["job"]["status"], "success")
            result = batch["results"][0]
            self.assertTrue(result["args"]["rated_only"])
            self.assertEqual(result["args"]["needs_firestop"], ["yes"])
            findings = json.loads(files[RATED_PENETRATIONS_KEY].getvalue_binary())["findings"]
            aps_rows = result["result"]["rows"]
            self.assertGreater(len(aps_rows), 2, answer)
            self.assertEqual(
                {finding["penetration_id"] for finding in findings},
                {row["pen_id"] for row in aps_rows},
            )
            self.assertEqual(len(findings), result["result"]["total"], answer)
            for finding in findings:
                self.assertEqual({element["role"] for element in finding["elements"]}, {"host", "penetrant"})
                for element in finding["elements"]:
                    self.assertIsInstance(element["db_id"], int)
            self.assertIsInstance(Controller().findings_view(params={}), vkt.TableResult)
            self.assertIsInstance(Controller().model_view(params={}), vkt.WebResult)


def read_test_file(files: dict[str, vkt.File], key: str) -> vkt.File:
    try:
        return files[key]
    except KeyError:
        raise FileNotFoundError(key) from None
