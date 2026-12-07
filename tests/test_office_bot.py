"""Exercise the office callback and reply API with a local HTTP service and a temporary journal."""
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import office_bot
import server


@contextmanager
def listening(httpd):
    with httpd:
        thread = Thread(target=httpd.serve_forever, args=(.02,), daemon=True)
        thread.start()
        try:
            yield httpd
        finally:
            httpd.shutdown()
            thread.join()


class OfficeGateway(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/model/v1/chat/completions":
            self.server.model_requests.append(body)
            answer = {"intent": "operation", "action": "task.save", "params": {"title": "准备验收清单"}}
            result = json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)
            return
        self.server.received.append((self.path, self.headers, body))
        self.send_response(self.server.reply_status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_):
        pass


class OfficeIntegrationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.object(server, "DATA", Path(folder)))
        stack.enter_context(patch.object(server, "INITIALIZED", set()))
        self.journal = stack.enter_context(listening(server.JournalHTTPServer(("127.0.0.1", 0), server.Request)))
        self.gateway = stack.enter_context(listening(HTTPServer(("127.0.0.1", 0), OfficeGateway)))
        self.gateway.received = []
        self.gateway.model_requests = []
        self.gateway.reply_status = 204
        self.base_url = f"http://127.0.0.1:{self.gateway.server_port}/office"
        self.credentials = {"url": self.base_url, "app_id": "journal-test", "token": "private-test-token"}

    def post(self, path, body, content_type="application/json", *, admin=False):
        connection = HTTPConnection("127.0.0.1", self.journal.server_port, timeout=5)
        headers = {"Content-Type": content_type}
        if admin:
            headers["Origin"] = f"http://127.0.0.1:{self.journal.server_port}"
        try:
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            connection.request("POST", path, body=body, headers=headers)
            reply = connection.getresponse()
            return reply.status, json.loads(reply.read())
        finally:
            connection.close()

    def settings(self, action="settings", body=None):
        code, result = self.post("/api/office." + action, body or {}, admin=True)
        self.assertEqual(code, 200, result)
        self.assertNotIn(self.credentials["token"], json.dumps(result))
        self.assertNotIn("token", result)
        return result

    def drain(self):
        for _ in range(12):
            if not office_bot.process_next(server.connection):
                return
        self.fail("office worker kept accepting the same work")

    def test_connection_settings_round_trip_without_disclosing_token(self):
        empty = self.settings()
        self.assertFalse(empty["has_token"])
        self.assertFalse(empty["callback_path"])
        code, _ = self.post("/api/office.save", {"url": self.base_url, "app_id": "journal-test"}, admin=True)
        self.assertEqual(code, 400)
        configured = self.settings("save", self.credentials)
        path = configured["callback_path"]
        self.assertTrue(path.startswith("/"))
        self.assertNotIn(self.credentials["token"], path)
        self.assertTrue(configured["has_token"])
        self.assertEqual(configured["app_id"], "journal-test")
        # Simulate opening the same journal after restarting the app.
        server.INITIALIZED.clear()
        self.assertEqual(self.settings()["callback_path"], path)
        self.assertEqual(self.settings("save", {"url": self.base_url, "app_id": "journal-test"})["callback_path"], path)
        state = self.post("/api/state", {}, admin=True)[1]
        self.assertNotIn(self.credentials["token"], json.dumps(state))

    def test_callback_validates_secret_and_payload_before_queueing(self):
        path = self.settings("save", self.credentials)["callback_path"]
        content = {"sessionId": "session-1", "text": "今天的进展"}
        prefix, separator, secret = path.rpartition("/")
        wrong_path = prefix + separator + ("x" if secret[:1] != "x" else "y") + secret[1:]
        self.assertIn(self.post(wrong_path, content)[0], (401, 403, 404))
        for body in ({}, {"sessionId": "session-1"}, {"sessionId": 3, "text": "你好"},
                     {"sessionId": "", "text": "你好"}, {"sessionId": "session-1", "text": "  "}, b"{"):
            with self.subTest(body=body):
                self.assertEqual(self.post(path, body)[0], 400)
        self.assertEqual(self.post(path, content, "text/plain")[0], 415)
        self.assertFalse(office_bot.process_next(server.connection))
        self.assertEqual(self.gateway.received, [])

    def test_queued_messages_reply_to_original_sessions_and_survive_restart(self):
        path = self.settings("save", self.credentials)["callback_path"]
        sessions = ["channel:小组-23", "thread-008"]
        for ident in sessions:
            code, result = self.post(path, {"sessionId": ident, "text": "本周有哪些计划"})
            self.assertEqual(code, 200, result)
            self.assertIs(result["ok"], True)
        self.assertEqual(self.gateway.received, [])
        server.INITIALIZED.clear()
        self.drain()
        self.assertCountEqual([body["sessionId"] for _, _, body in self.gateway.received], sessions)
        for endpoint, headers, reply in self.gateway.received:
            self.assertEqual(endpoint, "/office/v1/messages")
            self.assertEqual(headers["x-app-id"], self.credentials["app_id"])
            self.assertEqual(headers["x-app-token"], self.credentials["token"])
            self.assertEqual(headers.get_content_type(), "application/json")
            self.assertEqual(set(reply), {"sessionId", "text", "format"})
            self.assertEqual(reply["format"], "markdown")
            self.assertIn("模型不可用", reply["text"])
        self.assertFalse(office_bot.process_next(server.connection))

    def test_new_application_requires_its_own_token_and_retires_old_callback(self):
        old = self.settings("save", self.credentials)["callback_path"]
        new = {"url": self.base_url, "app_id": "new-app"}
        self.assertEqual(self.post("/api/office.save", new, admin=True)[0], 400)
        self.assertEqual(self.settings()["callback_path"], old)
        body = {"sessionId": "office-room", "text": "本周有哪些计划"}
        self.assertEqual(self.post(old, body)[0], 200)
        new_path = self.settings("save", {**new, "token": "new-app-token"})["callback_path"]
        self.assertNotEqual(old, new_path)
        self.assertIn(self.post(old, body)[0], (401, 403, 404))
        self.drain()
        self.assertFalse(any(headers["x-app-id"] == "new-app" for _, headers, _ in self.gateway.received))
        self.assertEqual(self.post(new_path, body)[0], 200)
        self.drain()
        self.assertEqual(self.gateway.received[-1][1]["x-app-token"], "new-app-token")

    def test_weekly_plan_markdown_reaches_the_office_chat_unchanged(self):
        callback = self.settings("save", self.credentials)["callback_path"]
        code, _ = self.post("/api/model.save", {"model": "test", "base_url": "http://127.0.0.1/v1"}, admin=True)
        self.assertEqual(code, 200)
        _, parent = self.post("/api/task.save", {"title": "开发工作日报系统"}, admin=True)
        _, child = self.post("/api/task.save", {"title": "进展时间线", "parent_id": parent["id"]}, admin=True)
        self.assertEqual(self.post("/api/plan.save", {"task_id": child["id"]}, admin=True)[0], 200)

        question = "本周有哪些计划"
        _, web = self.post("/api/assistant.chat", {"message": question}, admin=True)
        self.assertEqual(self.post(callback, {"sessionId": "weekly", "text": question})[0], 200)
        self.drain()
        _, _, message = self.gateway.received[0]
        self.assertEqual(message, {"sessionId": "weekly", "format": "markdown", "text": web["reply"]})
        self.assertIn("\n\n- **开发工作日报系统**\n  - 进展时间线（进行中）", message["text"])

    def test_model_driven_write_is_confirmed_only_in_the_requesting_session(self):
        path = self.settings("save", self.credentials)["callback_path"]
        model = {"model": "office-test", "base_url": f"http://127.0.0.1:{self.gateway.server_port}/model/v1"}
        self.assertEqual(self.post("/api/model.save", model, admin=True)[0], 200)

        def send(room, text):
            self.assertEqual(self.post(path, {"sessionId": room, "text": text})[0], 200)
            self.drain()
            _, _, reply = self.gateway.received[-1]
            self.assertEqual(reply["sessionId"], room)
            return reply["text"]

        self.assertIn("确认", send("first", "有个准备验收清单的活，帮我单列出来"))
        self.assertEqual([body["model"] for body in self.gateway.model_requests], ["office-test"])
        send("second", "确认")
        self.assertEqual(self.post("/api/state", {}, admin=True)[1]["tasks"], [])
        self.assertIn("准备验收清单", send("first", "确认"))
        tasks = self.post("/api/state", {}, admin=True)[1]["tasks"]
        self.assertEqual([task["title"] for task in tasks], ["准备验收清单"])

    def test_retry_delivers_saved_reply_without_running_assistant_again(self):
        path = self.settings("save", self.credentials)["callback_path"]
        self.gateway.reply_status = 503
        self.assertEqual(self.post(path, {"sessionId": "office-room", "text": "本周有哪些计划"})[0], 200)
        self.drain()
        failed_reply, = [body for _, _, body in self.gateway.received]
        self.assertIn("模型不可用", failed_reply["text"])
        self.gateway.reply_status = 200
        # The assistant's answer would change if this request ran again after model setup.
        model = {"name": "offline-fixture", "model": "test", "base_url": "http://127.0.0.1/v1"}
        self.assertEqual(self.post("/api/model.save", model, admin=True)[0], 200)
        with closing(server.connection()) as db, db:
            db.execute("UPDATE office_messages SET retry_at=0")
        self.drain()
        self.assertEqual([body for _, _, body in self.gateway.received], [failed_reply, failed_reply])
