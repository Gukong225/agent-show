"""Planner/executor: context references -> validated skills -> typed tools."""
from __future__ import annotations

import asyncio
import re
from copy import deepcopy
from typing import Protocol
from uuid import uuid4

from .contracts import ToolRequest, json_bytes, now, parse_time, require, validate_run
from tools import validate_datasets
from .planning import compact_context, tool_catalog


def operations_in(text: str) -> list[str]:
    patterns = [("classification", r"分类|classif"), ("change_detection", r"变化检测|变化对比|地物变化|change.?detect"),
                ("time_series", r"时序|NDVI|time.?series"), ("preprocessing", r"预处理|数据处理|preprocess"),
                ("detection", r"目标检测|建筑检测|船舶检测|检测建筑|检测船舶|object.?detect")]
    matches = [(m.start(), op) for op, pattern in patterns if (m := re.search(pattern, text, re.I))]
    if not matches:
        if re.search(r"变化|change", text, re.I):
            return ["change_detection"]
        if re.search(r"检测|detect", text, re.I):
            return ["detection"]
    return [op for _, op in sorted(matches)]


class Planner(Protocol):
    id: str
    async def plan(self, context: dict) -> dict: ...


class RulePlanner:
    id = "deterministic-demo-planner"

    async def plan(self, context: dict) -> dict:
        request = context["request"]
        operation = request.get("operation")
        if not operation:
            intents = operations_in(request["prompt"])
            require(len(intents) == 1, "请明确选择一个任务类型；复杂任务请使用对话接口", "AMBIGUOUS_INTENT")
            operation = intents[0]
        ids = request.get("datasetIds", [])
        if not ids:
            ids = [d["id"] for d in context["availableDatasets"]
                   if any(alias.casefold() in request["prompt"].casefold() for alias in d.get("aliases", []))]
        if not ids and re.search(r"分类图|地物图|classification.?map",request["prompt"],re.I):
            available = {d["id"] for d in context["availableDatasets"]}
            ids = next(([key for key in s.get("datasetIds",[]) if key in available]
                        for s in context["skills"] if any(step.get("operation")=="classification_map" for step in s["steps"])), [])
        if not ids and re.search(r"沿用|同一批|上次|上一批", request["prompt"]):
            require(context["memories"], "当前会话没有可沿用的数据")
            ids = context["memories"][-1]["datasetIds"]
        if not ids:
            optical = sorted((d for d in context["availableDatasets"] if d["modality"] == "optical" and d["crs"] != "LOCAL:PATCH"), key=lambda d: parse_time(d["acquiredAt"]))
            require(optical, "没有可自动选择的光学数据")
            ids = [optical[0]["id"], optical[-1]["id"]] if operation == "change_detection" else [d["id"] for d in optical] if operation == "time_series" else [optical[-1]["id"]]
        return {"operation": operation, "datasetIds": ids}


