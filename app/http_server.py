"""Stdlib HTTP transport. Request threads dispatch state mutations to one event loop.

This local-development server is intentionally framework-independent. Production
deployments can put Application.route behind ASGI and a durable job queue instead.
"""
import asyncio
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .contracts import AppError, json_bytes

MAX_BODY = 65536


class Runtime:
    def __init__(self, app, *, host="127.0.0.1", port=3000):
        self.app = app
        self.loop = asyncio.new_event_loop()
        runtime = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(30)

            def do_GET(self):
                self.handle_request()

            def do_POST(self):
                self.handle_request()

            def handle_request(self):
                try:
                    body = None
                    if self.command == "POST":
                        if self.headers.get("Transfer-Encoding"):
                            raise AppError("请使用 Content-Length 提交 JSON 请求")
                        try:
                            length = int(self.headers.get("Content-Length", "0"))
                        except ValueError as exc:
                            raise AppError("Content-Length 无效") from exc
                        if not 0 <= length <= MAX_BODY:
                            # Drain small oversized requests before closing. On Windows,
                            # unread body bytes can reset the socket and hide the 413.
                            # Bound both time and memory; never hand this body to the app.
                            if length > MAX_BODY:
                                self.connection.settimeout(1)
                                try:
                                    self.rfile.read(min(length, MAX_BODY * 2))
                                except (OSError, TimeoutError):
                                    pass
                            raise AppError("请求不能超过 64 KiB", 413, "BODY_TOO_LARGE")
                        raw = self.rfile.read(length)
                        if len(raw) != length:
                            raise AppError("请求体未完整接收")
                        # Consume bounded bodies before rejecting headers, avoiding
                        # Windows socket resets that can hide a 403/415 response.
                        origin = self.headers.get("Origin")
                        if origin and origin != f"http://{self.headers.get('Host')}":
                            raise AppError("跨域写入被拒绝", 403, "ORIGIN_REJECTED")
                        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                            raise AppError("需要 application/json", 415, "UNSUPPORTED_MEDIA_TYPE")
                        try:
                            body = json.loads(raw.decode("utf-8"), parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")))
                        except (ValueError, UnicodeDecodeError) as exc:
                            raise AppError("JSON 格式错误或含非有限数值") from exc
                    future = asyncio.run_coroutine_threadsafe(runtime.respond(self.command, self.path, body), runtime.loop)
                    status, content, headers = future.result()
                except AppError as exc:
                    status, content, headers = exc.status, json_bytes(exc.to_dict()), {}
                except Exception:
                    logging.exception("HTTP request failed")
                    status, content, headers = 500, json_bytes({"error": {"code": "INTERNAL_ERROR", "message": "服务内部错误，请查看日志"}}), {}
                self.send_response(status)
                for key, value in {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'", **headers}.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                try:
                    self.wfile.write(content)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.thread = threading.Thread(target=self.loop.run_forever, name="terra-event-loop", daemon=True)
        self.thread.start()

    async def respond(self, method, path, body):
        try:
            status, data, headers = await self.app.route(method, path, body)
            # Serialize on the state-owning loop, never while another thread mutates it.
            return status, data if isinstance(data, bytes) else json_bytes(data), headers
        except AppError as exc:
            return exc.status, json_bytes(exc.to_dict()), {}
        except TimeoutError:
            return 504, json_bytes({"error": {"code": "TOOL_TIMEOUT", "message": "模型工具调用超时"}}), {}
        except Exception:
            logging.exception("Application request failed")
            return 500, json_bytes({"error": {"code": "INTERNAL_ERROR", "message": "服务内部错误，请查看日志"}}), {}

    def close(self):
        # Call shutdown from a different thread than serve_forever (tests), or after
        # serve_forever exits via KeyboardInterrupt (main.py) using server_close.
        self.server.server_close()
        async def drain():
            await self.app.idle()
            await self.loop.shutdown_asyncgens()
            await self.loop.shutdown_default_executor()
        asyncio.run_coroutine_threadsafe(drain(), self.loop).result()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()
