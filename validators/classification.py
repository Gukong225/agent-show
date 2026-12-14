"""Classification summary constraints; failures use the shared retry/circuit path."""
import math

from app.contracts import require


class ClassificationValidator:
    id, operation = "classification-output", "classification"

    def __init__(self, constraints):
        require(isinstance(constraints, dict) and set(constraints) <= {"requireReal", "requirePredictionsUri"}, "分类校验约束无效")
        require(all(type(v) is bool for v in constraints.values()), "分类校验开关须为布尔值")
        self.constraints = constraints

    def validate(self, request, result, parameters):
        errors = []
        payload = result.payload
        rows = payload.get("classes")
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
            errors.append("classes 须为非空对象列表")
        else:
            labels = [row.get("label") for row in rows]
            if labels != parameters.get("classes"):
                errors.append("输出类别与请求类别或顺序不一致")
            fractions = [row.get("fraction") for row in rows]
            valid = all(type(v) in (int,float) and math.isfinite(v) and 0 <= v <= 1 for v in fractions)
            if not valid or not math.isclose(sum(fractions), 1, abs_tol=1e-6):
                errors.append("类别占比须为有限的 0–1 数值且总和为 1")
            if "sampleCount" in payload:
                count = payload["sampleCount"]
                counts = [row.get("count") for row in rows]
                valid_counts = type(count) is int and count > 0 and all(type(v) is int and v >= 0 for v in counts)
                if not valid_counts or sum(counts) != count:
                    errors.append("样本总数与分类计数不一致")
                elif valid and any(not math.isclose(n/count, f, abs_tol=1e-6) for n,f in zip(counts,fractions)):
                    errors.append("分类计数与占比不一致")
        metrics = payload.get("metrics", {})
        if not isinstance(metrics, dict) or any(type(v) not in (int,float) or not math.isfinite(v) or not (-1 if k == "kappa" else 0) <= v <= 1 for k,v in metrics.items()):
            errors.append("评估指标须为合法有限值")
        if self.constraints.get("requireReal") and result.synthetic:
            errors.append("该工具要求真实模型结果")
        if self.constraints.get("requirePredictionsUri") and not (isinstance(payload.get("predictionsUri"), str) and payload["predictionsUri"].startswith("file://")):
            errors.append("缺少服务端预测文件引用")
        return {"status": "failed" if errors else "passed", "validator": self.id, "errors": errors}
