"""Bounded JSON HTTP transport shared by remote specialists and chat models."""
import asyncio
import json
import math
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .contracts import AppError, json_bytes, require


def validate_endpoint(url):
    require(isinstance(url, str), "模型 API 地址须为字符串", "INVALID_CONFIGURATION")
    parsed = urlsplit(url)
    require(parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment,
            "模型 API 地址须为不含凭据、查询参数的 HTTP(S) 地址", "INVALID_CONFIGURATION")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class JSONClient:
    def __init__(self, endpoint, *, api_key_env=None, api_key=None, timeout=60):
        validate_endpoint(endpoint)
        require(type(timeout) in (int, float) and math.isfinite(timeout) and 0 < timeout <= 300, "API timeoutSeconds 须为 0–300 秒之间的正数")
        require(api_key_env is None or isinstance(api_key_env, str) and api_key_env, "apiKeyEnv 须为环境变量名或 null")
        require(api_key is None or isinstance(api_key, str), "apiKey 须为字符串或 null")
        self.endpoint, self.timeout = endpoint, timeout
        self._key = (api_key or "").strip() or (os.environ.get(api_key_env, "") if api_key_env else None)
        require(api_key_env is None or bool(self._key), f"未设置 API 密钥环境变量 {api_key_env}", "API_KEY_MISSING")
        require(not self._key or all(33 <= ord(c) <= 126 for c in self._key), "API 密钥包含非法字符，请检查填写内容", "INVALID_CONFIGURATION")

    async def post(self, body):
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._post, body), timeout=self.timeout)
        except TimeoutError:
            raise AppError("模型 API 请求超时", status=504, code="MODEL_API_TIMEOUT") from None

    def _post(self, body):
        raw = json_bytes(body)
        require(len(raw) <= 262144, "远程模型请求超过 256 KiB；仅发送数据索引和摘要", "API_REQUEST_TOO_LARGE")
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = "Bearer " + self._key
        request = Request(self.endpoint, data=raw, headers=headers, method="POST")
        try:
            with build_opener(NoRedirect()).open(request, timeout=self.timeout) as response:
                content = response.read(1048577)
        except HTTPError as exc:
            raise AppError(f"模型 API 返回 HTTP {exc.code}，请检查地址、模型与认证配置", status=502, code="MODEL_API_HTTP_ERROR") from None
        except (TimeoutError, URLError, OSError):
            raise AppError("模型 API 连接失败或超时，请检查服务器与网络", status=502, code="MODEL_API_CONNECTION_ERROR") from None
        require(len(content) <= 1048576, "模型响应超过 1 MiB，请返回文件引用", "INVALID_API_RESPONSE")
        try:
            result = json.loads(content, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, UnicodeError):
            raise AppError("模型 API 未返回有效 JSON", code="INVALID_API_RESPONSE") from None
        require(isinstance(result, dict), "模型 API 响应须为 JSON 对象", "INVALID_API_RESPONSE")
        return result
