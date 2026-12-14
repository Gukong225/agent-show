import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.application import Application
from app.catalog import DataCatalog, ROOT
from app.configuration import load_tools
from app.contracts import AppError, ToolRequest
from app.skills import SkillRegistry


class ConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-config-test-")
        self.path = Path(self.temp.name)
        self.models = json.loads((ROOT / "config/models.json").read_text(encoding="utf-8"))
        self.bindings = json.loads((ROOT / "config/tools.json").read_text(encoding="utf-8"))

    async def asyncTearDown(self):
        self.temp.cleanup()

    def write_configs(self):
        models, tools = self.path / "models.json", self.path / "tools.json"
        models.write_text(json.dumps(self.models), encoding="utf-8")
        tools.write_text(json.dumps(self.bindings), encoding="utf-8")
        return models, tools

    async def test_default_config_loads_five_bindings(self):
        tools = load_tools()
        self.assertEqual(len(tools.list()), 5)
        self.assertEqual(tools.bindings["classification"].model.id, "demo-classifier")
        self.assertTrue(all(t["mode"] == "mock" for t in tools.list()))
        self.assertEqual(type(tools.bindings["detection"]).__module__, "tools.detection")
        self.assertEqual(tools.bindings["detection"].describe()["implementation"], "tools.detection:DetectionTool")
        # Disabled private template imports a non-existent module only if enabled.
        self.assertNotIn("private-classifier-template", [t["adapter"] for t in tools.list()])

    async def test_config_defaults_and_request_override(self):
        self.bindings["tools"][1]["parameters"]["confidenceThreshold"] = .95
        tools = load_tools(*self.write_configs())
        datasets = tuple(await DataCatalog().resolve_many(["optical-2024-10"]))
        high = await tools.execute(ToolRequest("detection", datasets))
        self.assertEqual(len(high.payload["features"]), 0)
        override = await tools.execute(ToolRequest("detection", datasets, {"confidenceThreshold": .9}))
        self.assertEqual(len(override.payload["features"]), 1)

    async def test_python_factory_and_relative_weights_configuration(self):
        self.models["models"][1].update(provider="python_factory", factory="examples.models:create_model", weightsPath="weights/example.pt", options={"batchSize": 2})
        tools = load_tools(*self.write_configs())
        model = tools.bindings["classification"].model
        self.assertEqual(model.settings.weights_path, (self.path / "weights/example.pt").resolve())
        self.assertEqual(model.settings.options["batchSize"], 2)
        datasets = tuple(await DataCatalog().resolve_many(["optical-2024-10"]))
        result = await tools.execute(ToolRequest("classification", datasets))
        self.assertTrue(result.synthetic)
        self.assertIn("Python 工厂模型", result.summary)

    async def test_disabled_and_unknown_model_rejected(self):
        for model_id in ("private-classifier-template", "missing"):
            self.bindings["tools"][0]["model"] = model_id
            with self.subTest(model=model_id), self.assertRaises(AppError):
                load_tools(*self.write_configs())

    async def test_wrong_operation_unknown_fields_and_parameters_rejected(self):
        self.bindings["tools"][1]["model"] = "demo-classifier"
        with self.assertRaisesRegex(AppError, "未声明此操作"):
            load_tools(*self.write_configs())
        self.bindings["tools"][1]["model"] = "demo-core"
        self.bindings["tools"][1]["parameters"]["unknown"] = 1
        with self.assertRaisesRegex(AppError, "未知参数"):
            load_tools(*self.write_configs())

    async def test_invalid_llm_never_silently_falls_back(self):
        self.models["llm"]["enabled"] = True
        with self.assertRaises(AppError) as result:
            load_tools(*self.write_configs())
        self.assertEqual(result.exception.code, "INVALID_LLM_CONFIGURATION")

    async def test_duplicate_model_and_invalid_timeout(self):
        self.models["models"].append(self.models["models"][0])
        with self.assertRaisesRegex(AppError, "重复"):
            load_tools(*self.write_configs())
        self.models["models"].pop()
        self.bindings["tools"][0]["timeoutSeconds"] = -1
        with self.assertRaisesRegex(AppError, "超时"):
            load_tools(*self.write_configs())

    async def test_skill_config_runs_custom_building_flow(self):
        app = Application(data_dir=self.path / "state", skills_config=ROOT / "skills/building_survey.example.json")
        run = await app.agent.submit({"prompt": "建筑调查", "operation": "detection", "datasetIds": ["optical-2024-10"]})
        await app.idle()
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(run["skill"]["id"], "building-survey-example")
        self.assertEqual([s["type"] for s in run["steps"]], ["validate_inputs", "tool", "tool", "summarize"])
        self.assertEqual(run["steps"][0]["result"]["pixelQualityChecked"], False)
        self.assertEqual(run["steps"][2]["parameters"]["targetClasses"], ["building"])
        self.assertEqual(run["report"]["artifactIds"], [a["id"] for a in run["artifacts"]])
        self.assertTrue(run["report"]["synthetic"])
        self.assertEqual(run["report"]["title"], "建筑目标调查示例")
        features = app.store.get_artifact(run["artifacts"][-1]["id"])["payload"]["features"]
        self.assertEqual([f["properties"]["class"] for f in features], ["building"])

    async def test_invalid_json_and_failed_factory_are_explicit(self):
        path = self.path / "bad.json"
        path.write_text("{", encoding="utf-8")
        with self.assertRaises(AppError):
            load_tools(path)
        self.models["models"][1].update(provider="python_factory", factory="does_not_exist:create_model")
        with self.assertRaises(AppError) as result:
            load_tools(*self.write_configs())
        self.assertEqual(result.exception.code, "MODEL_FACTORY_FAILED")

    async def test_separate_tool_example_loads_and_executes(self):
        tools = load_tools(tools_path=ROOT / "config/tools.example.json")
        self.assertEqual(type(tools.bindings["detection"]).__module__, "tools.building_detection")
        datasets = tuple(await DataCatalog().resolve_many(["optical-2024-10"]))
        result = await tools.execute(ToolRequest("detection", datasets))
        self.assertEqual([f["properties"]["class"] for f in result.payload["features"]], ["building"])

    async def test_tool_factory_missing_or_mismatched_rejected(self):
        self.bindings["tools"][1]["factory"] = "tools.missing:MissingTool"
        with self.assertRaises(AppError) as result:
            load_tools(*self.write_configs())
        self.assertEqual(result.exception.code, "TOOL_FACTORY_FAILED")
        self.bindings["tools"][1]["factory"] = "tools.classification:ClassificationTool"
        self.bindings["tools"][1]["parameters"] = {}
        with self.assertRaisesRegex(AppError, "operation 不匹配"):
            load_tools(*self.write_configs())

    async def test_skill_directory_discovers_new_file_and_ignores_example(self):
        self.assertEqual(len(SkillRegistry().list()), 6)
        folder = self.path / "skills"
        folder.mkdir()
        original = SkillRegistry().for_operation("detection")
        (folder / "default.json").write_text(json.dumps(original), encoding="utf-8")
        extra = dict(original, id="my-detection", priority=10)
        (folder / "custom.json").write_text(json.dumps(extra), encoding="utf-8")
        (folder / "ignored.example.json").write_text("invalid", encoding="utf-8")
        registry = SkillRegistry(path=folder)
        self.assertEqual(len(registry.list()), 2)
        self.assertEqual(registry.for_operation("detection")["id"], "my-detection")

    async def test_duplicate_and_malformed_skill_files_rejected(self):
        skill = SkillRegistry().for_operation("detection")
        for name in ("a.json", "b.json"):
            (self.path / name).write_text(json.dumps(skill), encoding="utf-8")
        with self.assertRaisesRegex(AppError, "重复"):
            SkillRegistry(path=self.path)
        (self.path / "b.json").write_text("{", encoding="utf-8")
        with self.assertRaises(AppError) as result:
            SkillRegistry(path=self.path)
        self.assertEqual(result.exception.code, "INVALID_SKILL_FILE")

    async def test_legacy_skill_steps_and_unknown_handler(self):
        legacy = {"id": "legacy", "name": "旧版技能", "operation": "classification", "version": "1",
                  "minInputs": 1, "maxInputs": 1, "steps": ["classification"]}
        registry = SkillRegistry([legacy])
        self.assertEqual(registry.list()[0]["steps"][0]["type"], "tool")
        legacy["steps"] = [{"id": "bad", "title": "执行脚本", "type": "shell"}]
        with self.assertRaisesRegex(AppError, "不支持的技能步骤类型"):
            SkillRegistry([legacy])

    async def test_task_failure_stops_before_report(self):
        from tools import DetectionTool
        from app.models import CallableModelLibrary
        def broken(inputs):
            raise RuntimeError("示例检测失败")
        app = Application(data_dir=self.path / "state")
        app.tools.register(DetectionTool(CallableModelLibrary(broken, model_id="broken", version="1")), replace=True)
        run = await app.agent.submit({"prompt": "目标清查", "operation": "detection"})
        await app.idle()
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["steps"][-1]["status"], "pending")
        self.assertNotIn("report", run)


