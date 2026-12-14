"""Composition root and transport-neutral API routes, all on one asyncio loop."""
import asyncio
import re
import sys
from copy import deepcopy
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from .agent import Agent
from .catalog import DataCatalog, ROOT
from .chat import ChatService
from .contracts import AppError, ToolRequest, public_schemas, require, validate_run
from .skills import SkillRegistry
from .store import Store
from .configuration import load_tools, load_llm
from .llm import LLMPlanner
from .model_profiles import ModelProfiles
from .integrations import install_integrations
from .planning import planning_policy
from . import __version__


class Application:
    def __init__(self, *, data_dir=None, catalog=None, tools=None, skills=None, planner=None, tool_timeout=120,
                 models_config=None, tools_config=None, skills_config=None, validators_config=None, profiles_config=None):
        require(not (tools is not None and (models_config or tools_config or validators_config)), "tools 注入不能同时指定模型/工具/验证器配置")
        require(not (skills is not None and skills_config), "skills 注入不能同时指定技能配置")
        self.store = Store(data_dir if data_dir is not None else ROOT / ".runtime")
        self.catalog = catalog or DataCatalog()
        self.tools = tools if tools is not None else load_tools(models_config, tools_config, validators_config)
        install_integrations(self.tools)
        self.skills = skills if skills is not None else SkillRegistry(path=skills_config)
        for skill in self.skills.list():
            require(all(self.tools.supports(step["operation"], skill.get("datasetIds", [])) for step in skill["steps"] if step["type"] == "tool"), f"技能 {skill['id']} 所需工具未配置")
        self.llm = load_llm(models_config)
        require(not (planner is not None and self.llm is not None), "自定义 planner 与启用 llm 不能同时提供")
        llm_planner = LLMPlanner(self.llm) if self.llm else None
        self.agent = Agent(catalog=self.catalog, tools=self.tools, skills=self.skills, store=self.store, planner=planner or llm_planner, tool_timeout=tool_timeout)
        self.chat = ChatService(agent=self.agent, store=self.store, catalog=self.catalog, llm_planner=llm_planner)
        self._startup_planner = self.agent.planner
        self.profiles = ModelProfiles(startup_llm=self.llm, startup_tools=self.tools, path=profiles_config, tools_config=tools_config, validators_config=validators_config)
        self._switch_lock = asyncio.Lock()
        self._runtimes = [(self.agent, self.chat)]
        self.selection = {"plannerId": "startup", "toolsId": "startup"}
        self.selection_notice = None
        self.agent.model_selection = deepcopy(self.selection)
        saved = self.store.state.get("modelSelection")
        if saved:
            try:
                self._install_selection(saved["plannerId"], saved["toolsId"], self.profiles.build_llm(saved["plannerId"]), self.profiles.build_tools(saved["toolsId"]), persist=False)
            except (AppError, KeyError) as exc:
                self.selection_notice = f"上次模型方案未能恢复，当前使用启动配置：{exc}"

    def _install_selection(self, planner_id, tools_id, llm, tools, *, persist=True):
        install_integrations(tools)
        for skill in self.skills.list():
            require(all(tools.supports(s["operation"], skill.get("datasetIds", [])) for s in skill["steps"] if s["type"] == "tool"), "所选模型组合缺少技能所需工具")
        llm_planner = LLMPlanner(llm) if llm else None
        planner = self._startup_planner if planner_id == "startup" else None
        agent = Agent(catalog=self.catalog, tools=tools, skills=self.skills, store=self.store, planner=llm_planner or planner, tool_timeout=self.agent.tool_timeout)
        selection = {"plannerId": planner_id, "toolsId": tools_id}
        agent.model_selection = deepcopy(selection)
        chat = ChatService(agent=agent, store=self.store, catalog=self.catalog, llm_planner=llm_planner)
        # Existing tasks retain their old Agent/ChatService and model references.
        runtimes = [(a, c) for a, c in self._runtimes if a.tasks or c.tasks or c.busy] + [(agent, chat)]
        if persist:
            previous = self.store.state.get("modelSelection")
            self.store.state["modelSelection"] = deepcopy(selection)
            try:
                self.store.save()
            except Exception:
                if previous is None:
                    self.store.state.pop("modelSelection", None)
                else:
                    self.store.state["modelSelection"] = previous
                raise
        self._runtimes = runtimes
        self.agent, self.chat, self.llm, self.tools, self.selection = agent, chat, llm, tools, selection
        self.selection_notice = None

    def model_options(self):
        return {"selection": deepcopy(self.selection), "planners": self.profiles.list("planners"), "tools": self.profiles.list("tools"),
                "notice": self.selection_notice, "scope": "服务全局；仅影响新提交的任务，正在执行的任务使用原方案"}

    async def switch_models(self, body):
        require(isinstance(body, dict) and set(body) == {"plannerId", "toolsId"}, "模型切换仅接受 plannerId 和 toolsId")
        async with self._switch_lock:
            self.profiles.reload_if_changed()
            def build():
                return self.profiles.build_llm(body["plannerId"]), self.profiles.build_tools(body["toolsId"])
            llm, tools = await asyncio.to_thread(build)
            self._install_selection(body["plannerId"], body["toolsId"], llm, tools)
        return self.model_options()

    async def route(self, method: str, target: str, body=None) -> tuple[int, object, dict]:
        url = urlsplit(target)
        path = url.path
        if method == "GET":
            if path == "/api/planning":
                return 200, {**planning_policy(),"dynamicPlannerReady":callable(getattr(self.agent.planner,"plan_tools",None))}, {}
            if path == "/api/models":
                self.profiles.reload_if_changed()
                return 200, self.model_options(), {}
            if path == "/api/health":
                return 200, {"status": "ok", "interfaceVersion": "1.0", "planner": self.agent.planner.id, "demo": any(t.model.mode == "mock" for t in self.tools.bindings.values()), "llm": {"enabled": self.llm is not None, "model": self.llm.model if self.llm else None}, "runtime": f"Python {sys.version.split()[0]}", "implementationVersion": __version__}, {}
            if path == "/api/schema":
                schema = public_schemas()
                schema["tools"] = self.tools.list()
                return 200, schema, {}
            if path == "/api/tools":
                return 200, self.tools.list(), {}
            if path == "/api/skills":
                return 200, self.skills.list(), {}
            if path == "/api/datasets":
                values = parse_qs(url.query, keep_blank_values=True)
                require(all(len(v) == 1 for v in values.values()), "检索参数不得重复")
                query = {k: v[0] for k, v in values.items()}
                if "bbox" in query:
                    try:
                        query["bbox"] = [float(x) for x in query["bbox"].split(",")]
                    except ValueError as exc:
                        raise AppError("bbox 须为数字") from exc
                return 200, {"datasets": [d.to_dict() for d in await self.catalog.search(query)], "connectors": [{"id": c.id, "mode": c.mode} for c in self.catalog.connectors]}, {}
            if path == "/api/runs":
                return 200, [{k: v for k, v in r.items() if k not in ("context", "events")} for r in list(self.store.state["runs"].values())[-30:][::-1]], {}
            if path == "/api/sessions":
                sessions = [s for s in self.store.state["sessions"].values() if s["messages"]]
                return 200, [{"id": s["id"], "title": next((m["content"][:36] for m in s["messages"] if m["role"] == "user"), "新对话"), "createdAt": s["createdAt"], "busy": any(s["id"] in c.busy for _, c in self._runtimes)} for s in reversed(sessions)], {}
            image_match = re.fullmatch(r"/api/artifacts/([a-zA-Z0-9_-]{1,80})/image.png", path)
            document_match = re.fullmatch(r"/api/artifacts/([a-zA-Z0-9_-]{1,80})/document", path)
            if document_match:
                from urllib.parse import quote
                artifact=self.store.get_artifact(document_match[1])
                require(artifact["operation"] in ("document_create","document_edit","document_read"), "该产物没有文档")
                tool=self.tools.bindings.get(artifact["operation"])
                require(tool is not None,"文档工具不可用")
                data=tool.workspace.read_snapshot(artifact["payload"]["snapshotId"])
                filename=quote(artifact["payload"]["path"].rsplit("/",1)[-1],safe="")
                return 200,data,{"Content-Type":"text/plain; charset=utf-8","Content-Disposition":"attachment; filename*=UTF-8''"+filename}
            if image_match:
                artifact = self.store.get_artifact(image_match[1])
                require(artifact["operation"] == "classification_map", "该产物没有分类图")
                ids = artifact["inputIds"]
                require(len(ids) == 1 and ids[0] in self.tools.routes, "分类图模型路由不可用")
                tool = self.tools.routes[ids[0]].bindings.get("classification_map")
                require(tool is not None, "分类图工具未配置")
                return 200, await tool.read_image(artifact["payload"]["imageId"]), {"Content-Type":"image/png"}
            match = re.fullmatch(r"/api/(runs|sessions|artifacts)/([a-zA-Z0-9_-]{1,80})", path)
            if match:
                getter = {"runs": self.store.get_run, "sessions": self.store.session, "artifacts": self.store.get_artifact}[match[1]]
                return 200, deepcopy(getter(match[2])), {}
            static = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8")}
            if path in static:
                filename, mime = static[path]
                return 200, (ROOT / "web" / filename).read_bytes(), {"Content-Type": mime}
        if method == "POST":
            if path == "/api/models/select":
                return 200, await self.switch_models(body), {}
            if path == "/api/chat":
                if isinstance(body, dict) and body.get("sessionId"):
                    if isinstance(body["sessionId"], str) and any(body["sessionId"] in c.busy for _, c in self._runtimes):
                        raise AppError("当前会话正在分析，请等待完成后继续", status=409, code="SESSION_BUSY")
                return 202, await self.chat.send(body), {}
            if path == "/api/runs":
                run = await self.agent.submit(body)
                return 202, run, {"Location": f"/api/runs/{run['id']}"}
            if path == "/api/tools/execute":
                require(isinstance(body, dict) and set(body) <= {"operation", "datasetIds", "parameters"}, "工具请求含未知字段")
                require("operation" in body and "datasetIds" in body, "工具请求须含 operation 与 datasetIds")
                request = validate_run({"prompt": "独立工具调用", **{k: v for k, v in body.items() if k != "parameters"}})
                datasets = tuple(await self.catalog.resolve_many(request["datasetIds"]))
                run_id = f"tool-{uuid4()}"
                result = await asyncio.wait_for(self.tools.execute(ToolRequest(request["operation"], datasets, body.get("parameters", {}), run_id)), timeout=self.agent.tool_timeout)
                ref = self.store.artifact(run_id, request["operation"], result, request["datasetIds"])
                return 200, {**result.to_dict(), "artifact": ref, "synthetic": result.synthetic or any(d.synthetic for d in datasets)}, {}
        raise AppError("接口不存在", 404, "NOT_FOUND")

    async def idle(self):
        for agent, chat in list(self._runtimes):
            await chat.idle()
            await agent.idle()
