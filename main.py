"""One entry point: start the web demo, or run a task/tool from the command line."""
import argparse
import asyncio
import json
import os
import sys

sys.dont_write_bytecode = True

from app.application import Application
from app.catalog import ROOT
from app.contracts import AppError, OPERATIONS
from app.http_server import Runtime
from app.cli import console


def create_app(args):
    if args.data_dir:
        directory = args.data_dir
    elif args.command in (None, "serve"):
        directory = ROOT / ".runtime"
    else:
        directory = ROOT / ".runtime" / "cli"
    return Application(data_dir=directory, models_config=args.models_config,
                       tools_config=args.tools_config, skills_config=args.skills_config, validators_config=args.validators_config)


async def run_command(app, args):
    if args.command == "tools":
        return app.tools.list()
    if args.command == "chat":
        reply = await app.chat.send({"message": args.message, **({"sessionId": args.session_id} if args.session_id else {})})
        await app.idle()
        return reply
    body = {"operation": args.operation, "datasetIds": args.datasets}
    if args.command == "tool":
        body["parameters"] = json.loads(args.parameters)
        _, result, _ = await app.route("POST", "/api/tools/execute", body)
        return result
    run = await app.agent.submit({"prompt": args.prompt, **body})
    await app.idle()
    return run


def main():
    parser = argparse.ArgumentParser(description="Terra 遥感 Agent：网页服务与命令行统一入口")
    parser.add_argument("--host", default="127.0.0.1", help="网页监听地址；服务器内网访问时指定服务器内网 IP")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "3000")))
    parser.add_argument("--data-dir", help="状态目录；网页默认 .runtime，命令行默认 .runtime/cli")
    parser.add_argument("--models-config", help="模型配置，默认 config/models.json")
    parser.add_argument("--tools-config", help="工具绑定，默认 config/tools.json")
    parser.add_argument("--skills-config", help="技能目录或单个 JSON 文件，默认 skills/")
    parser.add_argument("--validators-config", help="结果校验配置，默认 config/validators.json")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", help="启动网页服务（默认）")
    commands.add_parser("tools", help="列出工具及模型绑定")
    chat = commands.add_parser("chat", help="不带消息进入连续对话；带消息执行单轮并输出 JSON")
    chat.add_argument("message", nargs="?")
    chat.add_argument("--session-id")
    for name in ("run", "tool"):
        command = commands.add_parser(name, help="运行 Agent 任务" if name == "run" else "直接调用工具")
        command.add_argument("operation", choices=OPERATIONS)
        command.add_argument("--datasets", nargs="*", default=[])
        if name == "run":
            command.add_argument("--prompt", default="运行标准遥感分析演示")
        else:
            command.add_argument("--parameters", default="{}")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port 须在 0–65535 之间")
    try:
        app = create_app(args)
        if args.command == "chat" and args.message is None:
            try:
                asyncio.run(console(app, args.session_id))
            except KeyboardInterrupt:
                pass
            return
        if args.command not in (None, "serve"):
            print(json.dumps(asyncio.run(run_command(app, args)), ensure_ascii=False, indent=2))
            return
        runtime = Runtime(app, host=args.host, port=args.port)
        print(f"Terra Agent (Python): http://{args.host}:{runtime.server.server_address[1]}", flush=True)
        try:
            runtime.server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            runtime.close()
    except (AppError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
