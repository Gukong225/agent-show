import tempfile
import json
import unittest
from pathlib import Path

from app.application import Application
from app.contracts import AppError, ToolRequest
from tools.document_base import DocumentWorkspace
from tools.document_list import DocumentListTool
from tools.document_read import DocumentReadTool
from tools.document_create import DocumentCreateTool
from tools.document_edit import DocumentEditTool


class DocumentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="document-tools-")
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.app=Application(data_dir=self.root/"state")
        self.workspace=DocumentWorkspace(self.root/"documents")
        for cls in (DocumentListTool,DocumentReadTool,DocumentCreateTool,DocumentEditTool):
            self.app.tools.register(cls(self.workspace),replace=True)

    async def call(self, operation, parameters):
        return await self.app.tools.execute(ToolRequest(operation,(),parameters))

    async def test_inventory_comes_from_registry_even_when_llm_is_broken(self):
        class Broken:
            async def decide(self,context):raise AssertionError("工具列表不应调用LLM")
        self.app.chat.llm_planner=Broken()
        result=await self.app.chat.send({"message":"你有什么工具"})
        answer=result["session"]["messages"][-1]
        self.assertEqual(answer["kind"],"tools")
        self.assertEqual(len(answer["tools"]),11)
        for row in self.app.tools.list():self.assertIn(row["id"],answer["content"])
        self.assertFalse(self.app.chat.busy)

    async def test_create_read_append_replace_and_immutable_download(self):
        _,created,_=await self.app.route("POST","/api/tools/execute",{"operation":"document_create","datasetIds":[],"parameters":{"path":"报告/demo.md","content":"# 初稿\n"}})
        self.assertFalse(created["synthetic"])
        self.assertEqual((self.workspace.root/"报告/demo.md").read_text(),"# 初稿\n")
        first_revision=created["payload"]["revision"]
        await self.call("document_edit",{"path":"报告/demo.md","text":"补充内容\n","expectedRevision":first_revision})
        await self.call("document_edit",{"path":"报告/demo.md","mode":"replace","oldText":"初稿","text":"正式报告"})
        read=await self.call("document_read",{"path":"报告/demo.md"})
        self.assertIn("正式报告",read.payload["content"])
        self.assertIn("补充内容",read.payload["content"])
        status,data,headers=await self.app.route("GET","/api/artifacts/"+created["artifact"]["id"]+"/document")
        self.assertEqual(status,200)
        self.assertEqual(data.decode(),"# 初稿\n")
        self.assertIn("UTF-8",headers["Content-Disposition"])
        listing=await self.call("document_list",{})
        self.assertEqual([f["path"] for f in listing.payload["files"]],["报告/demo.md"])

    async def test_no_overwrite_conflicting_revision_and_ambiguous_replace(self):
        original=await self.call("document_create",{"path":"note.txt","content":"same same"})
        with self.assertRaisesRegex(AppError,"已存在"):
            await self.call("document_create",{"path":"note.txt","content":"overwritten"})
        with self.assertRaisesRegex(AppError,"唯一匹配"):
            await self.call("document_edit",{"path":"note.txt","mode":"replace","oldText":"same","text":"new"})
        await self.call("document_edit",{"path":"note.txt","text":" changed"})
        with self.assertRaisesRegex(AppError,"已变化"):
            await self.call("document_edit",{"path":"note.txt","text":"stale","expectedRevision":original.payload["revision"]})

    async def test_workspace_escape_and_invalid_json_are_rejected(self):
        for path in ("../outside.txt","/etc/passwd","C:\\Windows\\a.txt",".versions/fake.md","config.py","folder/../../bad.md"):
            with self.subTest(path=path),self.assertRaises(AppError):
                await self.call("document_create",{"path":path,"content":"bad"})
        with self.assertRaisesRegex(AppError,"JSON"):
            await self.call("document_create",{"path":"invalid.json","content":"{"})
        self.assertFalse((self.workspace.root/"invalid.json").exists())

    async def test_document_only_dynamic_workflow_needs_no_imagery(self):
        class Planner:
            id="document-test-planner"
            async def plan_tools(self,context):
                return {"goal":"创建并读取文档","reason":"基础文档组合无需影像","steps":[
                  {"id":"write","title":"创建文档","toolId":"doc.create","datasetIds":[],"parameters":{"path":"task.md","content":"# 真实文件"},"dependsOn":[]},
                  {"id":"read","title":"读取文档","toolId":"doc.read","datasetIds":[],"parameters":{"path":"task.md"},"dependsOn":["write"]}]}
            async def observe_tools(self,context,observation):return {"action":"continue","reason":"按计划继续"}
        self.app.agent.planner=Planner()
        run=await self.app.agent.submit_dynamic({"prompt":"创建并读取文档","datasetIds":["optical-2024-10"]})
        await self.app.idle()
        self.assertEqual(run["status"],"succeeded",run.get("error"))
        self.assertFalse(run["synthetic"])
        self.assertEqual(len(run["artifacts"]),2)
        self.assertEqual(run["datasetIds"],[])
        self.assertEqual((self.workspace.root/"task.md").read_text(),"# 真实文件")

    async def test_report_includes_actual_upstream_summaries(self):
        artifact={"id":"source-result","operation":"classification","inputIds":["optical-2024-10"],"summary":"模拟分类：water 18%","payload":{},"provenance":{"synthetic":True}}
        result=await self.app.tools.execute(ToolRequest("document_create",(),{"path":"summary.md","content":"# 分析报告"},upstream_artifacts=(artifact,)))
        self.assertIn("模拟分类：water 18%",(self.workspace.root/"summary.md").read_text())
        await self.app.tools.execute(ToolRequest("document_create",(),{"path":"summary.json","content":"{}"},upstream_artifacts=(artifact,)))
        document=json.loads((self.workspace.root/"summary.json").read_text())
        self.assertEqual(document["toolResults"][0]["summary"],"模拟分类：water 18%")


if __name__=="__main__":unittest.main()
