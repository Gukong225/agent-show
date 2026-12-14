import asyncio
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.application import Application
from app.catalog import DataCatalog, MockDataConnector, ROOT
from app.contracts import (AppError, ModelInput, ModelPrediction, ToolRequest,
                                   validate_parameters)
from app.http_server import Runtime
from app.models import CallableModelLibrary
from app.store import Store
from tools import RemoteSensingTool, ToolRegistry


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-python-")
        self.app = Application(data_dir=self.temp.name)

    async def asyncTearDown(self):
        await self.app.idle()
        self.temp.cleanup()

    async def test_all_five_operations(self):
        for operation in ("classification", "detection", "change_detection", "preprocessing", "time_series"):
            with self.subTest(operation=operation):
                run = await self.app.agent.submit({"prompt": "运行标准分析", "operation": operation})
                await self.app.idle()
                self.assertEqual(run["status"], "succeeded")
                self.assertTrue(run["synthetic"])
                self.assertTrue(all(s["status"] == "succeeded" for s in run["steps"]))
                self.assertLessEqual(run["contextBytes"], 24000)
                artifact = self.app.store.get_artifact(run["artifacts"][-1]["id"])
                self.assertTrue(artifact["provenance"]["synthetic"])
                self.assertEqual(artifact["inputIds"], run["datasetIds"])

    async def test_invalid_request_and_data(self):
        for body in ({"prompt": ""}, {"prompt": "分类", "unknown": 1}, {"prompt": "分类", "datasetIds": ["missing"]}, {"prompt": "分类", "datasetIds": ["optical-2024-04"] * 2}, {"prompt": "分类", "datasetIds": ["sar-2024-10"]}, {"prompt": "变化检测", "datasetIds": ["optical-2024-04"]}):
            with self.subTest(body=body), self.assertRaises(AppError):
                await self.app.agent.submit(body)

    async def test_grid_mismatch_is_rejected(self):
        connector = MockDataConnector()
        connector.datasets[2] = replace(connector.datasets[2], resolution=30)
        self.app.agent.catalog = DataCatalog([connector])
        with self.assertRaisesRegex(AppError, "相同 CRS"):
            await self.app.agent.submit({"prompt": "变化检测"})

    async def test_catalog_spatial_temporal_filter(self):
        records = await self.app.catalog.search({"modality": "optical", "start": "2024-07-01", "end": "2024-08-01", "bbox": [121.12, 31.12, 121.18, 31.18]})
        self.assertEqual([d.id for d in records], ["optical-2024-07"])
        self.assertFalse(await self.app.catalog.search({"bbox": [0, 0, 1, 1]}))

    async def test_context_has_no_uri_pixels_or_results(self):
        records = json.loads((ROOT / "config/datasets.json").read_text(encoding="utf-8"))
        records[0]["rasterBytes"] = [255] * 10000
        self.app.agent.catalog = DataCatalog([MockDataConnector(records)])
        run = await self.app.agent.submit({"prompt": "分类"})
        await self.app.idle()
        context = json.dumps(run["context"])
        self.assertNotIn("mock://", context)
        self.assertNotIn("rasterBytes", context)
        self.assertNotIn("payload", context)
        self.app.agent.context_budget_bytes = 100
        with self.assertRaisesRegex(AppError, "超出预算"):
            await self.app.agent.submit({"prompt": "分类"})

    async def test_memory_and_restart(self):
        first = await self.app.agent.submit({"prompt": "分类", "datasetIds": ["optical-2024-04"]})
        await self.app.idle()
        second = await self.app.agent.submit({"prompt": "沿用上次数据做目标检测", "sessionId": first["sessionId"]})
        await self.app.idle()
        self.assertEqual(first["datasetIds"], second["datasetIds"])
        restarted = Store(self.temp.name)
        self.assertEqual(len(restarted.session(first["sessionId"])["memories"]), 2)
        self.assertEqual(restarted.get_artifact(second["artifacts"][0]["id"])["runId"], second["id"])

    async def test_standard_model_input_roles_and_tensor_spec(self):
        data = tuple(await self.app.catalog.resolve_many(["optical-2024-10", "optical-2024-04"]))
        tool = self.app.tools.bindings["change_detection"]
        inputs = tool.prepare(ToolRequest("change_detection", data, {"tileSize": 256, "bandOrder": ["red", "nir"], "scale": .0001}))
        self.assertIsInstance(inputs, ModelInput)
        self.assertEqual([r.role for r in inputs.rasters], ["before", "after"])
        self.assertEqual(inputs.rasters[0].dataset_id, "optical-2024-04")
        self.assertEqual(inputs.rasters[0].band_order, ("red", "nir"))
        self.assertEqual(inputs.rasters[0].batch_layout, "NCHW")
        self.assertEqual(inputs.rasters[0].tensor_dtype, "float32")
        self.assertEqual(inputs.rasters[0].tile_size, 256)

    async def test_parameters_strictly_validate_types_ranges_and_bands(self):
        for operation, params in (("detection", {"confidenceThreshold": 1.5}), ("classification", {"tileSize": True}), ("classification", {"scale": float("nan")}), ("time_series", {"index": "unknown"}), ("classification", {"shell": "x"}), ("classification", {"classes": []})):
            with self.subTest(params=params), self.assertRaises(AppError):
                validate_parameters(operation, params)
        data = tuple(await self.app.catalog.resolve_many(["optical-2024-04"]))
        with self.assertRaisesRegex(AppError, "缺少请求波段"):
            await self.app.tools.execute(ToolRequest("classification", data, {"bandOrder": ["VV"]}))

    async def test_python_model_library_wrapper_and_upstream_preprocessing(self):
        captured = []
        main_thread = threading.get_ident()
        def predict(inputs):
            self.assertNotEqual(main_thread, threading.get_ident())
            captured.append(inputs)
            return ModelPrediction("Python 模型接口测试", {"classes": []}, synthetic=True)
        model = CallableModelLibrary(predict, model_id="test-python-library", version="test", mode="mock")
        self.app.tools.register(RemoteSensingTool("classification", model), replace=True)
        run = await self.app.agent.submit({"prompt": "分类"})
        await self.app.idle()
        self.assertEqual(run["status"], "succeeded")
        self.assertTrue(captured[0].rasters[0].uri.startswith("mock://processed/"))
        self.assertEqual(captured[0].upstream_artifact_ids, (run["artifacts"][0]["id"],))
        self.assertEqual(run["artifacts"][-1]["provenance"]["adapter"], "test-python-library")

    async def test_mock_honors_detection_threshold(self):
        data = tuple(await self.app.catalog.resolve_many(["optical-2024-10"]))
        result = await self.app.tools.execute(ToolRequest("detection", data, {"confidenceThreshold": .9}))
        self.assertEqual(len(result.payload["features"]), 1)
        self.assertEqual(result.payload["features"][0]["properties"]["class"], "building")

    async def test_failed_library_keeps_prior_artifact_and_no_success_memory(self):
        def broken(_):
            raise RuntimeError("模型不可用")
        self.app.tools.register(RemoteSensingTool("classification", CallableModelLibrary(broken, model_id="broken", version="test")), replace=True)
        run = await self.app.agent.submit({"prompt": "分类"})
        await self.app.idle()
        self.assertEqual(run["status"], "failed")
        self.assertEqual(len(run["artifacts"]), 1)
        self.assertFalse(self.app.store.session(run["sessionId"])["memories"])

    async def test_invalid_prediction_fails_contract(self):
        model = CallableModelLibrary(lambda _: {"summary": "bad"}, model_id="bad", version="test")
        self.app.tools.register(RemoteSensingTool("classification", model), replace=True)
        run = await self.app.agent.submit({"prompt": "分类"})
        await self.app.idle()
        self.assertEqual(run["error"]["code"], "ADAPTER_CONTRACT_ERROR")

    async def test_timeout_records_failure(self):
        class SlowModel:
            id, version, mode = "slow", "test", "mock"
            async def predict(self, inputs):
                await asyncio.sleep(10)
        self.app.tools.register(RemoteSensingTool("classification", SlowModel()), replace=True)
        self.app.agent.tool_timeout = .01
        run = await self.app.agent.submit({"prompt": "分类"})
        await self.app.idle()
        self.assertEqual(run["error"]["code"], "TOOL_TIMEOUT")

    async def test_chat_catalog_workflow_summary_and_restore(self):
        first = await self.app.chat.send({"message": "有哪些可用的遥感数据？"})
        self.assertEqual(len(first["session"]["messages"][-1]["datasets"]), 5)
        second = await self.app.chat.send({"message": "先对秋季光学影像做分类，再做目标检测", "sessionId": first["sessionId"]})
        await self.app.idle()
        answer = second["session"]["messages"][-1]
        self.assertEqual(answer["status"], "completed")
        self.assertEqual([self.app.store.get_run(i)["operation"] for i in answer["runIds"]], ["classification", "detection"])
        summary = await self.app.chat.send({"message": "总结上次的分析结果", "sessionId": first["sessionId"]})
        self.assertEqual(summary["session"]["messages"][-1]["kind"], "summary")
        self.assertEqual(len(Store(self.temp.name).session(first["sessionId"])["messages"]), 6)

    async def test_chat_clarification_resumes_unfinished_step(self):
        first = await self.app.chat.send({"message": "对全部光学影像先做时序分析，再做分类"})
        await self.app.idle()
        self.assertEqual(first["session"]["messages"][-1]["status"], "failed")
        self.assertEqual(first["session"]["pendingIntent"]["operations"], ["classification"])
        second = await self.app.chat.send({"message": "换成秋季光学影像", "sessionId": first["sessionId"]})
        await self.app.idle()
        self.assertEqual(second["session"]["messages"][-1]["status"], "completed")
        self.assertEqual(len(second["session"]["memories"]), 2)

    async def test_chat_reuses_memory_and_rejects_unknown_intent(self):
        first = await self.app.chat.send({"message": "对春季光学影像做分类"})
        await self.app.idle()
        second = await self.app.chat.send({"message": "沿用上次数据做目标检测", "sessionId": first["sessionId"]})
        await self.app.idle()
        run = self.app.store.get_run(second["session"]["messages"][-1]["runIds"][0])
        self.assertEqual(run["datasetIds"], ["optical-2024-04"])
        next_reply = await self.app.chat.send({"message": "不明确的操作", "sessionId": first["sessionId"]})
        self.assertEqual(next_reply["session"]["messages"][-1]["kind"], "clarification")

    async def test_chat_prevents_concurrent_turns(self):
        first = await self.app.chat.send({"message": "对秋季光学影像做分类"})
        with self.assertRaises(AppError) as raised:
            await self.app.chat.send({"message": "分类", "sessionId": first["sessionId"]})
        self.assertEqual(raised.exception.code, "SESSION_BUSY")
        await self.app.idle()

    async def test_restart_recovers_both_run_and_message(self):
        session = self.app.store.session()
        session["messages"].append({"role": "assistant", "content": "执行中", "status": "running"})
        self.app.store.state["runs"]["interrupted"] = {"id": "interrupted", "status": "running"}
        self.app.store.save()
        restarted = Store(self.temp.name)
        self.assertEqual(restarted.get_run("interrupted")["error"]["code"], "PROCESS_INTERRUPTED")
        self.assertEqual(restarted.session(session["id"])["messages"][-1]["status"], "failed")


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-http-")
        self.app = Application(data_dir=self.temp.name)
        self.runtime = Runtime(self.app, port=0)
        self.thread = threading.Thread(target=self.runtime.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.runtime.server.server_address[1]}"

    def tearDown(self):
        self.runtime.server.shutdown()
        self.thread.join()
        self.runtime.close()
        self.temp.cleanup()

    def request(self, path, body=None, **headers):
        raw = json.dumps(body).encode() if isinstance(body, dict) else body
        req = Request(self.base + path, data=raw, headers={"Content-Type": "application/json", **headers})
        try:
            response = urlopen(req, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            content = response.read()
            return response.status, json.loads(content) if response.headers["Content-Type"].startswith("application/json") else content

    def test_ui_schema_and_python_runtime(self):
        self.assertIn(b"TERRA", self.request("/")[1])
        self.assertIn("Python", self.request("/api/health")[1]["runtime"])
        self.assertEqual(self.request("/api/schema")[0], 200)
        tools = self.request("/api/tools")[1]
        self.assertEqual(len(tools), 11)
        self.assertIn("inputSchema", tools[0])

    def test_bad_http_inputs(self):
        self.assertEqual(self.request("/api/runs", b"{")[0], 400)
        self.assertEqual(self.request("/api/runs", b"x" * 66000)[0], 413)
        self.assertEqual(self.request("/api/chat", {"message": "你好"}, Origin="http://other.example")[0], 403)
        self.assertEqual(self.request("/api/datasets?bbox=a,b,c,d")[0], 400)
        self.assertEqual(self.request("/api/datasets?start=oops")[0], 400)
        self.assertEqual(self.request("/api/artifacts/__proto__")[0], 404)

    def test_standalone_typed_tool_api(self):
        status, result = self.request("/api/tools/execute", {"operation": "detection", "datasetIds": ["optical-2024-10"], "parameters": {"confidenceThreshold": .9}})
        self.assertEqual(status, 200)
        self.assertEqual(len(result["payload"]["features"]), 1)
        self.assertTrue(result["synthetic"])
        self.assertEqual(self.request(result["artifact"]["href"])[0], 200)
        self.assertEqual(result["validation"]["status"], "passed")

    def test_standalone_output_gate_returns_structured_422(self):
        from tools import DetectionTool
        def invalid(inputs):
            return ModelPrediction("invalid detection", {"features": "bad"}, synthetic=True)
        self.app.tools.register(DetectionTool(CallableModelLibrary(invalid, model_id="invalid", version="1")), replace=True)
        before = len(self.app.store.state["artifacts"])
        status, result = self.request("/api/tools/execute", {"operation": "detection", "datasetIds": ["optical-2024-10"]})
        self.assertEqual(status, 422)
        self.assertEqual(result["error"]["validation"]["status"], "failed")
        self.assertEqual(result["error"]["code"], "VALIDATION_CIRCUIT_OPEN")
        self.assertEqual(result["error"]["validation"]["attemptCount"], 3)
        self.assertEqual(len(self.app.store.state["artifacts"]), before)

    def test_chat_workflow_and_session_history(self):
        status, reply = self.request("/api/chat", {"message": "对春季和秋季影像做变化检测"})
        self.assertEqual(status, 202)
        asyncio.run_coroutine_threadsafe(self.app.idle(), self.runtime.loop).result(timeout=10)
        session = self.request(f"/api/sessions/{reply['sessionId']}")[1]
        self.assertEqual(session["messages"][-1]["status"], "completed")
        self.assertEqual(self.request("/api/sessions")[1][0]["id"], reply["sessionId"])


if __name__ == "__main__":
    unittest.main()
