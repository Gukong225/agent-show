"""Runnable specialist HTTP contract example; replace predict with your server model."""
import argparse
import asyncio
import json
import os
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.contracts import AppError, ModelInput, RasterInput, json_bytes, require
from app.models import MockModelLibrary


def predict(body):
    """Server entry: here load your weights/SDK and return ModelPrediction."""
    require(isinstance(body, dict) and set(body) == {"model", "modelVersion", "input"}, "模型请求字段无效")
    raw = dict(body["input"])
    raw["rasters"] = tuple(RasterInput(**raster) for raster in raw["rasters"])
    inputs = ModelInput(**raw)
    # This example remains synthetic; no raster file is read or generated.
    return asyncio.run(MockModelLibrary().predict(inputs))


def create_server(host="127.0.0.1", port=8100, api_key_env=None):
    key = os.environ.get(api_key_env) if api_key_env else None
    require(not api_key_env or key, "服务端密钥环境变量未设置")
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                require(self.path == "/predict", "路径不存在")
                if key and self.headers.get("Authorization") != "Bearer " + key:
                    raise AppError("认证失败", status=401, code="UNAUTHORIZED")
                require(not self.headers.get("Transfer-Encoding"), "不支持分块请求")
                length = int(self.headers.get("Content-Length", "0"))
                require(0 < length <= 262144, "请求须在 256 KiB 内")
                prediction = predict(json.loads(self.rfile.read(length)))
                status, data = 200, asdict(prediction)
            except AppError as exc:
                status, data = exc.status, exc.to_dict()
            except Exception:
                status, data = 400, {"error": "模型输入或推理错误"}
            content = json_bytes(data)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(content)
    return ThreadingHTTPServer((host, port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--api-key-env")
    args = parser.parse_args()
    server = create_server(args.host, args.port, args.api_key_env)
    print(f"Synthetic specialist HTTP example: http://{args.host}:{server.server_port}/predict", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