class Agent:
    def __init__(self, *, catalog, tools, skills, store, planner=None, context_budget_bytes=24000, tool_timeout=120):
        self.catalog, self.tools, self.skills, self.store = catalog, tools, skills, store
        self.planner = planner or RulePlanner()
        self.context_budget_bytes, self.tool_timeout = context_budget_bytes, tool_timeout
        self.tasks: dict[str, asyncio.Task] = {}

    async def submit_dynamic(self, raw: dict) -> dict:
        from .dynamic import submit_dynamic
        return await submit_dynamic(self,raw)

    async def submit(self, raw: dict, *, skill_id=None) -> dict:
        request = validate_run(raw)
        session = self.store.session(request.get("sessionId"))
        context = compact_context({"request": request, "availableDatasets": [d.compact() for d in (await self.catalog.search())[:100]],
                   "tools":tool_catalog(self.tools),
                   "skills": self.skills.list(), "memories": deepcopy(session["memories"][-5:]),
                   "conversation": [{"role": m["role"], "content": m["content"][:500]} for m in session["messages"][-6:]]})
        size = len(json_bytes(context))
        require(size <= self.context_budget_bytes, "元数据上下文超出预算，请缩小目录", "CONTEXT_BUDGET_EXCEEDED")
        plan = await self.planner.plan(deepcopy(context))
        if isinstance(plan,dict) and plan.get("strategy")=="dynamic":
            return await self.submit_dynamic({**request,"datasetIds":plan["datasetIds"]})
        require(isinstance(plan, dict) and plan.get("operation") and plan.get("datasetIds"), "规划器须返回操作和数据 ID", "INVALID_PLAN")
        validate_run({"prompt": request["prompt"], "operation": plan["operation"], "datasetIds": plan["datasetIds"]})
        datasets = tuple(sorted(await self.catalog.resolve_many(plan["datasetIds"]), key=lambda d: parse_time(d.acquired_at)))
        skill = self.skills.find(plan["operation"], datasets, skill_id or plan.get("skillId"))
        if skill is None:
            require(skill_id is None and not plan.get("skillId"), "指定技能不适用于当前数据", "INVALID_LLM_PLAN")
            return await self.submit_dynamic({**request,"datasetIds":plan["datasetIds"]})
        if re.search(r"分类图|地物图|classification.?map",request["prompt"],re.I):
            require(any(s.get("operation")=="classification_map" for s in skill["steps"]),
                    "所选数据没有可制图的像素预测与空间索引，请选择 Houston 配对 patch 数据")
        require(skill["minInputs"] <= len(datasets) <= skill["maxInputs"], f"{skill['name']}输入数量不匹配")
        if skill.get("modality"):
            require(all(d.modality == skill["modality"] for d in datasets), f"{skill['name']}当前仅支持 {skill['modality']} 数据", "INCOMPATIBLE_MODALITY")
        validate_datasets(plan["operation"], datasets)
        steps = [step for step in skill["steps"] if step.get("when") != "classification_map_requested"
                 or re.search(r"分类图|地物图|classification.?map", request["prompt"], re.I)]
        for step in steps:
            if step["type"] == "tool":
                require(self.tools.supports(step["operation"], [d.id for d in datasets]), f"技能所需工具缺失：{step['operation']}")
        run = {"id": str(uuid4()), "sessionId": session["id"], "prompt": request["prompt"], "status": "queued", "createdAt": now(),
               "operation": plan["operation"], "datasetIds": [d.id for d in datasets], "planner": self.planner.id,
               "planning": {"strategy":"skill","reason":"使用技能库中已注册且适用于当前数据的固定流程","revision":0},
               "skill": {"id": skill["id"], "version": skill["version"], "name": skill["name"], "goal": skill.get("goal", "")}, "modelSelection": deepcopy(getattr(self, "model_selection", {})), "context": context, "contextBytes": size,
               "steps": [{**deepcopy(step), "status": "pending"} for step in steps], "artifacts": [], "events": []}
        self.store.state["runs"][run["id"]] = run
        self.store.save()
        task = asyncio.create_task(self.execute(run, skill, datasets), name=f"run:{run['id']}")
        self.tasks[run["id"]] = task
        task.add_done_callback(lambda _: self.tasks.pop(run["id"], None))
        return run

    def event(self, run, kind, message):
        run["events"].append({"type": kind, "message": message, "time": now()})
        self.store.save()

    async def execute(self, run, skill, datasets):
        try:
            run["status"] = "running"
            self.event(run, "plan", f"使用技能 {skill['id']}@{skill['version']}，{len(datasets)} 景数据已通过校验")
            for step in run["steps"]:
                step.update(status="running", startedAt=now())
                self.event(run, "step_start", step["title"])
                if step["type"] == "validate_inputs":
                    validate_datasets(run["operation"], datasets)
                    step["result"] = {"datasetIds": run["datasetIds"], "metadataValidated": True, "pixelQualityChecked": False}
                    step.update(status="succeeded", finishedAt=now())
                    self.event(run, "step_end", "输入元数据检查通过；未执行云量、清晰度或真实配准检查")
                    continue
                if step["type"] == "summarize":
                    require(run["artifacts"], "尚无可汇总的产物")
                    run["report"] = {"title": skill["name"], "goal": skill.get("goal", ""), "datasetIds": run["datasetIds"],
                                     "findings": [a["summary"] for a in run["artifacts"]], "artifactIds": [a["id"] for a in run["artifacts"]],
                                     "limitations": deepcopy(skill.get("limitations", [])),
                                     "synthetic": any(a["provenance"]["synthetic"] for a in run["artifacts"]) or any(d.synthetic for d in datasets)}
                    step.update(status="succeeded", finishedAt=now())
                    self.event(run, "step_end", "任务报告已汇总：数据索引、工具摘要、产物引用与限制说明")
                    continue
                self.event(run, "tool_start", f"调用 rs.{step['operation']}")
                request = ToolRequest(step["operation"], datasets, deepcopy(step.get("parameters", skill.get("parameters", {}).get(step["operation"], {}))), run["id"], tuple(self.store.get_artifact(a["id"]) for a in run["artifacts"]))
                def record_attempt(record):
                    attempts = step.setdefault("attempts", [])
                    previous = next((a for a in attempts if a["attempt"] == record["attempt"]), None)
                    if previous is None:
                        attempts.append(record)
                    else:
                        previous.update(record)
                    if record.get("validation"):
                        step["validation"] = deepcopy(record["validation"])
                    reason = "; ".join(record.get("validation", {}).get("errors", []))
                    self.event(run, "model_attempt", f"{step['title']}：第 {record['attempt']}/3 次尝试 {record['status']}" + (f"；{reason}" if reason else ""))
                result = await asyncio.wait_for(self.tools.execute(request, on_attempt=record_attempt), timeout=self.tool_timeout)
                step["validation"] = deepcopy(result.validation)
                self.event(run, "output_validation", f"{step['title']}结果校验：{result.validation['status']}")
                ref = self.store.artifact(run["id"], step["operation"], result, run["datasetIds"])
                run["artifacts"].append(ref)
                step.update(status="succeeded", artifactId=ref["id"], finishedAt=now())
                self.event(run, "tool_end", result.summary)
            run.update(status="succeeded", summary=run["artifacts"][-1]["summary"], finishedAt=now(), synthetic=any(a["provenance"]["synthetic"] for a in run["artifacts"]) or any(d.synthetic for d in datasets))
            self.store.remember(run)
            self.event(run, "complete", "任务完成，结果已保存为产物索引，会话仅记录摘要")
        except Exception as exc:
            code = "TOOL_TIMEOUT" if isinstance(exc, TimeoutError) else getattr(exc, "code", "EXECUTION_FAILED")
            message = "模型工具调用超时" if isinstance(exc, TimeoutError) else str(exc)
            run.update(status="failed", finishedAt=now(), error={"code": code, "message": message})
            if hasattr(exc, "validation"):
                run["error"]["validation"] = deepcopy(exc.validation)
            for step in run["steps"]:
                if step["status"] == "running":
                    step.update(status="failed", finishedAt=now())
                    if hasattr(exc, "validation"):
                        step["validation"] = deepcopy(exc.validation)
                        self.event(run, "output_validation", "模型结果被验证器拦截，未保存为产物")
            self.event(run, "error", message)
        self.store.save()

    async def wait_for(self, run_id):
        if task := self.tasks.get(run_id):
            await task
        return self.store.get_run(run_id)

    async def idle(self):
        while self.tasks:
            await asyncio.gather(*list(self.tasks.values()))
            await asyncio.sleep(0)
