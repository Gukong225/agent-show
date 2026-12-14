"""Execute validated open plans; observe results and revise only unexecuted steps."""
import asyncio
from copy import deepcopy
from uuid import uuid4

from .contracts import AppError, ToolRequest, json_bytes, now, require, validate_run
from .planning import compact_context, planning_policy, tool_catalog, validate_plan


async def submit_dynamic(agent, raw):
    request=validate_run(raw)
    policy=planning_policy()
    require(policy["dynamicEnabled"], "开放规划已关闭", "DYNAMIC_PLANNING_DISABLED")
    require(callable(getattr(agent.planner,"plan_tools",None)), "开放规划需要启用大模型；当前仍可执行已有固定技能", "DYNAMIC_PLANNER_REQUIRED")
    ids=request.get("datasetIds",[])
    session=agent.store.session(request.get("sessionId"))
    records=await agent.catalog.resolve_many(ids)
    context=compact_context({"request":request,"availableDatasets":[d.compact() for d in records],
                             "skills":agent.skills.list(),"tools":tool_catalog(agent.tools),
                             "memories":deepcopy(session["memories"][-3:]),"policy":policy})
    require(len(json_bytes(context)) <= agent.context_budget_bytes, "动态规划上下文超出预算", "CONTEXT_BUDGET_EXCEEDED")
    planned=await agent.planner.plan_tools(deepcopy(context))
    plan=await validate_plan(planned,agent,ids)
    require(not request.get("operation") or any(s["operation"]==request["operation"] for s in plan["steps"]),
            "开放计划遗漏了用户指定的操作", "INVALID_DYNAMIC_PLAN")
    run={"id":str(uuid4()),"sessionId":session["id"],"prompt":request["prompt"],"status":"queued","createdAt":now(),
         "operation":plan["steps"][-1]["operation"],"datasetIds":list(dict.fromkeys(key for s in plan["steps"] for key in s["datasetIds"])),"scopeDatasetIds":ids,"planner":agent.planner.id,
         "requestedOperation":request.get("operation"),
         "skill":{"id":"dynamic-plan","version":"1.0","name":"开放工具规划","goal":plan["goal"]},
         "planning":{"strategy":"dynamic","reason":plan["reason"],"revision":0,"history":[],"policy":policy},
         "modelSelection":deepcopy(getattr(agent,"model_selection",{})),"context":context,"contextBytes":len(json_bytes(context)),
         "steps":plan["steps"],"artifacts":[],"events":[]}
    agent.store.state["runs"][run["id"]]=run
    agent.store.save()
    task=asyncio.create_task(execute_dynamic(agent,run,context),name="dynamic:"+run["id"])
    agent.tasks[run["id"]]=task
    task.add_done_callback(lambda _:agent.tasks.pop(run["id"],None))
    return run


