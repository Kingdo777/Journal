"""Offline regression tests; all work records and Codex sessions are fixtures."""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assistant_service
import collector
import domain
import reports


class WorklogTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE files(id TEXT PRIMARY KEY,name TEXT,mime TEXT,body BLOB)")
        domain.init(self.db)
        reports.init(self.db)
        assistant_service.init(self.db)
        collector.init(self.db)
        self.day = date(2026, 11, 30)
        clock = patch.object(domain, "_today", side_effect=lambda: self.day)
        clock.start()
        self.addCleanup(clock.stop)

    def command(self, action, **values):
        with self.db:
            return domain.command(self.db, action, values)

    def state(self, day=None):
        with self.db:
            return domain.state(self.db, day or self.day.isoformat())

    def task(self, title="开发日报", kind="long", **values):
        return self.command("task.save", title=title, kind=kind, **values)["id"]

    def plan(self, task, title="验证模型连接", **values):
        data = {"task_id": task, "title": title, "week": self.day.isoformat(), **values}
        return self.command("plan.save", **data)["id"]

    def test_reopen_keeps_task_identity_and_respects_task_kind(self):
        task = self.task()
        for status in ["done", "active", "dropped", "paused", "active"]:
            self.command("task.status", id=task, status=status)
        state = self.state()
        self.assertEqual([(r["id"], r["status"]) for r in state["tasks"]], [(task, "active")])
        self.assertEqual(len(state["events"]), 5)
        self.assertTrue(all(row["task_id"] == task for row in state["events"]))
        for kind in ("ongoing", "recurring"):
            template = self.task("维护任务", kind)
            with self.assertRaises(ValueError):
                self.command("task.status", id=template, status="done")
            for status in ("dropped", "active"):
                self.command("task.status", id=template, status=status)
            goal = self.plan(template, title="处理本次工作")
            for status in ("done", "active"):
                self.command("plan.status", id=goal, status=status)
        child = self.task("子任务", "short", parent_id=task)
        with self.assertRaises(ValueError):
            self.command("task.save", id=task, parent_id=child)

    def test_weekly_preview_does_not_freeze_an_unfinished_goal(self):
        plan = self.plan(self.task(), due="2026-12-02")
        next_week = "2026-12-07"
        projected = self.state(next_week)["plans"]
        self.assertEqual({x["origin"] for x in projected}, {"planned", "carried"})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM plans").fetchone()[0], 1)
        self.command("plan.status", id=plan, status="done")
        self.assertEqual(len(self.state(next_week)["plans"]), 1)
        self.command("plan.status", id=plan, status="paused")
        self.day = date.fromisoformat(next_week)
        first, carried = self.state()["plans"]
        self.assertEqual((carried["lineage"], carried["due"], carried["status"]),
                         (first["lineage"], "2026-12-02", "paused"))
        self.command("plan.status", id=carried["id"], status="done")
        self.assertEqual([(p["id"], p["status"]) for p in self.state()["plans"]],
                         [(plan, "paused"), (carried["id"], "done")])
        self.assertEqual(len(self.state("2026-12-14")["plans"]), 2)

    def test_edit_progress_validates_week_attachments_and_revision(self):
        task = self.task()
        plan = self.plan(task)
        self.db.execute("INSERT INTO files VALUES ('art','截图.png','image/png',X'01')")
        submission = dict(plan_id=plan, day="2026-11-30", title="已接通", client_token="record-once",
                          attachments=[{"id": "art", "name": "wrong-name"}])
        first = self.command("entry.save", **submission)
        with self.assertRaises(ValueError):
            self.command("entry.save", id=first["id"], day="2026-12-07")
        with self.assertRaises(ValueError):
            self.command("entry.save", id=first["id"], attachments=["missing"])
        self.command("entry.save", id=first["id"], title="已接通并验证", expected_updated_at=first["updated_at"])
        with self.assertRaises(ValueError):
            self.command("entry.save", id=first["id"], title="旧编辑", expected_updated_at=first["updated_at"])
        self.assertEqual(self.command("entry.save", **submission)["id"], first["id"])
        entries = self.state()["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["title"], "已接通并验证")
        self.assertEqual(entries[0]["attachments"], [{"id": "art", "name": "截图.png"}])

    def test_recurring_pause_resume_and_independent_overdue_occurrences(self):
        task = self.task("周五巡检", "recurring", repeat_days=7, anchor="2026-12-04", auto_plan=True)
        self.assertEqual(self.state()["plans"][0]["occurrence"], "2026-12-04")
        self.command("task.status", id=task, status="paused")
        self.assertEqual(self.state()["plans"], [])
        self.day = date(2026, 12, 7)
        self.command("task.status", id=task, status="active")
        future = self.state()["plans"][0]
        self.command("plan.save", id=future["id"], expected_updated_at=future["updated_at"], title="本期巡检")
        self.day = date(2026, 12, 18)
        current = {p["occurrence"]: p for p in self.state()["plans"] if p["week"] == "2026-12-14"}
        self.assertEqual(set(current), {"2026-12-11", "2026-12-18"})
        self.assertNotEqual(current["2026-12-11"]["lineage"], current["2026-12-18"]["lineage"])
        self.command("plan.status", id=current["2026-12-11"]["id"], status="done")
        self.assertEqual(next(p for p in self.state()["plans"] if p["id"] == current["2026-12-18"]["id"])["status"], "active")
        self.assertEqual(len(self.state()["plans"]), 3)

    def test_reports_follow_work_day_reopen_and_preserve_sent_editions(self):
        self.day = date(2026, 12, 28)
        task = self.task()
        child = self.task("设置界面", "short", parent_id=task)
        plan = self.plan(child)
        original = self.command("entry.save", plan_id=plan, day="2026-12-31", title="校验服务配置")
        self.command("entry.save", plan_id=plan, day="2027-01-01", title="支持双模型")
        for status in ("done", "active", "done"):
            self.command("task.status", id=child, status=status)
        month = reports.build(self.db, "month", "2026-12-31")
        self.assertEqual((month["stats"]["completed"],len(month["reopened"])), (1,1))
        self.assertEqual([e["title"] for e in month["entries"]], ["校验服务配置"])
        self.assertEqual(len(reports.build(self.db, "week", "2027-01-01")["entries"]), 2)
        self.assertEqual(len(reports.build(self.db, "year", "2027-01-01")["entries"]), 1)
        request = dict(period="month", day="2026-12-31", request_id="send-once")
        sent = reports.dispatch(self.db, "report.archive", request)
        self.command("entry.save", id=original["id"], title="改后结果")
        self.assertIn("改后结果", reports.build(self.db, "month", "2026-12-31")["markdown"])
        self.assertEqual(reports.dispatch(self.db, "report.archive", request), sent)
        self.assertNotIn("改后结果", sent["markdown"])

    def test_month_end_counts_occurrence_at_actual_cutoff(self):
        task = self.task("月底巡检", "recurring", repeat_days=7, anchor="2026-11-30", auto_plan=True)
        plan = self.state()["plans"][0]
        self.assertEqual(plan["task_id"], task)
        self.day = date(2026, 12, 1)
        self.command("plan.status", id=plan["id"], status="done")
        counts = reports.build(self.db, "month", "2026-11-30")["occurrences"]
        self.assertEqual((counts["total"], counts["done"], counts["open"]), (1, 0, 1))

    def test_assistant_only_drafts_and_uses_the_selected_scope(self):
        task = self.task("常设告警", "ongoing")
        unique = self.plan(task, title="处理告警")
        self.plan(self.task("另一项目"), title="完成联调")
        chat = {"task_id": task, "day": self.day.isoformat(), "message": "今天处理了 8 条告警，明天继续。"}
        reply = assistant_service.dispatch(self.db, "assistant.chat", chat)
        self.assertEqual((reply["mode"],reply["intent"]), ("offline","draft"))
        self.assertEqual([r["plan_id"] for r in reply["drafts"]], [unique])
        self.assertNotIn("明天", reply["drafts"][0]["title"])
        self.assertEqual(self.state()["entries"], [])
        self.command("entry.save", **reply["drafts"][0])
        query = assistant_service.dispatch(self.db, "assistant.chat", {**chat,"message": "今天进展如何？"})
        self.assertEqual(query["intent"], "query")
        self.assertIn("8 条告警", query["reply"])
        self.assertEqual(len(self.state()["entries"]), 1)

    def test_collector_only_reads_selected_fixture_and_confirmation_is_idempotent(self):
        goal = self.plan(self.task())
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            logs = base / "sessions"
            logs.mkdir()
            for name in ("selected", "unrelated"):
                (base / name).mkdir()
                events = [{"type": "session_meta", "payload": {"id":name, "cwd":str(base/name)}},
                          {"type": "event_msg", "timestamp":"2026-11-30T08:00:00Z",
                           "payload":{"type": "task_complete","turn_id":"one",
                                      "last_agent_message":f"已验证模型连接 · {name}"}}]
                path = logs / (name + ".jsonl")
                path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events), encoding="utf-8")
                instant = datetime.fromisoformat("2026-11-30T09:00:00+00:00").timestamp()
                os.utime(path, (instant, instant))
            with patch.object(collector, "sessions_dir", return_value=logs):
                collector.dispatch(self.db, "collector.save", {"projects":[str(base/"selected")]})
                day = {"day":"2026-11-30"}
                self.assertEqual(collector.dispatch(self.db, "collector.run", day)["added"], 1)
                item, = collector.dispatch(self.db, "collector.list", day)["items"]
                self.assertEqual(item["plan_id"], goal)
                collector.dispatch(self.db, "collector.update", {"id":item["id"], "title":"人工校正"})
                self.assertEqual(collector.dispatch(self.db, "collector.run", day)["added"], 0)
                self.assertEqual(self.state()["entries"], [])
                confirmed = collector.dispatch(self.db, "collector.confirm", {"id":item["id"]})
                self.assertEqual(confirmed, collector.dispatch(self.db, "collector.confirm", {"id":item["id"]}))
            entry, = self.state()["entries"]
            self.assertEqual((entry["title"], entry["source"]), ("人工校正","codex"))


if __name__ == "__main__":
    unittest.main()
