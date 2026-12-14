"""Real UTF-8 document IO, bounded to an explicit workspace; no model dependency."""
import hashlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path

from app.catalog import ROOT
from app.contracts import ModelPrediction, require
from app.models import CallableModelLibrary
from .base import RemoteSensingTool

LOCK = threading.RLock()


class DocumentWorkspace:
    def __init__(self, root=None):
        config=json.loads((ROOT/"config/documents.json").read_text(encoding="utf-8"))
        require(config.get("schemaVersion")=="1.0", "文档配置版本无效")
        self.root=Path(root or ROOT/config["root"]).resolve()
        self.maximum=config["maxFileBytes"]
        self.extensions=set(config["allowedExtensions"])
        require(type(self.maximum) is int and 0<self.maximum<=10485760 and self.extensions<= {".md",".txt",".json"}, "文档配置无效")

    def path(self, name):
        require(isinstance(name,str) and 0<len(name)<=240 and not any(c in name for c in ("\\",":","\0")), "请使用文档工作区内的相对路径")
        raw=Path(name)
        require(not raw.is_absolute() and all(part not in (".","..") and not part.startswith(".") for part in raw.parts), "文档路径不允许绝对路径、上级目录或隐藏文件")
        path=(self.root/raw).resolve()
        require(path.is_relative_to(self.root) and path.suffix.lower() in self.extensions, "文档仅支持工作区内的 md/txt/json 文件")
        return path

    def snapshot(self, path, content):
        data=content.encode("utf-8")
        require(len(data)<=self.maximum, "文档超过大小上限")
        revision=hashlib.sha256(data).hexdigest()
        snapshot_id=revision+path.suffix.lower()
        directory=self.root/".versions"
        directory.mkdir(parents=True,exist_ok=True)
        target=directory/snapshot_id
        if not target.exists():target.write_bytes(data)
        return {"path":path.relative_to(self.root).as_posix(),"documentUri":path.as_uri(),"revision":revision,
                "sizeBytes":len(data),"snapshotId":snapshot_id}

    def read_text(self,path):
        require(path.is_file(), "文档不存在")
        require(path.stat().st_size<=self.maximum,"文档超过大小上限")
        return path.read_text(encoding="utf-8")

    def predict(self, inputs):
        operation, params=inputs.operation,inputs.parameters
        with LOCK:
            if operation=="document_list":
                files=[]
                if self.root.exists():
                    for path in sorted(self.root.rglob("*")):
                        if any(part.startswith(".") for part in path.relative_to(self.root).parts):continue
                        if path.is_file() and path.resolve().is_relative_to(self.root) and path.suffix.lower() in self.extensions:
                            files.append({"path":path.relative_to(self.root).as_posix(),"sizeBytes":path.stat().st_size})
                            if len(files)>=100:break
                summary="文档工作区共有 %d 项（最多列出100项）："%len(files)+"、".join(f["path"] for f in files[:20])
                return ModelPrediction(summary[:2000],{"files":files,"workspace":str(self.root)},False)
            path=self.path(params.get("path"))
            if operation=="document_read":
                content=self.read_text(path)
                excerpt=content[params["offset"]:params["offset"]+params["limit"]]
                payload={**self.snapshot(path,content),"content":excerpt,"offset":params["offset"],"totalChars":len(content),"truncated":params["offset"]+len(excerpt)<len(content)}
                return ModelPrediction("读取文档 %s。内容摘录：\n%s"%(payload["path"],excerpt[:800]),payload,False)
            if operation=="document_create":
                require(not path.exists(),"文档已存在，请使用编辑工具")
                content=params["content"]
                sources=params.get("sourceSummaries",[])
                if sources:
                    if path.suffix.lower()==".json":
                        try:document=json.loads(content or "{}")
                        except ValueError:require(False,"JSON 文档语法无效")
                        require(isinstance(document,dict),"包含分析结果的 JSON 报告须为对象")
                        document["toolResults"]=sources
                        content=json.dumps(document,ensure_ascii=False,indent=2)
                    else:
                        content+="\n\n## 工具执行结果\n"+"\n".join("- "+s["summary"]+"（产物 "+s["id"]+"）" for s in sources)
                action="已创建"
            else:
                content=self.read_text(path)
                revision=hashlib.sha256(content.encode("utf-8")).hexdigest()
                require(not params["expectedRevision"] or params["expectedRevision"]==revision,"文档已变化，请重新读取后编辑", "DOCUMENT_REVISION_CONFLICT")
                require(bool(params["text"]),"编辑文本不能为空")
                if params["mode"]=="append":content+=params["text"]
                else:
                    require(bool(params["oldText"]) and content.count(params["oldText"])==1,"替换内容须在文档中唯一匹配")
                    content=content.replace(params["oldText"],params["text"],1)
                action="已编辑"
            data=content.encode("utf-8")
            require(len(data)<=self.maximum,"文档超过大小上限")
            if path.suffix.lower()==".json":
                try:json.loads(content)
                except ValueError:require(False,"JSON 文档语法无效")
            path.parent.mkdir(parents=True,exist_ok=True)
            if operation=="document_create":
                with path.open("x",encoding="utf-8",newline="") as file:file.write(content)
            else:
                with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as file:
                    temporary=Path(file.name);file.write(data)
                try:os.replace(temporary,path)
                finally:
                    if temporary.exists():temporary.unlink()
            payload=self.snapshot(path,content)
            return ModelPrediction(action+"文档 "+payload["path"]+"。",payload,False)

    def read_snapshot(self, snapshot_id):
        require(isinstance(snapshot_id,str) and re.fullmatch(r"[a-f0-9]{64}\.(?:md|txt|json)",snapshot_id),"文档版本 ID 无效")
        path=self.root/".versions"/snapshot_id
        require(path.is_file() and path.stat().st_size<=self.maximum,"文档版本不存在或过大")
        return path.read_bytes()


class DocumentTool(RemoteSensingTool):
    operation_name=""
    description=""

    def __init__(self, workspace=None):
        self.workspace=workspace or DocumentWorkspace()
        model=CallableModelLibrary(self.workspace.predict,model_id="builtin-document-tools",version="1.0",mode="real")
        super().__init__(self.operation_name,model)

    def describe(self):
        return {**super().describe(),"id":"doc."+self.operation_name.removeprefix("document_"),
                "description":self.description,"requiresDatasets":False}

    def prepare(self,request):
        from dataclasses import replace
        inputs=super().prepare(request)
        if self.operation!="document_list":self.workspace.path(inputs.parameters.get("path"))
        summaries=[{"id":a["id"],"summary":a["summary"][:1200]} for a in request.upstream_artifacts
                   if not a.get("operation","").startswith("document_")]
        return replace(inputs,parameters={**inputs.parameters,"sourceSummaries":summaries})
