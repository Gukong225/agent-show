"""Validate tool input -> prepare ModelInput -> predict -> normalize ToolResult."""
from __future__ import annotations

from copy import deepcopy
import asyncio
import math

from app.contracts import (DatasetRef, ModelInput, ModelPrediction, NAMES, OPERATIONS,
                         RasterInput, ToolRequest, ToolResult, parameter_schema,
                         parse_time, require, validate_parameters)
from app.models import ModelLibrary, MockModelLibrary

INPUT_COUNTS = {"classification": (1, 1), "detection": (1, 1), "change_detection": (2, 2), "preprocessing": (1, 20), "time_series": (3, 20), "classification_map": (1, 1)}
INPUT_COUNTS.update({name:(0,0) for name in ("document_list","document_read","document_create","document_edit")})


def validate_datasets(operation: str, datasets: tuple[DatasetRef, ...]):
    require(operation in OPERATIONS, "operation 不支持")
    minimum, maximum = INPUT_COUNTS[operation]
    require(minimum <= len(datasets) <= maximum, f"{NAMES[operation]}需要 {minimum}–{maximum} 景影像")
    require(all(isinstance(d, DatasetRef) for d in datasets), "工具输入须为 DatasetRef")
    require(len({d.id for d in datasets}) == len(datasets), "数据 ID 不得重复")
    if operation != "preprocessing":
        require(all(d.modality == "optical" for d in datasets), f"{NAMES[operation]}当前仅支持 optical 数据", "INCOMPATIBLE_MODALITY")
    if operation in ("change_detection", "time_series"):
        require(len({parse_time(d.acquired_at) for d in datasets}) == len(datasets), "时序数据须具有不同采集时间")
        first = datasets[0]
        require(all((d.crs, d.resolution, d.bbox, d.bands) == (first.crs, first.resolution, first.bbox, first.bands) for d in datasets), "当前技能要求相同 CRS、分辨率、范围和波段；请先接入真实配准工具", "INCOMPATIBLE_GRID")
    if operation == "time_series":
        require(all({"red", "nir"} <= set(d.bands) for d in datasets), "NDVI 需要 red 与 nir 波段")


class RemoteSensingTool:
    def __init__(self, operation: str, model: ModelLibrary, *, default_parameters: dict | None = None, timeout_seconds: float = 120):
        require(operation in OPERATIONS, "工具操作不支持")
        require(model.mode in ("mock", "real") and bool(model.id) and bool(model.version) and callable(model.predict), "模型库接口无效")
        self.operation, self.model = operation, model
        self.default_parameters = validate_parameters(operation, {} if default_parameters is None else default_parameters)
        require(type(timeout_seconds) in (int, float) and math.isfinite(timeout_seconds) and timeout_seconds > 0, "工具超时须为正数")
        self.timeout_seconds = timeout_seconds

    def describe(self) -> dict:
        minimum, maximum = INPUT_COUNTS[self.operation]
        return {"id": f"rs.{self.operation}", "operation": self.operation, "name": NAMES[self.operation],
                "description": f"通过统一影像引用调用{NAMES[self.operation]}工具；仅返回摘要、统计与产物引用。",
                "adapter": self.model.id, "modelVersion": self.model.version, "mode": self.model.mode, "interfaceVersion": "1.0",
                "implementation": f"{type(self).__module__}:{type(self).__name__}",
                "defaultParameters": deepcopy(self.default_parameters), "timeoutSeconds": self.timeout_seconds,
                "inputSchema": {"type": "object", "additionalProperties": False, "required": ["operation", "datasetIds"], "properties": {
                    "operation": {"const": self.operation}, "datasetIds": {"type": "array", "minItems": minimum, "maxItems": maximum, "uniqueItems": True, "items": {"type": "string", "pattern": "^[a-zA-Z0-9_-]{1,80}$"}}, "parameters": parameter_schema(self.operation)}},
                "outputSchema": {"type": "object", "required": ["summary", "payload", "provenance"], "properties": {"summary": {"type": "string", "maxLength": 2000}, "payload": {"type": "object"}, "provenance": {"type": "object", "required": ["adapter", "modelVersion", "synthetic"]}}}}

    def prepare(self, request: ToolRequest) -> ModelInput:
        require(isinstance(request, ToolRequest) and request.operation == self.operation, "工具请求类型或操作不匹配")
        datasets = tuple(sorted(request.datasets, key=lambda d: parse_time(d.acquired_at)))
        validate_datasets(self.operation, datasets)
        require(isinstance(request.parameters, dict), "parameters 须为对象")
        params = validate_parameters(self.operation, {**self.default_parameters, **request.parameters})
        # The executor supplies trusted upstream artifacts; reuse their prepared URI refs.
        processed = {}
        for artifact in request.upstream_artifacts:
            if artifact.get("operation") == "preprocessing":
                for output in artifact.get("payload", {}).get("outputs", []):
                    require(isinstance(output, dict) and isinstance(output.get("uri"), str), "预处理输出 URI 无效")
                    require(output.get("datasetId") in {d.id for d in datasets}, "预处理输出的数据 ID 与输入不一致")
                    processed[output["datasetId"]] = output["uri"]
        rasters = []
        for i, d in enumerate(datasets):
            bands = tuple(params.get("bandOrder", d.bands))
            require(set(bands) <= set(d.bands), f"影像 {d.id} 缺少请求波段")
            if self.operation == "time_series":
                require({"red", "nir"} <= set(bands), "NDVI 输入波段须包含 red 与 nir")
            role = ("before", "after")[i] if self.operation == "change_detection" else "time_step" if self.operation == "time_series" else "image"
            rasters.append(RasterInput(d.id, processed.get(d.id, d.uri), d.modality, d.acquired_at, d.bbox, d.crs, d.resolution, bands, role,
                                      tile_size=params["tileSize"], normalize=params["normalize"], scale=params["scale"], offset=params["offset"]))
        return ModelInput(self.operation, request.run_id, tuple(rasters), params, tuple(a["id"] for a in request.upstream_artifacts), retry_context=deepcopy(request.retry_context))

    async def execute(self, request: ToolRequest) -> ToolResult:
        inputs = self.prepare(request)
        prediction = await asyncio.wait_for(self.model.predict(inputs), timeout=self.timeout_seconds)
        require(isinstance(prediction, ModelPrediction), "模型库须返回 ModelPrediction", "ADAPTER_CONTRACT_ERROR")
        result = ToolResult(prediction.summary, prediction.payload, self.model.id, self.model.version, prediction.synthetic)
        result.to_dict()  # Runtime contract validation before any persistence.
        return result
