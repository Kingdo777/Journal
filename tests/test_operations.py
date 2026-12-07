"""Assistant actions use the journal's existing records, validation and transactions."""
import json
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assistant_service
import collector
import domain
import journal_operations as ops
import reports


class OperationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name, "journal.sqlite3")
        self.db = self.connect()
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE files(id TEXT PRIMARY KEY,name TEXT,mime TEXT,body BLOB)")
        for module in (domain, reports, assistant_service, collector, ops):
            module.init(self.db)
        self.db.commit()
        self.day = domain._today().isoformat()

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def proposal(self, action, **p):
        return ops.prepare(self.db, action, p)["operation"]

    def confirm_concurrently(self, token):
        def confirm(_):
            db = self.connect()
            try:
                return ops.execute(db, token)
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(confirm, range(2))
        self.assertEqual(first, second)
        return first

    def record(self, **values):
        params = {"task_title": "上线记录", "day": self.day, "title": "运行检查完成", **values}
        return self.proposal("work.record", **params)

    def configure_chat_for_commands(self):
        assistant_service.dispatch(self.db, "model.save", {"base_url":"http://localhost/v1", "model":"test"})
        self.enterContext(patch.object(assistant_service, "_completion", side_effect=AssertionError("命令应由本机处理")))

    def test_pin_confirm_and_query_and_previous_task_preview(self):
        task = domain.command(self.db, "task.save", {"title": "整理报表"})["id"]
        self.configure_chat_for_commands()
        def chat(message):
            return assistant_service.dispatch(self.db, "assistant.chat", {"message": message})

        legacy = self.proposal("task.save", id=task, title="复核报表")
        snapshot = json.loads(self.db.execute("SELECT initial_state FROM assistant_operations WHERE token=?",
                                              (legacy["token"],)).fetchone()[0])
        for field in ("pinned", "detail", "attachments"):
            snapshot["id"].pop(field, None)
        self.db.execute("UPDATE assistant_operations SET initial_state=? WHERE token=?",
                        (json.dumps(snapshot), legacy["token"]))
        ops.execute(self.db, legacy["token"])
        request = {"intent":"operation", "action":"task.pin", "params":{"id":task, "pinned":True}}
        with patch.object(assistant_service, "_completion", return_value=json.dumps(request)):
            card = chat("把复核报表置顶")["operation"]
        query = '操作 task.list {"pinned":true}'
        self.assertNotIn("复核报表", chat(query)["reply"])
        self.assertIn("复核报表", card["summary"])
        result = ops.execute(self.db, card["token"])
        self.assertEqual(ops.execute(self.db, card["token"]), result)
        listing = chat(query)
        self.assertIn("复核报表", listing["reply"])
        self.assertIn("已置顶", listing["reply"])
        self.assertNotIn(task, listing["reply"])
        self.assertEqual([r["id"] for r in listing["references"]], [task])
        ops.execute(self.db, self.proposal("task.pin", id=task, pinned=False)["token"])
        self.assertNotIn("复核报表", chat(query)["reply"])

    def test_pin_requires_root_in_chat_and_after_reparenting(self):
        root = domain.command(self.db, "task.save", {"title": "月报"})["id"]
        task = domain.command(self.db, "task.save", {"title": "账目复核"})["id"]
        self.configure_chat_for_commands()
        ops.execute(self.db, self.proposal("task.pin", id=task, pinned=True)["token"])
        move = self.proposal("task.save", id=task, parent_id=root)
        self.assertIn("取消置顶", move["summary"])
        ops.execute(self.db, move["token"])
        self.assertEqual(ops.prepare(self.db, "task.list", {"pinned": True})["references"], [])

        command = "操作 task.pin " + json.dumps({"id":task, "pinned":True})
        reply = assistant_service.dispatch(self.db, "assistant.chat", {"message":command})
        self.assertEqual(reply["intent"], "clarify")
        self.assertIn("一级任务", reply["reply"])
        self.assertNotIn("operation", reply)

    def test_key_entry_chat_create_edit_query_and_legacy_confirm(self):
        self.configure_chat_for_commands()
        def chat(text, **params):
            return assistant_service.dispatch(self.db, "assistant.chat", {"message":text, "day":self.day, **params})
        card = chat("今天完成了生产切换任务，标记为关键进展")["operation"]
        self.assertTrue(card["params"]["is_key"])
        self.assertEqual(card["params"]["detail"], "")
        self.assertIn("关键进展", card["summary"])
        record = ops.execute(self.db, card["token"])["result"]
        entry_id, task_id = record["entry_id"], record["task_id"]
        matches = chat("查看关键进展", task_id=task_id)
        self.assertIn("生产切换", matches["reply"])
        self.assertNotIn(entry_id, matches["reply"])
        self.assertEqual([r["id"] for r in matches["references"]], [entry_id])

        preview = chat("请修改任务「生产切换」在 "+self.day+" 的进展「生产切换」。\n原内容：已验证\n修改为：取消关键进展标记",
                       entry_id=entry_id,task_id=task_id)["operation"]
        self.assertEqual(preview["params"], {"id":entry_id, "is_key":False})
        ops.execute(self.db, preview["token"])
        self.assertEqual(chat("查看关键进展", task_id=task_id)["references"], [])
        self.assertEqual(chat("把这条进展标为关键进展")["intent"], "clarify")

        legacy = self.proposal("entry.save",id=entry_id,detail="补充核对记录")
        old = json.loads(self.db.execute("SELECT initial_state FROM assistant_operations WHERE token=?",
                                         (legacy["token"],)).fetchone()[0])
        old["id"].pop("is_key")
        self.db.execute("UPDATE assistant_operations SET initial_state=? WHERE token=?",
                        (json.dumps(old),legacy["token"]))
        ops.execute(self.db,legacy["token"])
        rows = domain.state(self.db, self.day)["entries"]
        self.assertEqual([(e["id"], e["is_key"], e["detail"]) for e in rows],[(entry_id, False, "补充核对记录")])

    def test_composite_review_concurrent_confirm_and_reports(self):
        with self.db:
            self.db.execute("INSERT INTO files(id,name) VALUES ('blob-id','日志.txt')")
        card = self.record(complete_task=True, detail="服务正常", attachments=["blob-id"])
        self.assertIn("日志.txt", card["summary"])
        self.assertIn("标记为完成", card["summary"])
        self.assertEqual(domain.state(self.db, self.day)["tasks"], [])
        self.confirm_concurrently(card["token"])
        state = domain.state(self.db, self.day)
        self.assertEqual([row["status"] for row in state["tasks"]], ["done"])
        self.assertEqual(len(state["plans"]), 1)
        self.assertEqual(state["plans"][0]["status"], "done")
        self.assertEqual([e["attachments"] for e in state["entries"]], [[{"id":"blob-id","name":"日志.txt"}]])
        self.assertIn("服务正常", ops.prepare(self.db, "report.get", {"day":self.day})["reply"])
        listing = ops.prepare(self.db, "entry.list", {})
        self.assertIn("运行检查完成", listing["reply"])
        self.assertEqual([r["id"] for r in listing["references"]], [state["entries"][0]["id"]])

    def test_work_record_checks_only_its_task_and_projected_week(self):
        self.enterContext(patch.object(domain, "_today", return_value=date(2026, 12, 3)))
        task = domain.command(self.db, "task.save", {"title": "例行复核", "kind": "recurring",
            "anchor": "2026-12-07", "repeat_days": 1, "auto_plan": True})["id"]
        day = "2026-12-08"
        plan = domain.state(self.db, day)["plans"][0]
        with patch.object(domain, "state", side_effect=AssertionError("record loaded the whole journal")):
            preview = self.proposal("work.record", task_id=task, day=day, title="完成复核", plan_id=plan["id"])
            receipt = ops.execute(self.db, preview["token"])
        self.assertEqual(receipt["result"]["plan_id"], plan["id"])
        saved = domain.state(self.db, day)["entries"]
        self.assertEqual([(e["id"], e["plan_id"]) for e in saved], [(receipt["result"]["entry_id"], plan["id"])])

    def test_weekly_membership_chat_add_create_and_record(self):
        self.configure_chat_for_commands()
        def chat(text):
            return assistant_service.dispatch(self.db, "assistant.chat", {"message": text, "day": self.day})

        task = domain.command(self.db, "task.save", {"title":"部署"})["id"]
        card = chat("把部署加入本周计划")["operation"]
        self.assertEqual(card["params"]["task_id"], task)
        self.assertEqual(domain.state(self.db, self.day)["plans"], [])
        first = ops.execute(self.db, card["token"])["result"]["id"]
        again = ops.execute(self.db, chat("把部署加入本周计划")["operation"]["token"])
        self.assertEqual(again["result"]["id"], first)
        params = {"task_id":task, "day":self.day, "title":"服务可用"}
        record = self.proposal("work.record", **params)
        self.assertIn("已在周计划中", record["summary"])
        self.assertEqual(ops.execute(self.db, record["token"])["result"]["plan_id"], first)
        self.assertNotIn("部署 / 部署", chat("查看本周计划")["reply"])

        new = chat("新建任务：补齐验收清单并加入本周计划")["operation"]
        self.assertEqual(new["params"]["new_task"], {"title":"补齐验收清单"})
        self.assertEqual(len(domain.state(self.db, self.day)["tasks"]), 1)
        added = ops.execute(self.db, new["token"])["result"]
        self.assertEqual(ops.execute(self.db, new["token"])["result"], added)
        domain.command(self.db, "task.status", {"id":task, "status":"paused"})
        self.assertNotIn("operation", chat("把部署加入本周计划"))
        self.assertEqual(len(domain.state(self.db, self.day)["plans"]), 2)

    def test_weekly_plan_questions_use_the_selected_week_and_task(self):
        self.configure_chat_for_commands()
        tasks = {}
        for title, week in (("整理评审材料", "2026-11-30"), ("质量巡检", "2026-11-30"), ("旧任务", "2026-11-23")):
            tasks[title] = domain.command(self.db, "task.save", {"title":title})["id"]
            domain.command(self.db, "plan.save", {"task_id":tasks[title], "week":week})

        def ask(message, **params):
            return assistant_service.dispatch(self.db, "assistant.chat", {"message":message, "day":"2026-12-03", **params})

        for question in ("本周有哪些计划", "本周计划有哪些？", "这周有什么工作安排？", "帮我看看这周的计划"):
            with self.subTest(question=question):
                reply = ask(question)
                self.assertEqual(reply["intent"], "query")
                self.assertIn("整理评审材料", reply["reply"])
                self.assertIn("质量巡检", reply["reply"])
                self.assertNotIn("旧任务", reply["reply"])
        scoped = ask("本周有哪些计划", task_id=tasks["质量巡检"])["reply"]
        self.assertIn("质量巡检", scoped)
        self.assertNotIn("整理评审材料", scoped)
        upcoming = domain.command(self.db, "task.save", {"title":"下期交付"})["id"]
        domain.command(self.db, "plan.save", {"task_id":upcoming, "week":"2026-12-07"})
        for question in ("下周有哪些计划", "查看下一周的周计划"):
            reply = ask(question)
            self.assertIn("下期交付", reply["reply"])
            self.assertEqual({r["week"] for r in reply["references"]}, {"2026-12-07"})
        with patch.object(assistant_service, "_completion", return_value='{"intent":"out_of_scope"}'):
            self.assertEqual(ask("本周有哪些旅游计划？")["intent"], "out_of_scope")

    def test_weekly_plan_shows_task_hierarchy_and_keeps_ids_in_display_order(self):
        self.enterContext(patch.object(domain, "_today", return_value=date(2026, 12, 3)))
        root = domain.command(self.db, "task.save", {"title": "发布工作手记"})["id"]
        check = domain.command(self.db, "task.save", {"title": "联调", "parent_id": root, "due": "2026-12-04"})["id"]
        build = domain.command(self.db, "task.save", {"title": "打包", "parent_id": root})["id"]
        runtime = domain.command(self.db, "task.save", {"title": "核对运行时", "parent_id": build})["id"]
        independent = domain.command(self.db, "task.save", {"title": "整理评审材料"})["id"]
        plans = {task: domain.command(self.db, "plan.save", {"task_id":task, "week":"2026-11-30"})["id"]
                 for task in (check, independent, runtime, build)}
        domain.command(self.db, "task.status", {"id":build, "status":"done"})
        result = ops.prepare(self.db, "plan.list", {"week":"2026-12-02"})
        self.assertEqual(result["reply"].splitlines(), [
            "**本周计划（11月30日到12月6日）**，共 4 项。", "",
            "- **发布工作手记**", "  - 联调（进行中，12月4日截止）",
            "  - **打包**（完成）", "    - 核对运行时（进行中）", "- 整理评审材料（进行中）",
        ])
        order = [check, build, runtime, independent]
        self.assertEqual([r["task_id"] for r in result["references"]], order)
        self.assertEqual([r["id"] for r in result["references"]], [plans[task] for task in order])
        empty = ops.prepare(self.db, "plan.list", {"week":"2026-11-23"})
        self.assertIn("上周", empty["reply"])
        self.assertIn("还没有安排任务", empty["reply"])
        self.assertEqual(empty["references"], [])

    def test_progress_markdown_keeps_record_text_and_links_inside_each_item(self):
        row = {"day": self.day, "id": "entry", "plan_id": "plan", "is_key": True,
               "title": "复核 **指标**", "detail": "详情见 https://example.com/test_v1?q=a&v=2。\n# 模拟标题",
               "attachments": [{"name": "[记录].txt"}]}
        result = ops.progress_result([row], {"plan": "接入"}, {"plan": "task"}, span=self.day)
        self.assertEqual(result["reply"].splitlines()[2:], [
            r"- **关键进展** · 复核 \*\*指标\*\*（接入）" + "  ",
            "  详情见 <https://example.com/test_v1?q=a&v=2>。" + "  ",
            r"  \# 模拟标题" + "  ", r"  附件：\[记录\].txt",
        ])
        self.assertEqual(result["references"][0]["title"], row["title"])

    def test_markdown_links_preserve_literal_titles_and_surrounding_punctuation(self):
        url = "https://example.com/doc_v1(test)"
        for left, right in [("「", "」。"), ("『", "』"), ("（", "）"), ("(", ")"), ("", "（任务）")]:
            with self.subTest(left=left, right=right):
                self.assertEqual(ops.markdown_text(left + url + right), left + f"<{url}>" + right)
        self.assertEqual(ops.markdown_text(f"[文档]({url}/)"), rf"\[文档\](<{url}/>)")

    def test_parent_child_and_week_share_one_confirmation(self):
        card = self.proposal("plan.save", new_parent={"title":"系统解耦"}, new_task={"title":"模块迁移"},
                             week="2026-12-02")
        for label in ("系统解耦", "模块迁移", "周计划", "2026-11-30"):
            self.assertIn(label, card["summary"])
        before = domain.state(self.db, self.day)
        self.assertEqual((before["tasks"], before["plans"]), ([], []))

        result = self.confirm_concurrently(card["token"])["result"]
        state = domain.state(self.db, self.day)
        self.assertCountEqual([(t["title"], t["id"], t["parent_id"]) for t in state["tasks"]],
                              [("系统解耦", result["parent_id"], None),
                               ("模块迁移", result["task_id"], result["parent_id"])])
        self.assertEqual([(p["id"], p["task_id"], p["week"]) for p in state["plans"]],
                         [(result["id"], result["task_id"], "2026-11-30")])
        self.assertEqual(state["plans"][0]["title"], "模块迁移")

    def test_subtask_confirmation_rechecks_ancestors_and_rolls_back_composite_writes(self):
        root = domain.command(self.db, "task.save", {"title":"发布"})["id"]
        child = domain.command(self.db, "task.save", {"title":"发布前准备", "parent_id":root})["id"]
        card = self.proposal("plan.save", new_task={"title":"签字", "parent_id":child}, week=self.day)
        domain.command(self.db, "task.status", {"id":root, "status":"paused"})
        with self.assertRaises(ValueError):
            ops.execute(self.db, card["token"])
        domain.command(self.db, "task.status", {"id":root, "status":"active"})
        with self.assertRaises(ValueError):
            self.proposal("plan.save", new_parent={"title":"临时组", "parent_id":child},
                          new_task={"title":"验收记录"}, week=self.day)
        state = domain.state(self.db, self.day)
        self.assertEqual({t["id"] for t in state["tasks"]}, {root, child})
        self.assertEqual(state["plans"], [])

    def test_last_step_failure_rolls_back_hierarchy_and_can_retry(self):
        card = self.proposal("plan.save", new_parent={"title":"交付"}, new_task={"title":"校样"})
        self.db.execute("""CREATE TRIGGER reject_new_membership BEFORE INSERT ON plans
                           BEGIN SELECT RAISE(ABORT, '模拟周计划写入失败'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "模拟周计划写入失败"):
            ops.execute(self.db, card["token"])
        state = domain.state(self.db, self.day)
        self.assertEqual((state["tasks"], state["plans"]), ([], []))
        self.db.execute("DROP TRIGGER reject_new_membership")
        result = ops.execute(self.db, card["token"])["result"]
        state = domain.state(self.db, self.day)
        self.assertEqual(len(state["tasks"]), 2)
        self.assertEqual([p["task_id"] for p in state["plans"]], [result["task_id"]])

    def test_parent_appearing_after_preview_requires_new_confirmation(self):
        fields = {"new_parent":{"title":"材料整理"}, "new_task":{"title":"样张归档"}}
        original = self.proposal("plan.save", **fields)
        parent_id = domain.command(self.db, "task.save", {"title":"材料整理"})["id"]
        with self.assertRaises(ValueError):
            ops.execute(self.db, original["token"])
        self.assertEqual(len(domain.state(self.db, self.day)["tasks"]), 1)
        self.assertEqual(domain.state(self.db, self.day)["plans"], [])
        with self.assertRaises(ValueError):
            self.proposal("plan.save", new_parent=fields["new_parent"],
                          new_task={"title":"样张归档", "parent_id":parent_id})
        revised = self.proposal("plan.save", new_task={"title":"样张归档", "parent_id":parent_id})
        child_id = ops.execute(self.db, revised["token"])["result"]["task_id"]
        state = domain.state(self.db, self.day)
        self.assertCountEqual([(t["id"], t["parent_id"]) for t in state["tasks"]],
                              [(parent_id, None), (child_id, parent_id)])
        self.assertEqual([p["task_id"] for p in state["plans"]], [child_id])

    def test_historical_aliases_and_task_based_entry_lookup(self):
        self.configure_chat_for_commands()
        task = domain.command(self.db, "task.save", {"title":"发布"})["id"]
        card = self.proposal("entry.save", task_id=task, day=self.day, title="验证")
        self.assertIn("加入工作日期所在周", card["summary"])
        entry = ops.execute(self.db, card["token"])["result"]["id"]
        member = domain.state(self.db, self.day)["plans"][0]
        self.db.execute("""INSERT INTO plans(id,task_id,week,title,due,status,origin,occurrence,lineage,updated_at)
            SELECT 'old-plan-id',task_id,week,'旧标题',due,status,origin,occurrence,'old-lineage',updated_at
            FROM plans WHERE id=?""", (member["id"],))
        self.db.execute("UPDATE entries SET plan_id='old-plan-id' WHERE id=?", (entry,))
        answer = ops.prepare(self.db, "entry.list", {"plan_id":"old-plan-id"})
        self.assertNotIn(entry, answer["reply"])
        self.assertIn("验证", answer["reply"])
        self.assertEqual([r["id"] for r in answer["references"]], [entry])
        self.assertIn("发布", answer["reply"])
        self.assertNotIn("旧标题", answer["reply"])
        plan = ops.prepare(self.db, "plan.list", {"id":"old-plan-id"})
        self.assertNotIn(member["id"], plan["reply"])
        self.assertEqual([r["id"] for r in plan["references"]], [member["id"]])
        scoped = assistant_service.dispatch(self.db, "assistant.chat", {
            "message":'操作 entry.list {"plan_id":"old-plan-id"}', "day":self.day, "task_id":task})
        self.assertEqual([r["id"] for r in scoped["references"]], [entry])

    def test_old_plan_status_preview_cannot_change_task(self):
        task = domain.command(self.db, "task.save", {"title":"部署"})["id"]
        member = domain.command(self.db, "plan.save", {"task_id":task})["id"]
        self.db.execute("INSERT INTO assistant_operations(token,action,params,initial_state) VALUES(?,?,?,?)",
                        ("old-token", "plan.status", json.dumps({"id":member,"status":"done"}), "{}"))
        with self.assertRaisesRegex(ValueError, "重新生成操作预览"):
            ops.execute(self.db, "old-token")
        self.assertEqual(domain.state(self.db, self.day)["tasks"][0]["status"], "active")

    def test_composite_collision_and_atomic_validation(self):
        card = self.record()
        domain.command(self.db, "task.save", {"title":"上线记录"})
        with self.assertRaisesRegex(ValueError, "同名"):
            ops.execute(self.db, card["token"])
        with self.assertRaisesRegex(ValueError, "同名"):
            self.record()
        for invalid in ({"title":" "}, {"attachments":["missing"]}, {"complete_task":True, "task_kind":"recurring"}):
            with self.assertRaises(ValueError):
                self.record(task_title="测试", **invalid)
        state = domain.state(self.db, self.day)
        self.assertEqual([t["title"] for t in state["tasks"]], ["上线记录"])
        self.assertEqual(state["entries"], [])
        self.assertEqual(state["plans"], [])

    def test_regular_update_stale_target_cancellation_and_safe_allowlist(self):
        task = domain.command(self.db, "task.save", {"title":"校对日报"})["id"]
        edit = self.proposal("task.save", id=task, title="新日报")
        self.assertIn("校对日报", edit["summary"])
        domain.command(self.db, "task.save", {"id":task,"title":"已变更"})
        with self.assertRaisesRegex(ValueError,"已变化"):
            ops.execute(self.db, edit["token"])
        other = self.proposal("task.status", id=task, status="done")
        ops.cancel(self.db, other["token"])
        with self.assertRaisesRegex(ValueError,"找不到"):
            ops.execute(self.db, other["token"])
        for action, params in [("model.save", {"base_url":"http://example.test"}), ("model.default",{"api_key":"x"}),
                               ("collector.run",{"path":"/tmp"}), ("assistant.execute",{"token":"other"})]:
            with self.assertRaises(ValueError):
                ops.prepare(self.db, action, params)

    def test_archive_snapshot_frozen_at_preview(self):
        card = self.record()
        ops.execute(self.db, card["token"])
        archive = self.proposal("report.archive", period="day", day=self.day)
        entry = domain.state(self.db, self.day)["entries"][0]
        domain.command(self.db, "entry.save", {"id":entry["id"],"title":"修订后"})
        saved = ops.execute(self.db, archive["token"])["result"]
        self.assertIn("运行检查完成", saved["markdown"])
        self.assertNotIn("修订后", saved["markdown"])
        self.assertEqual(saved["markdown"], ops.prepare(self.db,"report.snapshot",{"id":saved["id"]})["reply"])

    def test_uploaded_files_append_on_edit_and_names_are_verified(self):
        with self.db:
            self.db.executemany("INSERT INTO files(id,name) VALUES (?,?)", [("first","旧文件"),("second","新文件")])
        entry = ops.execute(self.db, self.record(attachments=["first"])["token"])["result"]["entry_id"]
        card = self.proposal("entry.save", id=entry, attachments=[{"id":"second","name":"伪造名字"}])
        self.assertNotIn("伪造名字", card["summary"])
        self.assertIn("旧文件、新文件", card["summary"])
        ops.execute(self.db, card["token"])
        row = domain.state(self.db, self.day)["entries"][0]
        self.assertEqual([f["id"] for f in row["attachments"]], ["first","second"])

    def test_chat_task_edit_appends_only_submitted_files_after_confirmation(self):
        self.configure_chat_for_commands()
        self.db.executemany("INSERT INTO files(id,name) VALUES (?,?)",
                            [("old","清单.txt"), ("new","验收.txt"), ("unrelated","其他.txt")])
        task = domain.command(self.db, "task.save", {"title":"联调", "attachments":["old"]})["id"]
        params = {"id":task, "detail":"交付签字记录", "attachments":["unrelated"]}
        card = assistant_service.dispatch(self.db, "assistant.chat", {
            "message":"操作 task.save " + json.dumps(params, ensure_ascii=False),
            "attachments":[{"id":"new","name":"客户端名称"}]})["operation"]
        self.assertIn("验收.txt", card["summary"])
        self.assertNotIn("其他.txt", card["summary"])
        self.assertNotIn("客户端名称", card["summary"])
        self.assertEqual(domain.state(self.db, self.day)["tasks"][0]["detail"], "")
        ops.execute(self.db, card["token"])
        edited, = domain.state(self.db, self.day)["tasks"]
        self.assertEqual(edited["detail"], params["detail"])
        self.assertEqual([file["id"] for file in edited["attachments"]], ["old", "new"])

        nested = {"new_parent":{"title":"二期", "attachments":["unrelated"]},
                  "new_task":{"title":"签收", "detail":"二期验收", "attachments":["unrelated"]}}
        card = assistant_service.dispatch(self.db, "assistant.chat", {
            "message":"操作 plan.save " + json.dumps(nested, ensure_ascii=False),
            "attachments":["new"]})["operation"]
        self.assertNotIn("其他.txt", card["summary"])
        result = ops.execute(self.db, card["token"])["result"]
        tasks = {t["id"]:t for t in domain.state(self.db, self.day)["tasks"]}
        self.assertEqual(tasks[result["parent_id"]]["attachments"], [])
        self.assertEqual(tasks[result["task_id"]]["attachments"], [{"id":"new", "name":"验收.txt"}])

    def test_model_deletion_preview_uses_only_public_metadata(self):
        with self.db:
            self.db.execute("INSERT INTO llm_profiles VALUES(?,?,?,?,?,?)",
                            ("prof","本机模型","openai-compatible","http://localhost:8000/v1","local",b"private"))
        card = self.proposal("model.delete", id="prof")
        self.assertIn("本机模型", card["summary"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM llm_profiles").fetchone()[0], 1)
        initial = self.db.execute("SELECT initial_state FROM assistant_operations").fetchone()[0]
        self.assertNotIn("private", initial)
        self.assertNotIn("secret", initial)
        ops.execute(self.db, card["token"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM llm_profiles").fetchone()[0], 0)

    def test_model_save_origin_change_and_credential_fields(self):
        card = self.proposal("model.save", name="本机", base_url="http://localhost:8000/v1/", model="chat")
        self.assertIn("http://localhost:8000/v1", card["summary"])
        profile = ops.execute(self.db, card["token"])["result"]["profile"]
        with self.db:
            self.db.execute("UPDATE llm_profiles SET secret=? WHERE id=?", (b"Pexisting", profile["id"]))
        with self.assertRaises(ValueError):
            self.proposal("model.save", id=profile["id"], api_key="should-not-pass")
        update = self.proposal("model.save", id=profile["id"], base_url="http://localhost:8001/v1")
        self.assertIn("清除", update["summary"])
        self.assertEqual(self.db.execute("SELECT secret FROM llm_profiles").fetchone()[0], b"Pexisting")
        ops.execute(self.db, update["token"])
        self.assertEqual(self.db.execute("SELECT secret FROM llm_profiles").fetchone()[0], b"")

    def test_model_connectivity_runs_only_on_confirmation_and_reports_failures(self):
        model = ops.execute(self.db, self.proposal("model.save", name="测试连接", model="local",
                                                   base_url="http://localhost:8000/v1")["token"])["result"]["profile"]
        for ok in (True, False):
            with patch.object(assistant_service, "_completion", return_value="OK",
                              side_effect=None if ok else ValueError("服务不可用")) as probe:
                card = self.proposal("model.test", id=model["id"])
                self.assertIn(model["name"], card["summary"])
                self.assertIn(model["base_url"], card["summary"])
                probe.assert_not_called()
                result = ops.execute(self.db, card["token"])
                self.assertEqual(result["result"]["ok"], ok)
                self.assertIn("通过" if ok else "失败", result["reply"])
                self.assertEqual(ops.execute(self.db, card["token"]), result)
                probe.assert_called_once()

    def test_slow_confirmations_allow_progress_saves_and_share_one_receipt(self):
        model = assistant_service.dispatch(self.db, "model.save", {"model":"test", "base_url":"http://localhost/v1"})["profile"]
        collector.save_settings(self.db, {"projects":[str(self.path.parent)]})
        self.db.commit()
        task = domain.command(self.db, "task.save", {"title":"独立任务"})["id"]
        for action, args, slow_step, value in (
            ("model.test", {"id":model["id"]}, "assistant_service._completion", "OK"),
            ("collector.run", {"day":self.day}, "collector._model_pass", ""),
        ):
            with self.subTest(action=action):
                token = self.proposal(action, **args)["token"]
                entered, finish = Event(), Event()

                def wait_for_progress(*args, **kwargs):
                    entered.set()
                    self.assertTrue(finish.wait(5))
                    return value

                def confirm():
                    with closing(self.connect()) as db:
                        return ops.execute(db, token)

                with patch.object(collector, "sessions_dir", return_value=self.path.parent), \
                     patch(slow_step, side_effect=wait_for_progress) as external, ThreadPoolExecutor(2) as pool:
                    first = pool.submit(confirm)
                    try:
                        self.assertTrue(entered.wait(5))
                        duplicate = pool.submit(confirm)
                        self.db.execute("PRAGMA busy_timeout=150")
                        domain.command(self.db, "entry.save", {"task_id":task, "title":action, "day":self.day})
                    finally:
                        finish.set()
                    self.assertEqual(first.result(), duplicate.result())
                    self.assertEqual(first.result(), ops.execute(self.db, token))
                    external.assert_called_once()
                    with self.assertRaisesRegex(ValueError, "已经执行"):
                        ops.cancel(self.db, token)

    def test_failed_collection_can_retry_the_same_confirmation(self):
        collector.save_settings(self.db, {"projects":[str(self.path.parent)]})
        self.db.commit()
        token = self.proposal("collector.run", day=self.day)["token"]
        with patch.object(collector, "sessions_dir", return_value=self.path.parent), \
             patch.object(collector, "_model_pass", side_effect=[RuntimeError("retry"), ""]) as work:
            with self.assertRaisesRegex(RuntimeError, "retry"):
                ops.execute(self.db, token)
            result = ops.execute(self.db, token)
            self.assertEqual(ops.execute(self.db, token), result)
            self.assertEqual(work.call_count, 2)

    def test_collector_settings_preview_full_roots_and_stale_scheduler(self):
        root = str(self.path.parent.resolve())
        card = self.proposal("collector.save", projects=[root], time="17:30", enabled=True)
        self.assertIn(root, card["summary"])
        self.assertIn("每天 17:30", card["summary"])
        self.assertFalse(collector.settings(self.db)["enabled"])
        collector.save_settings(self.db, {"time": "09:00"})
        with self.assertRaisesRegex(ValueError, "已变化"):
            ops.execute(self.db, card["token"])
        replacement = self.proposal("collector.save", projects=[root], enabled=True)
        self.assertIn("09:00", replacement["summary"])
        ops.execute(self.db, replacement["token"])
        readback = ops.prepare(self.db, "collector.settings", {})
        self.assertIn(root, readback["reply"])
        self.assertIn("每天 09:00", readback["reply"])
