"""MFT fusion classification; one catalog reference identifies paired HSI/LiDAR patches."""
from app.contracts import require
from .base import RemoteSensingTool

HOUSTON_CLASSES = [
    "healthy_grass", "stressed_grass", "synthetic_grass", "trees", "soil",
    "water", "residential", "commercial", "road", "highway", "railway",
    "parking_lot_1", "parking_lot_2", "tennis_court", "running_track",
]


class MFTClassificationTool(RemoteSensingTool):
    def __init__(self, model, **options):
        parameters = {"classes": HOUSTON_CLASSES, "normalize": False,
                      **options.pop("default_parameters", {})}
        super().__init__("classification", model, default_parameters=parameters, **options)

    def describe(self):
        return {**super().describe(), "name": "MFT 高光谱/LiDAR 融合分类",
                "description": "输入一个 mft:// 配对 patch 数据索引；服务端读取 HSI(N,11,11,144) 与 LiDAR(N,11,11,1)，返回 Houston 15 类统计及预测文件引用。"}

    def prepare(self, request):
        inputs = super().prepare(request)
        require(inputs.rasters[0].uri.startswith("mft://"),
                "MFT 需要 mft:// 数据索引，对应服务端配置的已配准 HSI/LiDAR patch")
        require(not request.upstream_artifacts, "MFT 使用已准备的配对 patch，不接受通用预处理产物")
        require(inputs.parameters["classes"] == HOUSTON_CLASSES, "Houston MFT 权重固定输出 15 类，不能改为通用四类")
        require(inputs.parameters["normalize"] is False and inputs.parameters["scale"] == 1
                and inputs.parameters["offset"] == 0 and "bandOrder" not in inputs.parameters,
                "MFT patch 已按训练约定准备，不支持重复归一化、缩放或重排波段")
        return inputs
