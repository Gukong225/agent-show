"""A separate tool renders a validated upstream classification artifact."""
from dataclasses import replace

from app.contracts import require
from .base import RemoteSensingTool


class ClassificationMapTool(RemoteSensingTool):
    def __init__(self, model, **options):
        super().__init__("classification_map", model, **options)

    def describe(self):
        return {**super().describe(), "name": "地物分类图生成",
                "description": "读取上游分类预测引用和已验证的空间索引，生成带图例的分类 PNG；不重新运行分类模型。"}

    def prepare(self, request):
        inputs = super().prepare(request)
        artifacts = [a for a in request.upstream_artifacts if a.get("operation") == "classification"]
        require(artifacts, "请先执行地物分类，再生成分类图")
        source = artifacts[-1]
        require(source.get("inputIds") == [d.id for d in request.datasets], "分类产物与制图数据不一致")
        require(not source.get("provenance", {}).get("synthetic", True), "该制图工具需要真实分类预测")
        uri = source.get("payload", {}).get("predictionsUri")
        require(isinstance(uri, str) and uri.startswith("file://"), "分类产物缺少预测文件引用")
        return replace(inputs, parameters={**inputs.parameters, "predictionsUri": uri})

    async def read_image(self, image_id):
        library = getattr(self.model, "library", self.model)
        require(callable(getattr(library,"read_image",None)), "模型适配器不支持图片读取")
        return await library.read_image(image_id)
