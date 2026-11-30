"""A clearly marked, separate example workspace; no demo content enters personal data."""
from datetime import timedelta
from uuid import uuid4

import domain


def populate(db):
    db.execute("CREATE TABLE IF NOT EXISTS demo_seed(version INTEGER PRIMARY KEY)")
    if db.execute("SELECT 1 FROM demo_seed LIMIT 1").fetchone():
        return
    today = domain._today()
    monday = today - timedelta(days=today.weekday())
    previous = monday - timedelta(weeks=1)

    def task(title, kind, parent=None, due=None, **fields):
        return domain.command(db, "task.save", dict(title=title, kind=kind, parent_id=parent,
                              due=due.isoformat() if due else None, **fields))["id"]

    def plan(task_id, title, week, due=None, status="active", **fields):
        return domain.command(db, "plan.save", dict(task_id=task_id, title=title,
                              week=week.isoformat(), due=due.isoformat() if due else None, status=status, **fields))["id"]

    def entry(plan_id, day, title, detail, attachments=None):
        domain.command(db, "entry.save", dict(plan_id=plan_id, day=day.isoformat(),
                       title=title, detail=detail, source="manual", attachments=attachments or []))

    journal = task("开发工作日报系统", "long", due=monday + timedelta(days=25))
    model = task("模型配置页", "short", journal, monday + timedelta(days=3))
    log = task("进展时间线", "short", journal, monday + timedelta(days=4))
    alert = task("清理运行告警", "ongoing")
    review = task("整理产品评审材料", "short", due=monday + timedelta(days=2))
    quality = task("每周质量巡检", "recurring", repeat_days=7, anchor=(monday + timedelta(days=4)).isoformat())
    last = plan(log, "交付任务详情初稿", previous, previous + timedelta(days=4), status="done")
    entry(last, previous, "梳理任务与周目标的关联", "梳理同一任务跨多个工作周的记录方式。")
    entry(last, previous + timedelta(days=2), "完成进展节点草图", "节点包含工作摘要、所属周目标和附件。")
    entry(last, previous + timedelta(days=4), "交付首版任务详情", "评审通过后确定用连续时间线展示进展。")
    inherited = plan(model, "验证本地模型连接", previous, monday + timedelta(days=3))
    entry(inherited, previous + timedelta(days=3), "确定连接配置字段", "保留服务地址、模型名称与密钥配置。")
    domain.state(db, today.isoformat())
    carried = db.execute("SELECT id FROM plans WHERE task_id=? AND week=?", (model, monday.isoformat())).fetchone()["id"]
    file_id = uuid4().hex
    db.execute("INSERT INTO files VALUES (?,?,?,?)", (file_id, "联调记录.txt", "text/plain",
               "示例记录\n本地模型返回测试结果，连接状态可以保存。".encode()))
    entry(carried, today, "本地模型连接验证通过", "已验证连接成功和超时反馈，待补充鉴权失败情形。",
          [{"id": file_id, "name": "联调记录.txt"}])
    timeline = plan(log, "完成时间线交互联调", monday, monday + timedelta(days=4))
    entry(timeline, today, "接入节点展开与原位编辑", "已完成展开、收起和修改后回显，保持同一记录标识。")
    ops = plan(alert, "处理本周新增告警", monday)
    entry(ops, today, "清理 8 条重复告警", "核对事件来源并合并重复记录。")
    materials = plan(review, "提交产品评审材料", monday, monday + timedelta(days=2))
    entry(materials, monday, "提交第一版评审清单", "已整理本轮讨论范围与需要确认的交互。")
    domain.command(db, "plan.status", {"id": materials, "status": "done"})
    plan(quality, "完成周五质量巡检", monday, monday + timedelta(days=4), occurrence=(monday + timedelta(days=4)).isoformat())
    db.execute("INSERT INTO demo_seed VALUES(1)")
