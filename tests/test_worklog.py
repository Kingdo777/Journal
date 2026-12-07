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
import journal_operations
import reports


class WorklogTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE files(id TEXT PRIMARY KEY,name TEXT,mime TEXT,body BLOB)")
        self.day = date(2026, 11, 30)
        self.enterContext(patch.object(domain, "_today", side_effect=lambda: self.day))
        domain.init(self.db)
        reports.init(self.db)
        assistant_service.init(self.db)
        collector.init(self.db)

    def command(self, action, **values):
        with self.db:
            return domain.command(self.db, action, values)

    def state(self, day=None):
        with self.db:
            return domain.state(self.db, day or self.day.isoformat())

    def task(self, title="开发日报", kind="long", **values):
        return self.command("task.save", title=title, kind=kind, **values)["id"]

    def plan(self, task):
        return self.command("plan.save", task_id=task, week=self.day.isoformat())["id"]

    def test_task_pin_preserves_hierarchy_versions_and_progress(self):
        parent = self.task()
        child = self.task("验收", parent_id=parent)
        grandchild = self.task("验收清单", parent_id=child)
        before = self.state()
        old = next(t for t in before["tasks"] if t["id"] == parent)
        self.assertIs(old["pinned"], False)
        for nested in (child, grandchild):
            with self.subTest(task=nested), self.assertRaisesRegex(ValueError, "只有一级任务可以置顶"):
                self.command("task.pin", id=nested, pinned=True)
        pinned = self.command("task.pin", id=parent, pinned=True, expected_updated_at=old["updated_at"])
        self.assertNotEqual(pinned["updated_at"], old["updated_at"])
        self.assertEqual(self.command("task.pin", id=parent, pinned=True), pinned)
        with self.assertRaisesRegex(ValueError, "已被更新"):
            self.command("task.pin", id=parent, pinned=False, expected_updated_at=old["updated_at"])
        for value in ("false", 1, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.command("task.pin", id=parent, pinned=value)
        self.command("task.save", id=parent, title="已核对", expected_updated_at=pinned["updated_at"])
        state = self.state()
        edited = next(t for t in state["tasks"] if t["id"] == parent)
        self.assertIs(edited["pinned"], True)
        self.assertEqual(next(t for t in state["tasks"] if t["id"] == child)["parent_id"], parent)
        for key in ("events", "entries", "plans"):
            self.assertEqual(state[key], before[key])
        self.command("task.pin", id=parent, pinned=False, expected_updated_at=edited["updated_at"])
        self.assertFalse(any(t["pinned"] for t in self.state()["tasks"]))

    def test_moving_pinned_root_under_another_task_clears_its_pin(self):
        root = self.task()
        other = self.task("验收")
        self.command("task.pin", id=root, pinned=True)
        self.command("task.pin", id=other, pinned=True)
        self.command("task.save", id=other, parent_id=root)
        self.assertEqual([t["id"] for t in self.state()["tasks"] if t["pinned"]], [root])
        self.command("task.save", id=other, parent_id=None)
        self.assertEqual([t["id"] for t in self.state()["tasks"] if t["pinned"]], [root])
        self.assertTrue(self.command("task.pin", id=other, pinned=True)["pinned"])

    def test_migration_removes_only_legacy_subtask_pins_once(self):
        root = self.task()
        child = self.task("验收", parent_id=root)
        self.task("复核", parent_id=child)
        self.db.execute("UPDATE tasks SET pinned=1")
        before = {t["id"]: t for t in self.state()["tasks"]}
        domain.init(self.db)
        migrated = self.state()["tasks"]
        for task in migrated:
            old = before[task["id"]]
            if task["id"] == root:
                self.assertEqual(task, old)
            else:
                self.assertIs(task["pinned"], False)
                self.assertGreater(task["updated_at"], old["updated_at"])
                self.assertEqual(task, {**old, "pinned": False, "updated_at": task["updated_at"]})
        domain.init(self.db)
        self.assertEqual(self.state()["tasks"], migrated)

    def test_task_metadata_migrates_existing_tasks_once(self):
        self.db.execute("DROP TABLE tasks")
        self.db.execute("""CREATE TABLE tasks (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
            parent_id TEXT REFERENCES tasks(id), due TEXT, repeat_days INTEGER, anchor TEXT,
            auto_plan INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        stamp = "2026-11-30T00:00:00+00:00"
        self.db.execute("""INSERT INTO tasks(id,title,kind,status,created_at,updated_at)
            VALUES ('old','联调','short','active',?,?)""", (stamp, stamp))
        domain.init(self.db)
        old, = self.state()["tasks"]
        self.assertEqual((old["title"], old["updated_at"], old["pinned"]), ("联调", stamp, False))
        self.assertEqual((old["detail"], old["attachments"]), ("", []))
        self.command("task.pin", id="old", pinned=True)
        self.command("task.save", id="old", detail="已核对原任务")
        domain.init(self.db)
        upgraded, = self.state()["tasks"]
        self.assertIs(upgraded["pinned"], True)
        self.assertEqual((upgraded["detail"], upgraded["attachments"]), ("已核对原任务", []))

    def test_work_dates_reject_out_of_range_inputs(self):
        task = self.task()
        for day in ("2024-12-31", "2037-01-01"):
            for action, values in (
                ("task.save", {"id": task, "due": day}),
                ("task.save", {"title": "周期", "kind": "recurring", "anchor": day}),
                ("entry.save", {"task_id": task, "title": "进展", "day": day}),
                ("plan.save", {"task_id": task, "week": day}),
                ("day.mark", {"day": day, "kind": "rest"}),
            ):
                with self.subTest(action=action, day=day), self.assertRaisesRegex(ValueError, "2025.*2036"):
                    self.command(action, **values)
            with self.assertRaisesRegex(ValueError, "2025.*2036"):
                self.state(day)
            with self.assertRaisesRegex(ValueError, "2025.*2036"):
                reports.build(self.db, "year", day)
            with self.assertRaisesRegex(ValueError, "2025.*2036"):
                collector.dispatch(self.db, "collector.list", {"day": day})
            with self.assertRaisesRegex(ValueError, "2025.*2036"):
                journal_operations.prepare(self.db, "work.record", {"day": day, "task_id": task, "title": "进展"})
        self.assertEqual(self.state()["entries"], [])
        # Historical fields remain readable and unrelated task changes preserve them.
        self.db.execute("UPDATE tasks SET due='2037-06-30' WHERE id=?", (task,))
        self.command("task.status", id=task, status="paused")
        self.assertEqual(self.state()["tasks"][0]["due"], "2037-06-30")

    def test_boundary_weeks_keep_membership_and_clip_reports_and_recurrence(self):
        task = self.task()
        for day, monday, first, last in [
            ("2025-01-01", "2024-12-30", "2025-01-01", "2025-01-05"),
            ("2036-12-31", "2036-12-29", "2036-12-29", "2036-12-31"),
        ]:
            plan = self.command("plan.save", task_id=task, week=monday)["id"]
            self.command("entry.save", plan_id=plan, day=day, title="边界进展")
            report = reports.build(self.db, "week", day)
            self.assertEqual((report["start"], report["end"]), (first, last))
            self.assertEqual([p["week"] for p in report["plans"]], [monday])
            self.assertEqual([e["day"] for e in report["entries"]], [day])
            listing = journal_operations.prepare(self.db, "plan.list", {"week": monday})
            self.assertIn("开发日报", listing["reply"])
            self.assertNotIn(plan, listing["reply"])
            self.assertEqual([ref["id"] for ref in listing["references"]], [plan])
        self.task(kind="recurring", auto_plan=True, anchor="2036-12-31", repeat_days=1)
        scheduled = [p for p in self.state("2036-12-31")["plans"] if p["origin"] == "recurring"]
        self.assertEqual([p["occurrences"] for p in scheduled], [["2036-12-31"]])
        self.assertEqual(reports.build(self.db, "year", "2036-12-31")["upcoming"], [])

    def test_legacy_version_tokens_can_be_used_to_update_tasks(self):
        for stamp in ("2099-01-01 16:59:59.999999", "2099-01-01T16:59:59.999999Z",
                      "2099-01-02T00:59:59.999999+08:00"):
            with self.subTest(stamp=stamp):
                task = self.task()
                self.db.execute("UPDATE tasks SET updated_at=? WHERE id=?", (stamp, task))
                result = self.command("task.status", id=task, status="done", expected_updated_at=stamp)
                self.assertEqual(result["updated_at"], "2099-01-01T17:00:00.000000+00:00")
                with self.assertRaisesRegex(ValueError, "已被更新"):
                    self.command("task.status", id=task, status="active", expected_updated_at=stamp)

    def test_mixed_timestamp_formats_are_ordered_by_instant(self):
        task = self.task()
        plan = self.plan(task)
        entry = self.command("entry.save", plan_id=plan, day=self.day.isoformat(), title="联调")["id"]
        earlier = "2026-11-30T18:00:00+08:00"
        later = "2026-11-30 12:00:00"
        self.db.execute("UPDATE tasks SET created_at=?, updated_at=? WHERE id=?", (earlier, earlier, task))
        self.db.execute("UPDATE plans SET updated_at=? WHERE id=?", (later, plan))
        self.db.execute("UPDATE entries SET created_at=? WHERE id=?", (later, entry))
        self.db.executemany("""INSERT INTO events(id,task_id,day,before,after,created_at)
                            VALUES(?,?,?,?,?,?)""", [
            ("pause", task, self.day.isoformat(), "active", "paused", earlier),
            ("finish", task, self.day.isoformat(), "paused", "done", later),
        ])
        self.db.execute("UPDATE tasks SET status='done' WHERE id=?", (task,))

        state = self.state()
        historical, = state["tasks"]
        self.assertEqual(historical["created_at"], "2026-11-30T10:00:00.000000+00:00")
        self.assertEqual(historical["completed_at"], "2026-11-30T12:00:00.000000+00:00")
        self.assertEqual([event["id"] for event in state["events"]], ["finish", "pause"])
        self.assertEqual(state["entries"][0]["created_at"], historical["completed_at"])
        self.assertEqual(state["plans"][0]["updated_at"], later)
        self.assertEqual(historical["updated_at"], earlier)

    def test_completion_time_tracks_the_current_done_transition(self):
        saved = self.command("task.save", title="发布", status="done")
        task_id, first = saved["id"], saved["updated_at"]

        def task():
            return self.state()["tasks"][0]

        self.assertEqual((task()["created_at"], task()["completed_at"]), (first, first))
        self.command("task.save", id=task_id, detail="补充验收说明")
        self.assertEqual(task()["completed_at"], first)
        self.command("task.status", id=task_id, status="active")
        self.assertIsNone(task()["completed_at"])
        last = self.command("task.status", id=task_id, status="done")["updated_at"]
        self.assertGreater(last, first)
        self.command("task.pin", id=task_id, pinned=True)
        self.assertEqual((task()["created_at"], task()["completed_at"]), (first, last))

        # A historical task may lack its final status event, or its entire history.
        self.db.execute("DELETE FROM events WHERE created_at=?", (last,))
        self.assertIsNone(task()["completed_at"])
        self.db.execute("DELETE FROM events")
        self.assertIsNone(task()["completed_at"])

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
            self.plan(template)
            self.command("task.status", id=template, status="paused")
            member = next(p for p in self.state()["plans"] if p["task_id"] == template)
            self.assertEqual(member["status"], "paused")
        child = self.task("子任务", "short", parent_id=task)
        with self.assertRaises(ValueError):
            self.command("task.save", id=task, parent_id=child)

    def test_new_subtasks_require_active_ancestors_and_fit_three_levels(self):
        root = self.task("版本发布")
        child = self.task("上线检查", parent_id=root)
        member = self.command("plan.save", week=self.day.isoformat(), new_task={"title":"校验签名", "parent_id":child})
        leaf = member["task_id"]
        for parent, status_id in ((root, root), (child, child), (child, root)):
            for status in ("paused", "done", "dropped"):
                with self.subTest(parent=parent, status_id=status_id, status=status):
                    self.command("task.status", id=status_id, status=status)
                    with self.assertRaises(ValueError):
                        self.task("临时检查", parent_id=parent)
                    self.command("task.status", id=status_id, status="active")
        with self.assertRaises(ValueError):
            self.command("plan.save", week=self.day.isoformat(), new_task={"title":"第四层", "parent_id":leaf})
        state = self.state()
        self.assertEqual({t["id"]:t["parent_id"] for t in state["tasks"]}, {root:None, child:root, leaf:child})
        self.assertEqual([p["id"] for p in state["plans"]], [member["id"]])

    def test_task_move_checks_descendants_and_preserves_legacy_links_on_edit(self):
        root = self.task("验收")
        child = self.task("接口", parent_id=root)
        leaf = self.task("核对响应", parent_id=child)
        target = self.task("交接")
        with self.assertRaises(ValueError):
            self.command("task.save", id=root, parent_id=target)
        self.command("task.save", id=child, parent_id=target)
        self.command("task.status", id=target, status="paused")
        self.command("task.save", id=child, parent_id=target, title="补充接口说明")
        # Reproduce a fourth-level link saved by versions that allowed any depth.
        legacy = self.task("旧检查项")
        self.db.execute("UPDATE tasks SET parent_id=? WHERE id=?", (leaf, legacy))
        self.command("task.save", id=legacy, parent_id=leaf, title="历史检查项")
        with self.assertRaises(ValueError):
            self.task("更深的检查项", parent_id=legacy)
        state = self.state()
        self.assertEqual({t["id"]:t["parent_id"] for t in state["tasks"]},
                         {root:None, child:target, leaf:child, target:None, legacy:leaf})
        self.command("task.save", id=legacy, parent_id=root)
        self.assertEqual(next(t["parent_id"] for t in self.state()["tasks"] if t["id"] == legacy), root)

    def test_weekly_plan_membership_uses_task_fields_and_previews_active_tasks(self):
        task = self.task("发布验收", due="2026-12-04")
        first = self.command("plan.save", task_id=task)
        repeated = self.command("plan.save", task_id=task, week="2026-12-03")
        self.assertEqual(first["id"], repeated["id"])
        next_plan, = [p for p in self.state("2026-12-07")["plans"] if p["week"] == "2026-12-07"]
        self.assertEqual(next_plan["task_id"], task)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM plans").fetchone()[0], 1)
        self.command("task.save", id=task, title="发布检查", due="2026-12-06")
        self.command("task.status", id=task, status="done")
        member, = self.state()["plans"]
        self.assertEqual((member["title"], member["due"], member["status"]), ("发布检查", "2026-12-06", "done"))
        self.assertEqual(member["id"], first["id"])
        for status in ("done", "paused", "dropped"):
            self.command("task.status", id=task, status=status)
            self.assertFalse(any(p["week"] == "2026-12-07" for p in self.state("2026-12-07")["plans"]))
            with self.assertRaisesRegex(ValueError, "进行中"):
                self.command("plan.save", task_id=task, week="2026-12-07")
        self.command("task.status", id=task, status="active")
        second = self.command("plan.save", task_id=task, week="2026-12-07")
        self.assertEqual(second["id"], next_plan["id"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(self.state()["plans"]), 2)

    def test_carry_across_missed_weeks_preserves_progress_and_excludes_unplanned_tasks(self):
        self.day = date(2026, 12, 28)
        parent = self.task("跨年交付")
        child = self.task("验收", parent_id=parent)
        old = self.plan(child)
        self.command("entry.save", plan_id=old, day="2026-12-31", title="完成走查")
        inactive = self.task("已交付")
        self.plan(inactive)
        self.command("task.status", id=inactive, status="done")
        self.state()
        self.day = date(2027, 1, 18)
        state = self.state()
        expected = ["2026-12-28", "2027-01-04", "2027-01-11", "2027-01-18"]
        self.assertEqual(sorted(p["week"] for p in state["plans"] if p["task_id"] == child), expected)
        self.assertEqual([(p["task_id"], p["week"]) for p in state["plans"] if p["task_id"] != child],
                         [(inactive, "2026-12-28")])
        self.assertEqual([(e["day"], e["plan_id"]) for e in state["entries"]], [("2026-12-31", old)])
        self.assertEqual(self.state()["plans"], state["plans"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM plans").fetchone()[0], 5)

    def test_monday_status_write_keeps_the_arrived_week_and_stops_next_week(self):
        tasks = [self.task("先记录完成"), self.task("先编辑任务")]
        for task in tasks:
            self.plan(task)
        self.day = date(2026, 12, 7)
        self.command("task.status", id=tasks[0], status="done")
        self.command("task.save", id=tasks[1], status="paused")
        self.assertEqual({p["task_id"] for p in self.state()["plans"] if p["week"] == "2026-12-07"}, set(tasks))
        self.day = date(2026, 12, 14)
        self.command("task.status", id=tasks[1], status="active")
        self.assertFalse(any(p["week"] == "2026-12-14" for p in self.state()["plans"]))

    def test_rollout_brings_forward_last_week_without_rewriting_older_gaps(self):
        last_week = self.task("上周手动安排")
        archived = self.task("之前单独安排")
        self.command("plan.save", task_id=archived, week="2026-11-02")
        self.command("plan.save", task_id=last_week, week="2026-11-23")
        # Earlier versions already stored these plans, but had no rollout checkpoint.
        self.db.execute("DROP TABLE plan_rollover")
        domain.init(self.db)
        memberships = {(p["week"], p["task_id"]) for p in self.state()["plans"]}
        self.assertEqual(memberships, {("2026-11-02", archived), ("2026-11-23", last_week),
                                      ("2026-11-30", last_week)})

    def test_create_subtask_in_week_is_atomic_and_idempotent(self):
        parent = self.task()
        payload = dict(week="2026-12-09", new_task={"title":"回归验证","parent_id":parent}, client_token="create-once")
        created = self.command("plan.save", **payload)
        self.assertEqual(self.command("plan.save", **payload), created)
        state = self.state()
        self.assertEqual(len(state["tasks"]), 2)
        member, = state["plans"]
        self.assertEqual((member["week"], member["task_id"]), ("2026-12-07", created["task_id"]))
        self.assertEqual(next(t for t in state["tasks"] if t["id"]==member["task_id"])["parent_id"], parent)
        with self.assertRaises(ValueError):
            self.command("plan.save", week="invalid", new_task={"title":"不应保存"})
        self.assertEqual(len(self.state()["tasks"]), 2)

    def test_legacy_multiple_plans_display_all_progress_and_preserve_original_links(self):
        task = self.task("测试")
        week = self.day.isoformat()
        with self.db:
            for ident in ("old-first", "old-second"):
                row = dict(id=ident, task_id=task, week=week, title=ident, due="2026-12-02",
                           status="done", origin="planned", occurrence=None, lineage=ident, updated_at=domain._now())
                domain._write(self.db, "plans", row)
                self.db.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)",
                                ("entry-"+ident,ident,week,ident,ident,"[]","manual",row["updated_at"],row["updated_at"],1))
        state = self.state()
        member, = state["plans"]
        self.assertEqual((member["id"], member["title"], member["status"], member["due"]), ("old-first","测试","active",None))
        self.assertEqual({(e["id"], e["plan_id"]) for e in state["entries"]},
                         {("entry-old-first","old-first"),("entry-old-second","old-first")})
        self.assertEqual(self.command("plan.save", task_id=task)["id"], member["id"])
        self.command("entry.save", id="entry-old-second", plan_id="old-first", detail="更新正文")
        self.assertEqual(self.db.execute("SELECT plan_id FROM entries WHERE id='entry-old-second'").fetchone()[0], "old-second")
        self.command("entry.save", day=week, title="继续", plan_id="old-second")
        self.assertEqual(len(self.state()["entries"]), 3)

    def test_task_and_work_day_can_link_progress_without_a_separate_plan_form(self):
        task = self.task()
        with self.assertRaises(ValueError):
            self.command("entry.save", day="2026-12-07", task_id=task, title=" ")
        self.assertEqual(self.state()["plans"], [])
        saved = self.command("entry.save", day="2026-12-07", task_id=task, title="完成验收")
        entry, = self.state()["entries"]
        member, = self.state()["plans"]
        self.assertEqual((entry["plan_id"], member["task_id"], member["week"]), (member["id"], task, "2026-12-07"))
        with self.assertRaisesRegex(ValueError,"不一致"):
            self.command("entry.save", id=saved["id"], plan_id=member["id"], task_id=self.task("其他"))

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

    def test_recurring_pause_resume_keeps_one_membership_per_week(self):
        task = self.task("质量巡检", "recurring", repeat_days=2, anchor="2026-12-04", auto_plan=True)
        preview, = self.state()["plans"]
        self.assertEqual(preview["occurrences"], ["2026-12-04", "2026-12-06"])
        self.assertIsNone(preview["due"])
        self.command("task.status", id=task, status="paused")
        self.assertEqual(self.state()["plans"], [])
        self.day = date(2026, 12, 7)
        self.command("task.status", id=task, status="active")
        preview, = self.state()["plans"]
        self.assertEqual(self.command("plan.save", task_id=task)["id"], preview["id"])
        self.day = date(2026, 12, 18)
        previous, current = self.state()["plans"]
        self.assertEqual(previous["occurrences"], ["2026-12-08", "2026-12-10", "2026-12-12"])
        self.assertEqual(current["occurrences"], ["2026-12-14", "2026-12-16", "2026-12-18", "2026-12-20"])

    def test_key_progress_round_trip_and_omitted_field_edits(self):
        plan = self.plan(self.task())
        props = dict(plan_id=plan, day=self.day.isoformat(), title="完成验收")
        key = self.command("entry.save", **props, is_key=True)["id"]
        ordinary = self.command("entry.save", **props)["id"]
        self.command("entry.save", id=key, detail="已签收")
        flags = {e["id"]: e["is_key"] for e in self.state()["entries"]}
        self.assertIs(flags[key], True)
        self.assertIs(flags[ordinary], False)
        for invalid in (None, 1, "false", []):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.command("entry.save", id=key, is_key=invalid)
        self.command("entry.save", id=key, is_key=False)
        self.command("entry.save", id=ordinary, is_key=True)
        flags = {e["id"]: e["is_key"] for e in self.state()["entries"]}
        self.assertIs(flags[key], False)
        self.assertIs(flags[ordinary], True)

    def test_entry_save_only_materializes_the_target_tasks_week(self):
        self.day = date(2025, 1, 1)
        regular = self.task("普通任务")
        recurring = self.task("巡检", "recurring", repeat_days=1, anchor="2025-01-01", auto_plan=True)
        other = self.task("其他巡检", "recurring", repeat_days=1, anchor="2025-01-01", auto_plan=True)
        self.day = date(2026, 12, 3)
        statements = []
        self.db.set_trace_callback(statements.append)
        self.addCleanup(self.db.set_trace_callback, None)

        self.command("entry.save", task_id=regular, day="2026-12-03", title="普通记录")
        # A caller may still hold a Friday preview after the week has ended.
        prefix = f"p:2026-11-23:r:{recurring}:"
        result = self.command("entry.save", plan_id=prefix + "2026-11-27", day="2026-11-27", title="补记")
        stored_plan = self.db.execute("SELECT plan_id FROM entries WHERE id=?", (result["id"],)).fetchone()[0]
        self.assertEqual(stored_plan, prefix + "2026-11-23")
        checks = [sql for sql in statements if sql.startswith("SELECT 1 FROM plans WHERE id=")]
        self.assertLessEqual(len(checks), 8)  # Seven due days and the requested preview ID.
        self.assertFalse(any(other in sql for sql in checks))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM plans WHERE task_id=? AND week=?",
                                         (recurring, "2026-11-23")).fetchone()[0], 7)

        # A future week's projected ID can be saved first. It remains canonical
        # when that week arrives and earlier calendar dates are materialized.
        prefix = f"p:2026-12-07:r:{recurring}:"
        future = prefix + "2026-12-11"
        entry = self.command("entry.save", plan_id=future, day="2026-12-11", title="未来周")
        self.day = date(2026, 12, 9)
        self.command("entry.save", id=entry["id"], title="已复核")
        linked = self.db.execute("SELECT plan_id FROM entries WHERE id=?", (entry["id"],)).fetchone()[0]
        self.assertEqual(linked, future)
        occurrences = [row[0] for row in self.db.execute(
            "SELECT occurrence FROM plans WHERE task_id=? AND week=? ORDER BY occurrence", (recurring, "2026-12-07"))]
        self.assertEqual(occurrences, ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-11"])

    def test_disabling_recurrence_preserves_occurrences_due_under_the_old_rule(self):
        task = self.task("质量巡检", "recurring", repeat_days=1, anchor="2026-11-30", auto_plan=True)
        self.day = date(2026, 12, 2)
        self.command("task.save", id=task, auto_plan=False)
        self.day = date(2026, 12, 7)
        plans = self.state()["plans"]
        self.assertEqual([p["occurrences"] for p in plans], [["2026-11-30", "2026-12-01", "2026-12-02"]])

    def test_key_progress_migrates_existing_records_once(self):
        plan = self.plan(self.task())
        self.db.execute("DROP TABLE entries")
        self.db.execute("""CREATE TABLE entries (
            id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id),
            day TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL,
            attachments TEXT NOT NULL, source TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        stamp = "2026-11-30T00:00:00+00:00"
        self.db.execute("""INSERT INTO entries VALUES
            ('legacy', ?, ?, '验收', '核对清单', '[]', 'manual', ?, ?)""",
                        (plan, self.day.isoformat(), stamp, stamp))
        domain.init(self.db)
        entry, = self.state()["entries"]
        self.assertEqual((entry["id"], entry["detail"], entry["updated_at"]), ("legacy", "核对清单", stamp))
        self.assertIs(entry["is_key"], False)
        self.command("entry.save", id="legacy", is_key=True)
        domain.init(self.db)
        self.assertIs(self.state()["entries"][0]["is_key"], True)

    def test_reports_follow_work_day_reopen_and_preserve_sent_editions(self):
        self.day = date(2026, 12, 28)
        task = self.task()
        child = self.task("设置界面", "short", parent_id=task)
        plan = self.plan(child)
        original = self.command("entry.save", plan_id=plan, day="2026-12-31", title="校验服务配置")
        self.command("entry.save", plan_id=plan, day="2027-01-01", title="支持双模型")
        for status in ("done", "active", "done"):
            self.command("task.status", id=child, status=status)
        self.day = date(2027, 1, 1)
        month = reports.build(self.db, "month", "2026-12-31")
        self.assertEqual((month["stats"]["completed"],len(month["reopened"])), (1,1))
        self.assertEqual([e["title"] for e in month["entries"]], ["校验服务配置"])
        self.assertEqual(len(reports.build(self.db, "week", "2027-01-01")["entries"]), 2)
        self.assertEqual(len(reports.build(self.db, "year", "2027-01-01")["entries"]), 1)
        request = dict(period="month", day="2026-12-31", request_id="send-once",
                       markdown="12 月的配置校验已完成。")
        sent = reports.dispatch(self.db, "report.archive", request)
        self.command("entry.save", id=original["id"], title="改后结果")
        revised = reports.build(self.db, "month", "2026-12-31")
        self.assertEqual([entry["title"] for entry in revised["entries"]], ["改后结果"])
        self.assertEqual(revised["markdown"], "")
        self.assertEqual(reports.dispatch(self.db, "report.archive", request), sent)
        self.assertNotIn("改后结果", sent["markdown"])

    def test_month_end_uses_task_status_at_cutoff(self):
        task = self.task("月底巡检", "recurring", repeat_days=7, anchor="2026-11-30", auto_plan=True)
        plan = self.state()["plans"][0]
        self.assertEqual(plan["task_id"], task)
        self.day = date(2026, 12, 1)
        self.command("task.status", id=task, status="paused")
        report = reports.build(self.db, "month", "2026-11-30")
        self.assertEqual(report["occurrences"]["total"], 1)
        self.assertEqual(report["plans"][0]["status"], "active")

    def test_assistant_only_drafts_and_uses_the_selected_scope(self):
        assistant_service.dispatch(self.db, "model.save", {"base_url":"http://localhost/v1", "model":"test"})
        task = self.task("常设告警", "ongoing")
        unique = self.plan(task)
        self.plan(self.task("另一项目"))
        chat = {"task_id": task, "day": self.day.isoformat(), "message": "今天处理了 8 条告警，明天继续。"}
        proposal = {"intent":"draft", "drafts":[{"title":"处理了 8 条告警", "plan_id":unique}]}
        with patch.object(assistant_service, "_completion", return_value=json.dumps(proposal)) as infer:
            reply = assistant_service.dispatch(self.db, "assistant.chat", chat)
            context = json.loads(infer.call_args.args[2][-1]["content"])["工作记录上下文"]
        self.assertEqual([row["id"] for row in context["当周计划"]], [unique])
        self.assertEqual((reply["mode"],reply["intent"]), ("model","draft"))
        self.assertEqual([r["plan_id"] for r in reply["drafts"]], [unique])
        self.assertNotIn("明天", reply["drafts"][0]["title"])
        self.assertEqual(self.state()["entries"], [])
        self.command("entry.save", **reply["drafts"][0])
        with patch.object(assistant_service, "_completion", return_value=json.dumps({"intent":"query"})):
            query = assistant_service.dispatch(self.db, "assistant.chat", {**chat,"message": "今天进展如何？"})
        self.assertEqual(query["intent"], "query")
        self.assertIn("8 条告警", query["reply"])
        self.assertEqual(len(self.state()["entries"]), 1)
        self.assertEqual([r["task_id"] for r in query["references"]], [task])

    def test_weekly_list_keeps_followup_target_outside_chat_text(self):
        assistant_service.dispatch(self.db, "model.save", {"base_url":"http://localhost/v1", "model":"test"})
        tasks = [self.task("验收", parent_id=self.task(parent)) for parent in ("客户交付", "内部平台")]
        plans = [self.plan(task) for task in tasks]
        args = {"day":self.day.isoformat()}
        with patch.object(assistant_service, "_completion", side_effect=AssertionError("expected journal query")):
            listing = assistant_service.dispatch(self.db, "assistant.chat", {**args, "message":"看看周计划"})
            clarification = assistant_service.dispatch(self.db, "assistant.chat", {**args, "message":"我完成了验收"})
        self.assertEqual([c["label"] for c in clarification["choices"]], ["1. 客户交付里的验收", "2. 内部平台里的验收"])
        self.assertEqual([ref["id"] for ref in clarification["references"]], tasks)
        self.assertEqual({r["id"] for r in listing["references"]}, set(plans))
        self.assertTrue(all(ident not in listing["reply"] for ident in plans + tasks))
        history = [{"role":"assistant", "content":listing["reply"],
                    "references":[{**r, "title":"过期的名称"} for r in listing["references"]]}]
        def choose_second(profile, system, messages, *, structured):
            self.assertTrue(structured)
            state = json.loads(messages[-1]["content"])["工作记录上下文"]
            first, second = state["最近清单引用"][0]["条目"]
            self.assertEqual((first["序号"], second["序号"], second["title"]), (1, 2, "验收"))
            return json.dumps({"intent":"operation", "action":"task.status",
                               "params":{"id":second["task_id"], "status":"done"}})
        with patch.object(assistant_service, "_completion", side_effect=choose_second):
            followup = assistant_service.dispatch(self.db, "assistant.chat",
                {**args, "message":"把第二项标为完成", "history":history})
        target = listing["references"][1]["task_id"]
        card = followup["operation"]
        self.assertEqual(card["params"]["id"], target)
        parent = self.db.execute("SELECT p.title FROM tasks t JOIN tasks p ON t.parent_id=p.id WHERE t.id=?",
                                 (target,)).fetchone()[0]
        self.assertIn(parent + "里的验收", card["summary"])
        self.assertNotIn(target, card["summary"])
        self.assertEqual(self.db.execute("SELECT status FROM tasks WHERE id=?", (target,)).fetchone()[0], "active")
        receipt = journal_operations.execute(self.db, card["token"])
        self.assertIn(parent + "里的验收", receipt["reply"])
        self.assertNotIn(target, receipt["reply"])
        self.assertEqual([row[0] for row in self.db.execute("SELECT id FROM tasks WHERE status='done'")], [target])

        # Narrowing the task scope also narrows references from the old list.
        question = {"intent":"clarify", "question":f"你打算什么时候完成「{target}」？"}
        with patch.object(assistant_service, "_completion", return_value=json.dumps(question)) as infer:
            clarify = assistant_service.dispatch(self.db, "assistant.chat",
                {**args, "task_id":target, "message":"刚才那个呢", "history":history})
        context = json.loads(infer.call_args.args[2][-1]["content"])["工作记录上下文"]
        remaining, = context["最近清单引用"][0]["条目"]
        self.assertEqual((remaining["序号"], remaining["task_id"]), (2, target))
        self.assertEqual(clarify["reply"], "你打算什么时候完成「验收」？")

    def test_collector_only_reads_selected_fixture_and_confirmation_is_idempotent(self):
        goal = self.plan(self.task("模型连接"))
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
                chosen = self.task("另一项联调")
                confirmed = collector.dispatch(self.db, "collector.confirm", {"id":item["id"], "is_key":True, "task_id":chosen})
                self.assertEqual(confirmed, collector.dispatch(self.db, "collector.confirm", {"id":item["id"]}))
            entry, = self.state()["entries"]
            member = next(p for p in self.state()["plans"] if p["id"] == entry["plan_id"])
            self.assertEqual(member["task_id"], chosen)
            self.assertEqual((entry["title"], entry["source"]), ("人工校正","codex"))
            self.assertIs(entry["is_key"], True)


if __name__ == "__main__":
    unittest.main()
