"""Implement this protocol to adapt a proprietary Python model library."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Protocol

from .contracts import ModelInput, ModelPrediction, require


class ModelLibrary(Protocol):
    id: str
    version: str
    mode: str  # mock | real
    async def predict(self, inputs: ModelInput) -> ModelPrediction: ...


class CallableModelLibrary:
    """Wrap a synchronous Python predict function without blocking the API event loop.

    Read rasters, tile, create float32 NCHW tensors and run GPU inference inside the
    callback or its remote worker. Manage device/model locks there when necessary.
    This adapter never reads imagery or imports a specific ML framework itself.
    """
    def __init__(self, predict: Callable[[ModelInput], ModelPrediction], *, model_id: str, version: str, mode: str = "real"):
        require(callable(predict) and bool(model_id) and bool(version) and mode in ("mock", "real"), "模型库接口无效")
        self.callback, self.id, self.version, self.mode = predict, model_id, version, mode

    async def predict(self, inputs: ModelInput) -> ModelPrediction:
        return await asyncio.to_thread(self.callback, inputs)




class MockModelLibrary:
    id, version, mode = "mock-specialist-models", "synthetic-fixtures-v2", "mock"

    async def predict(self, inputs: ModelInput) -> ModelPrediction:
        op, rasters, params = inputs.operation, inputs.rasters, inputs.parameters
        if op == "preprocessing":
            payload = {"outputs": [{"datasetId": d.dataset_id, "uri": f"mock://processed/{d.dataset_id}.cog.tif", "format": "COG", "tileSize": d.tile_size} for d in rasters], "checks": ["metadata_validated", "synthetic_processing_only"]}
            summary = f"模拟预处理完成：{len(rasters)} 景；输出为占位 COG 索引，未生成栅格文件。"
        elif op == "classification":
            weights = {"water": .18, "vegetation": .46, "built_up": .28, "bare_soil": .08}
            classes = params["classes"]
            total = sum(weights.get(c, 1) for c in classes)
            payload = {"unit": "fraction", "classes": [{"label": c, "fraction": weights.get(c, 1) / total} for c in classes], "rasterUri": f"mock://results/{rasters[0].dataset_id}/classes.tif"}
            summary = "模拟分类：" + "、".join(f"{c['label']} {c['fraction']:.0%}" for c in payload["classes"]) + "。数值为演示固定值。"
        elif op == "detection":
            w, s, e, n = rasters[0].bbox
            fixtures = [("building", .92, .3, .4), ("ship", .87, .6, .7)]
            features = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [w + (e-w)*x, s + (n-s)*y]}, "properties": {"class": label, "confidence": confidence}}
                        for label, confidence, x, y in fixtures if label in params["targetClasses"] and confidence >= params["confidenceThreshold"]]
            payload = {"type": "FeatureCollection", "coordinateReferenceSystem": "EPSG:4326", "features": features}
            summary = f"模拟检测：{len(features)} 个示例目标，位置与置信度均为合成数据。"
        elif op == "change_detection":
            payload = {"before": rasters[0].dataset_id, "after": rasters[1].dataset_id, "changedFraction": .124, "rasterUri": "mock://results/change-mask.tif", "transitions": [{"from": "vegetation", "to": "built_up", "fraction": .074}, {"from": "bare_soil", "to": "vegetation", "fraction": .05}]}
            summary = "模拟变化检测：变化占比 12.4%，其中植被转建设用地 7.4%。数值为演示固定值。"
        elif op == "time_series":
            payload = {"index": "NDVI", "unit": "dimensionless", "points": [{"datasetId": d.dataset_id, "date": d.acquired_at[:10], "value": [.42, .68, .51][i % 3]} for i, d in enumerate(rasters)]}
            summary = f"模拟 NDVI 时序：{len(rasters)} 个时相；数值为合成序列，不能用于判断真实趋势。"
        else:
            require(False, f"模型不支持 {op}")
        return ModelPrediction(summary, payload, synthetic=True)
