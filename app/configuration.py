"""Trusted local JSON -> model libraries -> tool registry. Never load via user chat."""
from __future__ import annotations

import importlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .catalog import ROOT
from .contracts import OPERATIONS, AppError, require, valid_id
from .models import MockModelLibrary
from tools import RemoteSensingTool, ToolRegistry
from validators import ValidatorRegistry
from .remote_model import RemoteModelLibrary
from .llm import LLMClient, validate_llm_config


@dataclass(frozen=True)
class ModelSettings:
    id: str
    provider: str
    mode: str
    version: str
    operations: tuple[str, ...]
    device: str
    weights_path: Path | None
    options: dict


def read_config(path: str | Path) -> tuple[Path, dict]:
    path = Path(path).resolve()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise AppError(f"无法读取配置：{path}", code="INVALID_CONFIGURATION") from exc
    require(isinstance(data, dict) and data.get("schemaVersion") == "1.0", "配置 schemaVersion 须为 1.0", "INVALID_CONFIGURATION")
    return path, data


class ConfiguredModel:
    """Expose configured identity while preserving the wrapped prediction contract."""
    def __init__(self, settings: ModelSettings, library):
        require(callable(getattr(library, "predict", None)), "工厂须返回具有 async predict 的模型库")
        require(getattr(library, "mode", None) == settings.mode, "工厂模型 mode 与配置不一致")
        self.settings, self.library = settings, library
        self.id, self.version, self.mode = settings.id, settings.version, settings.mode

    async def predict(self, inputs):
        require(inputs.operation in self.settings.operations, "模型不支持此操作")
        return await self.library.predict(inputs)


def load_tools(models_path=None, tools_path=None, validators_path=None) -> ToolRegistry:
    model_path, config = read_config(models_path or ROOT / "config/models.json")
    _, bindings = read_config(tools_path or ROOT / "config/tools.json")
    require(set(config) <= {"schemaVersion", "models", "llm"}, "模型配置含未知字段")
    require(set(bindings) <= {"schemaVersion", "tools"}, "工具配置含未知字段")
    llm = config.get("llm", {"enabled": False})
    validate_llm_config(llm)
    records = config.get("models")
    require(isinstance(records, list), "models 须为列表")
    specs = {}
    for raw in records:
        require(isinstance(raw, dict) and set(raw) <= {"id", "provider", "enabled", "mode", "version", "operations", "device", "weightsPath", "factory", "options"}, "模型配置字段无效")
        require(valid_id(raw.get("id")) and raw["id"] not in specs, "模型 ID 无效或重复")
        require(raw.get("provider") in ("mock", "python_factory", "http_api") and type(raw.get("enabled")) is bool and raw.get("mode") in ("mock", "real"), "模型 provider/enabled/mode 无效")
        require(isinstance(raw.get("version"), str) and bool(raw["version"]), "模型版本无效")
        ops = raw.get("operations")
        require(isinstance(ops, list) and ops and all(isinstance(op, str) and op in OPERATIONS for op in ops) and len(set(ops)) == len(ops), "模型 operations 无效")
        require(isinstance(raw.get("device", "cpu"), str) and bool(raw.get("device", "cpu")), "device 无效")
        require(isinstance(raw.get("options", {}), dict), "options 须为对象")
        require(raw.get("weightsPath") is None or isinstance(raw["weightsPath"], str) and bool(raw["weightsPath"]), "weightsPath 无效")
        if raw["provider"] == "mock":
            require(raw["mode"] == "mock", "mock provider 必须标记 mode=mock")
        elif raw["provider"] == "python_factory":
            require(isinstance(raw.get("factory"), str) and re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", raw["factory"]), "factory 须为 package.module:function")
        specs[raw["id"]] = raw
    rows = bindings.get("tools")
    require(isinstance(rows, list) and rows, "tools 须为非空列表")
    registry = ToolRegistry([], validators=ValidatorRegistry(validators_path))
    libraries = {}
    for row in rows:
        require(isinstance(row, dict) and set(row) <= {"operation", "model", "factory", "parameters", "timeoutSeconds"}, "工具绑定字段无效")
        require(isinstance(row.get("operation"), str) and row["operation"] in OPERATIONS, "绑定操作无效")
        entry = row.get("factory")
        require(isinstance(entry, str) and re.fullmatch(r"tools\.[A-Za-z_]\w*:[A-Za-z_]\w*", entry), "工具 factory 须为 tools.module:ToolClass")
        require(isinstance(row.get("model"), str) and row["model"] in specs, "绑定模型不存在")
        raw = specs[row["model"]]
        require(raw["enabled"], f"绑定模型未启用：{raw['id']}")
        require(row["operation"] in raw["operations"], "绑定模型未声明此操作")
        if raw["id"] not in libraries:
            weights = (model_path.parent / raw["weightsPath"]).resolve() if raw.get("weightsPath") else None
            settings = ModelSettings(raw["id"], raw["provider"], raw["mode"], raw["version"], tuple(raw["operations"]), raw.get("device", "cpu"), weights, raw.get("options", {}))
            if raw["provider"] == "mock":
                library = MockModelLibrary()
            elif raw["provider"] == "http_api":
                library = RemoteModelLibrary(settings)
            else:
                module, name = raw["factory"].split(":")
                try:
                    factory = getattr(importlib.import_module(module), name)
                    library = factory(settings)
                except Exception as exc:
                    raise AppError(f"模型工厂加载失败：{raw['id']}，请检查 factory 和服务端日志", code="MODEL_FACTORY_FAILED") from exc
            libraries[raw["id"]] = ConfiguredModel(settings, library)
        module, name = entry.split(":")
        try:
            tool_class = getattr(importlib.import_module(module), name)
        except (ImportError, AttributeError) as exc:
            raise AppError(f"工具模块加载失败：{entry}", code="TOOL_FACTORY_FAILED") from exc
        require(isinstance(tool_class, type) and issubclass(tool_class, RemoteSensingTool), "工具工厂须指向 RemoteSensingTool 的子类")
        tool = tool_class(libraries[raw["id"]], default_parameters=row.get("parameters", {}), timeout_seconds=row.get("timeoutSeconds", 120))
        require(tool.operation == row["operation"], "工具实现与绑定的 operation 不匹配")
        registry.register(tool)
    return registry


def load_llm(models_path=None):
    _, config = read_config(models_path or ROOT / "config/models.json")
    settings = config.get("llm", {"enabled": False})
    validate_llm_config(settings)
    return LLMClient(settings) if settings["enabled"] else None
