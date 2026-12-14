"""Boundary validation, typed dataset/model IO, and operation-specific parameters."""
from __future__ import annotations

import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

DOCUMENT_OPERATIONS = ("document_list", "document_read", "document_create", "document_edit")
OPERATIONS = ("classification", "detection", "change_detection", "preprocessing", "time_series", "classification_map") + DOCUMENT_OPERATIONS
NAMES = dict(zip(OPERATIONS, ("地物分类", "目标检测", "变化检测", "数据预处理", "时序分析", "分类图生成", "列出文档", "读取文档", "创建文档", "编辑文档")))
ID_PATTERN = r"[a-zA-Z0-9_-]{1,80}"


class AppError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "INVALID_REQUEST"):
        super().__init__(message)
        self.status, self.code = status, code

    def to_dict(self):
        error = {"code": self.code, "message": str(self)}
        if hasattr(self, "validation"):
            error["validation"] = deepcopy(self.validation)
        return {"error": error}


def require(condition: Any, message: str, code: str = "INVALID_REQUEST") -> None:
    if not condition:
        raise AppError(message, code=code)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def json_bytes(value: Any, *, pretty: bool = False) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2 if pretty else None).encode("utf-8")


def parse_time(value: str) -> datetime:
    require(isinstance(value, str), "日期须为 ISO 8601 字符串")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AppError("日期须为 ISO 8601 格式") from exc
    return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc)


def valid_id(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(ID_PATTERN, value) is not None


def validate_run(raw: Any) -> dict:
    require(isinstance(raw, dict), "请求必须是 JSON 对象")
    require(set(raw) <= {"prompt", "operation", "datasetIds", "sessionId"}, "请求含未知字段")
    prompt = raw.get("prompt")
    require(isinstance(prompt, str) and 0 < len(prompt.strip()) <= 2000 and len(prompt) <= 2000, "prompt 须为 1–2000 字符")
    if "operation" in raw:
        require(isinstance(raw["operation"], str) and raw["operation"] in OPERATIONS, "operation 不支持")
    if "datasetIds" in raw:
        ids = raw["datasetIds"]
        require(isinstance(ids, list) and len(ids) <= 20 and all(valid_id(x) for x in ids), "datasetIds 须为最多 20 个合法数据 ID")
        require(len(set(ids)) == len(ids), "datasetIds 不得重复")
    if "sessionId" in raw:
        require(valid_id(raw["sessionId"]), "sessionId 不合法")
    return {**deepcopy(raw), "prompt": prompt.strip()}


def validate_bbox(value: Any) -> tuple[float, float, float, float]:
    require(isinstance(value, (list, tuple)) and len(value) == 4, "bbox 须为四个数字")
    require(all(type(v) in (int, float) and math.isfinite(v) for v in value), "bbox 数值无效")
    w, s, e, n = value
    require(-180 <= w < e <= 180 and -90 <= s < n <= 90, "bbox 须为合法 WGS84 范围")
    return tuple(value)


@dataclass(frozen=True)
class DatasetRef:
    """URI is a worker reference; no pixels or tensor bytes belong here."""
    id: str
    source: str
    uri: str
    modality: Literal["optical", "sar", "derived"]
    acquired_at: str
    bbox: tuple[float, float, float, float]
    crs: str
    resolution: float
    bands: tuple[str, ...]
    summary: str
    size_bytes: int
    synthetic: bool = False
    title: str = ""
    aliases: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: dict) -> DatasetRef:
        require(isinstance(raw, dict), "数据索引须为对象")
        required = {"id", "source", "uri", "modality", "acquiredAt", "bbox", "crs", "resolution", "bands", "summary", "sizeBytes"}
        require(required <= set(raw), "数据索引缺少必要字段")
        require(valid_id(raw["id"]), "数据 ID 无效")
        for key in ("source", "uri", "crs", "summary"):
            require(isinstance(raw[key], str) and 0 < len(raw[key]) <= 2048, f"数据 {key} 无效")
        require(raw["modality"] in ("optical", "sar", "derived"), "数据模态无效")
        parse_time(raw["acquiredAt"])
        resolution = raw["resolution"]
        require(type(resolution) in (int, float) and math.isfinite(resolution) and resolution > 0, "resolution 须为正数")
        bands = raw["bands"]
        require(isinstance(bands, list) and 0 < len(bands) <= 256 and all(isinstance(b, str) and 0 < len(b) <= 64 for b in bands), "bands 无效")
        require(len(set(bands)) == len(bands), "波段不得重复")
        require(type(raw["sizeBytes"]) in (int, float) and math.isfinite(raw["sizeBytes"]) and raw["sizeBytes"] >= 0, "sizeBytes 无效")
        require(type(raw.get("synthetic", False)) is bool, "synthetic 须为布尔值")
        require(isinstance(raw.get("title", ""), str), "title 须为字符串")
        aliases = raw.get("aliases", [])
        require(isinstance(aliases, list) and len(aliases) <= 20 and all(isinstance(a, str) and 0 < len(a) <= 80 for a in aliases), "数据 aliases 无效")
        return cls(raw["id"], raw["source"], raw["uri"], raw["modality"], raw["acquiredAt"], validate_bbox(raw["bbox"]), raw["crs"], float(resolution), tuple(bands), raw["summary"], int(raw["sizeBytes"]), raw.get("synthetic", False), raw.get("title", ""), tuple(aliases))

    def to_dict(self) -> dict:
        return {"id": self.id, "source": self.source, "uri": self.uri, "modality": self.modality,
                "acquiredAt": self.acquired_at, "bbox": list(self.bbox), "crs": self.crs,
                "resolution": self.resolution, "bands": list(self.bands), "summary": self.summary,
                "sizeBytes": self.size_bytes, "synthetic": self.synthetic, "title": self.title or self.id, "aliases": list(self.aliases)}

    def compact(self) -> dict:
        return {k: (v[:240] if k == "summary" else v) for k, v in self.to_dict().items()
                if k in {"id", "source", "modality", "acquiredAt", "bbox", "crs", "resolution", "bands", "summary", "synthetic", "aliases"}}


