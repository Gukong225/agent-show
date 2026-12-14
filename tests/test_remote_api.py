import asyncio
import json
import tempfile
import threading
import unittest
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app.application import Application
from app.catalog import DataCatalog, ROOT
from app.configuration import load_tools
from app.contracts import AppError, ToolRequest
from app.llm import LLMClient, LLMPlanner
from examples.remote_server import predict


class RemoteAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-http-test-")
        self.path = Path(self.temp.name)
        self.calls, self.invalid_attempts = [], 0
        self.status, self.invalid_reply, self.fail_explanation = 200, None, False
        self.decision = {"kind": "task", "reply": "执行检测", "operations": ["detection"], "datasetIds": ["optical-2024-10"]}
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.calls.append((self.path, body, self.headers.get("Authorization")))
                status = owner.status
                if self.path == "/predict":
                    result = predict(body)
                    data = {"summary": result.summary, "payload": result.payload, "synthetic": result.synthetic}
                    if body["input"]["operation"] == "detection" and body["input"]["retry_context"]["attempt"] <= owner.invalid_attempts:
                        data["payload"]["features"][0]["properties"]["class"] = "invalid-class"
                else:
                    summary = "解释以下实际执行" in body["messages"][0]["content"]
                    text = "模拟检测结果解释。" if summary else json.dumps(owner.decision)
                    data = {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}
                    if summary and owner.fail_explanation: status = 503
                if owner.invalid_reply is not None: data = owner.invalid_reply
                raw = json.dumps(data).encode()
                self.send_response(status)
                if status == 302: self.send_header("Location", owner.base + "/redirected")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.models = json.loads((ROOT / "config/models.json").read_text(encoding="utf-8"))
        self.llm = {"enabled": True, "provider": "openai_compatible", "model": "local-planner", "baseUrl": self.base + "/v1", "apiKeyEnv": None, "timeoutSeconds": 3, "maxOutputTokens": 512, "temperature": 0, "jsonMode": True}

    async def asyncTearDown(self):
        await asyncio.to_thread(self.server.shutdown)
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def config(self, *, remote=False, llm=False):
        if remote:
            for model in self.models["models"]:
                if model["enabled"]:
                    model.update(provider="http_api", mode="real", weightsPath=None, options={"endpoint": self.base + "/predict", "apiKeyEnv": "TERRA_TEST_API_KEY", "timeoutSeconds": 3})
        if llm: self.models["llm"] = self.llm
        path = self.path / "models.json"
        path.write_text(json.dumps(self.models), encoding="utf-8")
        return path

    async def test_remote_prediction_feedback_and_recovery(self):
        self.invalid_attempts = 2
        with patch.dict("os.environ", {"TERRA_TEST_API_KEY": "test-only-key"}):
            registry = load_tools(self.config(remote=True))
            datasets = tuple(await DataCatalog().resolve_many(["optical-2024-10"]))
            result = await registry.execute(ToolRequest("detection", datasets))
        self.assertEqual(result.validation["attemptCount"], 3)
        self.assertEqual([c[1]["input"]["retry_context"]["attempt"] for c in self.calls], [1, 2, 3])
        self.assertIn("类别", self.calls[1][1]["input"]["retry_context"]["previousFailures"][0]["validation"]["errors"][0])
        self.assertEqual(self.calls[0][2], "Bearer test-only-key")
        self.assertNotIn("test-only-key", json.dumps(result.to_dict()))
        self.assertTrue(result.synthetic)

    async def test_real_http_llm_routes_executes_and_explains(self):
        with patch.dict("os.environ", {"TERRA_TEST_API_KEY": "test-only-key"}):
            app = Application(data_dir=self.path / "state", models_config=self.config(remote=True, llm=True))
            reply = await app.chat.send({"message": "请帮我清点这片区域的建筑物"})
            await app.idle()
        answer = reply["session"]["messages"][-1]
        self.assertEqual(answer["status"], "completed")
        self.assertIn("模拟", answer["content"])
        run = app.store.get_run(answer["runIds"][0])
        self.assertEqual(run["planner"], "openai-compatible-llm-planner")
        self.assertEqual(run["status"], "succeeded")
        llm_calls = [c for c in self.calls if c[0] == "/v1/chat/completions"]
        self.assertEqual(len(llm_calls), 2)
        self.assertEqual(llm_calls[0][1]["model"], "local-planner")
        self.assertNotIn("mock://", llm_calls[0][1]["messages"][1]["content"])
        self.assertNotIn("payload", llm_calls[0][1]["messages"][1]["content"])

    async def test_remote_three_failures_trip_circuit_without_invalid_artifact(self):
        self.invalid_attempts = 3
        with patch.dict("os.environ", {"TERRA_TEST_API_KEY": "test-only-key"}):
            app = Application(data_dir=self.path / "circuit", models_config=self.config(remote=True))
            run = await app.agent.submit({"prompt": "检测", "operation": "detection", "datasetIds": ["optical-2024-10"]})
            await app.idle()
        self.assertEqual(run["error"]["code"], "VALIDATION_CIRCUIT_OPEN")
        self.assertEqual([a["operation"] for a in run["artifacts"]], ["preprocessing"])
        detection_calls = [c for c in self.calls if c[1].get("input", {}).get("operation") == "detection"]
        self.assertEqual(len(detection_calls), 3)
        self.assertNotIn("report", run)

    async def test_remote_bad_contract_and_http_error_do_not_retry(self):
        with patch.dict("os.environ", {"TERRA_TEST_API_KEY": "test-only-key"}):
            registry = load_tools(self.config(remote=True))
        datasets = tuple(await DataCatalog().resolve_many(["optical-2024-10"]))
        self.invalid_reply = {"payload": {}}
        with self.assertRaises(AppError) as raised: await registry.execute(ToolRequest("detection", datasets))
        self.assertEqual(raised.exception.code, "ADAPTER_CONTRACT_ERROR")
        self.assertEqual(len(self.calls), 1)
        self.status = 401
        with self.assertRaises(AppError) as raised: await registry.execute(ToolRequest("detection", datasets))
        self.assertEqual(raised.exception.code, "MODEL_API_HTTP_ERROR")
        self.assertEqual(len(self.calls), 2)

    async def test_llm_general_reply_and_invalid_plan(self):
        app = Application(data_dir=self.path / "chat", models_config=self.config(llm=True))
        self.decision = {"kind": "reply", "reply": "可以协助你分析遥感数据。", "operations": [], "datasetIds": []}
        reply = await app.chat.send({"message": "你好"})
        await app.idle()
        self.assertEqual(reply["session"]["messages"][-1]["status"], "completed")
        self.assertEqual(app.store.state["runs"], {})
        self.decision = {"kind": "task", "reply": "", "operations": ["shell"], "datasetIds": ["optical-2024-10"]}
        failed = await app.chat.send({"message": "运行脚本"})
        await app.idle()
        self.assertEqual(failed["session"]["messages"][-1]["error"]["code"], "INVALID_LLM_PLAN")
        self.assertEqual(app.store.state["runs"], {})

    async def test_llm_cannot_rewrite_explicit_dataset_or_invent_one(self):
        planner = LLMPlanner(LLMClient(self.llm))
        context = {"request": {"prompt": "检测", "datasetIds": ["optical-2024-04"]}, "availableDatasets": [{"id": "optical-2024-10"}, {"id": "optical-2024-04"}]}
        with self.assertRaisesRegex(AppError, "改写"): await planner.decide(context)
        self.decision["datasetIds"] = ["made-up"]
        with self.assertRaisesRegex(AppError, "不存在"): await planner.decide(context)

    async def test_dynamic_route_keeps_scope_and_normalizes_intent_operations(self):
        planner=LLMPlanner(LLMClient(self.llm))
        self.decision={"kind":"dynamic","reply":"自定义工具组合","operations":["detection","classification"],"datasetIds":["optical-2024-10"]}
        context={"request":{"prompt":"组合分析","datasetIds":["optical-2024-10"]},"availableDatasets":[{"id":"optical-2024-10"}]}
        result=await planner.decide(context)
        self.assertEqual(result["kind"],"dynamic")
        self.assertEqual(result["operations"],[])
        self.assertEqual(result["datasetIds"],["optical-2024-10"])

    async def test_unknown_fixed_skill_is_rejected(self):
        planner=LLMPlanner(LLMClient(self.llm))
        self.decision={"kind":"task","reply":"执行","operations":["classification"],"datasetIds":["optical-2024-10"],"skillId":"invented-skill"}
        context={"request":{"prompt":"分类"},"availableDatasets":[{"id":"optical-2024-10"}],"skills":[{"id":"land-cover","operation":"classification"}]}
        with self.assertRaisesRegex(AppError,"固定技能"):
            await planner.decide(context)

    async def test_http_errors_no_redirect_and_no_silent_fallback(self):
        app = Application(data_dir=self.path / "failed", models_config=self.config(llm=True))
        self.status = 401
        reply = await app.chat.send({"message": "做分类"})
        await app.idle()
        self.assertEqual(reply["session"]["messages"][-1]["error"]["code"], "MODEL_API_HTTP_ERROR")
        self.assertEqual(app.store.state["runs"], {})
        self.status = 302
        with self.assertRaises(AppError): await LLMClient(self.llm).complete("test", {})
        self.assertFalse(any(c[0] == "/redirected" for c in self.calls))

    async def test_missing_key_bad_response_and_context_budget(self):
        self.llm["apiKeyEnv"] = "TERRA_TEST_UNSET_KEY"
        with patch.dict("os.environ", {}, clear=True), self.assertRaisesRegex(AppError, "未设置"):
            Application(data_dir=self.path / "missing", models_config=self.config(llm=True))
        self.llm["apiKeyEnv"] = None
        self.invalid_reply = {"choices": ["bad"]}
        with self.assertRaises(AppError) as raised: await LLMClient(self.llm).complete("test", {})
        self.assertEqual(raised.exception.code, "INVALID_LLM_RESPONSE")
        before = len(self.calls)
        with self.assertRaises(AppError): await LLMClient(self.llm).complete("test", {"large": "x" * 25000})
        self.assertEqual(len(self.calls), before)

    async def test_inline_key_overrides_environment_and_is_sent_only_as_header(self):
        self.llm.update(apiKey="inline-secret", apiKeyEnv="TEST_LLM_KEY")
        with patch.dict("os.environ", {"TEST_LLM_KEY":"env-secret"}):
            await LLMClient(self.llm).complete("test", {})
        self.assertEqual(self.calls[-1][2], "Bearer inline-secret")
        self.assertNotIn("inline-secret", json.dumps(self.calls[-1][1]))
        self.llm["apiKey"] = ""
        with patch.dict("os.environ", {"TEST_LLM_KEY":"env-secret"}):
            await LLMClient(self.llm).complete("test", {})
        self.assertEqual(self.calls[-1][2], "Bearer env-secret")

    async def test_summary_failure_keeps_successful_analysis(self):
        self.fail_explanation = True
        app = Application(data_dir=self.path / "summary", models_config=self.config(llm=True))
        reply = await app.chat.send({"message": "检测"})
        await app.idle()
        answer = reply["session"]["messages"][-1]
        self.assertEqual(answer["status"], "completed")
        self.assertIn("explanationError", answer)
        self.assertEqual(app.store.get_run(answer["runIds"][0])["status"], "succeeded")


if __name__ == "__main__": unittest.main()
