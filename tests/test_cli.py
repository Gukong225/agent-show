import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
import os
from pathlib import Path

from app.application import Application
from app.catalog import ROOT
from app.cli import console
from tools import DetectionTool


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terra-console-")
        self.path = Path(self.temp.name)

    def tearDown(self): self.temp.cleanup()

    def cli(self, text, *args):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "main.py", "--data-dir", str(self.path), "chat", *args],
                                input=text, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def state(self): return json.loads((self.path / "state.json").read_text(encoding="utf-8"))

    def test_multi_turn_reuses_memory_and_history_in_one_session(self):
        output = self.cli("\n对春季光学影像做地物分类\n沿用上次数据做目标检测\n/history\n/session\n/exit\n")
        state = self.state()
        self.assertEqual(len(state["sessions"]), 1)
        session = next(iter(state["sessions"].values()))
        self.assertEqual(len(session["messages"]), 4)
        self.assertEqual([m["datasetIds"] for m in session["memories"]], [["optical-2024-04"], ["optical-2024-04"]])
        self.assertTrue(all(r["status"] == "succeeded" for r in state["runs"].values()))
        self.assertIn("产物：", output)
        self.assertIn("已保存会话", output)

    def test_resume_existing_session_across_processes(self):
        self.cli("对春季光学影像做分类\n/quit\n")
        session_id = next(iter(self.state()["sessions"]))
        output = self.cli("沿用上次数据做目标检测\n", "--session-id", session_id)
        self.assertIn("已保存会话", output)
        session = self.state()["sessions"][session_id]
        self.assertEqual(len(session["memories"]), 2)
        self.assertEqual(session["memories"][-1]["datasetIds"], ["optical-2024-04"])

    def test_new_session_and_invalid_command_do_not_pollute_history(self):
        output = self.cli("你好\n/new\n/help\n/bad\n/use missing\n/models\n/model rules demo\n你好\n/exit\n")
        state = self.state()
        self.assertEqual(len(state["sessions"]), 2)
        self.assertEqual([len(s["messages"]) for s in state["sessions"].values()], [2, 2])
        self.assertIn("会话不存在", output)
        self.assertIn("未知命令", output)
        self.assertIn("模型已切换", output)
        self.assertEqual(state["modelSelection"], {"plannerId":"rules", "toolsId":"demo"})

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_windows_launcher_opens_console_using_real_python(self):
        result = subprocess.run(["cmd.exe", "/d", "/c", str(ROOT / "chat.cmd"), "-DataDir", str(self.path)],
                                input="/exit\n", capture_output=True, text=True, encoding="utf-8", timeout=30,
                                env={**os.environ, "TERRA_PYTHON": sys.executable})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("CLI 连续对话", result.stdout)
        self.assertIn("你>", result.stdout)
        self.assertIn("已保存会话", result.stdout)


class ConsoleAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_use_command_returns_to_old_session(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Application(data_dir=directory)
            first = app.store.session()
            lines = iter(["/new", f"/use {first['id']}", "你好", "/exit"])
            await console(app, first["id"], read=lambda _: next(lines), write=lambda _: None)
            self.assertEqual(len(first["messages"]), 2)
            self.assertEqual(len(app.store.state["sessions"]), 2)

    async def test_inference_interrupt_marks_turn_failed_and_saves(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Application(data_dir=directory)
            entered = asyncio.Event()
            class SlowModel:
                id, version, mode = "slow-cli", "1", "mock"
                async def predict(self, inputs):
                    entered.set()
                    await asyncio.Event().wait()
            app.tools.register(DetectionTool(SlowModel()), replace=True)
            lines = iter(["对秋季光学影像做目标检测"])
            output = []
            task = asyncio.create_task(console(app, read=lambda _: next(lines), write=output.append))
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
            run = next(iter(app.store.state["runs"].values()))
            self.assertEqual(run["error"]["code"], "CLI_INTERRUPTED")
            session = next(iter(app.store.state["sessions"].values()))
            self.assertEqual(session["messages"][-1]["status"], "failed")
            self.assertIn("已保存会话", output[-1])


if __name__ == "__main__": unittest.main()
