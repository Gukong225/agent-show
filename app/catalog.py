"""Multi-source metadata connectors; executed on the Python API process."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Protocol

from .contracts import AppError, DatasetRef, parse_time, require, validate_bbox

ROOT = Path(__file__).resolve().parents[1]


class DataConnector(Protocol):
    id: str
    mode: str
    async def search(self, query: dict) -> list[DatasetRef]: ...
    async def resolve(self, dataset_id: str) -> DatasetRef | None: ...


def overlaps(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


class MockDataConnector:
    id, mode = "mock-catalog", "mock"

    def __init__(self, datasets: list[dict] | None = None):
        records = datasets if datasets is not None else json.loads((ROOT / "config/datasets.json").read_text(encoding="utf-8"))
        self.datasets = [DatasetRef.from_dict(d) for d in records]

    async def search(self, query: dict | None = None) -> list[DatasetRef]:
        q = query or {}
        return deepcopy([d for d in self.datasets
                         if (not any(k in q for k in ("bbox", "start", "end")) or d.crs != "LOCAL:PATCH")
                         and (not q.get("modality") or d.modality == q["modality"])
                         and (not q.get("source") or d.source == q["source"])
                         and (not q.get("start") or parse_time(d.acquired_at) >= parse_time(q["start"]))
                         and (not q.get("end") or parse_time(d.acquired_at) <= parse_time(q["end"]))
                         and (not q.get("bbox") or overlaps(d.bbox, q["bbox"]))])

    async def resolve(self, dataset_id: str) -> DatasetRef | None:
        return next((deepcopy(d) for d in self.datasets if d.id == dataset_id), None)


class DataCatalog:
    def __init__(self, connectors: list[DataConnector] | None = None):
        self.connectors = connectors if connectors is not None else [MockDataConnector()]
        require(len({c.id for c in self.connectors}) == len(self.connectors), "连接器 ID 重复")

    async def search(self, query: dict | None = None) -> list[DatasetRef]:
        q = query or {}
        require(set(q) <= {"modality", "source", "start", "end", "bbox"}, "未知数据检索参数")
        if "modality" in q:
            require(q["modality"] in ("optical", "sar", "derived"), "modality 不支持")
        for key in ("start", "end"):
            if key in q:
                parse_time(q[key])
        if "start" in q and "end" in q:
            require(parse_time(q["start"]) <= parse_time(q["end"]), "start 须早于 end")
        if "bbox" in q:
            validate_bbox(q["bbox"])
        records = [d for c in self.connectors for d in await c.search(q)]
        require(all(isinstance(d, DatasetRef) for d in records), "连接器须返回 DatasetRef")
        require(len({d.id for d in records}) == len(records), "跨源数据 ID 冲突")
        return records

    async def resolve_many(self, ids: list[str]) -> list[DatasetRef]:
        records = []
        for dataset_id in ids:
            matches = [d for c in self.connectors if (d := await c.resolve(dataset_id)) is not None]
            if not matches:
                raise AppError(f"数据不存在：{dataset_id}", 404, "DATASET_NOT_FOUND")
            require(len(matches) == 1, "跨源数据 ID 冲突")
            require(isinstance(matches[0], DatasetRef), "连接器须返回 DatasetRef")
            records.append(matches[0])
        return records
