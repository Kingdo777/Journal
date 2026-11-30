"""Use real HTTP parsing/serialization and an isolated SQLite database."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from urllib.parse import quote
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class MemoryTransport:
    def __init__(self, request):
        self.incoming = io.BytesIO(request)
        self.outgoing = bytearray()

    def makefile(self, *args):
        return self.incoming

    def sendall(self, data):
        self.outgoing.extend(data)


def http(method, url, body=None, space="personal", content_type="application/json"):
    if isinstance(body, dict):
        body = json.dumps(body, ensure_ascii=False).encode()
    body = body or b""
    headers = f"{method} {url} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nX-Workspace: {space}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    wire = MemoryTransport(headers.encode("ascii") + body)
    server.Request(wire, ("127.0.0.1", 12345), SimpleNamespace(server_port=8765))
    head, value = bytes(wire.outgoing).split(b"\r\n\r\n", 1)
    if b"Content-Type: application/json" in head:
        value = json.loads(value)
    return int(head.split(b" ", 2)[1]), value


class HttpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.object(server, "DATA", Path(self.temp.name)))
        self.enterContext(patch.object(server, "INITIALIZED", set()))

    def call(self, action, body, space="personal"):
        code, result = http("POST", "/api/" + action, body, space)
        self.assertEqual(code, 200, result)
        return result

    def test_app_assets_sample_and_workspace_isolation(self):
        for url in ("/", "/base.css", "/app.js", "/tasks.js", "/reports.js", "/assistant.js", "/api/health"):
            self.assertEqual(http("GET", url)[0], 200, url)
        self.assertEqual(http("GET", "/../server.py")[0], 404)
        demo = self.call("state", {}, "demo")
        self.assertGreater(len(demo["entries"]), 3)
        self.assertEqual(self.call("state", {})["tasks"], [])
        for period in ("day", "week", "month", "year"):
            result = self.call("report.get", {"period": period, "day": demo["today"]}, "demo")
            self.assertIn("本地模型连接验证通过", result["markdown"])

    def test_upload_edit_report_snapshot_and_reopen(self):
        today = self.call("state", {})["today"]
        monday = server.domain._monday(server.domain._date(today)).isoformat()
        task = self.call("task.save", {"title": "联调", "kind": "long"})["id"]
        plan = self.call("plan.save", {"task_id": task, "week": monday, "title": "完成回归"})["id"]
        binary = b"attachment-example"
        code, file = http("POST", "/api/upload?name=" + quote("测试.txt"), binary, content_type="application/octet-stream")
        self.assertEqual(code, 201)
        saved = self.call("entry.save", {"plan_id": plan, "day": today, "title": "初次验证", "attachments": [file]})
        before = self.call("report.archive", {"period": "day", "day": today})
        self.call("entry.save", {"id": saved["id"], "title": "核验完成"})
        self.call("task.status", {"id": task, "status": "done"})
        self.call("task.status", {"id": task, "status": "active"})
        self.assertIn("核验完成", self.call("report.get", {"period": "day", "day": today})["markdown"])
        self.assertIn("初次验证", self.call("report.snapshot", {"id": before["id"]})["markdown"])
        self.assertEqual(http("GET", "/files/" + file["id"])[1], binary)
        self.assertEqual(http("GET", "/files/" + file["id"]+"?space=demo")[0], 404)
        self.assertEqual(http("POST", "/api/entry.save", {"plan_id": plan, "day": "2000-01-01", "title": "错周"})[0], 400)
