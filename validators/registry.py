"""Load switches/constraints and gate tool results before they become artifacts."""
import json
from pathlib import Path

from app.contracts import AppError, require
from .base import OutputValidationError
from .detection import DetectionValidator
from .classification import ClassificationValidator
from .classification_map import ClassificationMapValidator

VALIDATORS = {"detection": DetectionValidator, "classification": ClassificationValidator, "classification_map": ClassificationMapValidator}


class ValidatorRegistry:
    def __init__(self, path=None):
        path = Path(path) if path is not None else Path(__file__).resolve().parent.parent / "config/validators.json"
        try:
            config = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise AppError(f"无法读取验证器配置：{path}", code="INVALID_CONFIGURATION") from exc
        require(isinstance(config, dict) and set(config) == {"schemaVersion", "enabled", "validators"} and config["schemaVersion"] == "1.0", "验证器配置格式无效")
        require(type(config["enabled"]) is bool and isinstance(config["validators"], list), "验证器开关或列表无效")
        self.enabled, self.bindings = config["enabled"], {}
        for row in config["validators"]:
            require(isinstance(row, dict) and set(row) == {"operation", "enabled", "constraints"}, "验证器字段无效")
            operation = row["operation"]
            require(isinstance(operation, str) and operation in VALIDATORS and operation not in self.bindings, "验证器操作不支持或重复")
            require(type(row["enabled"]) is bool, "单项验证器 enabled 须为布尔值")
            self.bindings[operation] = (row["enabled"], VALIDATORS[operation](row["constraints"]))

    def describe(self, operation):
        binding = self.bindings.get(operation)
        return {"enabled": self.enabled and bool(binding and binding[0]), "configured": binding is not None}

    def validate(self, request, result, parameters):
        binding = self.bindings.get(request.operation)
        if not self.enabled or not binding or not binding[0]:
            reason = "global_disabled" if not self.enabled else "not_configured" if not binding else "validator_disabled"
            return {"status": "skipped", "reason": reason, "errors": []}
        report = binding[1].validate(request, result, parameters)
        if report["status"] == "failed":
            raise OutputValidationError(report)
        return report
