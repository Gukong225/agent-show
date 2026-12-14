"""Interactive multi-turn terminal client using the same Application as the web UI."""
import asyncio
import shlex

from .contracts import AppError, now

HELP = """直接输入消息开始对话（每次一行）。
/help                 显示帮助
/session              显示当前会话 ID
/new                  开始新会话，保留旧会话
/use <会话ID>         继续已有会话
/history              查看当前会话消息
/models               列出模型预设及配置状态
/tools                列出实际注册的工具
/model <规划ID> <工具ID>  切换模型，例如 /model rules demo
/exit 或 /quit        保存并退出
Ctrl+D（Windows 可用 Ctrl+Z 再回车）也可退出。"""


async def console(app, session_id=None, *, read=input, write=print):
    session = app.store.session(session_id)
    write("Terra Agent · CLI 连续对话；输入 /help 查看命令，/exit 退出。")
    write(f"会话 ID：{session['id']}")
    write(f"规划器：{app.agent.planner.id}；模型：{app.llm.model if app.llm else '未启用大模型'}")
    try:
        while True:
            try:
                text = read("你> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not text:
                continue
            try:
                if text.startswith("/"):
                    parts = shlex.split(text)
                    command, args = parts[0], parts[1:]
                    if command in ("/exit", "/quit") and not args:
                        break
                    if command == "/help" and not args:
                        write(HELP)
                    elif command == "/session" and not args:
                        write(f"会话 ID：{session['id']}")
                    elif command == "/new" and not args:
                        session = app.store.session()
                        write(f"新会话 ID：{session['id']}")
                    elif command == "/use" and len(args) == 1:
                        session = app.store.session(args[0])
                        write(f"继续会话：{session['id']}")
                    elif command == "/history" and not args:
                        write("当前会话暂无消息。" if not session["messages"] else "\n\n".join(f"{'你' if m['role'] == 'user' else 'Terra'}：{m['content']}" for m in session["messages"]))
                    elif command == "/models" and not args:
                        _, options, _ = await app.route("GET", "/api/models")
                        write(f"当前选择：{options['selection']['plannerId']} / {options['selection']['toolsId']}")
                        for group, label in (("planners", "规划"), ("tools", "工具")):
                            write(label + "预设：")
                            for p in options[group]:
                                write(f"  {p['id']} · {p['name']} · {p['status']}")
                    elif command == "/tools" and not args:
                        from .capabilities import describe_tools
                        write(describe_tools(app.tools))
                    elif command == "/model" and len(args) == 2:
                        await app.switch_models({"plannerId": args[0], "toolsId": args[1]})
                        write(f"模型已切换：{args[0]} / {args[1]}")
                    else:
                        write("未知命令或参数不正确，请输入 /help。")
                    continue
                _, reply, _ = await app.route("POST", "/api/chat", {"message": text, "sessionId": session["id"]})
                write("Terra 正在处理…")
                await app.idle()
                session = reply["session"]
                answer = session["messages"][-1]
                write("Terra：" + answer["content"])
                for run_id in answer.get("runIds", []):
                    run = app.store.get_run(run_id)
                    write(f"  任务 {run_id} · {run['status']}")
                    for artifact in run["artifacts"]:
                        write(f"  产物：{app.store.directory / (artifact['id'] + '.json')}")
            except (AppError, ValueError) as exc:
                write(f"操作失败：{exc}")
    except asyncio.CancelledError:
        # SIGINT during inference cancels the current turn rather than leaving it running.
        for run in app.store.state["runs"].values():
            if run["sessionId"] == session["id"] and run["status"] in ("queued", "running"):
                run.update(status="failed", finishedAt=now(), error={"code": "CLI_INTERRUPTED", "message": "终端对话被中断"})
                for step in run["steps"]:
                    if step["status"] in ("pending", "running"):
                        step.update(status="failed", finishedAt=now())
        for message in session["messages"]:
            if message.get("status") == "running":
                message.update(status="failed", content="本轮对话已被终端中断，可重新提交。")
        raise
    finally:
        app.store.save()
        write(f"已保存会话：{session['id']}。可使用 chat --session-id {session['id']} 继续。")