async def execute_dynamic(agent,run,context):
    policy=run["planning"]["policy"]
    completed=[]
    try:
        run["status"]="running"
        agent.event(run,"dynamic_plan",run["planning"]["reason"])
        while len(completed)<len(run["steps"]):
            require(len(completed)<policy["maxToolSteps"], "开放流程达到工具步骤上限", "DYNAMIC_STEP_LIMIT")
            step=run["steps"][len(completed)]
            step.update(status="running",startedAt=now())
            agent.event(run,"step_start",step["title"])
            datasets=tuple(await agent.catalog.resolve_many(step["datasetIds"]))
            dependencies=[s for s in completed if s["id"] in step["dependsOn"]]
            upstream=[]
            for dependency in dependencies:
                artifact=agent.store.get_artifact(dependency["artifactId"])
                if artifact["operation"]=="preprocessing":
                    artifact["payload"]["outputs"]=[item for item in artifact["payload"].get("outputs",[]) if item.get("datasetId") in step["datasetIds"]]
                upstream.append(artifact)
            upstream=tuple(upstream)
            def record_attempt(record):
                attempts=step.setdefault("attempts",[])
                old=next((a for a in attempts if a["attempt"]==record["attempt"]),None)
                if old is None: attempts.append(deepcopy(record))
                else: old.update(deepcopy(record))
                agent.event(run,"model_attempt",step["title"]+"：第 %s/3 次 %s"%(record["attempt"],record["status"]))
            result=await asyncio.wait_for(agent.tools.execute(ToolRequest(step["operation"],datasets,step["parameters"],run["id"],upstream),on_attempt=record_attempt),timeout=agent.tool_timeout)
            ref=agent.store.artifact(run["id"],step["operation"],result,step["datasetIds"])
            run["artifacts"].append(ref)
            step.update(status="succeeded",finishedAt=now(),artifactId=ref["id"],validation=deepcopy(result.validation))
            completed.append(step)
            agent.event(run,"tool_end",result.summary)
            if not policy["observeAfterEachStep"]:
                continue
            observation={"goal":run["skill"]["goal"],"completed":[{"id":s["id"],"operation":s["operation"],"datasetIds":s["datasetIds"],
                "summary":agent.store.get_artifact(s["artifactId"])["summary"],
                "synthetic":agent.store.get_artifact(s["artifactId"])["provenance"]["synthetic"],
                "validation":s["validation"]["status"]} for s in completed],
                "pending":[{k:v for k,v in s.items() if k not in ("status","type")} for s in run["steps"][len(completed):]],
                "remainingReplans":policy["maxReplans"]-run["planning"]["revision"]}
            decision=await agent.planner.observe_tools(deepcopy(context),observation)
            require(isinstance(decision,dict) and set(decision)<={"action","reason","plan"}
                    and decision.get("action") in ("continue","replan","stop") and isinstance(decision.get("reason"),str),
                    "观察决策格式无效", "INVALID_DYNAMIC_PLAN")
            run["planning"]["history"].append({"afterStep":step["id"],**deepcopy(decision)})
            agent.event(run,"plan_observation",decision["reason"])
            if decision["action"]=="stop":
                raise AppError("开放规划停止："+decision["reason"],code="DYNAMIC_PLANNER_STOPPED")
            if decision["action"]=="replan":
                require(run["planning"]["revision"]<policy["maxReplans"], "已达到重新规划上限", "DYNAMIC_REPLAN_LIMIT")
                revised=await validate_plan(decision.get("plan"),agent,run["scopeDatasetIds"],completed=completed,remaining=policy["maxToolSteps"]-len(completed))
                require(revised["goal"]==run["skill"]["goal"], "重新规划不能改写原目标", "INVALID_DYNAMIC_PLAN")
                require(not run.get("requestedOperation") or any(s["operation"]==run["requestedOperation"] for s in completed+revised["steps"]),
                        "重新规划遗漏了用户指定的操作", "INVALID_DYNAMIC_PLAN")
                run["planning"]["history"][-1]["previousPending"]=deepcopy(run["steps"][len(completed):])
                run["planning"]["revision"]+=1
                run["steps"]=completed+revised["steps"]
                run["datasetIds"]=list(dict.fromkeys(key for s in run["steps"] for key in s["datasetIds"]))
                agent.event(run,"dynamic_replan","保留已完成结果，更新剩余步骤："+revised["reason"])
        run["report"]={"title":"开放工具规划报告","goal":run["skill"]["goal"],"datasetIds":run["datasetIds"],
                       "findings":[a["summary"] for a in run["artifacts"]],"artifactIds":[a["id"] for a in run["artifacts"]],
                       "limitations":["仅组合已注册工具；模拟工具结果保持模拟标记。"],
                       "synthetic":any(a["provenance"]["synthetic"] for a in run["artifacts"])}
        run.update(status="succeeded",finishedAt=now(),summary="；".join(a["summary"] for a in run["artifacts"])[-2000:],
                   synthetic=run["report"]["synthetic"] or any(d.synthetic for d in await agent.catalog.resolve_many(run["datasetIds"])))
        agent.store.remember(run)
        agent.event(run,"complete","开放计划执行完成")
    except Exception as exc:
        run.update(status="failed",finishedAt=now(),error={"code":getattr(exc,"code","TOOL_TIMEOUT" if isinstance(exc,TimeoutError) else "DYNAMIC_EXECUTION_FAILED"),"message":str(exc)})
        if hasattr(exc,"validation"):run["error"]["validation"]=deepcopy(exc.validation)
        for step in run["steps"]:
            if step["status"]=="running":step.update(status="failed",finishedAt=now())
        agent.event(run,"error",str(exc))
    agent.store.save()
