"""Tool registration; configured loading selects each standalone module."""
from copy import deepcopy
import asyncio

from app.contracts import ToolRequest, ToolResult, require
from app.retry import execute_validated, MAX_ATTEMPTS
from validators import ValidatorRegistry
from .base import RemoteSensingTool
from .classification import ClassificationTool
from .detection import DetectionTool
from .change_detection import ChangeDetectionTool
from .preprocessing import PreprocessingTool
from .time_series import TimeSeriesTool


class ToolRegistry:
    def __init__(self, tools: list[RemoteSensingTool] | None = None, *, validators=None):
        self.bindings = {}
        self.routes = {}
        self.validators = validators if validators is not None else ValidatorRegistry()
        for tool in tools if tools is not None else [ClassificationTool(), DetectionTool(), ChangeDetectionTool(), PreprocessingTool(), TimeSeriesTool()]:
            self.register(tool)

    def register(self, tool: RemoteSensingTool, *, replace: bool = False):
        require(isinstance(tool, RemoteSensingTool), "请注册 RemoteSensingTool")
        require(replace or tool.operation not in self.bindings, f"工具已注册：{tool.operation}")
        self.bindings[tool.operation] = tool

    def list(self) -> list[dict]:
        rows = [{**tool.describe(), "outputValidation": {**self.validators.describe(tool.operation), "maxAttempts": MAX_ATTEMPTS}} for tool in self.bindings.values()]
        for dataset_id, registry in self.routes.items():
            for row in registry.list():
                rows.append({**row, "id": row["id"] + "." + dataset_id,
                             "datasetIds": [dataset_id]})
        return deepcopy(rows)

    def register_route(self, dataset_id, registry):
        """A dataset-bound registry owns its operations; never fall back to mocks."""
        self.routes[dataset_id] = registry

    def supports(self, operation, dataset_ids=()):
        routes = {key for key in dataset_ids if key in self.routes}
        if routes:
            return len(dataset_ids) == 1 and operation in self.routes[next(iter(routes))].bindings
        return operation in self.bindings

    async def execute(self, request: ToolRequest, *, on_attempt=None) -> ToolResult:
        require(isinstance(request, ToolRequest), "工具输入须为 ToolRequest")
        routes = {d.id for d in request.datasets if d.id in self.routes}
        if routes:
            require(len(request.datasets) == 1 and len(routes) == 1,
                    "专用配对 patch 不支持与其他数据混合调用")
            return await self.routes[next(iter(routes))].execute(request, on_attempt=on_attempt)
        require(request.operation in self.bindings, f"工具未注册：{request.operation}", "TOOL_NOT_FOUND")
        tool = self.bindings[request.operation]
        return await asyncio.wait_for(execute_validated(tool, self.validators, request, on_attempt=on_attempt), timeout=tool.timeout_seconds)
