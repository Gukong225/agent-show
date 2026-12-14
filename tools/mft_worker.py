"""Standalone Python 3.8+ worker. Run this file directly in FMambaBackup.

No Agent imports: the Agent may use Python 3.11 in a different environment.
Only trusted server configuration selects model source, checkpoint and MAT files.
"""
import argparse
import ast
import copy
import json
import os
import re
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

CLASSES = ["healthy_grass", "stressed_grass", "synthetic_grass", "trees", "soil",
           "water", "residential", "commercial", "road", "highway", "railway",
           "parking_lot_1", "parking_lot_2", "tennis_court", "running_track"]


class MFTWorker:
    def __init__(self, config):
        # Must precede importing torch / initializing CUDA.
        os.environ["CUDA_VISIBLE_DEVICES"] = str(config.get("gpu", "1"))
        import numpy as np
        import torch
        import torch.nn as nn
        from einops import rearrange
        self.np, self.torch, self.config = np, torch, config
        torch.set_num_threads(4)
        self.device = config.get("device", "cuda:0")
        source = Path(config["sourcePath"])
        tree = ast.parse(source.read_text())
        # Original MFT.py trains at import time. Compile only its model classes.
        namespace = {"__name__": "mft_inference", "torch": torch, "nn": nn,
                     "LayerNorm": nn.LayerNorm, "Linear": nn.Linear, "Dropout": nn.Dropout,
                     "copy": copy, "rearrange": rearrange, "patchsize": 11}
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
        exec(compile(ast.Module(body=classes, type_ignores=[]), str(source), "exec"), namespace)
        self.model = namespace["MFT"](16, 144, 1, 15, False)
        # state_dict avoids unpickling the old full-model checkpoint.
        state = torch.load(config["weightsPath"], map_location="cpu")
        self.model.load_state_dict(state, strict=True)
        self.model.to(self.device).eval()
        self.output_dir = Path(config["outputDir"])
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def predict(self, body):
        from scipy.io import loadmat
        np, torch, config = self.np, self.torch, self.config
        if body.get("model") != config["modelId"] or body.get("modelVersion") != config["version"]:
            raise ValueError("模型 ID 或版本不匹配")
        inputs = body["input"]
        if inputs.get("operation") == "classification_map":
            if inputs.get("interface_version") != "1.0":
                raise ValueError("接口版本不支持")
            from classification_map_worker import render_classification_map
            return render_classification_map(inputs, config, CLASSES)
        if inputs.get("operation") != "classification" or inputs.get("interface_version") != "1.0":
            raise ValueError("仅支持 classification / interface_version 1.0")
        rasters, parameters = inputs["rasters"], inputs["parameters"]
        if len(rasters) != 1 or parameters.get("classes") != CLASSES:
            raise ValueError("须提供单个配对数据索引与固定 Houston 15 类")
        if parameters.get("normalize", False) or parameters.get("scale", 1) != 1 or parameters.get("offset", 0) != 0 or "bandOrder" in parameters:
            raise ValueError("patch 输入不允许重复归一化、缩放或波段重排")
        # Client URIs never become filesystem paths; use the server-side allowlist.
        entry = config["datasets"].get(rasters[0]["uri"])
        if entry is None:
            raise ValueError("未注册的 MFT 配对数据索引")
        hsi = loadmat(entry["hsiPath"])[entry.get("key", "Data")].astype(np.float32)
        lidar = loadmat(entry["lidarPath"])[entry.get("key", "Data")].astype(np.float32)
        if hsi.ndim != 4 or hsi.shape[1:] != (11,11,144) or lidar.shape != (hsi.shape[0],11,11,1) or not len(hsi):
            raise ValueError("输入须为同序配准的 HSI(N,11,11,144) 和 LiDAR(N,11,11,1)")
        if not np.isfinite(hsi).all() or not np.isfinite(lidar).all():
            raise ValueError("输入包含 NaN/Inf")
        count, predictions = len(hsi), []
        batch_size = config.get("batchSize", 64)
        with torch.inference_mode():
            for start in range(0, count, batch_size):
                x = torch.from_numpy(hsi[start:start+batch_size]).permute(0,3,1,2).flatten(2).to(self.device)
                y = torch.from_numpy(lidar[start:start+batch_size]).permute(0,3,1,2).flatten(2).to(self.device)
                logits = self.model(x, y)
                if logits.shape != (len(x),15) or not torch.isfinite(logits).all().item():
                    raise ValueError("模型输出形状错误或包含 NaN/Inf")
                predictions.append(logits.argmax(1).cpu().numpy())
        predictions = np.concatenate(predictions)
        histogram = np.bincount(predictions, minlength=15)
        output = (self.output_dir / (uuid4().hex + ".npz")).resolve()
        np.savez_compressed(output, predictions=predictions + 1)
        payload = {"model": "MFT", "sampleCount": count, "unit": "fraction",
                   "classes": [{"label": label, "count": int(histogram[i]), "fraction": float(histogram[i]/count)} for i,label in enumerate(CLASSES)],
                   "predictionsUri": output.as_uri(), "predictionLabelBase": 1,
                   "inputUri": rasters[0]["uri"], "patchSize": 11,
                   "limitations": ["占比仅针对输入 patch 样本，不代表全区域面积占比。", "未生成地理栅格；恢复地图需要逐样本空间坐标。"]}
        if entry.get("labelsPath"):
            from sklearn.metrics import accuracy_score, confusion_matrix, cohen_kappa_score
            labels = loadmat(entry["labelsPath"])[entry.get("key", "Data")].reshape(-1)
            if len(labels) != count or not np.isin(labels, np.arange(1,16)).all():
                raise ValueError("真值标签须为同序的 N 个 1–15 类整数")
            matrix = confusion_matrix(labels-1, predictions, labels=np.arange(15))
            each = np.divide(matrix.diagonal(), matrix.sum(1), out=np.zeros(15,dtype=float), where=matrix.sum(1)!=0)
            payload["metrics"] = {"OA": float(accuracy_score(labels-1,predictions)), "AA": float(each.mean()), "kappa": float(cohen_kappa_score(labels-1,predictions))}
        return {"summary": "MFT 完成 %d 个 HSI/LiDAR 配对 patch 的 15 类分类；预测已保存。" % count,
                "payload": payload, "synthetic": False}


