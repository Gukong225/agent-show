"""Remote specialist model: standard ModelInput JSON -> ModelPrediction JSON."""
from dataclasses import asdict
import asyncio
import re
from urllib.request import Request, build_opener
from urllib.error import URLError

from .contracts import ModelPrediction, require
from .http_client import JSONClient
from .http_client import NoRedirect
from .contracts import AppError


class RemoteModelLibrary:
    def __init__(self, settings):
        options = settings.options
        require(set(options) <= {"endpoint", "apiKeyEnv", "apiKey", "timeoutSeconds"}, "远程模型 options 含未知字段")
        require(settings.mode == "real" and settings.weights_path is None, "http_api 模型须为 real 且不指定本地权重")
        self.id, self.version, self.mode = settings.id, settings.version, settings.mode
        self.client = JSONClient(options.get("endpoint"), api_key_env=options.get("apiKeyEnv"), api_key=options.get("apiKey"), timeout=options.get("timeoutSeconds", 60))

    async def predict(self, inputs):
        response = await self.client.post({"model": self.id, "modelVersion": self.version, "input": asdict(inputs)})
        require(set(response) == {"summary", "payload", "synthetic"} and isinstance(response["summary"], str) and
                isinstance(response["payload"], dict) and type(response["synthetic"]) is bool, "远程模型须返回 summary、payload、synthetic", "ADAPTER_CONTRACT_ERROR")
        return ModelPrediction(response["summary"], response["payload"], response["synthetic"])

    async def read_image(self, image_id):
        require(isinstance(image_id,str) and re.fullmatch(r"[a-f0-9]{32}\.png",image_id), "图片 ID 无效")
        endpoint = self.client.endpoint.rsplit("/",1)[0] + "/media/" + image_id
        def read():
            headers = {"Authorization":"Bearer "+self.client._key} if self.client._key else {}
            try:
                with build_opener(NoRedirect()).open(Request(endpoint,headers=headers),timeout=self.client.timeout) as response:
                    content=response.read(8*1024*1024+1)
                require(len(content)<=8*1024*1024 and content.startswith(b"\x89PNG\r\n\x1a\n"), "远程图片格式或大小无效")
                return content
            except (URLError,OSError) as exc:
                raise AppError("分类图读取失败，请检查模型服务连接",code="MEDIA_UNAVAILABLE") from exc
        return await asyncio.to_thread(read)
