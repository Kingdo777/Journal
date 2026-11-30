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

    def plan(task_id, week):
        return domain.command(db, "plan.save", dict(task_id=task_id, week=week.isoformat()))["id"]

    def entry(plan_id, day, title, detail, attachments=None):
        domain.command(db, "entry.save", dict(plan_id=plan_id, day=day.isoformat(),
                       title=title, detail=detail, source="manual", attachments=attachments or []))

    journal = task("开发工作日报系统", "long", due=monday + timedelta(days=25))
    model = task("模型配置页", "short", journal, monday + timedelta(days=3))
    log = task("进展时间线", "short", journal, monday + timedelta(days=4))
    alert = task("清理运行告警", "ongoing")
    review = task("整理产品评审材料", "short", due=monday + timedelta(days=2))
    quality = task("每周质量巡检", "recurring", repeat_days=7, anchor=(monday + timedelta(days=4)).isoformat())
    last = plan(log, previous)
    entry(last, previous, "梳理任务与周计划的关联", "梳理同一任务跨多个工作周的记录方式。")
    entry(last, previous + timedelta(days=2), "完成进展节点草图", "节点包含工作摘要、所属任务和附件。")
    entry(last, previous + timedelta(days=4), "交付首版任务详情", "评审通过后确定用连续时间线展示进展。")
    entry(plan(model, previous), previous + timedelta(days=3), "确定连接配置字段", "保留服务地址、模型名称与密钥配置。")
    file_id = uuid4().hex
    db.execute("INSERT INTO files VALUES (?,?,?,?)", (file_id, "联调记录.txt", "text/plain",
               "示例记录\n本地模型返回测试结果，连接状态可以保存。".encode()))
    entry(plan(model, monday), today, "本地模型连接验证通过", "已验证连接成功和超时反馈，待补充鉴权失败情形。",
          [{"id": file_id, "name": "联调记录.txt"}])
    timeline = plan(log, monday)
    entry(timeline, today, "接入节点展开与原位编辑", "已完成展开、收起和修改后回显，保持同一记录标识。")
    ops = plan(alert, monday)
    entry(ops, today, "清理 8 条重复告警", "核对事件来源并合并重复记录。")
    materials = plan(review, monday)
    entry(materials, monday, "提交第一版评审清单", "已整理本轮讨论范围与需要确认的交互。")
    domain.command(db, "task.status", {"id": review, "status": "done"})
    plan(quality, monday)
    db.execute("INSERT INTO demo_seed VALUES(1)")
