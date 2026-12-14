import json
import asyncio
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from app.application import Application
from app.catalog import DataCatalog, ROOT
from app.contracts import AppError, ModelPrediction, ToolRequest
from app.models import CallableModelLibrary
from tools import DetectionTool, ToolRegistry
from validators import OutputValidationError, ValidatorRegistry


class ValidatorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-validator-")
        self.path = Path(self.temp.name)
        self.config = json.loads((ROOT / "config/validators.json").read_text(encoding="utf-8"))
        self.datasets = tuple(await DataCatalog().resolve_many(["optical-2024-10"]))
        self.payload = {"type": "FeatureCollection", "coordinateReferenceSystem": "EPSG:4326", "features": [
            {"type": "Feature", "properties": {"class": "building", "confidence": .92},
             "geometry": {"type": "Point", "coordinates": [121.15, 31.15]}}]}

    async def asyncTearDown(self):
        self.temp.cleanup()

    def registry(self):
        config_path = self.path / "validators.json"
        config_path.write_text(json.dumps(self.config), encoding="utf-8")
        model = CallableModelLibrary(lambda _: ModelPrediction("fixture", deepcopy(self.payload), True), model_id="fixture", version="1", mode="mock")
        return ToolRegistry([DetectionTool(model)], validators=ValidatorRegistry(config_path))

    async def execute(self, **parameters):
        return await self.registry().execute(ToolRequest("detection", self.datasets, parameters))

    async def test_valid_detection_and_effective_request_constraints(self):
        result = await self.execute(confidenceThreshold=.9)
        self.assertEqual(result.validation["status"], "passed")
        with self.assertRaises(OutputValidationError):
            await self.execute(confidenceThreshold=.95)
        with self.assertRaises(OutputValidationError):
            await self.execute(targetClasses=["ship"])

    async def test_wrong_shape_class_confidence_and_geometry_rejected(self):
        original = deepcopy(self.payload)
        for part, value in (("shape", {}), ("class", "car"), ("confidence", True), ("confidence", -1),
                            ("confidence", 1.5), ("coordinates", [0, 0]), ("coordinates", [181, 91]),
                            ("coordinates", [121.15]), ("geometry", None), ("properties", None), ("crs", "EPSG:32651")):
            with self.subTest(part=part, value=value):
                self.payload = deepcopy(original)
                feature = self.payload["features"][0]
                if part == "shape": self.payload = value
                elif part in ("class", "confidence"): feature["properties"][part] = value
                elif part == "coordinates": feature["geometry"][part] = value
                elif part == "crs": self.payload["coordinateReferenceSystem"] = value
                else: feature[part] = value
                with self.assertRaises(OutputValidationError) as raised:
                    await self.execute()
                self.assertEqual(raised.exception.code, "VALIDATION_CIRCUIT_OPEN")
                self.assertEqual(raised.exception.validation["attemptCount"], 3)
                self.assertEqual(raised.exception.to_dict()["error"]["validation"]["status"], "failed")

    async def test_count_constraints_empty_result_and_polygon(self):
        self.payload["features"] = []
        self.assertEqual((await self.execute()).validation["status"], "passed")
        self.config["validators"][0]["constraints"]["minTargets"] = 1
        with self.assertRaises(OutputValidationError): await self.execute()
        self.config["validators"][0]["constraints"]["minTargets"] = 0
        self.config["validators"][0]["constraints"]["maxTargets"] = 0
        self.payload["features"] = [{"type": "Feature", "properties": {"class": "building", "confidence": .9},
                                      "geometry": {"type": "Polygon", "coordinates": [[[121.11,31.11],[121.12,31.11],[121.12,31.12],[121.11,31.11]]]}}]
        with self.assertRaises(OutputValidationError): await self.execute()
        self.config["validators"][0]["constraints"]["maxTargets"] = 10
        self.assertEqual((await self.execute()).validation["status"], "passed")
        self.payload["features"][0]["geometry"]["coordinates"][0].pop()
        with self.assertRaises(OutputValidationError): await self.execute()

    async def test_switches_skip_business_gate_but_keep_basic_contract(self):
        self.payload = {"arbitrary": "json"}
        self.config["enabled"] = False
        self.assertEqual((await self.execute()).validation["reason"], "global_disabled")
        self.config["enabled"] = True
        self.config["validators"][0]["enabled"] = False
        self.assertEqual((await self.execute()).validation["reason"], "validator_disabled")
        self.payload = {"invalid": float("nan")}
        with self.assertRaises(AppError) as raised:
            await self.execute()
        self.assertEqual(raised.exception.code, "ADAPTER_CONTRACT_ERROR")

    async def test_invalid_configuration_rejected_even_when_disabled(self):
        for field, value in (("minConfidence", 2), ("minTargets", -1), ("maxTargets", True), ("allowedClasses", []), ("withinInputBounds", "false"), ("unknown", 1)):
            with self.subTest(field=field):
                self.config["enabled"] = False
                self.config["validators"][0]["constraints"] = {field: value}
                with self.assertRaises(AppError): self.registry()

    async def test_failed_gate_stops_flow_without_artifact_memory_or_report(self):
        self.payload["features"][0]["properties"]["confidence"] = .1
        app = Application(data_dir=self.path / "state")
        app.tools.register(self.registry().bindings["detection"], replace=True)
        run = await app.agent.submit({"prompt": "检测建筑", "operation": "detection"})
        await app.idle()
        self.assertEqual(run["error"]["code"], "VALIDATION_CIRCUIT_OPEN")
        self.assertEqual(len(run["steps"][-2]["attempts"]), 3)
        self.assertEqual(run["error"]["validation"]["circuitState"], "open")
        self.assertEqual(run["steps"][-2]["validation"]["status"], "failed")
        self.assertEqual(run["steps"][-1]["status"], "pending")
        self.assertEqual([a["operation"] for a in run["artifacts"]], ["preprocessing"])
        self.assertFalse(app.store.session(run["sessionId"])["memories"])
        self.assertNotIn("report", run)

    async def test_feedback_repairs_second_result_without_relaxing_constraints(self):
        received = []
        def predict(inputs):
            received.append(deepcopy(inputs))
            payload = deepcopy(self.payload)
            if inputs.retry_context["attempt"] == 1:
                payload["features"][0]["properties"]["class"] = "car"
            return ModelPrediction("retry fixture", payload, True)
        registry = self.registry()
        registry.register(DetectionTool(CallableModelLibrary(predict, model_id="repair", version="1", mode="mock")), replace=True)
        result = await registry.execute(ToolRequest("detection", self.datasets, {"confidenceThreshold": .9}))
        self.assertEqual(len(received), 2)
        self.assertEqual(received[1].parameters, received[0].parameters)
        self.assertEqual(received[1].rasters, received[0].rasters)
        failures = received[1].retry_context["previousFailures"]
        self.assertIn("类别", failures[0]["validation"]["errors"][0])
        self.assertEqual(result.validation["attemptCount"], 2)
        self.assertEqual(result.validation["circuitState"], "closed")
        self.assertEqual([a["status"] for a in result.validation["attempts"]], ["failed", "succeeded"])

    async def test_three_failures_trip_circuit_and_next_call_starts_fresh(self):
        received = []
        def predict(inputs):
            received.append(inputs.retry_context["attempt"])
            return ModelPrediction("fixture", deepcopy(self.payload), True)
        registry = self.registry()
        registry.register(DetectionTool(CallableModelLibrary(predict, model_id="repeat", version="1", mode="mock")), replace=True)
        self.payload["features"][0]["properties"]["confidence"] = .1
        with self.assertRaises(OutputValidationError) as raised:
            await registry.execute(ToolRequest("detection", self.datasets))
        self.assertEqual(received, [1, 2, 3])
        self.assertEqual(len(raised.exception.validation["attempts"]), 3)
        self.assertIn("置信度", str(raised.exception))
        self.payload["features"][0]["properties"]["confidence"] = .92
        result = await registry.execute(ToolRequest("detection", self.datasets))
        self.assertEqual(received, [1, 2, 3, 1])
        self.assertEqual(result.validation["attemptCount"], 1)

    async def test_disabled_gate_and_model_errors_never_retry(self):
        received = []
        def broken(inputs):
            received.append(inputs.retry_context["attempt"])
            raise RuntimeError("sdk failed")
        registry = self.registry()
        registry.register(DetectionTool(CallableModelLibrary(broken, model_id="broken", version="1")), replace=True)
        with self.assertRaisesRegex(RuntimeError, "sdk failed"):
            await registry.execute(ToolRequest("detection", self.datasets))
        self.assertEqual(received, [1])
        self.config["enabled"] = False
        self.payload = {"bad": "shape"}
        result = await self.execute()
        self.assertEqual(result.validation["attemptCount"], 1)
        self.assertEqual(result.validation["status"], "skipped")

    async def test_agent_recovered_retry_persists_only_valid_result(self):
        calls = []
        def predict(inputs):
            calls.append(inputs.retry_context["attempt"])
            payload = deepcopy(self.payload)
            if len(calls) < 3:
                payload["features"][0]["properties"]["confidence"] = .1
            return ModelPrediction("fixture", payload, True)
        app = Application(data_dir=self.path / "recovered")
        app.tools.register(DetectionTool(CallableModelLibrary(predict, model_id="repair", version="1", mode="mock")), replace=True)
        run = await app.agent.submit({"prompt": "检测建筑", "operation": "detection"})
        await app.idle()
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(calls, [1, 2, 3])
        self.assertEqual([a["operation"] for a in run["artifacts"]], ["preprocessing", "detection"])
        self.assertEqual(run["steps"][-2]["validation"]["attemptCount"], 3)
        self.assertIn("report", run)

    async def test_total_timeout_cancels_retry_loop(self):
        calls, records = [], []
        class SlowModel:
            id, version, mode = "slow", "1", "mock"
            async def predict(self, inputs):
                calls.append(inputs.retry_context["attempt"])
                await asyncio.sleep(1)
        registry = self.registry()
        registry.register(DetectionTool(SlowModel(), timeout_seconds=.02), replace=True)
        with self.assertRaises(TimeoutError):
            await registry.execute(ToolRequest("detection", self.datasets), on_attempt=records.append)
        self.assertEqual(calls, [1])
        self.assertEqual(records[-1]["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
