"""Constraints for a real map artifact, integrated with retry and circuit breaking."""
import re
from app.contracts import require


class ClassificationMapValidator:
    id, operation = "classification-map-output", "classification_map"

    def __init__(self, constraints):
        require(isinstance(constraints,dict) and not constraints, "分类图校验暂无可调约束")

    def validate(self, request, result, parameters):
        p, errors = result.payload, []
        if result.synthetic:
            errors.append("分类图必须来自真实分类预测")
        if not isinstance(p.get("imageId"),str) or not re.fullmatch(r"[a-f0-9]{32}\.png",p["imageId"]):
            errors.append("缺少合法 PNG 产物 ID")
        if any(type(p.get(k)) is not int or p[k] <= 0 for k in ("width","height","mappedPixelCount")):
            errors.append("图片尺寸与绘制像素数必须为正整数")
        if not isinstance(p.get("legend"),list) or len(p["legend"]) != 15:
            errors.append("分类图须包含 15 类图例")
        sources = [a for a in request.upstream_artifacts if a.get("operation")=="classification"]
        if sources and p.get("mappedPixelCount") != sources[-1].get("payload",{}).get("sampleCount"):
            errors.append("绘制像素数与上游分类样本数不一致")
        if p.get("scope") != "test_pixels_only" or p.get("nodata") != 0 or p.get("georeferenced") is not False:
            errors.append("须明确测试像素范围、NoData 及非地理配准限制")
        return {"status":"failed" if errors else "passed","validator":self.id,"errors":errors}
