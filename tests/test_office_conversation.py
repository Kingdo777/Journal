"""Office messages use the same scope, confirmation and task references as the web assistant."""
import json
import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assistant_service
import domain
import office_conversation
import reports


class OfficeConversationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        day = date(2026, 12, 7)
        self.enterContext(patch.object(domain, "_today", return_value=day))
        self.enterContext(patch.object(assistant_service, "_today", return_value=day))
        self.db.execute("CREATE TABLE files(id TEXT PRIMARY KEY,name TEXT,mime TEXT,body BLOB)")
        with self.db:
            domain.init(self.db)
            reports.init(self.db)
            assistant_service.init(self.db)
            office_conversation.init(self.db)

    def configure_model(self):
        assistant_service.dispatch(self.db, "model.save", {"model": "local", "base_url": "http://localhost/v1"})

    def send(self, number, text, session="alice", binding="office"):
        return office_conversation.respond(self.db, binding, session, text, number)

    def test_scoped_review_cancellation_and_retried_confirmation(self):
        self.assertIn("请先添加模型", self.send(1, "今天有什么工作？"))
        self.configure_model()
        proposal = '操作 task.save {"title":"复核合同"}'
        card = self.send(2, proposal)
        token, = self.db.execute("SELECT token FROM assistant_operations").fetchone()
        self.assertTrue(card.startswith("**新建任务**\n\n- **标题**：复核合同"))
        self.assertTrue(card.endswith("回复 **确认** 执行，或回复 **取消**。"))
        self.assertNotIn(token, card)
        self.assertEqual(self.send(2, proposal), card)
        self.assertIn("没有待确认", self.send(3, "确认", session="bob"))
        self.assertIn("没有待确认", self.send(4, "确认", binding="other-office"))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)
        self.assertIn("已取消", self.send(5, "取消"))
        self.assertIn("没有待确认", self.send(6, "确认"))
        self.assertIsNone(self.db.execute("SELECT token FROM assistant_operations WHERE token=?", (token,)).fetchone())
        self.send(7, proposal)
        saved = self.send(8, "确认")
        self.assertIn("已创建任务「复核合同」", saved)
        self.assertEqual(self.send(8, "确认"), saved)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 1)

    def test_follow_up_uses_only_its_sessions_references_without_database_write_lock(self):
        self.configure_model()
        ident = domain.command(self.db, "task.save", {"title": "合同校对"})["id"]
        listed = self.send(1, "操作 task.list {}")
        self.assertIn("合同校对", listed)
        self.assertNotIn(ident, listed)
        def infer(profile, system, messages, **options):
            self.assertFalse(self.db.in_transaction)
            ctx = json.loads(messages[-1]["content"])["工作记录上下文"]
            self.assertEqual(ctx["最近清单引用"][0]["条目"][0]["id"], ident)
            self.assertTrue(any("合同校对" in item["content"] for item in messages[:-1]))
            return json.dumps({"intent":"operation","action":"task.pin","params":{"id":ident,"pinned":True}})
        with patch.object(assistant_service, "_completion", side_effect=infer):
            preview = self.send(2, "把第一项置顶")
        self.assertIn("合同校对", preview)
        self.assertNotIn(ident, preview)
        self.assertIn("置顶", self.send(3, "好的"))
        with patch.object(assistant_service, "_completion", return_value='{"intent":"out_of_scope"}'):
            unrelated = self.send(4, "给我讲个笑话", session="bob")
        self.assertIn("工作手记", unrelated)

    def test_model_format_failure_keeps_pending_confirmation_and_last_valid_context(self):
        self.configure_model()
        self.send(1, '操作 task.save {"title":"复核合同"}')
        state = "SELECT history,pending FROM office_bot_sessions"
        before = tuple(self.db.execute(state).fetchone())
        error = assistant_service.StructuredReplyError("暂时无法整理这条消息。")
        with patch.object(assistant_service, "dispatch", side_effect=error) as dispatch:
            note = self.send(2, "补充说明一下")
            self.assertIn("上一次的操作预览仍待确认", note)
            self.assertEqual(self.send(2, "补充说明一下"), note)
            dispatch.assert_called_once()
        self.assertEqual(tuple(self.db.execute(state).fetchone()), before)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)
        self.assertIn("已创建任务「复核合同」", self.send(3, "确认"))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 1)

    def test_multiple_progress_drafts_require_confirmation_and_commit_together(self):
        self.configure_model()
        task = domain.command(self.db, "task.save", {"title": "校验接口"})["id"]
        plan = domain.command(self.db, "plan.save", {"task_id": task})["id"]
        response = json.dumps({"intent": "draft", "drafts": [
            {"plan_id": plan, "title": "完成联调"}, {"plan_id": plan, "title": "编写文档"}]})
        with patch.object(assistant_service, "_completion", return_value=response):
            preview = self.send(1, "记两条进展")
        self.assertIn("完成联调", preview)
        self.assertIn("编写文档", preview)
        self.assertIn("**1. 新建进展**", preview)
        self.assertIn("**2. 新建进展**", preview)
        self.assertIn("保存以上 2 条进展", preview)
        self.assertNotIn(plan, preview)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 0)
        saved = self.send(2, "确认全部")
        self.assertIn("已记下进展「完成联调」", saved)
        self.assertIn("已记下进展「编写文档」", saved)
        self.assertEqual(self.send(2, "确认全部"), saved)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 2)

    def test_numbered_selection_still_requires_confirmation(self):
        self.configure_model()
        for title in ("合同整理", "合同复核"):
            domain.command(self.db, "task.save", {"title": title})
        listing = self.send(1, "今天完成了合同")
        self.assertIn("1. 合同", listing)
        self.assertIn("2. 合同", listing)
        self.assertIn("1 到 2", self.send(2, "9"))
        self.assertIn("回复 **确认**", self.send(3, "2"))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 0)
        self.assertIn("合同复核", self.send(4, "确认"))

    def test_multiline_field_remains_one_bullet_and_report_markdown_passes_through(self):
        self.configure_model()
        params = {"title": "审阅 **草案**", "detail": "校对正文。\n标题：附录"}
        preview = self.send(1, "操作 task.save " + json.dumps(params))
        self.assertIn("- **任务详情**：校对正文。  \n  标题：附录", preview)
        self.assertNotIn("审阅 **草案**", preview)
        self.assertIn("审阅", preview)
        query = self.send(2, '操作 report.get {"period":"week","day":"2026-12-07"}')
        report = assistant_service.dispatch(self.db, "assistant.chat", {
            "message": '操作 report.get {"period":"week","day":"2026-12-07"}'})["reply"]
        self.assertEqual(query, report)
        archive = self.send(3, '操作 report.archive {"period":"week","day":"2026-12-07"}')
        self.assertIn("\n\n" + report + "\n\n", archive)

    def test_stale_second_draft_rolls_back_the_first(self):
        self.configure_model()
        tasks = [domain.command(self.db, "task.save", {"title": title})["id"] for title in ("接口", "前端")]
        plans = [domain.command(self.db, "plan.save", {"task_id": task})["id"] for task in tasks]
        drafts = [{"plan_id": plan, "title": title} for plan, title in zip(plans, ("联调", "交互"))]
        with patch.object(assistant_service, "_completion",
                          return_value=json.dumps({"intent": "draft", "drafts": drafts})):
            self.assertIn("确认", self.send(1, "记下这两条进展"))
        with self.db:
            self.db.execute("DELETE FROM plans WHERE id=?", (plans[1],))
        failure = self.send(2, "确认")
        self.assertNotIn("已记下", failure)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 0)
