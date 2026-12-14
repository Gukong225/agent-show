"""Persisted multi-turn dialogue and sequential workflows; deterministic demo routing."""
from __future__ import annotations

import asyncio
import re
from uuid import uuid4
from copy import deepcopy

from .agent import operations_in
from .contracts import AppError, NAMES, now, require, validate_run
from .planning import compact_context, tool_catalog, planning_policy
from .capabilities import describe_tools, is_tool_question


class ChatService:
    def __init__(self, *, agent, store, catalog, llm_planner=None):
        self.agent, self.store, self.catalog = agent, store, catalog
        self.llm_planner = llm_planner
        self.busy: set[str] = set()
        self.tasks: set[asyncio.Task] = set()

    def message(self, session, role, content, **extra):
        message = {"id": str(uuid4()), "role": role, "content": content, "createdAt": now(), "modelSelection": deepcopy(getattr(self.agent, "model_selection", {})), **extra}
        session["messages"].append(message)
        self.store.save()
        return message

    def select_datasets(self, text, records):
        mentioned = [d.id for d in records if d.id in text]
        if mentioned:
            return mentioned
        aliases = [d.id for d in records if any(alias.casefold() in text.casefold() for alias in d.aliases)]
        if aliases:
            return aliases
        seasons = [{"春季": "04", "夏季": "07", "秋季": "10"}[s] for s in re.findall(r"春季|夏季|秋季", text)]
        modality = "sar" if re.search(r"SAR|雷达", text, re.I) else "optical" if seasons or re.search(r"光学|多光谱", text) else None
        if not seasons and not modality and not re.search(r"全部|所有", text):
            return []
        return [d.id for d in records if (not modality or d.modality == modality) and (not seasons or d.acquired_at[5:7] in seasons)
                and (not modality or d.crs != "LOCAL:PATCH")]

    async def send(self, raw):
        require(isinstance(raw, dict) and set(raw) <= {"message", "datasetIds", "sessionId"}, "对话请求无效或含未知字段")
        request = validate_run({"prompt": raw.get("message"), **{k: v for k, v in raw.items() if k != "message"}})
        session = self.store.session(request.get("sessionId"))
        if session["id"] in self.busy:
            raise AppError("当前会话正在分析，请等待完成后继续", 409, "SESSION_BUSY")
        self.busy.add(session["id"])
        background = False
        try:
            records = await self.catalog.search()
            if request.get("datasetIds"):
                await self.catalog.resolve_many(request["datasetIds"])
            text = request["prompt"]
            self.message(session, "user", text, datasetIds=request.get("datasetIds", []))

            if is_tool_question(text):
                self.message(session,"assistant",describe_tools(self.agent.tools),kind="tools",status="completed",
                             tools=self.agent.tools.list(),suggestions=["列出文档工作区中的文件", "创建一个 demo.md 文档，内容为：# 遥感分析笔记"])
                return {"sessionId":session["id"],"session":session}

            if self.llm_planner is not None:
                answer = self.message(session, "assistant", "正在理解需求并规划任务…", kind="task", status="running", runIds=[])
                context = {"request": request, "availableDatasets": [d.compact() for d in records[:100]],
                           "skills": self.agent.skills.list(), "tools":tool_catalog(self.agent.tools), "policy":planning_policy(), "memories": deepcopy(session["memories"][-5:]),
                           "conversation": [{"role": m["role"], "content": m["content"][:500]} for m in session["messages"][:-1][-6:]],
                           "pendingIntent": deepcopy(session.get("pendingIntent", {}))}
                task = asyncio.create_task(self.execute_llm(session, answer, context), name=f"llm-chat:{session['id']}")
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
                background = True
                return {"sessionId": session["id"], "session": session}

            def reply(content, **extra):
                self.message(session, "assistant", content, status="completed", **extra)
                return {"sessionId": session["id"], "session": session}

            if re.search(r"解释|总结|上次.*结果|结果.*(如何|什么|怎样)|为什么", text) and not re.search(r"再做|执行|运行|开始", text):
                memories = session["memories"][-5:]
                if not memories:
                    return reply("这个会话还没有完成的分析。可以先让我做分类、检测、变化检测或时序分析。", suggestions=["对秋季影像做地物分类"])
                summaries = "\n".join(f"• {NAMES[m['operation']]}：{m['summary']}" for m in memories)
                synthetic = any(self.store.get_run(m["runId"]).get("synthetic", True) for m in memories)
                note = "演示数值来自合成数据，不能据此判断真实变化。" if synthetic else "以上内容来自已完成工具的结果摘要。"
                return reply(f"最近的分析结果如下：\n{summaries}\n\n{note}", kind="summary", runIds=[m["runId"] for m in memories])

            operations = operations_in(text)
            ids = request.get("datasetIds") or self.select_datasets(text, records)
            if re.search(r"有哪些|列出|查找|查询|检索|搜索|可用", text) and re.search(r"数据|影像|图像", text) and not operations:
                found = [d for d in records if not ids or d.id in ids]
                return reply(f"找到 {len(found)} 项数据，其中 {sum(not d.synthetic for d in found)} 项为真实数据索引。选择数据后，告诉我要进行哪种分析。", kind="catalog", datasets=[d.compact() for d in found], suggestions=["对 Houston 高光谱和 LiDAR 做分类", "对秋季光学影像做地物分类", "对春季和秋季影像做变化检测"])
            if re.search(r"你好|您好|你能|你的能力|有哪些能力|支持什么|如何使用|怎么用|技能库", text) and not operations:
                return reply("我可以检索多源遥感数据，并调用地物分类、目标检测、变化检测、数据预处理与 NDVI 时序分析。\n可以直接描述目标，或者先选择数据。执行步骤、结果和产物会显示在对话中。", suggestions=["有哪些可用的遥感数据？", "先对秋季影像做分类，再做目标检测"])
            if not operations:
                operations = session.get("pendingIntent", {}).get("operations", [])
            if not operations:
                return reply("你希望进行哪种分析？请说明任务类型和时相，例如“比较春季和秋季的地物变化”。", kind="clarification", suggestions=["对秋季影像做地物分类", "对秋季影像做目标检测", "对全部光学影像做 NDVI 时序分析"])
            ids = ids or session.get("pendingIntent", {}).get("datasetIds", [])
            if not ids and re.search(r"沿用|上次|同一批|上一批|继续|再做|这批|这些影像", text):
                if not session["memories"]:
                    return reply("当前会话没有可沿用的数据，请先指定影像。", kind="clarification", suggestions=["有哪些可用的遥感数据？"])
                ids = session["memories"][-1]["datasetIds"]
            session.pop("pendingIntent", None)
            plan = " → ".join(NAMES[op] for op in operations)
            answer = self.message(session, "assistant", f"我将进行{plan}。{'使用指定影像。' if ids else '按任务要求选择示例影像。'}\n正在检查数据并调用工具…", kind="task", status="running", runIds=[], operations=operations)
            task = asyncio.create_task(self.execute(session, answer, operations, ids, text), name=f"chat:{session['id']}")
            self.tasks.add(task)
            task.add_done_callback(lambda task: self.tasks.discard(task))
            background = True
            return {"sessionId": session["id"], "session": session}
        finally:
            if not background:
                self.busy.discard(session["id"])

    async def execute_llm(self, session, answer, context):
        try:
            decision = await self.llm_planner.decide(context)
            if decision["kind"] == "reply":
                answer.update(status="completed", kind="summary", content=decision["reply"])
                return
            if decision["kind"] == "dynamic":
                answer.update(content="技能库没有完整匹配的流程，正在生成开放工具计划…",planningStrategy="dynamic")
                self.store.save()
                run=await self.agent.submit_dynamic({"prompt":context["request"]["prompt"],"datasetIds":decision["datasetIds"],"sessionId":session["id"]})
                answer["runIds"].append(run["id"])
                self.store.save()
                await self.agent.wait_for(run["id"])
                if run["status"]!="succeeded":
                    raise AppError(run["error"]["message"],code=run["error"]["code"])
                answer.update(status="completed",content="开放计划执行完成。\n"+run["summary"],suggestions=["总结上次的分析结果"])
                return
            operations, ids = decision["operations"], decision["datasetIds"]
            answer.update(content="正在执行：" + " → ".join(NAMES[op] for op in operations), operations=operations)
            session.pop("pendingIntent", None)
            self.store.save()
            answer["planningStrategy"]="skill"
            await self.execute(session, answer, operations, ids, context["request"]["prompt"],skill_id=decision.get("skillId"))
        except Exception as exc:
            answer.update(status="failed", content=f"大模型规划未完成：{exc}", error={"code": getattr(exc, "code", "LLM_EXECUTION_FAILED")})
        finally:
            self.busy.discard(session["id"])
            self.store.save()

    async def execute(self, session, answer, operations, ids, text, *, skill_id=None):
        completed = []
        try:
            for operation in operations:
                run = await self.agent.submit({"prompt": text, "operation": operation, "datasetIds": ids, "sessionId": session["id"]},skill_id=skill_id)
                answer["runIds"].append(run["id"])
                self.store.save()
                await self.agent.wait_for(run["id"])
                if run["status"] == "failed":
                    raise AppError(run["error"]["message"], code=run["error"]["code"])
                completed.append(run)
            summary = "\n".join(f"• {NAMES[r['operation']]}：{r['summary']}" for r in completed)
            answer.update(status="completed", content=f"分析已完成。\n{summary}\n\n可展开执行记录、查看产物，或继续让我解释结果、沿用数据进行下一项分析。", suggestions=["总结上次的分析结果", "有哪些可用的遥感数据？"])
            if self.llm_planner is not None:
                try:
                    explanation = await self.llm_planner.summarize(completed)
                    answer["content"] = "分析已完成。\n" + explanation
                except Exception as exc:
                    answer["content"] += f"\n大模型解释未完成：{exc}。以上为工具原始摘要。"
                    answer["explanationError"] = {"code": getattr(exc, "code", "LLM_EXECUTION_FAILED")}
        except Exception as exc:
            prefix = "已完成 " + "、".join(NAMES[r["operation"]] for r in completed) + "。\n" if completed else ""
            answer.update(status="failed", kind="clarification", content=f"{prefix}暂时无法继续：{exc}\n请补充或调整数据，我会保留尚未完成的分析目标。", error={"code": getattr(exc, "code", "CHAT_EXECUTION_FAILED")}, suggestions=["有哪些可用的遥感数据？"])
            session["pendingIntent"] = {"operations": operations[len(completed):], "datasetIds": ids}
        finally:
            self.busy.discard(session["id"])
            self.store.save()

    async def idle(self):
        while self.tasks:
            await asyncio.gather(*list(self.tasks))
            # Python 3.12 may complete gather synchronously for done tasks. Yield
            # so their removal callbacks run before checking the set again.
            await asyncio.sleep(0)
