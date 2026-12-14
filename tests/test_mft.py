import unittest
import tempfile
from unittest.mock import patch
from dataclasses import replace

from app.contracts import AppError, ToolRequest, ModelPrediction
from app.models import CallableModelLibrary
from app.application import Application
from examples.mft import create_app
from tools.mft import HOUSTON_CLASSES, MFTClassificationTool
from tools.registry import ToolRegistry
from validators.base import ValidationCircuitOpen


class MFTTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mft-tool-test-")
        self.addCleanup(self.temp.cleanup)
        self.app = create_app(data_dir=self.temp.name)
        self.datasets = tuple(await self.app.catalog.resolve_many(["houston-mft-test"]))

    async def test_config_and_input_guards(self):
        tool = self.app.tools.bindings["classification"]
        inputs = tool.prepare(ToolRequest("classification", self.datasets))
        self.assertEqual(inputs.parameters["classes"], HOUSTON_CLASSES)
        self.assertFalse(inputs.parameters["normalize"])
        cases = [ToolRequest("classification", (replace(self.datasets[0], uri="file:///unpaired.tif"),)),
                 ToolRequest("classification", self.datasets, {"classes": ["water"]}),
                 ToolRequest("classification", self.datasets, {"normalize": True}),
                 ToolRequest("classification", self.datasets, {"bandOrder": ["hsi_001"]})]
        for request in cases:
            with self.subTest(request=request), self.assertRaises(AppError):
                tool.prepare(request)

    async def test_validation_feedback_and_circuit(self):
        calls = []
        def predict(inputs):
            calls.append(inputs.retry_context)
            return ModelPrediction("bad", {"classes": [{"label": "water", "fraction": 2}]}, False)
        model = CallableModelLibrary(predict, model_id="test-mft", version="1")
        registry = ToolRegistry([MFTClassificationTool(model)], validators=self.app.tools.validators)
        with self.assertRaises(ValidationCircuitOpen):
            await registry.execute(ToolRequest("classification", self.datasets))
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(calls[2]["previousFailures"]), 2)

    async def test_valid_real_result_and_retry_recovery(self):
        calls = []
        def predict(inputs):
            calls.append(inputs.retry_context)
            count = 14 if len(calls) == 1 else 15
            return ModelPrediction("MFT result", {"sampleCount": count,
                "classes": [{"label": label, "count": 1, "fraction": 1/15} for label in HOUSTON_CLASSES],
                "predictionsUri": "file:///server/results/predictions.npz",
                "metrics": {"OA": .88, "AA": .89, "kappa": .87}}, False)
        model = CallableModelLibrary(predict, model_id="test-mft", version="1")
        registry = ToolRegistry([MFTClassificationTool(model)], validators=self.app.tools.validators)
        result = await registry.execute(ToolRequest("classification", self.datasets))
        self.assertEqual(result.validation["status"], "passed")
        self.assertEqual(result.validation["attemptCount"], 2)
        self.assertFalse(result.synthetic)

    async def test_default_web_catalog_routes_houston_without_changing_demo(self):
        app = Application(data_dir=self.temp.name)
        records = await app.catalog.search()
        self.assertEqual(app.chat.select_datasets("对 Houston 高光谱和 LiDAR 做分类", records), ["houston-mft-test"])
        self.assertEqual(app.chat.select_datasets("对休斯顿做分类", records), ["houston-mft-test"])
        calls = []
        async def predict(inputs):
            calls.append(inputs)
            return ModelPrediction("真实 MFT 测试结果", {"sampleCount": 15,
                "classes": [{"label": label, "count": 1, "fraction": 1/15} for label in HOUSTON_CLASSES],
                "predictionsUri": "file:///server/predictions.npz"}, False)
        route = app.tools.routes["houston-mft-test"]
        with patch.object(route.bindings["classification"].model, "predict", predict):
            result = await app.chat.send({"message": "对 Houston 高光谱和 LiDAR 做分类"})
            await app.idle()
        run = app.store.get_run(result["session"]["messages"][-1]["runIds"][0])
        self.assertEqual(run["status"], "succeeded")
        self.assertFalse(run["synthetic"])
        self.assertEqual(run["skill"]["id"], "mft-houston-classification")
        self.assertEqual([s["type"] for s in run["steps"]], ["validate_inputs", "tool", "summarize"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].rasters[0].uri, "mft://houston-test")
        normal = await app.agent.submit({"prompt": "对秋季影像做分类", "operation": "classification", "datasetIds": ["optical-2024-10"]})
        await app.idle()
        self.assertTrue(normal["synthetic"])
        await app.switch_models({"plannerId": "rules", "toolsId": "demo"})
        self.assertIn("houston-mft-test", app.tools.routes)

    async def test_houston_cannot_fall_back_to_mock_detection(self):
        app = Application(data_dir=self.temp.name)
        data = tuple(await app.catalog.resolve_many(["houston-mft-test"]))
        with self.assertRaisesRegex(AppError, "工具未注册"):
            await app.tools.execute(ToolRequest("detection", data))


if __name__ == "__main__":
    unittest.main()
