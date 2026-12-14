"""Detection output gate: GeoJSON structure, labels, confidence, geometry and count."""
import math

from app.contracts import require


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


class DetectionValidator:
    id, operation = "detection-output", "detection"

    def __init__(self, constraints: dict):
        allowed = {"minConfidence", "allowedClasses", "minTargets", "maxTargets", "withinInputBounds"}
        require(isinstance(constraints, dict) and set(constraints) <= allowed, "检测校验约束含未知字段")
        self.constraints = dict(constraints)
        c = self.constraints
        require(number(c.get("minConfidence", 0)) and 0 <= c.get("minConfidence", 0) <= 1, "minConfidence 须在 0–1 之间")
        require(type(c.get("minTargets", 0)) is int and type(c.get("maxTargets", 10000)) is int and 0 <= c.get("minTargets", 0) <= c.get("maxTargets", 10000) <= 100000, "目标数量约束无效")
        require(type(c.get("withinInputBounds", True)) is bool, "withinInputBounds 须为布尔值")
        if "allowedClasses" in c:
            require(isinstance(c["allowedClasses"], list) and c["allowedClasses"] and all(isinstance(x, str) and x for x in c["allowedClasses"]), "allowedClasses 须为非空字符串列表")

    def validate(self, request, result, parameters):
        c, payload, errors = self.constraints, result.payload, []
        def reject(message):
            if len(errors) < 20:
                errors.append(message)
        if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
            reject("输出须为含 features 列表的 FeatureCollection")
            features = []
        else:
            features = payload["features"]
        if payload.get("coordinateReferenceSystem") != "EPSG:4326":
            reject("检测结果坐标系须为 EPSG:4326")
        if not c.get("minTargets", 0) <= len(features) <= c.get("maxTargets", 10000):
            reject("目标数量超出配置范围")
        threshold = max(c.get("minConfidence", 0), parameters["confidenceThreshold"])
        classes = set(parameters["targetClasses"])
        if "allowedClasses" in c:
            classes &= set(c["allowedClasses"])
        for index, feature in enumerate(features):
            if len(errors) >= 20:
                break
            prefix = f"features[{index}]"
            if not isinstance(feature, dict) or feature.get("type") != "Feature":
                reject(prefix + " 须为 Feature 对象")
                continue
            properties = feature.get("properties")
            if not isinstance(properties, dict):
                reject(prefix + " 缺少 properties")
            else:
                label, confidence = properties.get("class"), properties.get("confidence")
                if not isinstance(label, str) or label not in classes:
                    reject(prefix + " 类别不在允许范围")
                if not number(confidence) or not threshold <= confidence <= 1:
                    reject(prefix + " 置信度不满足阈值或范围")
            geometry = feature.get("geometry")
            points = []
            if isinstance(geometry, dict):
                coords = geometry.get("coordinates")
                if geometry.get("type") == "Point":
                    points = [coords]
                elif geometry.get("type") == "Polygon" and isinstance(coords, list) and coords:
                    for ring in coords:
                        if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                            reject(prefix + " Polygon 环须至少四点且闭合")
                        else:
                            points.extend(ring)
            if not points:
                reject(prefix + " 须提供 Point 或 Polygon 几何")
            for point in points:
                if not isinstance(point, list) or len(point) != 2 or not all(number(x) for x in point):
                    reject(prefix + " 坐标须为有限二维数值")
                    continue
                x, y = point
                if not (-180 <= x <= 180 and -90 <= y <= 90):
                    reject(prefix + " 经纬度超出范围")
                if c.get("withinInputBounds", True):
                    # DatasetRef.bbox is always WGS84; crs describes the raster grid.
                    if not any(d.bbox[0] <= x <= d.bbox[2] and d.bbox[1] <= y <= d.bbox[3] for d in request.datasets):
                        reject(prefix + " 坐标超出输入影像范围")
        return {"validator": self.id, "version": "1.0", "status": "failed" if errors else "passed",
                "checkedTargets": len(features), "effectiveMinConfidence": threshold,
                "checks": ["structure", "crs", "target_count", "classes", "confidence", "geometry"], "errors": errors}
