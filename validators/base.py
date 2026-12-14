"""Shared validator contract and a failure carrying structured audit details."""
from typing import Protocol

from app.contracts import AppError, ToolRequest, ToolResult


class ResultValidator(Protocol):
    id: str
    operation: str
    def validate(self, request: ToolRequest, result: ToolResult, parameters: dict) -> dict: ...


class OutputValidationError(AppError):
    def __init__(self, report: dict):
        super().__init__("模型结果校验失败：" + "; ".join(report["errors"]), status=422, code="OUTPUT_VALIDATION_FAILED")
        self.validation = report


class ValidationCircuitOpen(OutputValidationError):
    def __init__(self, report: dict):
        super().__init__(report)
        self.code = "VALIDATION_CIRCUIT_OPEN"
        self.args = (f"连续 {report['attemptCount']} 次结果校验失败，已熔断停止。最后原因：" + "; ".join(report["errors"]),)
