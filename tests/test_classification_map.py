import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.application import Application
from app.contracts import AppError, ModelPrediction, ToolRequest
from tools.classification_map_worker import COLORS, render_classification_map
from tools.mft import HOUSTON_CLASSES


@unittest.skipUnless(importlib.util.find_spec("numpy") and importlib.util.find_spec("PIL"), "可选模型制图依赖未安装")
class ClassificationMapTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import numpy as np
        self.temp = tempfile.TemporaryDirectory(prefix="classification-map-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.output = self.directory / "results"
        self.output.mkdir()
        self.predictions = self.output / "predictions.npz"
        self.spatial = self.directory / "spatial.npz"
        np.savez_compressed(self.predictions,predictions=np.array([1,6]))
        np.savez_compressed(self.spatial,coordinates=np.array([[0,1],[2,3]]),shape=np.array([4,5]))
        self.config={"outputDir":str(self.output),"datasets":{"mft://houston-test":{"spatialIndexPath":str(self.spatial)}}}
        self.inputs={"rasters":[{"uri":"mft://houston-test"}],"parameters":{"predictionsUri":self.predictions.as_uri()}}

    async def test_map_positions_colors_and_nodata(self):
        import numpy as np
        from PIL import Image
        result=render_classification_map(self.inputs,self.config,HOUSTON_CLASSES)
        self.assertFalse(result["synthetic"])
        with Image.open(self.output/result["payload"]["imageId"]) as image:
            self.assertEqual(image.getpixel((1,60)),tuple(bytes.fromhex(COLORS[0][1:])))
            self.assertEqual(image.getpixel((3,62)),tuple(bytes.fromhex(COLORS[5][1:])))
            self.assertEqual(image.getpixel((0,60)),(18,25,35))
        with np.load((self.output/result["payload"]["imageId"]).with_suffix(".labels.npz")) as data:
            self.assertEqual(data["labels"][0,1],1)
            self.assertEqual(data["labels"][2,3],6)
            self.assertEqual(np.count_nonzero(data["labels"]),2)

    async def test_reject_missing_or_duplicate_coordinates_and_external_path(self):
        import numpy as np
        self.config["datasets"]["mft://houston-test"].pop("spatialIndexPath")
        with self.assertRaisesRegex(ValueError,"空间索引"):
            render_classification_map(self.inputs,self.config,HOUSTON_CLASSES)
        self.config["datasets"]["mft://houston-test"]["spatialIndexPath"]=str(self.spatial)
        np.savez_compressed(self.spatial,coordinates=np.array([[0,1],[0,1]]),shape=np.array([4,5]))
        with self.assertRaisesRegex(ValueError,"越界或重复"):
            render_classification_map(self.inputs,self.config,HOUSTON_CLASSES)
        self.inputs["parameters"]["predictionsUri"]=(self.directory/"outside.npz").as_uri()
        with self.assertRaisesRegex(ValueError,"输出目录"):
            render_classification_map(self.inputs,self.config,HOUSTON_CLASSES)

    async def test_agent_map_step_reuses_upstream_predictions_and_serves_image(self):
        app=Application(data_dir=self.directory/"agent")
        calls=[]
        async def predict(inputs):
            calls.append(inputs)
            if inputs.operation=="classification_map":
                self.assertEqual(inputs.parameters["predictionsUri"],self.predictions.as_uri())
                result=render_classification_map(self.inputs,self.config,HOUSTON_CLASSES)
                return ModelPrediction(result["summary"],result["payload"],False)
            return ModelPrediction("分类完成",{"sampleCount":2,"predictionsUri":self.predictions.as_uri(),
                 "classes":[{"label":label,"count":int(i in (0,5)),"fraction":.5 if i in (0,5) else 0} for i,label in enumerate(HOUSTON_CLASSES)]},False)
        registry=app.tools.routes["houston-mft-test"]
        with patch.object(registry.bindings["classification"].model,"predict",predict):
            run=await app.agent.submit({"prompt":"地物分类并生成分类图","operation":"classification"})
            await app.idle()
        self.assertEqual(run["status"],"succeeded",run.get("error"))
        self.assertEqual([x.operation for x in calls],["classification","classification_map"])
        self.assertEqual(len(run["artifacts"]),2)
        image_artifact=app.store.get_artifact(run["artifacts"][-1]["id"])
        self.assertEqual(image_artifact["payload"]["mappedPixelCount"],2)
        async def image_read(image_id):
            return (self.output/image_id).read_bytes()
        with patch.object(registry.bindings["classification_map"],"read_image",image_read):
            status,data,headers=await app.route("GET","/api/artifacts/"+image_artifact["id"]+"/image.png")
        self.assertEqual(status,200)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(headers["Content-Type"],"image/png")
        datasets=tuple(await app.catalog.resolve_many(["houston-mft-test"]))
        with self.assertRaisesRegex(AppError,"先执行地物分类"):
            registry.bindings["classification_map"].prepare(ToolRequest("classification_map",datasets))


if __name__=="__main__":
    unittest.main()