@dataclass(frozen=True)
class RasterInput:
    dataset_id: str
    uri: str
    modality: str
    acquired_at: str
    bbox: tuple[float, float, float, float]
    crs: str
    resolution: float
    band_order: tuple[str, ...]
    role: str = "image"  # image | before | after | time_step
    tile_size: int = 512
    tensor_dtype: str = "float32"
    image_layout: str = "CHW"
    batch_layout: str = "NCHW"
    normalize: bool = True
    scale: float = 1.0
    offset: float = 0.0


@dataclass(frozen=True)
class ModelInput:
    """The model-library entry point. Raster reads/tiling/tensors run inside its worker."""
    operation: str
    run_id: str
    rasters: tuple[RasterInput, ...]
    parameters: dict
    upstream_artifact_ids: tuple[str, ...] = ()
    interface_version: str = "1.0"
    retry_context: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ModelPrediction:
    summary: str
    payload: dict
    synthetic: bool


@dataclass(frozen=True)
class ToolRequest:
    operation: str
    datasets: tuple[DatasetRef, ...]
    parameters: dict = field(default_factory=dict)
    run_id: str = "standalone"
    upstream_artifacts: tuple[dict, ...] = ()
    retry_context: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    summary: str
    payload: dict
    adapter: str
    model_version: str
    synthetic: bool
    validation: dict | None = None

    def to_dict(self) -> dict:
        require(isinstance(self.summary, str) and len(self.summary) <= 2000 and isinstance(self.payload, dict), "模型结果格式无效", "ADAPTER_CONTRACT_ERROR")
        require(type(self.synthetic) is bool and bool(self.adapter) and bool(self.model_version), "模型结果缺少来源信息", "ADAPTER_CONTRACT_ERROR")
        result = {"summary": self.summary, "payload": self.payload, "provenance": {"adapter": self.adapter, "modelVersion": self.model_version, "synthetic": self.synthetic}}
        if self.validation is not None:
            result["validation"] = deepcopy(self.validation)
        try:
            json_bytes(result)
        except (TypeError, ValueError) as exc:
            raise AppError("结果须为有限值 JSON，数组/栅格请保存为文件并返回 URI", code="ADAPTER_CONTRACT_ERROR") from exc
        return result