class ExamplesTests(unittest.TestCase):
    def test_all_examples_run_offline(self):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "examples.demo", "all"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("tools", "skills", "models", "data", "memory", "planner", "function"):
            self.assertIn(f"=== {name} ===", result.stdout)


class EntryPointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-entry-test-")

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "main.py", "--data-dir", self.temp.name, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_unified_tools_entry(self):
        tools = self.run_cli("tools")
        self.assertEqual(len(tools), 11)
        self.assertEqual(tools[0]["adapter"], "demo-classifier")

    def test_unified_agent_entry(self):
        run = self.run_cli("run", "classification", "--datasets", "optical-2024-10")
        self.assertEqual(run["status"], "succeeded")

    def test_unified_tool_entry(self):
        result = self.run_cli("tool", "detection", "--datasets", "optical-2024-10", "--parameters", '{"confidenceThreshold":0.9}')
        self.assertEqual(len(result["payload"]["features"]), 1)

    def test_unified_chat_entry_keeps_session(self):
        first = self.run_cli("chat", "对春季光学影像做分类")
        second = self.run_cli("chat", "沿用上次数据做目标检测", "--session-id", first["sessionId"])
        self.assertEqual(second["session"]["messages"][-1]["status"], "completed")
        self.assertEqual(second["session"]["memories"][-1]["datasetIds"], ["optical-2024-04"])

    def test_example_model_config_path(self):
        run = self.run_cli("--models-config", "config/models.example.json", "run", "classification", "--datasets", "optical-2024-10")
        self.assertEqual(run["artifacts"][-1]["provenance"]["modelVersion"], "python-factory-example-v1")

    def test_source_directories_have_one_level(self):
        for name in ("app", "tools", "skills", "validators", "web", "config", "examples", "tests", "docs"):
            children = [p.name for p in (ROOT / name).iterdir() if p.is_dir() and p.name != "__pycache__"]
            self.assertEqual(children, [], f"{name} 仍有不必要的子目录")


if __name__ == "__main__":
    unittest.main()
