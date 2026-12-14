import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.catalog import ROOT

from app.application import Application
from app.contracts import AppError, ModelPrediction
from tools import DetectionTool, ToolRegistry


class ModelProfileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-profiles-")
        self.path = Path(self.temp.name)
        config = json.loads((ROOT / "config/model_profiles.json").read_text(encoding="utf-8"))
        for row in config["planners"]:
            if "apiKey" in row["llm"]:
                row["llm"]["apiKey"] = ""
            if row["id"] == "deepseek":
                row["llm"].update(provider="openai_compatible", model="deepseek-flash", baseUrl="https://api.deepseek.com", apiKeyEnv="DEEPSEEK_API_KEY")
        self.profiles_path = self.path / "profiles.json"
        self.profiles_path.write_text(json.dumps(config), encoding="utf-8")
        self.app = Application(data_dir=self.path, profiles_config=self.profiles_path)

    async def asyncTearDown(self):
        await self.app.idle()
        self.temp.cleanup()

    async def test_presets_show_configuration_status_without_keys(self):
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "private-test-key"}):
            _, options, _ = await self.app.route("GET", "/api/models")
        planners = {p["id"]: p for p in options["planners"]}
        self.assertTrue(planners["deepseek"]["configReady"])
        self.assertTrue(planners["rules"]["configReady"])
        self.assertIn("ollama", planners)
        self.assertIn("lmstudio", planners)
        self.assertNotIn("private-test-key", json.dumps(options))
        self.assertFalse(next(p for p in options["tools"] if p["id"] == "local-weights")["configReady"])

    async def test_switch_offline_and_persist_selection(self):
        _, options, _ = await self.app.route("POST", "/api/models/select", {"plannerId": "rules", "toolsId": "python-demo"})
        self.assertEqual(options["selection"], {"plannerId": "rules", "toolsId": "python-demo"})
        run = await self.app.agent.submit({"prompt": "分类", "operation": "classification"})
        await self.app.idle()
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(run["modelSelection"]["toolsId"], "python-demo")
        self.assertEqual(run["artifacts"][-1]["provenance"]["modelVersion"], "python-factory-example-v1")
        restored = Application(data_dir=self.path, profiles_config=self.profiles_path)
        self.assertEqual(restored.selection, options["selection"])
        self.assertIsNone(restored.selection_notice)

    async def test_bad_selection_is_atomic(self):
        original = self.app.agent
        for body in ({"plannerId":"unknown","toolsId":"demo"}, {"plannerId":"rules","toolsId":"local-weights"}, {"plannerId":"rules","toolsId":"demo","baseUrl":"http://other"}):
            with self.subTest(body=body), self.assertRaises(AppError):
                await self.app.route("POST", "/api/models/select", body)
            self.assertIs(self.app.agent, original)
        self.assertNotIn("modelSelection", self.app.store.state)

    async def test_online_switch_requires_key_and_does_not_call_provider(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(AppError):
                await self.app.switch_models({"plannerId":"deepseek","toolsId":"demo"})
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY":"private-test-key"}):
            await self.app.switch_models({"plannerId":"deepseek","toolsId":"demo"})
        self.assertEqual(self.app.agent.planner.id, "openai-compatible-llm-planner")
        self.assertEqual(self.app.llm.model, "deepseek-flash")
        self.assertNotIn("private-test-key", self.app.store.file.read_text(encoding="utf-8"))
        with patch.dict("os.environ", {}, clear=True):
            restored = Application(data_dir=self.path, profiles_config=self.profiles_path)
        self.assertEqual(restored.selection["plannerId"], "startup")
        self.assertIn("未能恢复", restored.selection_notice)

    async def test_local_vllm_uses_environment_url_model_and_optional_auth(self):
        self.app.profiles.entries["planners"]["vllm"]["llm"].update(model="$ENV:TERRA_VLLM_MODEL", baseUrl="$ENV:TERRA_VLLM_URL")
        with patch.dict("os.environ", {"TERRA_VLLM_URL":"http://127.0.0.1:19876/v1", "TERRA_VLLM_MODEL":"my-local-model"}):
            await self.app.switch_models({"plannerId":"vllm","toolsId":"demo"})
        self.assertEqual(self.app.llm.model, "my-local-model")
        self.assertEqual(self.app.llm.client.endpoint, "http://127.0.0.1:19876/v1/chat/completions")
        await self.app.switch_models({"plannerId":"rules","toolsId":"demo"})
        self.assertIsNone(self.app.llm)

    async def test_inline_key_is_used_but_never_exposed_or_persisted(self):
        self.app.profiles.entries["planners"]["deepseek"]["llm"]["apiKey"] = "inline-test-key"
        with patch.dict("os.environ", {}, clear=True):
            await self.app.switch_models({"plannerId":"deepseek","toolsId":"demo"})
        self.assertEqual(self.app.llm.client._key, "inline-test-key")
        self.assertNotIn("inline-test-key", json.dumps(self.app.model_options()))
        self.assertNotIn("inline-test-key", self.app.store.file.read_text(encoding="utf-8"))

    async def test_saved_key_reloads_without_restart_and_bad_json_keeps_old_catalog(self):
        config = json.loads(self.profiles_path.read_text(encoding="utf-8"))
        next(r for r in config["planners"] if r["id"] == "deepseek")["llm"]["apiKey"] = "test-reloaded-key"
        self.profiles_path.write_text(json.dumps(config), encoding="utf-8")
        with patch.dict("os.environ", {}, clear=True):
            _, options, _ = await self.app.route("GET", "/api/models")
            self.assertTrue(next(r for r in options["planners"] if r["id"] == "deepseek")["configReady"])
            await self.app.switch_models({"plannerId":"deepseek", "toolsId":"demo"})
        self.assertEqual(self.app.llm.client._key, "test-reloaded-key")
        self.assertNotIn("test-reloaded-key", json.dumps(options))
        original = self.app.agent
        self.profiles_path.write_text("{", encoding="utf-8")
        with self.assertRaises(AppError):
            await self.app.route("GET", "/api/models")
        self.assertIs(self.app.agent, original)
        self.assertIn("deepseek", self.app.profiles.entries["planners"])

    async def test_inflight_task_keeps_models_and_session_lock(self):
        entered, release = asyncio.Event(), asyncio.Event()
        class SlowModel:
            id, version, mode = "old-model", "old-version", "mock"
            async def predict(self, inputs):
                entered.set()
                await release.wait()
                return ModelPrediction("old model", {"type":"FeatureCollection", "coordinateReferenceSystem":"EPSG:4326", "features":[]}, True)
        self.app.tools.register(DetectionTool(SlowModel()), replace=True)
        old_agent = self.app.agent
        reply = await self.app.chat.send({"message":"对秋季影像做目标检测"})
        await entered.wait()
        try:
            await self.app.switch_models({"plannerId":"rules","toolsId":"demo"})
            with self.assertRaises(AppError) as raised:
                await self.app.route("POST", "/api/chat", {"message":"再做分类","sessionId":reply["sessionId"]})
            self.assertEqual(raised.exception.status, 409)
            self.assertIsNot(self.app.agent, old_agent)
        finally:
            release.set()
        await self.app.idle()
        run = self.app.store.get_run(reply["session"]["messages"][-1]["runIds"][0])
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(run["artifacts"][-1]["provenance"]["modelVersion"], "old-version")
        self.assertEqual(run["modelSelection"]["toolsId"], "startup")
        new_run = await self.app.agent.submit({"prompt":"检测","operation":"detection"})
        await self.app.idle()
        self.assertEqual(new_run["modelSelection"]["toolsId"], "demo")
        self.assertNotEqual(new_run["artifacts"][-1]["provenance"]["modelVersion"], "old-version")


if __name__ == "__main__": unittest.main()
