"""Hybrid planning policy, compact capability context and executable-plan validation."""
import json
from copy import deepcopy

from .catalog import ROOT
from .contracts import DOCUMENT_OPERATIONS, ToolRequest, require, valid_id, validate_parameters
from tools.base import validate_datasets


def planning_policy():
    config = json.loads((ROOT / "config/planning.json").read_text(encoding="utf-8"))
    require(set(config) == {"schemaVersion","skillFirst","dynamicEnabled","observeAfterEachStep","maxToolSteps","maxReplans","maxPlanOutputTokens"}
            and config["schemaVersion"] == "1.0", "规划配置格式无效")
    require(config["skillFirst"] is True, "当前混合规划要求技能优先")
    require(type(config["dynamicEnabled"]) is bool and type(config["observeAfterEachStep"]) is bool, "规划开关须为布尔值")
    require(type(config["maxToolSteps"]) is int and 1 <= config["maxToolSteps"] <= 20, "规划步骤上限须为 1–20")
    require(type(config["maxReplans"]) is int and 0 <= config["maxReplans"] <= 5, "重新规划上限须为 0–5")
    require(type(config["maxPlanOutputTokens"]) is int and 512 <= config["maxPlanOutputTokens"] <= 16384, "规划输出预算须为 512–16384 token")
    return config


def compact_context(context):
    result = deepcopy(context)
    result["skills"] = [{k:v for k,v in skill.items() if k in
        {"id","name","operation","description","goal","datasetIds","modality","minInputs","maxInputs","steps"}}
        for skill in result.get("skills", [])]
    return result


def tool_catalog(registry):
    return [{"id":row["id"], "operation":row["operation"], "name":row["name"],
             "description":row["description"], "mode":row["mode"],
             "datasetIds":row.get("datasetIds"),
             "requiresDatasets":row.get("requiresDatasets",True),
             "parameters":row["inputSchema"]["properties"]["parameters"],
             "defaults":row["defaultParameters"],
             "requiresArtifacts":["classification"] if row["operation"]=="classification_map" else []}
            for row in registry.list()]


def resolve_tool(registry, tool_id, dataset_ids):
    row = next((r for r in registry.list() if r["id"] == tool_id),None)
    require(row is not None, "计划选择了未注册的工具", "INVALID_DYNAMIC_PLAN")
    require(registry.supports(row["operation"],dataset_ids), "工具不支持所选数据", "INVALID_DYNAMIC_PLAN")
    routed = any(key in registry.routes for key in dataset_ids)
    require((not routed and not row.get("datasetIds")) or
            (routed and set(dataset_ids) <= set(row.get("datasetIds") or [])),
            "数据专用工具不匹配，禁止用其他模型代替", "INVALID_DYNAMIC_PLAN")
    binding = registry.routes[dataset_ids[0]] if routed else registry
    return binding.bindings[row["operation"]]


async def validate_plan(raw, agent, scope_ids, *, completed=(), remaining=None):
    """Only registered tools, typed parameters, scoped data and earlier dependencies."""
    policy = planning_policy()
    require(isinstance(raw,dict) and set(raw)=={"goal","reason","steps"}, "动态计划字段须为 goal/reason/steps", "INVALID_DYNAMIC_PLAN")
    require(all(isinstance(raw.get(k),str) and 0 < len(raw[k]) <= 2000 for k in ("goal","reason")), "动态计划须说明目标与依据", "INVALID_DYNAMIC_PLAN")
    rows=raw["steps"]
    limit=policy["maxToolSteps"] if remaining is None else remaining
    require(isinstance(rows,list) and 1 <= len(rows) <= limit, "动态计划超出可执行步骤数", "INVALID_DYNAMIC_PLAN")
    previous={s["id"]:s for s in completed}
    normalized=[]
    for row in rows:
        require(isinstance(row,dict) and set(row)=={"id","title","toolId","datasetIds","parameters","dependsOn"}, "动态步骤字段无效", "INVALID_DYNAMIC_PLAN")
        require(valid_id(row["id"]) and row["id"] not in previous, "步骤 ID 无效或重复", "INVALID_DYNAMIC_PLAN")
        require(isinstance(row["title"],str) and 0 < len(row["title"]) <= 160, "步骤标题无效", "INVALID_DYNAMIC_PLAN")
        ids=row["datasetIds"]
        require(isinstance(ids,list) and all(valid_id(x) for x in ids) and len(set(ids))==len(ids)
                and set(ids)<=set(scope_ids), "步骤选择了范围外或重复的数据", "INVALID_DYNAMIC_PLAN")
        deps=row["dependsOn"]
        require(isinstance(deps,list) and all(isinstance(d,str) and d in previous for d in deps)
                and len(set(deps))==len(deps), "依赖须引用之前的步骤，禁止循环或前向引用", "INVALID_DYNAMIC_PLAN")
        tool=resolve_tool(agent.tools,row["toolId"],ids)
        datasets=tuple(await agent.catalog.resolve_many(ids))
        validate_datasets(tool.operation,datasets)
        params=validate_parameters(tool.operation,{**tool.default_parameters,**row["parameters"]}) if isinstance(row["parameters"],dict) else None
        require(params is not None, "步骤 parameters 须为对象", "INVALID_DYNAMIC_PLAN")
        if tool.operation!="classification_map":
            tool.prepare(ToolRequest(tool.operation,datasets,params))
        if tool.operation=="classification_map":
            require(any(previous[d]["operation"]=="classification" and previous[d]["datasetIds"]==ids for d in deps),
                    "分类图必须直接依赖同一数据的分类步骤", "INVALID_DYNAMIC_PLAN")
        for dep in deps:
            source=previous[dep]
            compatible=(True if tool.operation in DOCUMENT_OPERATIONS else
                        bool(set(source["datasetIds"]) & set(ids)) if source["operation"]=="preprocessing"
                        else set(source["datasetIds"]) <= set(ids))
            require(compatible, "上游数据与本步骤不一致", "INVALID_DYNAMIC_PLAN")
        step={**deepcopy(row),"parameters":params,"operation":tool.operation,"type":"tool","status":"pending"}
        previous[step["id"]]=step
        normalized.append(step)
    return {"goal":raw["goal"],"reason":raw["reason"],"steps":normalized}
