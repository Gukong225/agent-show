"""Real MFT tool + Agent workflow: python -m examples.mft [tool|agent|chat]."""
import argparse
import asyncio
import json

from app.application import Application
from app.catalog import DataCatalog, MockDataConnector, ROOT
from app.cli import console
from app.contracts import ToolRequest


def create_app(*, data_dir=None):
    # Patch files have no coordinates. Placeholder metadata must not drive GIS work.
    dataset = {"id": "houston-mft-test", "source": "MFT-Houston-patches",
               "uri": "mft://houston-test", "modality": "optical",
               "acquiredAt": "2012-01-01", "bbox": [-180,-90,180,90],
               "crs": "LOCAL:PATCH", "resolution": 1,
               "bands": ["hsi_%03d" % i for i in range(1,145)],
               "summary": "真实 Houston 测试集：12197 个 HSI/LiDAR 配对 patch。日期为年份占位，空间范围与分辨率为接口占位，不能用于时空分析。",
               "sizeBytes": 1711971304, "synthetic": False,
               "title": "Houston MFT 真实配对 patch 测试集"}
    return Application(data_dir=data_dir if data_dir is not None else ROOT / ".runtime/mft-agent",
                       catalog=DataCatalog([MockDataConnector([dataset])]),
                       models_config=ROOT / "config/models.mft.example.json",
                       tools_config=ROOT / "config/tools.mft.example.json",
                       validators_config=ROOT / "config/validators.mft.example.json",
                       skills_config=ROOT / "skills/mft_classification.example.json")


async def run(mode):
    app = create_app()
    if mode == "chat":
        return await console(app)
    if mode == "tool":
        data = tuple(await app.catalog.resolve_many(["houston-mft-test"]))
        result = await app.tools.execute(ToolRequest("classification", data, run_id="mft-demo"))
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        task = await app.agent.submit({"prompt": "使用 MFT 对 Houston 高光谱与 LiDAR 配对 patch 做分类", "operation": "classification", "datasetIds": ["houston-mft-test"]})
        await app.idle()
        print(json.dumps(task, ensure_ascii=False, indent=2))
        if task["status"] != "succeeded":
            raise RuntimeError(task.get("error"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["tool", "agent", "chat"], nargs="?", default="tool")
    asyncio.run(run(parser.parse_args().mode))
