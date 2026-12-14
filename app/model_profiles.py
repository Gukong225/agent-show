"""Trusted preset catalog; browsers select IDs, never endpoints, factories or keys."""
import importlib.util
import json
import os
from copy import deepcopy
from pathlib import Path

from .catalog import ROOT
from .configuration import load_tools, read_config
from .contracts import AppError, require, valid_id
from .llm import LLMClient, validate_llm_config


class ModelProfiles:
    def __init__(self, *, startup_llm, startup_tools, path=None, tools_config=None, validators_config=None):
        self.startup_llm, self.startup_tools = startup_llm, startup_tools
        self.tools_config, self.validators_config = tools_config, validators_config
        self.path = Path(path or ROOT / "config/model_profiles.json")
        try:
            config = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AppError("无法读取模型预设配置", code="INVALID_CONFIGURATION") from exc
        require(isinstance(config, dict) and set(config) == {"schemaVersion", "planners", "tools"} and config["schemaVersion"] == "1.0", "模型预设格式无效")
        self.entries = {}
        for group in ("planners", "tools"):
            require(isinstance(config[group], list), "模型预设须为列表")
            entries = {}
            for row in config[group]:
                require(isinstance(row, dict) and valid_id(row.get("id")) and row["id"] != "startup" and row["id"] not in entries, "模型预设 ID 无效或重复")
                require(isinstance(row.get("name"), str) and isinstance(row.get("description"), str) and row.get("category") in ("online", "local", "demo"), "模型预设说明无效")
                require(set(row) == {"id", "name", "description", "category", "llm" if group == "planners" else "modelsConfig"}, "模型预设字段无效")
                entries[row["id"]] = deepcopy(row)
            self.entries[group] = entries
        stat = self.path.stat()
        self._signature = (stat.st_mtime_ns, stat.st_size)

    def reload_if_changed(self):
        try:
            stat = self.path.stat()
        except OSError as exc:
            raise AppError("无法读取模型预设配置", code="INVALID_CONFIGURATION") from exc
        if (stat.st_mtime_ns, stat.st_size) == self._signature:
            return
        candidate = ModelProfiles(startup_llm=self.startup_llm, startup_tools=self.startup_tools,
                                  path=self.path, tools_config=self.tools_config, validators_config=self.validators_config)
        self.entries, self._signature = candidate.entries, candidate._signature

    @staticmethod
    def resolve(value):
        if isinstance(value, str) and value.startswith("$ENV:"):
            name = value[5:]
            require(bool(os.environ.get(name)), f"请设置环境变量 {name}", "PROFILE_NOT_CONFIGURED")
            return os.environ[name]
        if isinstance(value, dict):
            return {k: ModelProfiles.resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [ModelProfiles.resolve(v) for v in value]
        return value

    def get(self, group, profile_id):
        require(isinstance(profile_id, str) and profile_id in self.entries[group], "未知模型预设 ID", "UNKNOWN_MODEL_PROFILE")
        return self.entries[group][profile_id]

    def tool_path(self, row):
        require(isinstance(row["modelsConfig"], str), "modelsConfig 须为文件路径")
        path = (ROOT / row["modelsConfig"]).resolve()
        require(path.is_relative_to(ROOT.resolve()), "模型预设配置文件须位于项目目录")
        return path

    @staticmethod
    def check_key(name, key=None):
        require(name is None or isinstance(name, str) and name, "apiKeyEnv 配置无效")
        require(key is None or isinstance(key, str), "apiKey 须为字符串或 null")
        require(bool((key or "").strip()) or name is None or bool(os.environ.get(name)), f"请填写 apiKey，或设置环境变量 {name}", "PROFILE_NOT_CONFIGURED")

    def check(self, group, row):
        if group == "planners":
            settings = self.resolve(row["llm"])
            validate_llm_config(settings)
            if settings["enabled"]:
                self.check_key(settings.get("apiKeyEnv"), settings.get("apiKey"))
            return settings
        path = self.tool_path(row)
        _, config = read_config(path)
        for model in config["models"]:
            if not model["enabled"]: continue
            if model["provider"] == "http_api":
                self.check_key(model.get("options", {}).get("apiKeyEnv"), model.get("options", {}).get("apiKey"))
            elif model["provider"] == "python_factory":
                if model.get("weightsPath"):
                    require((path.parent / model["weightsPath"]).resolve().exists(), f"请配置 {row['modelsConfig']} 的权重文件", "PROFILE_NOT_CONFIGURED")
                module = model.get("factory", "").split(":")[0]
                try:
                    exists = importlib.util.find_spec(module) is not None
                except (ModuleNotFoundError, ValueError):
                    exists = False
                require(exists, f"请实现模型工厂 {module}", "PROFILE_NOT_CONFIGURED")
        return path

    def list(self, group):
        label = "启动配置（" + (self.startup_llm.model if self.startup_llm else "规则或自定义规划") + "）" if group == "planners" else "启动时的遥感模型组合"
        rows = [{"id": "startup", "name": label, "category": "local", "description": "恢复本次服务启动时的配置", "configReady": True, "status": "配置已加载；连通性由实际调用验证"}]
        for row in self.entries[group].values():
            try:
                self.check(group, row)
                ready, status = True, "配置就绪，可离线运行" if row["category"] == "demo" else "配置就绪；未探测服务连通性"
            except (AppError, KeyError, TypeError) as exc:
                ready, status = False, str(exc) if isinstance(exc, AppError) else "预设配置不完整"
            rows.append({k: row[k] for k in ("id", "name", "category", "description")} | {"configReady": ready, "status": status})
        return rows

    def build_llm(self, profile_id):
        if profile_id == "startup": return self.startup_llm
        settings = self.check("planners", self.get("planners", profile_id))
        return LLMClient(settings) if settings["enabled"] else None

    def build_tools(self, profile_id):
        if profile_id == "startup": return self.startup_tools
        path = self.check("tools", self.get("tools", profile_id))
        return load_tools(path, self.tools_config, self.validators_config)