def serve(config, port):
    worker = MFTWorker(config)

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, body):
            data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            match = re.fullmatch(r"/media/([a-f0-9]{32}\.png)", self.path)
            if match:
                path = worker.output_dir / match[1]
                if not path.is_file():
                    return self.respond(404, {"error": "image_not_found"})
                data = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.respond(200 if self.path == "/health" else 404,
                         {"ready": True, "model": config["modelId"]} if self.path == "/health" else {"error": "not_found"})

        def do_POST(self):
            if self.path != "/predict":
                return self.respond(404, {"error": "not_found"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    raise ValueError("请求大小须为 1–65536 字节")
                result = worker.predict(json.loads(self.rfile.read(size)))
                self.respond(200, result)
            except (ValueError, KeyError, TypeError) as exc:
                self.respond(400, {"error": str(exc)})
            except Exception:
                import traceback
                traceback.print_exc()
                self.respond(500, {"error": "MFT 推理失败，请检查服务端日志"})

    # Single worker serializes GPU requests. Bind loopback; use SSH forwarding remotely.
    server = HTTPServer(("127.0.0.1", port), Handler)
    print("MFT worker ready on 127.0.0.1:%d" % port, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MFT Houston patch inference service")
    parser.add_argument("--config", required=True)
    parser.add_argument("--port", type=int, default=8101)
    args = parser.parse_args()
    serve(json.loads(Path(args.config).read_text(encoding="utf-8-sig")), args.port)
