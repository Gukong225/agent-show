"""Single-process JSON persistence, compatible with the former JS state format."""
import json
import os
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from .contracts import AppError, ToolResult, json_bytes, now, valid_id


class Store:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.file = self.directory / "state.json"
        self.state = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {"version": 1, "runs": {}, "sessions": {}, "artifacts": {}}
        for run in self.state["runs"].values():
            if run["status"] in ("queued", "running"):
                run.update(status="failed", finishedAt=now(), error={"code": "PROCESS_INTERRUPTED", "message": "进程重启导致执行中断，请重新提交任务"})
                for step in run.get("steps", []):
                    if step["status"] == "running":
                        step["status"] = "failed"
        for session in self.state["sessions"].values():
            session.setdefault("messages", [])
            for message in session["messages"]:
                if message.get("status") == "running":
                    message.update(status="failed", content="上次对话任务因服务重启中断，请重新提交。已完成产物仍可查看。")
        self.save()

    def save(self):
        temp = self.file.with_suffix(".json.tmp")
        temp.write_bytes(json_bytes(self.state, pretty=True))
        os.replace(temp, self.file)

    def session(self, session_id: str | None = None) -> dict:
        if session_id is not None:
            if session_id not in self.state["sessions"]:
                raise AppError("会话不存在", 404, "SESSION_NOT_FOUND")
            return self.state["sessions"][session_id]
        session = {"id": str(uuid4()), "createdAt": now(), "memories": [], "messages": []}
        self.state["sessions"][session["id"]] = session
        self.save()
        return session

    def get_run(self, run_id: str) -> dict:
        if run_id not in self.state["runs"]:
            raise AppError("任务不存在", 404, "RUN_NOT_FOUND")
        return self.state["runs"][run_id]

    def artifact(self, run_id: str, operation: str, result: ToolResult, input_ids: list[str]) -> dict:
        artifact_id = str(uuid4())
        artifact = {"id": artifact_id, "runId": run_id, "operation": operation, "inputIds": input_ids, "createdAt": now(), "mediaType": "application/json", **result.to_dict()}
        content = json_bytes(artifact, pretty=True)
        (self.directory / f"{artifact_id}.json").write_bytes(content)
        ref = {"id": artifact_id, "runId": run_id, "operation": operation, "summary": result.summary, "provenance": artifact["provenance"], "href": f"/api/artifacts/{artifact_id}", "sizeBytes": len(content)}
        if result.validation is not None:
            ref["validation"] = deepcopy(result.validation)
        self.state["artifacts"][artifact_id] = ref
        self.save()
        return ref

    def get_artifact(self, artifact_id: str) -> dict:
        if not valid_id(artifact_id) or artifact_id not in self.state["artifacts"]:
            raise AppError("产物不存在", 404, "ARTIFACT_NOT_FOUND")
        return json.loads((self.directory / f"{artifact_id}.json").read_text(encoding="utf-8"))

    def remember(self, run: dict):
        session = self.session(run["sessionId"])
        session["memories"].append({"runId": run["id"], "operation": run["operation"], "datasetIds": deepcopy(run["datasetIds"]), "summary": run["summary"][:600], "artifactIds": [a["id"] for a in run["artifacts"]], "createdAt": run["finishedAt"]})
        session["memories"] = session["memories"][-50:]
        self.save()