COMMON_PARAMETERS = {
    "tileSize": {"type": "integer", "minimum": 32, "maximum": 4096, "default": 512},
    "bandOrder": {"type": "array", "minItems": 1, "maxItems": 256, "uniqueItems": True, "items": {"type": "string"}},
    "normalize": {"type": "boolean", "default": True},
    "scale": {"type": "number", "default": 1.0}, "offset": {"type": "number", "default": 0.0},
}
PARAMETERS = {
    "document_list": {},
    "document_read": {"path":{"type":"string","maxLength":240}, "offset":{"type":"integer","minimum":0,"maximum":1000000,"default":0}, "limit":{"type":"integer","minimum":1,"maximum":6000,"default":3000}},
    "document_create": {"path":{"type":"string","maxLength":240}, "content":{"type":"string","maxLength":12000,"default":""}},
    "document_edit": {"path":{"type":"string","maxLength":240}, "mode":{"type":"string","enum":["append","replace"],"default":"append"}, "text":{"type":"string","maxLength":12000,"default":""}, "oldText":{"type":"string","maxLength":12000,"default":""}, "expectedRevision":{"type":"string","maxLength":64,"default":""}},
    "classification_map": {"format": {"type": "string", "enum": ["png"], "default": "png"}},
    "classification": {"classes": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string"}, "default": ["water", "vegetation", "built_up", "bare_soil"]}},
    "detection": {"targetClasses": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string"}, "default": ["building", "ship"]}, "confidenceThreshold": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5}},
    "change_detection": {"changeType": {"type": "string", "enum": ["land_cover"], "default": "land_cover"}},
    "preprocessing": {},
    "time_series": {"index": {"type": "string", "enum": ["NDVI"], "default": "NDVI"}, "aggregation": {"type": "string", "enum": ["region_mean"], "default": "region_mean"}},
}


def parameter_schema(operation: str) -> dict:
    require(operation in OPERATIONS, "operation 不支持")
    return {"type": "object", "additionalProperties": False, "properties": deepcopy({**({} if operation in DOCUMENT_OPERATIONS else COMMON_PARAMETERS), **PARAMETERS[operation]})}


def validate_parameters(operation: str, raw: Any) -> dict:
    require(isinstance(raw, dict), "parameters 须为对象")
    props = parameter_schema(operation)["properties"]
    require(set(raw) <= set(props), f"{operation} 含未知参数：{', '.join(sorted(set(raw) - set(props)))}")
    values = {k: deepcopy(v["default"]) for k, v in props.items() if "default" in v}
    values.update(deepcopy(raw))
    for key, value in values.items():
        rule = props[key]
        kind = rule["type"]
        valid = {"integer": type(value) is int, "number": type(value) in (int, float), "boolean": type(value) is bool, "string": isinstance(value, str), "array": isinstance(value, list)}[kind]
        require(valid, f"参数 {key} 类型须为 {kind}")
        if kind in ("integer", "number"):
            require(math.isfinite(value) and value >= rule.get("minimum", -math.inf) and value <= rule.get("maximum", math.inf), f"参数 {key} 越界或不是有限值")
        if kind == "array":
            require(1 <= len(value) <= 256 and all(isinstance(x, str) and 0 < len(x) <= 64 for x in value), f"参数 {key} 须为非空字符串列表")
            require(len(set(value)) == len(value), f"参数 {key} 不得重复")
        if kind == "string":
            require(len(value)<=rule.get("maxLength",12000), f"参数 {key} 超过长度上限")
        if "enum" in rule:
            require(value in rule["enum"], f"参数 {key} 不支持")
    return values


def public_schemas() -> dict:
    ids = {"type": "array", "maxItems": 20, "uniqueItems": True, "items": {"type": "string", "pattern": f"^{ID_PATTERN}$"}}
    return {"interfaceVersion": "1.0", "schemas": {
        "runRequest": {"type": "object", "additionalProperties": False, "required": ["prompt"], "properties": {"prompt": {"type": "string", "minLength": 1, "maxLength": 2000}, "operation": {"enum": list(OPERATIONS)}, "datasetIds": ids, "sessionId": {"type": "string", "pattern": f"^{ID_PATTERN}$"}}},
        "chatRequest": {"type": "object", "additionalProperties": False, "required": ["message"], "properties": {"message": {"type": "string", "minLength": 1, "maxLength": 2000}, "datasetIds": ids, "sessionId": {"type": "string", "pattern": f"^{ID_PATTERN}$"}}},
        "toolParameters": {op: parameter_schema(op) for op in OPERATIONS},
        "modelInput": {"description": "ModelInput dataclass: operation, run_id, rasters[RasterInput], parameters, upstream_artifact_ids, interface_version. URI refs only; CHW/NCHW float32 tensor preparation is a worker responsibility."},
    }}
