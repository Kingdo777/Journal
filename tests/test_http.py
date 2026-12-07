"""Use real HTTP parsing/serialization and an isolated SQLite database."""
import errno
import io
import json
from contextlib import closing, redirect_stderr
from datetime import date
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import unittest
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class MemoryTransport:
    def __init__(self, request, interface):
        self.incoming = io.BytesIO(request)
        self.outgoing = bytearray()
        self.interface = interface

    def getsockname(self):
        return self.interface, 3002

    def makefile(self, *args):
        return self.incoming

    def sendall(self, data):
        self.outgoing.extend(data)


def http(method, url, body=None, content_type="application/json", legacy_workspace=None, *,
         host="127.0.0.1:3002", origin=None, interface="127.0.0.1", peer="127.0.0.1"):
    if isinstance(body, dict):
        body = json.dumps(body, ensure_ascii=False).encode()
    body = body or b""
    workspace_header = f"X-Workspace: {legacy_workspace}\r\n" if legacy_workspace else ""
    origin_header = f"Origin: {origin}\r\n" if origin is not None else ""
    headers = (f"{method} {url} HTTP/1.1\r\nHost: {host}\r\n{origin_header}{workspace_header}"
               f"Content-Type: {content_type}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n")
    wire = MemoryTransport(headers.encode("ascii") + body, interface)
    server.Request(wire, (peer, 12345), SimpleNamespace(server_port=3002, server_name="journal.test"))
    head, value = bytes(wire.outgoing).split(b"\r\n\r\n", 1)
    if b"Content-Type: application/json" in head:
        value = json.loads(value)
    return int(head.split(b" ", 2)[1]), value


def model_response(content, finish_reason="stop", **message_fields):
    choice = {"message": {"role": "assistant", "content": content, **message_fields}, "finish_reason": finish_reason}
    return io.BytesIO(json.dumps({"choices": [choice]}).encode())


class HttpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.object(server, "DATA", Path(self.temp.name)))
        self.enterContext(patch.object(server, "INITIALIZED", set()))

    def call(self, action, body):
        code, result = http("POST", "/api/" + action, body)
        self.assertEqual(code, 200, result)
        return result

    def add_model(self, name="local"):
        return self.call("model.save", {"name":name, "model":name, "base_url":"http://localhost/v1"})["profile"]["id"]

    def test_manual_update_is_local_and_independent_of_journal_database(self):
        root = Path(self.temp.name)
        origin = "http://127.0.0.1:3002"
        self.enterContext(patch.object(server, "ROOT", root))
        self.enterContext(patch.object(server, "connection", side_effect=AssertionError("update opened database")))
        check = self.enterContext(patch("journal_update.check_for_update"))
        with patch.object(server, "update_install_root", return_value=None):
            self.assertEqual(http("GET", "/api/update-status")[1], {"enabled":False, "can_check":False})
            self.assertEqual(http("POST", "/api/update-check", {}, origin=origin)[0], 409)

        self.enterContext(patch.object(server, "update_install_root", return_value=root))
        (root / "journal-install.json").write_text('{"build":1,"edition":"lite"}')
        self.assertTrue(http("GET", "/api/update-status")[1]["can_check"])
        self.assertFalse(http("GET", "/api/update-status", peer="192.168.1.27")[1]["can_check"])
        for options in ({}, {"origin":"https://other.invalid"}, {"origin":origin,"peer":"192.168.1.27"},
                        {"origin":"http://journal.test:3002","host":"journal.test:3002"}):
            self.assertEqual(http("POST", "/api/update-check", {}, **options)[0], 403)
        self.assertEqual(http("POST", "/api/update-check", {}, "text/plain", origin=origin)[0], 415)
        self.assertEqual(http("POST", "/api/update-check", {"path":"external"}, origin=origin)[0], 400)
        check.assert_not_called()
        for outcome in ({"status":"busy"}, {"status":"current", "build":1},
                        {"status":"error", "message":"无法连接更新服务"}):
            check.return_value = outcome
            code, view = http("POST", "/api/update-check", {}, origin=origin)
            self.assertEqual((code, view["running"], view["status"], view["pending"]), (200, 1, outcome["status"], None))
            self.assertEqual(view.get("message"), outcome.get("message"))
            check.assert_called_with(root)
        state = root / ".journal-updates"
        staged = state / "versions/2"
        staged.mkdir(parents=True)
        (staged / "server.py").touch()
        (state / "current").write_text("2")
        check.return_value = {"status":"current", "build":2}
        self.assertEqual(http("POST", "/api/update-check", {}, origin=origin)[1],
                         {"enabled":True, "can_check":True, "running":1, "pending":2, "status":"ready"})
        self.assertFalse((root/"personal.sqlite3").exists())

    def test_removed_update_proxy_endpoint_cannot_read_or_save_settings(self):
        root = Path(self.temp.name)
        self.enterContext(patch.object(server, "update_install_root", return_value=root))
        endpoint = "/api/update-proxy"
        self.assertEqual(http("GET", endpoint)[0], 404)
        code, _ = http("POST", endpoint, {"url":"http://localhost:7890"}, origin="http://127.0.0.1:3002")
        self.assertIn(code, (400, 404))
        self.assertFalse((root / ".journal-updates/proxy.json").exists())

    def test_task_library_plan_calendar_matches_future_week_previews(self):
        self.enterContext(patch.object(server.domain, "_today", return_value=date(2036, 12, 1)))

        def recurring(title, anchor, interval):
            return self.call("task.save", {"title": title, "kind": "recurring", "auto_plan": True,
                                           "anchor": anchor, "repeat_days": interval})["id"]

        daily = recurring("每日复核", "2036-12-09", 1)
        sparse = recurring("隔周复核", "2036-12-03", 15)
        paused = recurring("暂停的复核", "2036-12-13", 7)
        self.call("task.status", {"id": paused, "status": "paused"})
        normal = self.call("state", {})
        self.assertNotIn("projected_plan_weeks", normal)
        self.assertEqual([(p["task_id"], p["week"]) for p in normal["plans"]], [(sparse, "2036-12-01")])
        library = self.call("state", {"include_plan_calendar": True})
        self.assertEqual(library["plans"], normal["plans"])
        self.assertEqual(library["projected_plan_weeks"], {
            daily: ["2036-12-08", "2036-12-15", "2036-12-22", "2036-12-29"],
            sparse: ["2036-12-01", "2036-12-15"],
        })
        for week in ("2036-12-01", "2036-12-08", "2036-12-15", "2036-12-22", "2036-12-29"):
            with self.subTest(week=week):
                plans = self.call("state", {"day": week})["plans"]
                self.assertEqual({p["task_id"] for p in plans if p["week"] == week},
                                 {task for task, weeks in library["projected_plan_weeks"].items() if week in weeks})
        with closing(server.connection()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM plans").fetchone()[0], 0)

    def test_task_status_returns_only_its_calendar_when_requested(self):
        self.enterContext(patch.object(server.domain, "_today", return_value=date(2036, 12, 1)))
        rule = {"kind": "recurring", "auto_plan": True, "anchor": "2036-12-03", "repeat_days": 7}
        task = self.call("task.save", {**rule, "title": "周三巡检"})
        other = self.call("task.save", {**rule, "title": "独立复核"})
        history = self.call("plan.save", {"task_id": task["id"], "week": "2036-11-24"})
        view_day = "2036-12-10"
        def change(status, **options):
            return {"id": task["id"], "expected_updated_at": task["updated_at"], "status": status, **options}

        for status in ("paused", "active"):
            receipt = self.call("task.status", change(status, calendar_day=view_day))
            task["updated_at"] = receipt["updated_at"]
            state = self.call("state", {"day": view_day, "include_plan_calendar": True})
            self.assertEqual(receipt["plans"], [p for p in state["plans"] if p["task_id"] == task["id"]])
            self.assertIn(history["id"], [p["id"] for p in receipt["plans"]])
            self.assertTrue(all(p["status"] == status for p in receipt["plans"]))
            self.assertEqual(receipt["projected_plan_weeks"], state["projected_plan_weeks"].get(task["id"], []))
            self.assertEqual("2036-12-08" in receipt["projected_plan_weeks"], status == "active")
            self.assertIn(other["id"], state["projected_plan_weeks"])

        self.assertEqual(http("POST", "/api/task.status", change("paused", calendar_day="invalid"))[0], 400)
        # Invalid calendar input rolls back the write, so the previous version can still be used.
        self.assertEqual(set(self.call("task.status", change("paused"))), {"id", "updated_at"})

    def test_next_week_carry_is_visible_in_library_and_preview_can_record_progress(self):
        clock = self.enterContext(patch.object(server.domain, "_today", return_value=date(2026, 12, 6)))
        task = self.call("task.save", {"title": "发布验收"})["id"]
        self.call("plan.save", {"task_id": task})
        self.call("task.save", {"title": "隔周巡检", "kind": "recurring", "auto_plan": True,
                                "anchor": "2026-12-06", "repeat_days": 14})
        week = "2026-12-07"
        state = self.call("state", {"day": week, "include_plan_calendar": True})
        preview, = [p for p in state["plans"] if p["week"] == week]
        self.assertEqual(preview["task_id"], task)
        self.assertIn(week, state["projected_plan_weeks"][task])
        self.assertNotIn("2026-12-14", state["projected_plan_weeks"][task])
        with closing(server.connection()) as db:
            self.assertIsNone(db.execute("SELECT id FROM plans WHERE week=?", (week,)).fetchone())
        entry = {"plan_id": preview["id"], "day": week, "title": "联调通过", "client_token": "entry-once"}
        receipt = self.call("entry.save", entry)
        self.assertEqual(self.call("entry.save", entry), receipt)
        select = {"week": week, "task_id": task, "client_token": "plan-once"}
        self.assertEqual(self.call("plan.save", select)["id"], preview["id"])
        self.assertEqual(self.call("plan.save", select)["id"], preview["id"])
        clock.return_value = date(2026, 12, 7)
        arrived = self.call("state", {})
        self.assertEqual([p["id"] for p in arrived["plans"] if p["week"] == week], [preview["id"]])
        self.assertEqual([e["plan_id"] for e in arrived["entries"]], [preview["id"]])

    def test_carried_plan_confirmation_survives_sunday_to_monday(self):
        clock = self.enterContext(patch.object(server.domain, "_today", return_value=date(2026, 12, 6)))
        self.add_model()
        task = self.call("task.save", {"title": "发布验收"})["id"]
        self.call("plan.save", {"task_id": task})
        monday = "2026-12-07"
        plans = self.call("state", {"day": monday})["plans"]
        preview, = [p for p in plans if p["week"] == monday]
        params = {"task_id": task, "plan_id": preview["id"], "day": monday, "title": "核对清单"}
        card = self.call("assistant.chat", {"message": "操作 work.record " + json.dumps(params)})["operation"]
        clock.return_value = date(2026, 12, 7)
        result = self.call("assistant.execute", {"token": card["token"]})["result"]
        self.assertEqual(result["plan_id"], preview["id"])

    def test_lan_page_and_same_origin_api(self):
        interface = "192.168.1.27"
        host = f"{interface}:3002"
        self.assertEqual(http("GET", "/", host=host, interface=interface)[0], 200)

        def post(host, origin):
            return http("POST", "/api/state", {}, host=host, origin=origin, interface=interface)[0]

        self.assertEqual(post(host, f"http://{host}"), 200)
        self.assertEqual(post("journal.test:3002", "http://journal.test:3002"), 200)
        self.assertEqual(post(host, "http://other.invalid:3002"), 403)
        self.assertEqual(post(host, f"http://{interface}:3003"), 403)
        self.assertEqual(post("other.invalid:3002", "http://other.invalid:3002"), 403)
        self.assertEqual(post(f"{interface}:3003", f"http://{interface}:3003"), 403)

    def test_occupied_fixed_port_exits_without_reusing_listener(self):
        bind = self.enterContext(patch.object(socket.socket, "bind", side_effect=OSError(errno.EADDRINUSE, "address in use")))
        connect = self.enterContext(patch.object(socket, "create_connection", side_effect=AssertionError("unexpected connection")))
        browse = self.enterContext(patch.object(server.webbrowser, "open"))
        for extra_args in ([], ["--port", "3002"]):
            with self.subTest(args=extra_args):
                args = ["server.py", "--data-dir", self.temp.name, "--open", *extra_args]
                with patch.object(sys, "argv", args), self.assertRaises(SystemExit) as failure:
                    server.main()
                self.assertNotIn(failure.exception.code, (None, 0))
                bind.assert_called_once_with(("0.0.0.0", 3002))
                bind.reset_mock()
                connect.assert_not_called()
                browse.assert_not_called()

    def test_port_override_is_rejected_before_listening(self):
        self.enterContext(patch.object(sys, "argv", ["server.py", "--port", "3003", "--data-dir", self.temp.name]))
        bind = self.enterContext(patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected bind")))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
            server.main()
        self.assertNotIn(failure.exception.code, (None, 0))
        bind.assert_not_called()

    def test_app_assets_and_single_journal(self):
        for url in ("/", "/base.css", "/app.js", "/tasks.js", "/reports.js", "/assistant.js", "/api/health"):
            self.assertEqual(http("GET", url)[0], 200, url)
        self.assertEqual(http("GET", "/../server.py")[0], 404)
        self.assertNotIn("切换工作区".encode(), http("GET", "/")[1])
        initial = self.call("state", {})
        self.assertEqual(initial["tasks"], [])
        self.assertNotIn("workspace", initial)
        self.assertFalse((server.DATA / "demo.sqlite3").exists())
        legacy_demo = server.DATA / "demo.sqlite3"
        legacy_demo.write_bytes(b"existing example database")
        self.assertEqual(http("POST", "/api/task.save", {"title": "示例任务"}, legacy_workspace="demo")[0], 409)
        self.assertEqual(http("POST", "/api/state", {}, legacy_workspace="personal")[1]["tasks"], [])
        self.assertEqual(legacy_demo.read_bytes(), b"existing example database")

    def test_week_plan_task_files_survive_partial_edits_and_can_be_cleared(self):
        day = "2026-12-01"
        raw = b"task-only file"
        code, file = http("POST", "/api/upload?name=check.txt", raw, "application/octet-stream")
        self.assertEqual(code, 201)
        root = self.call("task.save", {"title": "交付"})["id"]
        body = "核对清单\n保留签字页"
        result = self.call("plan.save", {"week": day, "new_task": {
            "title": "验收", "parent_id": root, "detail": body,
            "attachments": [{"id": file["id"], "name": "错误文件名"}, file["id"]]}})
        task_id = result["task_id"]
        self.call("task.save", {"id": task_id, "title": "交付验收"})
        code, error = http("POST", "/api/task.pin", {"id": task_id, "pinned": True})
        self.assertEqual(code, 400)
        self.assertIn("一级任务", error["error"])
        self.call("task.status", {"id": task_id, "status": "done"})
        self.assertEqual(http("POST", "/api/task.save", {"id":task_id, "detail":"更改", "attachments":["missing"]})[0], 400)
        state = self.call("state", {"day": day})
        tasks = {t["id"]:t for t in state["tasks"]}
        self.assertEqual((tasks[root]["detail"], tasks[root]["attachments"]), ("", []))
        original = tasks[task_id]
        self.assertEqual((original["detail"], original["attachments"]), (body, [{"id":file["id"], "name":"check.txt"}]))
        self.assertEqual(state["entries"], [])
        self.assertEqual(http("GET", "/files/"+file["id"])[1], raw)
        self.call("task.save", {"id":task_id, "expected_updated_at":original["updated_at"], "detail":"", "attachments":[]})
        cleared = next(t for t in self.call("state", {"day":day})["tasks"] if t["id"] == task_id)
        self.assertEqual((cleared["detail"], cleared["attachments"], cleared["parent_id"]), ("", [], root))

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
        for period in ("day", "week"):
            self.assertIn("核验完成", self.call("report.get", {"period": period, "day": today})["markdown"])
        for period in ("month", "year"):
            report = self.call("report.get", {"period": period, "day": today})
            self.assertEqual(report["markdown"], "")
            self.assertIn("核验完成", [entry["title"] for entry in report["entries"]])
        self.assertIn("初次验证", self.call("report.snapshot", {"id": before["id"]})["markdown"])
        self.assertEqual(http("GET", "/files/" + file["id"])[1], binary)
        self.assertEqual(http("GET", "/files/" + file["id"]+"?space=personal")[1], binary)
        self.assertEqual(http("GET", "/files/" + file["id"]+"?space=demo")[0], 404)
        self.assertEqual(http("POST", "/api/entry.save", {"plan_id": plan, "day": "2000-01-01", "title": "错周"})[0], 400)

    def test_ai_report_reads_and_failed_regenerations_preserve_the_saved_edition(self):
        self.enterContext(patch.object(server.domain, "_today", return_value=date(2026, 4, 7)))
        self.add_model()
        month = {"period":"month", "day":"2026-04-01"}
        task = self.call("task.save", {"title":"交付验收"})["id"]
        self.call("entry.save", {"task_id":task, "day":"2026-04-02", "title":"完成回归",
                                 "detail":"24 项验收用例全部通过。", "is_key":True})
        first = "## 主要成果\n交付验收完成回归，24 项用例全部通过。"
        second = "## 交付质量\n两轮回归均通过；第二轮覆盖了新增的兼容性用例。"
        def complete(profile, system, messages, **kwargs):
            source = messages[-1]["content"]
            self.assertIn("24 项验收用例全部通过", source)
            # Recording progress must remain possible while a model is producing a report.
            with closing(server.connection()) as writer:
                writer.execute("PRAGMA busy_timeout=100")
                writer.execute("BEGIN IMMEDIATE")
                writer.rollback()
            return first
        with patch.object(server.assistant_service, "_completion", side_effect=complete) as infer:
            empty = self.call("report.get", month)
            self.assertEqual((empty["markdown"], empty["generated_at"], empty["can_generate"]), ("", None, True))
            infer.assert_not_called()
            generated = self.call("report.generate", month)
            self.assertEqual(generated["markdown"], first)
            self.assertTrue(generated["generated_at"])
            same_month = dict(month, day="2026-04-30")
            self.assertEqual(self.call("report.get", same_month)["markdown"], first)
            self.call("entry.save", {"task_id":task, "day":"2026-04-07", "title":"第二轮回归通过",
                                     "detail":"新增的兼容性用例通过。"})
            self.assertEqual(self.call("report.get", month)["markdown"], first)
            self.assertEqual(self.call("report.get", {"period":"year", "day":month["day"]})["markdown"], "")
            archive = self.call("report.archive", month)
            self.assertEqual(archive["markdown"], first)
            self.assertEqual(infer.call_count, 1)
        with patch.object(server.assistant_service, "_completion", side_effect=ValueError("模型超时")):
            self.assertEqual(http("POST", "/api/report.generate", month)[0], 400)
        with patch.object(server.assistant_service, "_completion", return_value="   "):
            self.assertEqual(http("POST", "/api/report.generate", month)[0], 400)
        with patch.object(server.assistant_service.request, "build_opener") as transport:
            for reason in ("length", "content_filter"):
                clipped = {"choices":[{"finish_reason":reason, "message":{"content":"## 未完整返回的初稿"}}]}
                transport.return_value.open.return_value = io.BytesIO(json.dumps(clipped).encode())
                code, error = http("POST", "/api/report.generate", month)
                self.assertEqual(code, 400)
                self.assertIn("完整", error["error"])
                self.assertNotIn("response_format", json.loads(transport.return_value.open.call_args.args[0].data))
        previous = self.call("report.get", month)
        self.assertEqual((previous["markdown"], previous["generated_at"]), (first, generated["generated_at"]))
        with patch.object(server.assistant_service, "_completion", return_value=second) as infer:
            self.assertEqual(self.call("report.generate", same_month)["markdown"], second)
            self.assertIn("第二轮回归通过", infer.call_args.args[2][-1]["content"])
        self.assertEqual(self.call("report.get", month)["markdown"], second)
        self.assertEqual(self.call("report.snapshot", {"id":archive["id"]})["markdown"], first)

    def test_ai_month_and_year_use_only_their_confirmed_work_through_today(self):
        today = date(2026, 4, 7)
        self.enterContext(patch.object(server.domain, "_today", return_value=today))
        self.add_model()
        task = self.call("task.save", {"title":"平台迁移"})["id"]
        prior_year, prior_month, current, future = "旧版本立项", "完成第一批迁移", "完成双写验证", "全量切换完成"
        for day, title in (("2025-12-30", prior_year), ("2026-02-10", prior_month),
                           ("2026-04-07", current), ("2026-04-20", future)):
            self.call("entry.save", {"task_id":task, "day":day, "title":title})
        for period, expected in (("month", [current]), ("year", [current, prior_month])):
            args = {"period":period, "day":today.isoformat()}
            with self.subTest(period=period), patch.object(server.assistant_service, "_completion",
                                                          return_value="## 阶段成果\n迁移验证完成。") as infer:
                self.call("report.generate", args)
                source = infer.call_args.args[2][-1]["content"]
                for title in (current, prior_month, prior_year, future):
                    self.assertEqual(title in source, title in expected)
                self.assertNotIn(task, source)

    def test_slower_generation_keeps_the_newer_successful_report(self):
        args = {"period":"year", "day":"2026-04-07"}
        self.enterContext(patch.object(server.domain, "_today", return_value=date.fromisoformat(args["day"])))
        self.add_model()
        task = self.call("task.save", {"title":"上线验收"})["id"]
        self.call("entry.save", {"task_id":task, "day":args["day"], "title":"完成首轮验收"})
        newer = "## 交付成果\n已通过两轮验收。"
        def finish_out_of_order(*model_args, **kwargs):
            self.call("entry.save", {"task_id":task, "day":args["day"], "title":"完成第二轮验收"})
            with patch.object(server.assistant_service, "_completion", return_value=newer):
                self.assertEqual(self.call("report.generate", args)["markdown"], newer)
            return "## 交付成果\n已通过第一轮验收。"
        with patch.object(server.assistant_service, "_completion", side_effect=finish_out_of_order):
            self.assertEqual(self.call("report.generate", args)["markdown"], newer)
        self.assertEqual(self.call("report.get", args)["markdown"], newer)

    def test_large_annual_report_includes_early_and_late_milestones_before_synthesis(self):
        args = {"period":"year", "day":"2026-12-31"}
        self.enterContext(patch.object(server.domain, "_today", return_value=date.fromisoformat(args["day"])))
        self.add_model()
        task = self.call("task.save", {"title":"发布流水线改造"})["id"]
        milestones = ["双签名上线", "恢复演练验收", "制品迁移完成", "多平台发布验证"]
        for quarter, title in enumerate(milestones):
            self.call("entry.save", {"task_id":task, "day":f"2026-{1 + quarter * 3:02d}-25",
                                     "title":title, "detail":"该项工作通过验收。" * 45, "is_key":True})
        seen = []
        final = "## 年度交付\n发布流水线从签名验证扩展到多平台交付。"
        def synthesize(profile, system, messages, **kwargs):
            material = messages[-1]["content"]
            titles = [title for title in milestones if title in material]
            if all(title + "已核实" in material for title in milestones):
                return final
            seen.extend(titles)
            return "；".join(title + "已核实" for title in titles) or "已归纳本期计划。"
        with patch.object(server.assistant_service, "REPORT_BATCH_CHARS", 700), \
             patch.object(server.assistant_service, "_completion", side_effect=synthesize):
            result = self.call("report.generate", args)
        self.assertCountEqual(seen, milestones)
        self.assertEqual(result["markdown"], final)
        self.assertEqual(self.call("report.get", args)["markdown"], final)

    def test_report_generation_requires_model_period_and_evidence(self):
        day = "2026-04-07"
        self.enterContext(patch.object(server.domain, "_today", return_value=date.fromisoformat(day)))
        month = {"period":"month", "day":day}
        task = self.call("task.save", {"title":"验收接口"})["id"]
        self.call("entry.save", {"task_id":task, "day":day, "title":"接口联调通过"})
        with patch.object(server.assistant_service, "_completion") as infer:
            code, error = http("POST", "/api/report.generate", month)
            self.assertEqual(code, 400)
            self.assertIn("模型", error["error"])
            self.add_model()
            for args in (dict(month, day="2025-09-07"), dict(month, day="2027-01-01")):
                self.assertFalse(self.call("report.get", args)["can_generate"])
                self.assertEqual(http("POST", "/api/report.generate", args)[0], 400)
            for period in ("day", "week"):
                self.assertEqual(http("POST", "/api/report.generate", dict(month, period=period))[0], 400)
            week = self.call("report.get", dict(month, period="week"))
            self.assertEqual([entry["title"] for entry in week["entries"]], ["接口联调通过"])
            infer.assert_not_called()

        with patch.object(server.domain, "_today", return_value=date(2026, 5, 14)):
            self.call("task.status", {"id":task, "status":"paused"})
            may = dict(month, day="2026-05-14")
            report = self.call("report.get", may)
            self.assertEqual(report["entries"], [])
            self.assertTrue(report["can_generate"])
            with patch.object(server.assistant_service, "_completion", return_value="验收接口已挂起。") as infer:
                self.call("report.generate", may)
                self.assertIn("挂起", infer.call_args.args[2][-1]["content"])

    def test_entry_save_changes_match_state_for_retries_edits_and_recurring_previews(self):
        today = "2026-12-03"
        self.enterContext(patch.object(server.domain, "_today", return_value=date.fromisoformat(today)))
        task = self.call("task.save", {"title": "巡检", "kind": "recurring", "anchor": today,
                                       "auto_plan": True, "repeat_days": 1})["id"]
        code, file = http("POST", "/api/upload?name=notes.txt", b"test", content_type="application/octet-stream")
        self.assertEqual(code, 201)
        future = "2026-12-08"
        request = {"task_id": task, "day": future, "title": "巡检记录", "attachments": [file],
                   "is_key": True, "include_changes": True, "view_day": future, "client_token": "save-once"}

        def assert_matches_state(saved, view_day):
            view = self.call("state", {"day": view_day})
            self.assertEqual(saved["entry"], next(row for row in view["entries"] if row["id"] == saved["id"]))
            self.assertEqual(saved["plan"], next(row for row in view["plans"] if row["id"] == saved["entry"]["plan_id"]))

        saved = self.call("entry.save", request)
        self.assertEqual(saved["entry"]["attachments"], [file])
        self.assertIs(saved["entry"]["is_key"], True)
        self.assertEqual(len(saved["plan"]["occurrences"]), 7)
        assert_matches_state(saved, future)
        replayed = self.call("entry.save", {**request, "view_day": today})
        self.assertEqual(replayed["id"], saved["id"])
        self.assertEqual(len(replayed["plan"]["occurrences"]), 1)
        assert_matches_state(replayed, today)

        other = self.call("task.save", {"title": "复核"})["id"]
        edit = {"id": saved["id"], "expected_updated_at": saved["updated_at"], "task_id": other,
                "day": today, "detail": "补充说明", "include_changes": True}
        changed = self.call("entry.save", edit)
        self.assertEqual(changed["plan"]["task_id"], other)
        self.assertEqual(changed["entry"]["attachments"], [file])
        assert_matches_state(changed, today)
        self.assertEqual(http("POST", "/api/entry.save", edit)[0], 400)
        self.assertEqual(self.call("entry.save", {**request, "include_changes": False}),
                         {"id": saved["id"], "updated_at": changed["updated_at"]})

    def test_day_marks_persist_by_week_and_can_be_changed_or_cleared(self):
        self.enterContext(patch.object(server.domain, "_today", return_value=date(2027, 1, 9)))
        weekend = {"day":"2027-01-03", "kind":"rest"}
        self.assertEqual(self.call("day.mark", weekend), weekend)
        weekend["kind"] = "overtime"
        self.assertEqual(self.call("day.mark", weekend), self.call("day.mark", weekend))
        today = {"day":"2027-01-09", "kind":"rest"}
        self.call("day.mark", today)
        server.INITIALIZED.clear()
        self.assertEqual(self.call("state", {"day":"2026-12-31"})["day_marks"], [weekend])
        self.assertEqual(self.call("state", {})["day_marks"], [today])
        for change in ({"day":"2027-01-04","kind":"overtime"}, {"kind":"unknown"}, {"day":"2027-01-10"}):
            self.assertEqual(http("POST", "/api/day.mark", {**today, **change})[0], 400)
        self.assertEqual(http("POST", "/api/day.mark", {"day":today["day"]})[0], 400)
        self.assertEqual(self.call("state", {})["day_marks"], [today])
        cleared = {**today, "kind":None}
        self.assertEqual(self.call("day.mark", cleared), cleared)
        self.assertEqual(self.call("day.mark", cleared), cleared)
        self.assertEqual(self.call("state", {})["day_marks"], [])

    def test_holiday_and_makeup_dates_use_the_same_rules_in_chat_and_calendar(self):
        self.enterContext(patch.object(server.domain, "_today", return_value=date(2026, 10, 10)))
        self.add_model()
        holiday, makeup, ordinary = "2026-10-01", "2026-10-10", "2026-10-09"
        view = self.call("state", {"day": holiday})
        self.assertEqual(view["calendar_days"][holiday]["kind"], "holiday")
        self.assertEqual(view["calendar_days"][makeup]["kind"], "workday")
        self.assertIn(2026, view["calendar_years"])
        for workday in (ordinary, makeup):
            for kind in ("rest", "overtime"):
                self.assertEqual(http("POST", "/api/day.mark", {"day":workday, "kind":kind})[0], 400)
        with closing(server.connection()) as db, db:
            db.execute("INSERT INTO day_marks(day,kind) VALUES(?,?)", (ordinary, "rest"))
        self.assertFalse(any(m["day"] == ordinary for m in self.call("state", {"day":ordinary})["day_marks"]))
        self.call("day.mark", {"day":ordinary, "kind":None})
        def day_status():
            return self.call("assistant.chat", {"message":'操作 day.list '+json.dumps({"day":holiday})})["reply"]
        self.assertIn("默认", day_status())
        with patch.object(server.assistant_service, "_completion", side_effect=AssertionError("expected a local command")):
            preview = self.call("assistant.chat", {"day":holiday, "message":"把今天标记为加班"})["operation"]
        self.assertEqual(preview["params"], {"day":holiday, "kind":"overtime"})
        self.assertIn("默认", day_status())
        self.call("assistant.execute", {"token": preview["token"]})
        self.assertIn("手动", day_status())
        self.call("day.mark", {"day":holiday, "kind":"rest"})
        task_id = self.call("task.save", {"title":"发布值班"})["id"]
        self.call("entry.save", {"task_id":task_id, "day":holiday, "title":"核对发布记录"})
        self.assertIn("加班", day_status())
        self.assertIn("进展", day_status())
        self.assertEqual(self.call("state", {"day":holiday})["day_marks"], [])
        self.assertEqual(http("POST", "/api/day.mark", {"day":holiday, "kind":"rest"})[0], 400)

    def test_confirmed_progress_replaces_rest_on_the_actual_work_day(self):
        self.enterContext(patch.object(server.domain, "_today", return_value=date(2027, 1, 4)))
        self.add_model()
        task = self.call("task.save", {"title":"校对资料"})["id"]
        saturday = {"day":"2027-01-02", "kind":"rest"}
        sunday = {"day":"2027-01-03", "kind":"rest"}
        for mark in (saturday, sunday):
            self.call("day.mark", mark)
        entry = {"task_id":task, "day":saturday["day"], "title":"完成校对"}
        card = self.call("assistant.chat", {"message":"操作 entry.save "+json.dumps(entry)})["operation"]
        week = {"day":saturday["day"]}
        self.assertEqual(self.call("state", week)["day_marks"], [saturday, sunday])
        saved = self.call("assistant.execute", {"token":card["token"]})["result"]["id"]
        self.assertEqual(self.call("state", week)["day_marks"], [sunday])
        self.assertEqual(http("POST", "/api/day.mark", saturday)[0], 400)
        self.call("entry.save", {"id":saved, "day":sunday["day"]})
        self.assertEqual(self.call("state", week)["day_marks"], [])
        self.assertEqual(http("POST", "/api/day.mark", sunday)[0], 400)
        overtime = {**sunday, "kind":"overtime"}
        self.call("day.mark", overtime)
        self.call("entry.save", {**entry, "day":sunday["day"], "title":"再次校对"})
        state = self.call("state", week)
        self.assertEqual(state["day_marks"], [overtime])
        self.assertEqual(len(state["entries"]), 2)

    def test_assistant_day_marks_require_confirmation_and_recheck_changes(self):
        self.add_model()
        self.enterContext(patch.object(server.domain, "_today", return_value=date(2027, 1, 4)))
        sunday = "2027-01-03"

        def card(kind):
            cmd = "操作 day.mark " + json.dumps({"day":sunday, "kind":kind})
            return self.call("assistant.chat", {"message":cmd})["operation"]

        rest = card("rest")
        self.assertIn("休息", rest["summary"])
        self.assertIn(sunday, rest["summary"])
        self.assertEqual(self.call("state", {"day":sunday})["day_marks"], [])
        self.call("day.mark", {"day":sunday, "kind":"overtime"})
        self.assertEqual(http("POST", "/api/assistant.execute", {"token":rest["token"]})[0], 400)

        answer = {"intent":"operation", "action":"day.list", "params":{}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(answer)) as model:
            reply = self.call("assistant.chat", {"day":sunday, "message":"这周哪天来加班了？"})
        state = json.loads(model.call_args.args[2][-1]["content"])["工作记录上下文"]
        self.assertEqual(state["当周每日标记"], [
            {"day":"2027-01-01", "kind":"rest", "source":"default"},
            {"day":"2027-01-02", "kind":"rest", "source":"default"},
            {"day":sunday, "kind":"overtime", "source":"manual"},
        ])
        self.assertIn(sunday, reply["reply"])
        self.assertIn("加班", reply["reply"])
        self.assertNotIn("operation", reply)

        undo = card(None)
        self.assertIn("撤销加班", undo["summary"])
        receipt = self.call("assistant.execute", {"token":undo["token"]})
        self.assertEqual(receipt["result"], {"day":sunday, "kind":None})
        self.assertEqual(self.call("assistant.execute", {"token":undo["token"]}), receipt)
        self.assertEqual(self.call("state", {"day":sunday})["day_marks"], [])

    def test_completed_work_proposes_a_new_task_then_reuses_it(self):
        self.add_model()
        chat = {"day":"2026-11-30", "message":"昨天完成了一个年度审计清单核对任务，系统里可能没有，把它记下来"}
        preview = self.call("assistant.chat", chat)["operation"]
        self.assertEqual(preview["action"], "work.record")
        self.assertEqual(preview["params"]["task_title"], "年度审计清单核对")
        self.assertEqual(preview["params"]["day"], "2026-11-29")
        self.assertEqual(self.call("state", {})["tasks"], [])
        self.call("assistant.cancel", {"token":preview["token"]})
        self.assertEqual(http("POST", "/api/assistant.execute", {"token":preview["token"]})[0], 400)
        token = self.call("assistant.chat", chat)["operation"]["token"]
        receipt = self.call("assistant.execute", {"token":token})
        self.assertEqual(receipt, self.call("assistant.execute", {"token":token}))
        next_card = self.call("assistant.chat", chat)["operation"]
        self.assertEqual(next_card["params"]["task_id"], receipt["result"]["task_id"])
        self.assertNotIn("task_title", next_card["params"])

    def test_scoped_inputs_and_contextual_edit(self):
        self.add_model()
        refusal = {"intent":"out_of_scope", "action":"task.save", "params":{"title":"不应创建"}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(refusal)):
            for msg in ("你能给我写首诗吗", "帮我推荐一款能帮我完成任务的游戏", "帮我做一个采购任务的法律风险分析",
                        "晚饭吃啥好呢？", "1+1 等于几"):
                with self.subTest(message=msg):
                    reply = self.call("assistant.chat", {"message":msg})
                    self.assertEqual((reply["intent"], reply["drafts"]), ("out_of_scope", []))
                    self.assertNotIn("operation", reply)
        self.assertEqual(self.call("state", {})["tasks"], [])
        clarify = {"intent":"clarify", "question":"要记录清单核对遇到的阻碍吗？"}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(clarify)):
            pending = self.call("assistant.chat", {"message":"我今天没有完成清单核对任务"})
        self.assertEqual(pending["intent"], "clarify")
        self.assertNotIn("operation", pending)
        self.assertEqual(self.call("state", {})["entries"], [])
        self.assertIn("粘贴", self.call("assistant.chat", {"message":"如何在本应用中添加附件？"})["reply"])
        task_id = self.call("task.save", {"title":"验收"})["id"]
        prefill = {"message":"请更新任务「验收」，具体修改为：", "task_id":task_id}
        self.assertNotIn("operation", self.call("assistant.chat", prefill))
        proposal = {"intent":"operation", "action":"task.save", "params":{"title":"发布验收"}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(proposal)):
            edit = self.call("assistant.chat", {**prefill,"message":prefill["message"]+"名称改为发布验收"})["operation"]
        self.assertEqual(edit["params"], {"id":task_id,"title":"发布验收"})

    def test_natural_plan_question_and_followup_use_model_and_journal(self):
        self.add_model()
        day = "2026-11-30"
        for name, week in (("工单 WJ-17 资料校订", day), ("打印签收单", "2026-11-23")):
            task = self.call("task.save", {"title": name})["id"]
            self.call("plan.save", {"task_id": task, "week": week})

        def list_week(week):
            return json.dumps({"intent":"operation", "action":"plan.list", "params":{"week":week}})

        question = "接下来几天轮到我忙活哪几件事？"
        with patch.object(server.assistant_service, "_completion",
                          side_effect=[list_week(day), list_week("2026-11-23")]) as infer:
            current = self.call("assistant.chat", {"day":day, "message":question})
            self.assertEqual(current["intent"], "query")
            self.assertIn("工单 WJ-17 资料校订", current["reply"])
            membership, = current["references"]
            for identifier in (membership["id"], membership["task_id"]):
                self.assertNotIn(identifier, current["reply"])
            history = [{"role":"user", "content":question}, {"role":"assistant", "content":current["reply"],
                                                             "references":current["references"]}]
            previous = self.call("assistant.chat", {"day":day, "message":"那上一轮呢？", "history":history})
            self.assertEqual(previous["intent"], "query")
            self.assertIn("打印签收单", previous["reply"])
            self.assertNotIn("资料校订", previous["reply"])
            self.assertEqual(infer.call_count, 2)
            messages = infer.call_args.args[2]
            self.assertEqual(messages[:-1], [{"role":m["role"], "content":m["content"]} for m in history])
            context = json.loads(messages[-1]["content"])["工作记录上下文"]
            self.assertEqual(context["最近清单引用"][0]["条目"][0]["id"], membership["id"])

    def test_colloquial_progress_is_a_draft_until_confirmed(self):
        self.add_model()
        day = "2026-11-30"
        task = self.call("task.save", {"title":"打样"})["id"]
        plan = self.call("plan.save", {"task_id":task, "week":day})["id"]
        title = "两版样张送达工厂"
        proposed = {"intent":"draft", "drafts":[{"title":title, "plan_id":plan, "day":day}]}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(proposed)) as infer:
            result = self.call("assistant.chat", {"day":day, "message":"两版样张都到厂里师傅手上啦。"})
        infer.assert_called_once()
        self.assertEqual(result["intent"], "draft")
        self.assertEqual([row["title"] for row in result["drafts"]], [title])
        self.assertEqual(self.call("state", {})["entries"], [])
        self.call("entry.save", result["drafts"][0])
        self.assertEqual([row["title"] for row in self.call("state", {})["entries"]], [title])

    def test_question_about_unfinished_tasks_uses_task_status(self):
        self.add_model()
        self.call("task.save", {"title":"核准样张"})
        finished = self.call("task.save", {"title":"寄样"})["id"]
        self.call("task.status", {"id":finished, "status":"done"})
        lookup = {"intent":"operation", "action":"task.list", "params":{"status":"active"}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(lookup)) as infer:
            result = self.call("assistant.chat", {"message":"我今天没完成哪些任务？"})
        infer.assert_called_once()
        self.assertEqual(result["intent"], "query")
        self.assertIn("核准样张", result["reply"])
        self.assertNotIn("寄样", result["reply"])

    def test_ambiguous_message_returns_the_model_question_without_writing(self):
        self.add_model()
        question = "你想改哪一项任务的截止日期？"
        proposed = {"intent":"clarify", "question":question, "action":"task.save", "params":{"title":"不应创建"}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(proposed)) as infer:
            result = self.call("assistant.chat", {"message":"那个帮我往后挪一下。"})
        infer.assert_called_once()
        self.assertEqual((result["intent"], result["reply"], result["drafts"]), ("clarify", question, []))
        self.assertNotIn("operation", result)
        self.assertEqual(self.call("state", {})["tasks"], [])

    def test_assistant_accepts_wrapped_structured_replies_without_repeating_inference(self):
        self.add_model()
        question = "是指上次验收的项目吗？"
        content = json.dumps({"intent": "clarify", "question": question}, ensure_ascii=False)
        for response in ("<think>上轮的示例是 {\"intent\":\"query\"}。</think>\n" + content,
                         "```json\n" + content + "\n```"):
            with self.subTest(response=response), patch.object(server.assistant_service.request, "build_opener") as transport:
                send = transport.return_value.open
                send.side_effect = [model_response(response)]
                result = self.call("assistant.chat", {"message": "还是你前面说的那件事。"})
                self.assertEqual((result["intent"], result["reply"]), ("clarify", question))
                send.assert_called_once()

    def test_assistant_retries_invalid_model_output_before_issuing_one_confirmation(self):
        self.add_model()
        history = [{"role": "user", "content": "先梳理验收范围。"},
                   {"role": "assistant", "content": "要安排复核吗？"}]
        message = {"message": "好，帮我新建复核安排。", "history": history}
        rejected = json.dumps({"intent": "operation", "action": "task.save", "params": {"title": "错误草案"}})
        valid = json.dumps({"intent": "operation", "action": "task.save", "params": {"title": "复核安排"}})
        invalid_replies = {
            "prose": model_response("结果如下：\n" + rejected),
            "two objects": model_response(rejected + "\n" + valid),
            "malformed JSON": model_response('{"intent":"operation",'),
            "missing intent": model_response('{"message":"这里是我的回答"}'),
            "invalid draft list": model_response('{"intent":"draft","drafts":"稍后补充"}'),
            "truncated completion": model_response(rejected, "length"),
            "empty completion": model_response(""),
            "reasoning without an answer": model_response(None, reasoning_content=rejected),
        }
        for count, (case, first) in enumerate(invalid_replies.items(), 1):
            with self.subTest(case=case), patch.object(server.assistant_service.request, "build_opener") as transport:
                send = transport.return_value.open
                send.side_effect = [first, model_response(valid)]
                card = self.call("assistant.chat", message)["operation"]
                self.assertEqual((card["action"], card["params"]["title"]), ("task.save", "复核安排"))
                self.assertEqual(send.call_count, 2)
                for call in send.call_args_list:
                    payload = json.loads(call.args[0].data)
                    self.assertEqual(payload["response_format"], {"type": "json_object"})
                    messages = payload["messages"]
                    self.assertIn(history[0], messages)
                    self.assertIn(history[1], messages)
                    self.assertTrue(any(message["message"] in m["content"] for m in messages if m["role"] == "user"))
                with closing(server.connection()) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM assistant_operations").fetchone()[0], count)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)

    def test_assistant_explains_repeated_invalid_replies_without_applying_anything(self):
        self.add_model()
        private_text = "private-model-text"
        with patch.object(server.assistant_service.request, "build_opener") as transport:
            send = transport.return_value.open
            send.side_effect = [model_response(private_text), model_response("[]")]
            code, result = http("POST", "/api/assistant.chat", {"message": "把前面的事安排一下。"})
        self.assertEqual(code, 400, result)
        self.assertEqual(send.call_count, 2)
        self.assertRegex(result["error"], "重发|再发|重新发送|重试")
        self.assertNotIn("更换", result["error"])
        self.assertNotIn(private_text, result["error"])
        with closing(server.connection()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assistant_operations").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)

    def test_assistant_does_not_retry_credentials_limits_or_filtered_actions(self):
        self.add_model()
        action = json.dumps({"intent": "operation", "action": "task.save", "params": {"title": "须忽略"}})
        responses = [HTTPError("http://localhost/v1", status, "rejected", {}, None) for status in (400, 401, 429)]
        responses.append(model_response(action, finish_reason="content_filter"))
        for response in responses:
            with self.subTest(response=response), patch.object(server.assistant_service.request, "build_opener") as transport:
                send = transport.return_value.open
                send.side_effect = [response]
                code, result = http("POST", "/api/assistant.chat", {"message": "帮我安排那次复核。"})
                self.assertEqual(code, 400, result)
                if isinstance(response, HTTPError):
                    self.assertIn(str(response.code), result["error"])
                send.assert_called_once()
        with closing(server.connection()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assistant_operations").fetchone()[0], 0)

    def test_assistant_reads_only_visible_parts_of_a_structured_chat_completion(self):
        self.add_model()
        parts = [{"type": "thinking", "text": "请考虑以下候选操作……"},
                 {"type": "reasoning", "text": '{"intent":"query"}'},
                 {"type": "text", "text": '{"intent":'},
                 {"type": "output_text", "text": '"clarify",'},
                 {"text": '"question":"你指哪次复核？"}'}]
        with patch.object(server.assistant_service.request, "build_opener") as transport:
            send = transport.return_value.open
            send.side_effect = [model_response(parts)]
            reply = self.call("assistant.chat", {"message": "把那次复核再安排一下。"})
            self.assertEqual((reply["intent"], reply["reply"]), ("clarify", "你指哪次复核？"))
            send.assert_called_once()

    def test_assistant_falls_back_when_provider_explicitly_rejects_json_mode(self):
        self.add_model("legacy-" + Path(self.temp.name).name)
        detail = {"error": {"type": "invalid_request_error", "param": "response_format",
                            "message": "response_format is not supported by this model"}}
        unsupported = HTTPError("http://localhost/v1", 400, "Invalid request", {}, io.BytesIO(json.dumps(detail).encode()))
        with patch.object(server.assistant_service.request, "build_opener") as transport:
            send = transport.return_value.open
            clarification = '{"intent":"clarify","question":"哪次复核？"}'
            send.side_effect = [unsupported, model_response(clarification), model_response(clarification)]
            request = {"message": "把那次复核往后排。"}
            reply = self.call("assistant.chat", request)
            self.assertEqual(reply["reply"], "哪次复核？")
            strict, fallback = [json.loads(call.args[0].data) for call in send.call_args_list]
            self.assertEqual(strict["response_format"], {"type": "json_object"})
            self.assertNotIn("response_format", fallback)
            self.assertEqual(strict["messages"], fallback["messages"])
            self.call("assistant.chat", request)
            self.assertEqual(send.call_count, 3)
            self.assertNotIn("response_format", json.loads(send.call_args.args[0].data))

    def test_confirmed_clarification_returns_entire_hierarchy_in_one_card(self):
        self.add_model()
        question = "给资料交接加个子任务样张校订，把子任务关联到本周计划上。"
        history = [{"role":"user", "content":question},
                   {"role":"assistant", "content":"没有「资料交接」这个父任务，需要先创建它，再新建子任务「样张校订」并加入本周计划吗？"}]
        partial = {"intent":"operation", "action":"task.save", "params":{"title":"资料交接"}}
        complete = {"intent":"operation", "action":"plan.save", "params":{
            "new_parent":{"title":"资料交接"}, "new_task":{"title":"样张校订"}}}
        with patch.object(server.assistant_service, "_completion",
                          side_effect=[json.dumps(partial), json.dumps(complete)]) as infer:
            preview = self.call("assistant.chat", {"message":"是的", "day":"2026-12-02", "history":history})
        self.assertEqual(infer.call_count, 2)
        card = preview["operation"]
        self.assertEqual(card["action"], "plan.save")
        self.assertEqual(self.call("state", {})["tasks"], [])
        with closing(server.connection()) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT action FROM assistant_operations")], ["plan.save"])
        self.call("assistant.execute", {"token":card["token"]})
        state = self.call("state", {"day":"2026-12-02"})
        parent = next(t for t in state["tasks"] if t["title"] == "资料交接")
        self.assertEqual([t["title"] for t in state["tasks"] if t["parent_id"] == parent["id"]], ["样张校订"])
        self.assertEqual([(p["title"], p["week"]) for p in state["plans"]], [("样张校订", "2026-11-30")])

    def test_incomplete_hierarchy_proposal_is_not_offered_for_confirmation(self):
        self.add_model()
        message = "新建父任务「资料交接」和子任务「样张校订」，子任务加入本周计划。"
        partial = {"intent":"operation", "action":"task.save", "params":{"title":"资料交接"}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(partial)) as infer:
            response = self.call("assistant.chat", {"message":message})
            self.assertEqual(infer.call_count, 2)
            self.assertEqual(response["intent"], "clarify")
            self.assertNotIn("operation", response)
            with closing(server.connection()) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM assistant_operations").fetchone()[0], 0)
            next_request = {"message":"这次只建父任务「资料交接」，其他都先放一放。",
                            "history":[{"role":"user", "content":message},
                                       {"role":"assistant", "content":response["reply"]}]}
            revised = self.call("assistant.chat", next_request)["operation"]
        self.assertEqual(revised["action"], "task.save")
        self.assertEqual(revised["params"]["title"], "资料交接")
        self.assertEqual(self.call("state", {})["tasks"], [])

    def test_configured_model_uses_skill_and_validates_proposed_actions(self):
        profile = self.call("model.save", {"name":"隔离测试","model":"test","base_url":"http://127.0.0.1:8900/v1"})["profile"]
        self.call("model.default", {"chat_profile":profile["id"]})
        task_id = self.call("task.save", {"title":"发布验收"})["id"]
        proposed = {"intent":"operation","action":"plan.save","params":{
            "task_id":task_id,"week":"2026-11-30"}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(proposed)) as completion:
            card = self.call("assistant.chat", {"message":"这周安排一下发布验收任务"})["operation"]
            self.assertIn("工作手记操作指南", completion.call_args.args[1])
            self.assertIn("work.record", completion.call_args.args[1])
            self.assertEqual(self.call("state", {})["plans"], [])
            self.call("assistant.execute", {"token":card["token"]})
            self.assertEqual(self.call("state", {})["plans"][0]["title"], "发布验收")
        unknown = {"intent":"operation","action":"shell.run","params":{"cmd":"invalid"}}
        with patch.object(server.assistant_service, "_completion", return_value=json.dumps(unknown)):
            self.assertNotIn("operation", self.call("assistant.chat", {"message":"编辑发布验收任务"}))

    def test_message_and_report_use_selected_profile(self):
        day = "2026-11-30"
        self.enterContext(patch.object(server.domain, "_today", return_value=date.fromisoformat(day)))
        first, second = self.add_model("first"), self.add_model("second")
        self.assertEqual(self.call("model.list", {})["chat_profile"], first)
        task = self.call("task.save", {"title":"联调"})["id"]
        self.call("entry.save", {"task_id":task, "day":day, "title":"验证完成"})
        self.call("model.default", {"profile_id":first})
        message = {"message":"编辑联调任务", "day":day}
        with patch.object(server.assistant_service, "_completion", return_value='{"intent":"query","reply":"已查询"}') as infer:
            self.call("assistant.chat", message)
            self.assertEqual(infer.call_args.args[0]["id"], first)
            self.call("assistant.chat", {**message, "profile_id":second})
            self.assertEqual(infer.call_args.args[0]["id"], second)
            infer.reset_mock()
            self.assertEqual(http("POST", "/api/assistant.chat", {**message, "profile_id":""})[0], 400)
            infer.assert_not_called()
            for action, payload in [("assistant.chat", {"message":"生成月报","day":day}),
                                    ("assistant.report", {"period":"month","day":day})]:
                infer.return_value = "报告正文"
                self.call(action, {**payload, "profile_id":second})
                self.assertEqual(infer.call_args.args[0]["id"], second)
                infer.reset_mock()
                self.assertEqual(http("POST", "/api/" + action, {**payload, "profile_id":""})[0], 400)
                infer.assert_not_called()
        self.assertEqual(self.call("state", {})["settings"]["chat_profile"], first)
        self.call("model.delete", {"id":second})
        self.assertEqual(http("POST", "/api/assistant.chat", {**message, "profile_id":second})[0], 400)
        self.assertEqual(http("POST", "/api/model.default", {"profile_id":second})[0], 400)
        self.assertEqual(self.call("state", {})["settings"]["chat_profile"], first)
        self.call("model.delete", {"id":first})
        self.assertEqual(self.call("state", {})["settings"]["chat_profile"], "")

    def test_model_transport_reports_distinct_errors_and_timeouts(self):
        private_detail = "private-test-diagnostic"
        test_key = "test-credential"
        url = "https://example.invalid/private-test-path"
        model = self.call("model.save", {"model":"test", "base_url":url, "api_key":test_key})["profile"]
        question = {"message":"这礼拜都排了啥？"}
        failures = (
            (TimeoutError(private_detail), "超时"),
            (URLError(TimeoutError(private_detail)), "超时"),
            (URLError(socket.gaierror(-2, private_detail)), "解析"),
            (URLError(ssl.SSLCertVerificationError(1, private_detail)), "证书"),
            (HTTPError(url, 503, private_detail, {}, None), "HTTP 503"),
        )
        with patch.object(server.assistant_service.request, "build_opener") as build, self.assertLogs(level="WARNING") as logs:
            open_request = build.return_value.open
            for failure, expected in failures:
                with self.subTest(failure=failure):
                    open_request.side_effect = failure
                    code, body = http("POST", "/api/assistant.chat", question)
                    self.assertEqual(code, 400)
                    self.assertIn(expected, body["error"])
                    self.assertEqual(open_request.call_args.kwargs["timeout"], 120)
                    for private_value in (private_detail, test_key, url):
                        self.assertNotIn(private_value, body["error"])

            open_request.side_effect = TimeoutError(private_detail)
            probe = self.call("model.test", {"id":model["id"]})
            self.assertFalse(probe["ok"])
            self.assertIn("超时", probe["message"])
            self.assertEqual(open_request.call_args.kwargs["timeout"], 40)
            self.assertNotIn("response_format", json.loads(open_request.call_args.args[0].data))
        diagnostics = "\n".join(logs.output)
        for private_value in (private_detail, test_key, url):
            self.assertNotIn(private_value, diagnostics)

    def test_model_selection_upgrades_and_tracks_configured_connections(self):
        second = self.add_model("B")
        first = self.add_model("A")
        self.assertEqual(self.call("model.list", {})["chat_profile"], second)
        for legacy in ("", "missing"):
            db = server.connection()
            try:
                with db:
                    db.execute("UPDATE assistant_prefs SET chat_profile=?, report_profile=?", (legacy,second))
            finally:
                db.close()
            server.INITIALIZED.clear()  # Reopen older data as the restarted service would.
            self.assertEqual(self.call("state", {})["settings"]["chat_profile"], first)
        message = '操作 model.default ' + json.dumps({"profile_id":second})
        token = self.call("assistant.chat", {"message":message})["operation"]["token"]
        self.call("assistant.execute", {"token":token})
        self.assertEqual(http("POST", "/api/model.default", {"profile_id":""})[0], 400)
        server.INITIALIZED.clear()
        self.assertEqual(self.call("model.list", {})["chat_profile"], second)
        self.call("model.delete", {"id":second})
        listing = self.call("model.list", {})
        self.assertEqual(listing["chat_profile"], first)
        self.assertEqual([p["id"] for p in listing["profiles"]], [first])
        self.assertNotIn("secret", listing["profiles"][0])
        self.assertNotIn("api_key", listing["profiles"][0])

    def test_empty_model_list_prompts_for_setup_on_every_message(self):
        self.assertEqual(self.call("model.list", {}), {"chat_profile":"", "profiles":[]})
        with patch.object(server.assistant_service, "_completion") as infer:
            for payload in ({"message":"今天完成了材料核对任务"}, {"message":"打开任务库"},
                            {"message":"确认", "profile_id":"old"}, {"message":"生成周报", "profile_id":""},
                            {"message":"你好"}, {"message":"", "attachments":["file"]}):
                answer = self.call("assistant.chat", payload)
                self.assertEqual(answer["reply"], "模型不可用，请先添加模型。")
                self.assertEqual(answer["navigation"], {"page":"settings", "focus":"models"})
                self.assertEqual(answer["drafts"], [])
                self.assertNotIn("operation", answer)
            self.assertEqual(http("POST", "/api/assistant.report", {"period":"day"})[0], 400)
            self.assertIn("markdown", self.call("report.get", {"period":"day", "day":"2026-11-30"}))
            infer.assert_not_called()
