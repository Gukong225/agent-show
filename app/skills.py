"""Load one workflow per skills/*.json; explicit files/directories may override it."""
import json
from copy import deepcopy
from pathlib import Path

from .catalog import ROOT
from .contracts import AppError, OPERATIONS, require, validate_parameters


class SkillRegistry:
    def __init__(self, skills: list[dict] | None = None, *, path: str | Path | None = None):
        require(not (skills is not None and path is not None), "技能对象与路径不能同时提供")
        self.skills = {}
        records = skills if skills is not None else self.load_files(path or ROOT / "skills")
        require(isinstance(records, list), "技能配置须为列表")
        for skill in records:
            self.register(skill)

    @staticmethod
    def load_files(path: str | Path) -> list[dict]:
        path = Path(path).resolve()
        require(path.exists(), f"技能路径不存在：{path}")
        files = sorted(p for p in path.glob("*.json") if not p.name.endswith(".example.json")) if path.is_dir() else [path]
        require(files, f"技能目录中没有启用的 JSON 文件：{path}")
        records = []
        for filename in files:
            try:
                value = json.loads(filename.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise AppError(f"无法读取技能文件：{filename.name}", code="INVALID_SKILL_FILE") from exc
            # A directory is one skill per file. Explicit legacy list files remain supported.
            require(isinstance(value, dict) or path.is_file() and isinstance(value, list), f"技能文件须为单个 JSON 对象：{filename.name}")
            records.extend([value] if isinstance(value, dict) else value)
        return records

    def register(self, skill: dict):
        require(isinstance(skill, dict), "技能须为对象")
        require(isinstance(skill.get("parameters", {}), dict), "技能 parameters 须为对象")
        require(type(skill.get("priority", 0)) is int, "技能 priority 须为整数")
        require(skill.get("id") and skill["id"] not in self.skills, "技能 ID 缺失或重复")
        require(skill.get("operation") in OPERATIONS, "技能操作不支持")
        steps = skill.get("steps")
        require(isinstance(steps, list) and steps, "技能须包含顺序步骤")
        normalized = []
        for index, raw in enumerate(steps):
            step = {"id": f"step-{index + 1}", "type": "tool", "operation": raw, "title": raw} if isinstance(raw, str) else deepcopy(raw)
            require(isinstance(step, dict) and step.get("type") in ("validate_inputs", "tool", "summarize"), "不支持的技能步骤类型")
            require(step.get("when") in (None, "classification_map_requested"), "不支持的技能步骤条件")
            require(isinstance(step.get("id"), str) and step["id"] and isinstance(step.get("title"), str) and step["title"], "步骤须有 id 和 title")
            require(step["id"] not in [s["id"] for s in normalized], "步骤 ID 重复")
            if step["type"] == "tool":
                require(step.get("operation") in OPERATIONS, "技能工具操作不支持")
                validate_parameters(step["operation"], step.get("parameters", skill.get("parameters", {}).get(step["operation"], {})))
            normalized.append(step)
        require(1 <= skill.get("minInputs", 0) <= skill.get("maxInputs", 0) <= 20, "技能输入数量无效")
        operations = [s["operation"] for s in normalized if s["type"] == "tool"]
        require(skill["operation"] in operations, "技能必须调用其目标操作的工具")
        require(set(skill.get("parameters", {})) <= set(operations), "技能参数须按步骤操作名分组")
        require(skill.get("failurePolicy", "stop") == "stop", "当前仅支持失败即停止")
        self.skills[skill["id"]] = {**deepcopy(skill), "steps": normalized}

    def list(self):
        return deepcopy(list(self.skills.values()))

    def find(self, operation: str, datasets=(), skill_id=None):
        ids = {d.id for d in datasets}
        match = next((s for s in sorted(self.list(), key=lambda s: s.get("priority", 0), reverse=True)
                      if s["operation"] == operation and
                      (skill_id is None or s["id"] == skill_id) and
                      (not s.get("datasetIds") or ids and ids <= set(s["datasetIds"]))), None)
        return match

    def for_operation(self, operation: str, datasets=(), skill_id=None):
        match=self.find(operation,datasets,skill_id)
        require(match, f"没有可用技能：{operation}")
        return match
