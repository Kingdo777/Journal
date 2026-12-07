"""Read journal data or prepare a versioned, one-time confirmation for a local change."""
import json
import re
from secrets import token_urlsafe
from threading import Lock
from weakref import WeakValueDictionary

import collector
import domain
import reports


ACTIONS = {
    "work.record": ("task_id", "task_title", "task_kind", "plan_id", "day", "title", "detail",
                    "attachments", "complete_task", "is_key"),
    "task.list": ("id", "query", "parent_id", "status", "kind", "pinned"),
    "plan.list": ("id", "query", "task_id", "week", "status"),
    "entry.list": ("id", "query", "task_id", "plan_id", "day", "is_key"),
    "day.list": ("day", "week"),
    "day.mark": ("day", "kind"),
    "task.save": ("id", "title", "detail", "attachments", "kind", "parent_id", "status", "due", "anchor", "repeat_days", "auto_plan"),
    "task.status": ("id", "status"),
    "task.pin": ("id", "pinned"),
    "plan.save": ("task_id", "new_task", "new_parent", "week"),
    "entry.save": ("id", "plan_id", "task_id", "day", "title", "detail", "attachments", "is_key"),
    "report.get": ("period", "day"),
    "report.list": ("period", "day"),
    "report.snapshot": ("id",),
    "report.archive": ("period", "day", "title"),
    "model.list": (),
    "model.save": ("id", "name", "provider", "base_url", "model"),
    "model.test": ("id",),
    "model.default": ("profile_id",),
    "model.prefs": ("preferences",),
    "model.delete": ("id",),
    "collector.list": ("day",),
    "collector.settings": (),
    "collector.save": ("projects", "enabled", "time"),
    "collector.source": ("id", "entry_id"),
    "collector.confirm": ("id", "title", "detail", "plan_id", "task_id", "day", "is_key"),
    "collector.update": ("id", "title", "detail", "plan_id", "day"),
    "collector.ignore": ("id",),
    "collector.run": ("day",),
}

WRITE_TITLES = {
    "work.record": "记录工作进展",
    "task.save": "保存任务", "task.status": "更新任务状态", "task.pin": "设置任务置顶",
    "plan.save": "加入周计划", "entry.save": "保存进展",
    "day.mark": "更新每日标记",
    "report.archive": "归档报告快照", "model.default": "切换助手模型", "model.prefs": "保存写作偏好",
    "model.delete": "删除模型连接",
    "model.save": "保存模型连接", "model.test": "测试模型连接",
    "collector.save": "保存采集设置",
    "collector.confirm": "确认采集草稿", "collector.update": "编辑采集草稿",
    "collector.ignore": "忽略采集草稿", "collector.run": "采集已配置的项目",
}
LABELS = {
    "id": "记录", "task_id": "任务", "plan_id": "周计划任务", "parent_id": "上级任务",
    "title": "标题", "kind": "任务类型", "status": "状态", "due": "截止日期", "week": "计划周",
    "occurrence": "本期日期", "day": "日期", "period": "报告周期", "detail": "进展内容",
    "repeat_days": "间隔天数", "anchor": "首次执行日期", "auto_plan": "自动排期",
    "preferences": "写作偏好", "profile_id": "助手模型",
    "name": "连接名称", "provider": "服务类型", "base_url": "接口地址", "model": "模型 ID",
    "is_key": "进展标记", "pinned": "置顶",
}
STATUS = {"active": "进行中", "paused": "挂起", "dropped": "放弃", "done": "完成"}
KIND = {"short": "短期", "long": "长期", "ongoing": "常设", "recurring": "周期"}
PERIOD = {"day": "日报", "week": "周报", "month": "月报", "year": "年报"}
DAY_MARKS = {"rest": "休息", "overtime": "加班"}
TABLES = {"task": "tasks", "plan": "plans", "entry": "entries", "collector": "codex_candidates", "model": "llm_profiles"}

# Confirmation requests reach the single journal HTTP service. Hold only a
# per-token lock while external I/O runs, so a duplicate waits for its receipt.
_token_locks = WeakValueDictionary()
_token_locks_guard = Lock()


def _token_lock(token):
    with _token_locks_guard:
        return _token_locks.setdefault(token, Lock())


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS assistant_operations (
        token TEXT PRIMARY KEY, action TEXT NOT NULL, params TEXT NOT NULL,
        initial_state TEXT NOT NULL, receipt TEXT)""")


def _params(action, supplied):
    if not isinstance(action, str) or action not in ACTIONS:
        raise ValueError("不支持这项工作手记操作")
    if isinstance(supplied, dict):
        supplied = dict(supplied)
        if action == "work.record":
            supplied.pop("plan_title", None)
        elif action == "plan.save" and "task_id" in supplied and "id" not in supplied:
            # Accept the obsolete display fields from older add-to-plan clients.
            for field in ("title", "status", "due", "occurrence"):
                supplied.pop(field, None)
    if not isinstance(supplied, dict) or supplied.keys() - set(ACTIONS[action]):
        raise ValueError("操作参数不符合工作手记接口")
    p = dict(supplied)
    if action == "day.mark":
        # The domain write also validates the nullable kind and current entries during preview and confirmation.
        domain.work_date(p.get("day"))
        return p
    for field, value in p.items():
        if field in ("new_task", "new_parent"):
            valid = isinstance(value, dict) and "id" not in value
            if valid:
                p[field] = _params("task.save", value)
        elif field in ("attachments", "projects"):
            valid = isinstance(value, list)
        elif field in ("auto_plan", "complete_task", "enabled", "is_key", "pinned"):
            valid = isinstance(value, bool)
        elif field == "repeat_days":
            valid = value is None or type(value) is int
        else:
            valid = isinstance(value, str) or (value is None and field in {"due", "parent_id", "occurrence", "anchor", "plan_id"})
        if not valid:
            raise ValueError(f"{LABELS.get(field,field)}的值无效")
    if "id" in p and not p["id"]:
        raise ValueError("请指定有效的记录")
    if ("kind" in p and p["kind"] not in KIND) or ("status" in p and p["status"] not in STATUS):
        raise ValueError("任务类型或状态无效")
    if action.startswith("report.") and action != "report.snapshot":
        p.setdefault("period", "day")
        p.setdefault("day", domain._today().isoformat())
    if action in ("collector.run", "collector.list"):
        p["day"] = collector.valid_day(p.get("day") or domain._today().isoformat())
    if action == "work.record":
        p.setdefault("day", domain._today().isoformat())
    if action == "plan.save":
        if "new_parent" in p and ("new_task" not in p or p["new_task"].get("parent_id")):
            raise ValueError("新建父任务时请同时提供要归入它的子任务")
        if "new_parent" in p:
            p["new_task"].pop("parent_id", None)
        if p.get("task_id") and "new_task" in p:
            raise ValueError("请选择已有任务或提供新任务")
        target = domain.work_date(p.get("week") or domain._today().isoformat(), "周计划日期", week_key=True)
        p["week"] = domain._monday(target).isoformat()
    return p


def canonical_plan_id(db, plan_id, plans):
    """Resolve a stored membership alias against these visible plans without writing."""
    if not isinstance(plan_id, str):
        return None
    if any(row["id"] == plan_id for row in plans):
        return plan_id
    old = db.execute("SELECT task_id, week FROM plans WHERE id=?", (plan_id,)).fetchone()
    if old:
        return next((row["id"] for row in plans
                     if row["week"] == old["week"] and row["task_id"] == old["task_id"]), None)
    return None


def _date_label(day):
    if isinstance(day, str):
        day = domain._date(day)
    year = f"{day.year}年" if day.year != domain._today().year else ""
    return f"{year}{day.month}月{day.day}日"


def task_label(task_id, tasks_by_id):
    path = reports._ancestors(task_id, tasks_by_id)
    return "里的".join(tasks_by_id[ident]["title"] for ident in path)


_MARKDOWN_TOKENS = re.compile(
    r"(?P<url>https?://[^\s\x00-\x1f\x7f<>\x22`\\，。；、！？：“”‘’「」『』（）【】《》]+)"
    r"|[\\`*_\[\]<>&~|]|^[#>+-](?=\s)|^[-=](?=[-=]{2,}$)", re.I)


def markdown_text(value):
    """Quote record text inside a Markdown list item, preserving clickable HTTP URLs."""
    text = " ".join(str(value).splitlines()).strip()

    def quote(match):
        url = match["url"]
        if not url:
            return "\\" + match[0]
        excess = {right: url.count(right) - url.count(left) for left, right in ("()", "[]", "{}")}
        end = len(url)
        while end:
            last = url[end - 1]
            if excess.get(last, 0) > 0:
                excess[last] -= 1
            elif last not in ".,;:!?'…":
                break
            end -= 1
        return f"<{url[:end]}>" + url[end:]

    text = _MARKDOWN_TOKENS.sub(quote, text)
    return re.sub(r"^(\d{1,9})([.)])(?=\s)", r"\1\\\2", text)


def _list_item(indent, text, row=None):
    """Keep multiline detail and attachment names inside their owning list item."""
    lines = [indent + "- " + text]
    if row is None:
        return lines[0]
    detail = (row.get("detail") or "").strip()
    if detail and detail != row["title"].strip():
        lines.extend(indent + "  " + markdown_text(line) if line.strip() else "" for line in detail.splitlines())
    if row.get("attachments"):
        names = "、".join(markdown_text(f["name"]) for f in row["attachments"])
        lines.append(indent + "  附件：" + names)
    return "  \n".join(lines)


def progress_result(entries, plan_labels, plan_task_ids, *, span=None, is_key=None, filtered=False):
    """Render confirmed progress in journal order, grouped by work date."""
    span_parts = span.split(" 至 ") if span else []
    period = "到".join(_date_label(day) for day in span_parts)
    kind = {True: "关键进展", False: "普通进展", None: "进展"}[is_key]
    if not entries:
        return {"reply": period + ("没有找到符合条件的" if filtered else "还没有记录") + kind + "。",
                "references": []}
    lines = [f"**{period}{kind}**，共 {len(entries)} 条。", ""]
    refs = []
    single_day = len(span_parts) == 1
    previous = None
    for row in entries:
        day = row["day"]
        if not single_day and day != previous:
            if previous is not None:
                lines.append("")
            lines.extend([f"**{_date_label(day)}**", ""])
        previous = day
        task = plan_labels.get(row["plan_id"])
        badge = "**关键进展** · " if is_key is None and row.get("is_key") else ""
        suffix = f"（{markdown_text(task)}）" if task else ""
        lines.append(_list_item("", badge + markdown_text(row["title"]) + suffix, row))
        ref = {"type": "entry", "id": row["id"], "title": row["title"], "day": day,
               "plan_id": row["plan_id"]}
        if row["plan_id"] in plan_task_ids:
            ref["task_id"] = plan_task_ids[row["plan_id"]]
        refs.append(ref)
    return {"reply": "\n".join(lines), "references": refs}


def _task_listing(rows, tasks, *, weekly, details):
    by_task = {(row["task_id"] if weekly else row["id"]): row for row in rows}
    tree = {}
    for ident in by_task:
        branch = tree
        for ancestor in reports._ancestors(ident, tasks):
            branch = branch.setdefault(ancestor, {})
    lines, refs = [], []

    def visit(nodes, indent):
        for ident, children in nodes.items():
            task = tasks[ident]
            title = markdown_text(task["title"])
            label = f"**{title}**" if children else title
            row = by_task.get(ident)
            if row is None:
                lines.append(_list_item(indent, label))
            else:
                ref = {"type":"plan" if weekly else "task", "id":row["id"], "title":task["title"]}
                if weekly:
                    ref.update(task_id=ident, week=row["week"])
                elif task["parent_id"]:
                    ref["parent_id"] = task["parent_id"]
                refs.append(ref)
                meta = [STATUS[row["status"]]]
                if not weekly and task["pinned"]:
                    meta.append("已置顶")
                if row["due"]:
                    meta.append(_date_label(row["due"]) + "截止")
                lines.append(_list_item(indent, f"{label}（{'，'.join(meta)}）", row if details else None))
            visit(children, indent + "  ")

    visit(tree, "")
    return lines, refs


def _week_label(week, *, plan=False):
    monday = domain._monday(week)
    start, end = max(monday, domain.FIRST_DAY), min(domain._sunday(monday), domain.LAST_DAY)
    dates = f"{_date_label(start)}到{_date_label(end)}"
    distance = (monday - domain._monday(domain._today())).days
    relative = {-7: "上周", 0: "本周", 7: "下周"}.get(distance)
    if plan:
        return f"{relative or '周'}计划（{dates}）"
    return f"{relative}（{dates}）" if relative else dates


def _journal_list(db, action, p):
    group = action.split(".")[0]
    item_id = p.get("id", "")
    projected_week = item_id.split(":")[1] if group == "plan" and item_id.startswith("p:") else None
    day = p.get("week") or p.get("day") or projected_week or domain._today().isoformat()
    target = domain.work_date(day, week_key=group == "plan")
    state = domain.state(db, max(target, domain.FIRST_DAY).isoformat())
    plans = {row["id"]: row for row in state["plans"]}
    tasks = {row["id"]: row for row in state["tasks"]}
    plan_filter = "id" if group == "plan" else "plan_id"
    if plan_filter in p and group in ("plan", "entry"):
        p[plan_filter] = canonical_plan_id(db, p[plan_filter], state["plans"])
    selected = []
    for row in state[TABLES[group]]:
        if any(row.get(key) != p[key] for key in ("id", "parent_id", "status", "kind", "plan_id", "day", "is_key", "pinned") if key in p):
            continue
        if group == "plan" and ("week" in p or "id" not in p) and row["week"] != domain._monday(target).isoformat():
            continue
        task_id = plans[row["plan_id"]]["task_id"] if group == "entry" else row.get("task_id")
        if "task_id" in p and task_id != p["task_id"]:
            continue
        if p.get("query", "").casefold() not in (row["title"] + " " + row.get("detail", "")).casefold():
            continue
        selected.append(row)

    if group == "entry":
        plan_task_ids = {plan_id: plans[plan_id]["task_id"] for plan_id in {row["plan_id"] for row in selected}}
        labels = {plan_id: task_label(task_id, tasks) for plan_id, task_id in plan_task_ids.items()}
        return progress_result(selected, labels, plan_task_ids, span=p.get("day"), is_key=p.get("is_key"),
                               filtered=bool(p.keys() - {"day", "is_key"}))

    weekly = group == "plan"
    lines, refs = _task_listing(selected, tasks, weekly=weekly,
                                details=not weekly and bool(item_id or p.get("query")))
    if weekly:
        week = domain._date(selected[0]["week"]) if selected else target
        period = _week_label(week, plan=True)
        filtered = bool(p.keys() - {"week"})
        if filtered:
            heading = f"**{period}**，符合条件的有 {len(refs)} 项。" if refs else f"{period}没有找到符合条件的计划任务。"
        else:
            heading = f"**{period}**，共 {len(refs)} 项。" if refs else f"{period}还没有安排任务。"
    else:
        heading = f"**任务清单**，共 {len(refs)} 项。" if refs else ("没有找到符合条件的任务。" if p else "任务库里还没有任务。")
    return {"reply": "\n".join([heading, "", *lines]) if lines else heading, "references": refs}


def _read(db, action, p):
    if action == "day.list":
        if "day" in p and "week" in p:
            raise ValueError("请指定工作日或查询周")
        day = domain.work_date(p.get("day", p.get("week", domain._today().isoformat())), week_key="week" in p)
        marks = domain.week_marks(db, day, effective=True)
        if "day" in p:
            marks = [mark for mark in marks if mark["day"] == p["day"]]
        reasons = {"default":"默认，无进展", "progress":"当天有进展", "manual":"手动标记"}
        return {"reply": "\n".join(f"- **{m['day']}** · {DAY_MARKS[m['kind']]}（{reasons[m['source']]}）" for m in marks)
                or "这段时间没有可标记休息或加班的日期。"}
    if action in ("task.list", "plan.list", "entry.list"):
        return _journal_list(db, action, p)
    if action.startswith("report."):
        report = reports.dispatch(db, action, p)
        if action == "report.list":
            lines, refs = [], []
            for row in report["archives"]:
                saved = domain._utc_timestamp(row["created_at"]).astimezone(collector.ZONE)
                lines.append(f"- {markdown_text(row['title'])}（{_date_label(saved)} {saved:%H:%M} 归档）")
                refs.append({"type": "report", "id": row["id"], "title": row["title"]})
            return {"reply": "\n".join(lines) or "这段时间还没有归档报告。", "references": refs}
        if action == "report.get" and not report["markdown"]:
            return {"reply": "这期" + PERIOD[report["period"]] + "还没有生成，可以在「工作报告」中生成。"}
        return {"reply":report["markdown"]}
    if action == "model.list":
        rows = db.execute("SELECT id,name,model FROM llm_profiles ORDER BY name,id").fetchall()
        selected = db.execute("SELECT chat_profile FROM assistant_prefs WHERE id=1").fetchone()["chat_profile"]
        lines = []
        for row in rows:
            model = f"（{markdown_text(row['model'])}）" if row["name"] != row["model"] else ""
            current = " · **当前使用**" if row["id"] == selected else ""
            lines.append(f"- {markdown_text(row['name'])}{model}{current}")
        refs = [{"type":"model", "id":row["id"], "title":row["name"]} for row in rows]
        return {"reply":"\n".join(lines) or "还没有配置模型。", "references":refs}
    result = collector.dispatch(db, action, p)
    if action == "collector.settings":
        return {"reply": _format_summary(_collector_items(result))[1]}
    if action == "collector.source":
        return {"reply":result["raw"]}
    rows = result["items"]
    states = {"pending":"待确认", "confirmed":"已确认", "ignored":"已忽略"}
    lines = [f"- {markdown_text(row['title'])}（{states[row['status']]}）" for row in rows]
    refs = [{"type":"collector", "id":row["id"], "title":row["title"], "day":row["day"]} for row in rows]
    return {"reply":"\n".join(lines) or "当天还没有采集草稿。", "references":refs}


def _snapshot(db, action, p):
    """Identify the exact rows in the preview; never fetch attachment bytes or model secrets."""
    if action in ("work.record", "entry.save", "plan.save", "collector.confirm", "collector.update"):
        # A Sunday confirmation card may refer to a preview that is due to be saved this Monday.
        domain._sync_carry(db)
    if action == "day.mark":
        old = db.execute("SELECT kind FROM day_marks WHERE day=?", (p["day"],)).fetchone()
        return {"mark": old[0] if old else None}
    if action == "work.record":
        return _record_targets(db, p)
    group = action.split(".")[0]
    refs = {}
    for field, table in (("id", TABLES.get(group)), ("task_id", "tasks"), ("parent_id", "tasks"),
                         ("plan_id", "plans"), ("profile_id", "llm_profiles")):
        if not p.get(field) or table is None:
            continue
        if table == "plans":
            r = domain._get_plan(db, p[field])
        elif table == "llm_profiles":
            r = db.execute("""SELECT id,name AS title,model,provider,base_url,length(secret)>0 AS has_key
                              FROM llm_profiles WHERE id=?""", (p[field],)).fetchone()
        else:
            r = db.execute(f"SELECT * FROM {table} WHERE id=?", (p[field],)).fetchone()
        if not r:
            raise ValueError(f"找不到指定的{LABELS[field]}")
        refs[field] = dict(r)
    if action in ("entry.save", "collector.confirm") and p.get("task_id") and not p.get("plan_id"):
        day = p.get("day") or refs.get("id", {}).get("day")
        week = domain._monday(domain.work_date(day, "工作日期")).isoformat()
        refs["membership"] = domain._find_membership(db, refs["task_id"], week, preview_week=week)
    if action == "plan.save" and "new_task" in p:
        # A newly created parent has no children yet. Watch its destination
        # for a conflicting name, exactly as for a child of an existing parent.
        task = p.get("new_parent", p["new_task"])
        title = domain._text(task.get("title"), "新任务名称")
        parent_id = task.get("parent_id") or None
        if db.execute("SELECT 1 FROM tasks WHERE title=? COLLATE NOCASE AND parent_id IS ?", (title, parent_id)).fetchone():
            raise ValueError("已有同名任务，请选定已有任务或填写其他名称")
        if parent_id:
            refs["new_parent"] = domain._one(db, "tasks", parent_id, "上级任务")
    if group == "model":
        refs["settings"] = dict(db.execute("SELECT id,chat_profile,preferences FROM assistant_prefs WHERE id=1").fetchone())
    if action == "collector.save":
        current = collector.settings(db)
        refs["config"] = {key: current[key] for key in ("projects", "enabled", "time")}
    if action == "collector.run":
        config = collector.settings(db)
        if not config["projects"]:
            raise ValueError("请先配置要采集的项目")
        refs["projects"] = config["projects"]
        profile = db.execute("SELECT p.id,p.name,p.model,p.base_url FROM llm_profiles p JOIN assistant_prefs s ON s.chat_profile=p.id").fetchone()
        refs["collector_model"] = dict(profile) if profile else None
    return refs


def _record_targets(db, p):
    if bool(p.get("task_id")) == bool(p.get("task_title")):
        raise ValueError("请选择一项已有任务，或填写新任务的名称")
    if p.get("task_id") and "task_kind" in p:
        raise ValueError("任务类型只用于新建任务")
    if p.get("plan_id") and not p.get("task_id"):
        raise ValueError("请指定这条周计划记录对应的任务")
    day = domain.work_date(p["day"], "工作日期")
    week = domain._monday(day).isoformat()
    plan = None
    if p.get("task_id"):
        task = domain._one(db, "tasks", p["task_id"], "任务")
        kind = task["kind"]
        domain._sync_week(db, task["id"], week)
        plan = domain._find_membership(db, task, week, preview_week=week)
    else:
        title = domain._text(p["task_title"], "新任务名称")
        folded = title.casefold()
        if any(row[0].strip().casefold() == folded for row in db.execute("SELECT title FROM tasks")):
            raise ValueError("已有同名任务，请选定已有任务或填写其他名称")
        task = None
        kind = p.get("task_kind", "short")
    if kind not in KIND:
        raise ValueError("无效的任务类型")
    if p.get("complete_task") and kind not in ("short", "long"):
        raise ValueError("常设或周期任务可以记录本次进展，请保留任务状态")
    if p.get("plan_id"):
        requested = domain._get_plan(db, p["plan_id"])
        if not plan or requested["id"] != plan["id"]:
            raise ValueError("周计划记录必须对应所选任务及实际工作日期所在周")
    return {"task": task, "plan": plan, "week": week}


def _record_work(db, p, refs):
    task = refs["task"] or domain.command(db, "task.save", {
        "title": p["task_title"], "kind": p.get("task_kind", "short")})
    plan = refs["plan"] or domain.command(db, "plan.save", {"task_id": task["id"], "week": refs["week"]})
    entry = domain.command(db, "entry.save", {
        "title": p.get("title"), "detail": p.get("detail", ""), "plan_id": plan["id"],
        "day": p["day"], "attachments": p.get("attachments", []), "source": "assistant",
        "is_key": p.get("is_key", False)})
    if p.get("complete_task") and task.get("status") != "done":
        domain.command(db, "task.status", {"id": task["id"], "status": "done"})
    return {"id": entry["id"], "entry_id": entry["id"], "task_id": task["id"], "plan_id": plan["id"]}


def _write(db, action, p, refs):
    if action == "work.record":
        return _record_work(db, p, refs)
    if action == "plan.save" and "new_task" in p:
        child = p["new_task"]
        if "new_parent" in p:
            parent = domain.command(db, "task.save", p["new_parent"])
            child = {**child, "parent_id": parent["id"]}
        member = domain.command(db, action, {"new_task": child, "week": p["week"]})
        if child.get("parent_id"):
            member["parent_id"] = child["parent_id"]
        return member
    group = action.split(".")[0]
    if group in ("task", "plan", "entry", "day"):
        return domain.command(db, action, p)
    if group == "report":
        return reports.dispatch(db, action, p)
    if group == "collector":
        return collector.dispatch(db, action, p)
    import assistant_service
    return assistant_service.dispatch(db, action, p)


def _collector_items(config):
    schedule = ("每天 " + config["time"] + "（北京时间）自动起草" if config["enabled"]
                else "已关闭每日自动起草，设置时间为 " + config["time"] + "（北京时间）")
    return [("采集的项目目录", config["projects"] or "未配置项目"), schedule]


def _task_name(db, task):
    names = [task["title"]]
    parent = task.get("parent_id")
    seen = {task["id"]}
    while parent and parent not in seen:
        seen.add(parent)
        row = db.execute("SELECT title,parent_id FROM tasks WHERE id=?", (parent,)).fetchone()
        if row is None:
            break
        names.append(row["title"])
        parent = row["parent_id"]
    return "里的".join(reversed(names))


def _summary_items(db, action, p, refs):
    if action == "day.mark":
        if p["kind"] is None:
            label = "撤销" + DAY_MARKS.get(refs["mark"], "每日标记")
        else:
            label = "标记为" + DAY_MARKS[p["kind"]]
        return [p["day"] + " · " + label]
    if action == "collector.save":
        return _collector_items(p)
    if action == "work.record":
        task_name = _task_name(db, refs["task"]) if refs["task"] else p["task_title"]
        lines = [("关联任务" if refs["task"] else "新建" + KIND[p.get("task_kind", "short")] + "任务", task_name),
                 ("已在周计划中" if refs["plan"] else "加入周计划") + "（" + refs["week"] + " 起）",
                 ("进展日期", p["day"]), ("进展标题", p["title"])]
        if p.get("detail"):
            lines.append(("内容", p["detail"]))
        if "is_key" in p:
            lines.append(("进展标记", "关键进展" if p["is_key"] else "普通进展"))
        if p.get("attachments"):
            lines.append(("附件", "、".join(f["name"] for f in p["attachments"])))
        if p.get("complete_task"):
            lines.append("同时将任务「" + task_name + "」标记为完成")
        return lines
    if action == "plan.save" and "new_task" in p:
        task = p["new_task"]
        task_refs = {"parent_id": refs["new_parent"]} if "new_parent" in refs else {}
        lines = []
        if "new_parent" in p:
            lines.extend(["新建父任务", *_summary_items(db, "task.save", p["new_parent"], task_refs),
                          f"在「{p['new_parent']['title']}」下新建子任务"])
        elif task.get("parent_id"):
            lines.append("新建子任务")
        lines.extend([*_summary_items(db, "task.save", task, task_refs), f"将「{task['title']}」加入周计划（{p['week']} 起）"])
        return lines
    lines = []
    for field, value in p.items():
        if field not in LABELS:
            continue
        if field in refs:
            row = refs[field]
            value = _task_name(db, row) if "parent_id" in row else row["title"]
        elif field in ("kind", "period", "status"):
            value = {"period": PERIOD, "kind": KIND, "status": STATUS}[field][value]
        elif field == "is_key":
            value = "关键进展" if value else "普通进展"
        elif isinstance(value, bool):
            value = "开启" if value else "关闭"
        elif value is None or value == "":
            value = "清除"
        label = "任务详情" if action == "task.save" and field == "detail" else LABELS[field]
        lines.append((label, str(value)))
    if action == "task.save" and p.get("parent_id") and refs.get("id", {}).get("pinned"):
        lines.append("移为子任务后会自动取消置顶")
    if "membership" in refs and refs["membership"] is None:
        lines.append("将该任务加入工作日期所在周的计划")
    if action == "collector.run":
        lines.append(("项目", "、".join(refs["projects"])))
        model = refs["collector_model"]
        if model:
            lines.append(f"匹配的 Codex 回复将交给已配置的模型「{model['name']}」整理。")
    if action == "model.delete":
        lines.append("将删除这项连接和保存的凭据。如果删除的是当前模型，助手会从剩余连接中选择。")
    if action == "model.test":
        target = refs["id"]
        lines.append(f"将向 {target['base_url']} 的模型 {target['model']} 发送连接测试。")
    if action == "model.save" and refs.get("id") and "base_url" in p:
        from assistant_service import _origin
        previous = refs["id"]
        if previous["has_key"] and _origin(previous["base_url"]) != _origin(p["base_url"]):
            lines.append("地址已跨源变更，保存时会清除这项连接原有的 API Key。")
    if action in ("entry.save", "task.save") and p.get("attachments"):
        lines.append(("附件", "、".join(f["name"] for f in p["attachments"])))
    return lines


def _format_summary(items, report=""):
    plain, markdown = [], []
    for item in items:
        if isinstance(item, tuple):
            label, value = item
            if isinstance(value, list):
                plain.append(label + "：\n" + "\n".join("- " + line for line in value))
                markdown.append(f"- **{label}**")
                for path in value:
                    # A code span keeps path separators and underscores literal on both platforms.
                    longest = max((len(run) for run in re.findall(r"`+", path)), default=0)
                    fence = "`" * (longest + 1)
                    markdown.append(f"  - {fence} {path} {fence}")
                continue
            plain.append(f"{label}：{value}")
            prefix = f"- **{label}**："
        else:
            value = item
            plain.append(value)
            prefix = "- "
        # Continuation lines stay inside their field, including text that resembles another field.
        markdown.append(prefix + "  \n  ".join(markdown_text(line) for line in value.splitlines()))
    if report:
        # The stored report already contains Markdown headings, lists and paragraphs.
        for output in (plain, markdown):
            output.extend(["", report])
    return "\n".join(plain), "\n".join(markdown)


def prepare(db, action, params):
    """Return a read answer immediately or a local, immutable mutation preview."""
    p = _params(action, params)
    if action not in WRITE_TITLES:
        return _read(db, action, p)
    return domain._transact(db, _prepare, action, p)


def _prepare(db, action, p):
    if not p or ("id" in p and len(p) == 1 and action.endswith((".save", ".status", ".update"))):
        raise ValueError("请说明要写入或更改的内容")
    if action == "model.prefs" and "preferences" not in p:
        raise ValueError("请提供写作偏好")
    if action.endswith(".status") and not (p.get("id") and p.get("status")):
        raise ValueError("请指定记录和新状态")
    # Reuse actual domain validation, including projected weeks, without applying
    # any business mutation until confirmation.
    db.execute("SAVEPOINT journal_preview")
    try:
        refs = _snapshot(db, action, p)
        if action == "report.archive":
            report = reports.dispatch(db, "report.get", p)
            p["markdown"] = report["markdown"]
        if action == "entry.save" and not p.get("id"):
            p["source"] = "assistant"
        if action in ("work.record", "entry.save", "task.save") and "attachments" in p:
            existing = json.loads(refs["id"]["attachments"]) if "id" in refs else []
            p["attachments"] = json.loads(domain._attachments(db, existing + p["attachments"]))
        if action == "plan.save":
            for field in ("new_task", "new_parent"):
                task = p.get(field, {})
                if "attachments" in task:
                    task["attachments"] = json.loads(domain._attachments(db, task["attachments"]))
        if action not in ("collector.run", "model.test"):
            preview = _write(db, action, p, refs)
            if action == "collector.save":
                p = {key: preview[key] for key in ACTIONS[action]}
            if action == "model.save":
                # Persist exactly the public settings validated by the native form.
                p.update({key: preview["profile"][key] for key in ("name","provider","base_url","model")})
    finally:
        db.execute("ROLLBACK TO journal_preview")
        db.execute("RELEASE journal_preview")
    token = token_urlsafe(24)
    db.execute("INSERT INTO assistant_operations(token,action,params,initial_state) VALUES(?,?,?,?)",
               (token, action, json.dumps(p), json.dumps(refs)))
    visible = {k: v for k, v in p.items() if k in ACTIONS[action]}
    title = WRITE_TITLES[action]
    if action == "plan.save" and "new_task" in p:
        title = "新建父子任务并将子任务加入周计划" if "new_parent" in p else "新建任务并加入周计划"
    if action in ("task.save", "entry.save"):
        title = ("更新" if "id" in p else "新建") + {"task.save": "任务", "entry.save": "进展"}[action]
    summary, summary_markdown = _format_summary(_summary_items(db, action, p, refs), p.get("markdown", ""))
    return {"reply": "你看这样可以吗？确认后我就执行。", "operation": {
        "action": action, "token": token, "title": title, "summary": summary,
        "summary_markdown": summary_markdown, "params": visible}}


def execute(db, token):
    """Perform the exact action shown to the user once, or return its existing receipt."""
    if not isinstance(token, str) or not token or len(token) > 128:
        raise ValueError("操作凭证无效")
    if db.in_transaction:
        # A caller can catch a rejected confirmation and keep using its outer
        # transaction. Roll back every step including the receipt in that case.
        db.execute("SAVEPOINT journal_execute")
        try:
            return _execute(db, token)
        except BaseException:
            db.execute("ROLLBACK TO journal_execute")
            raise
        finally:
            db.execute("RELEASE journal_execute")
    action = db.execute("SELECT action FROM assistant_operations WHERE token=?", (token,)).fetchone()
    if action and action[0] in ("model.test", "collector.run"):
        with _token_lock(token):
            return _execute_external(db, token)
    return domain._transact(db, _execute, token)


def _operation(db, token):
    row = db.execute("SELECT * FROM assistant_operations WHERE token=?", (token,)).fetchone()
    if not row:
        raise ValueError("找不到这项待确认操作")
    return row


def _confirmed_params(db, row):
    action, p = row["action"], json.loads(row["params"])
    if action == "plan.status" or (action == "plan.save" and p.keys() - set(ACTIONS["plan.save"])):
        raise ValueError("周计划已调整为任务清单，请重新生成操作预览")
    if action == "plan.save":
        p = _params(action, p)
    if action == "model.default" and not p.get("profile_id"):
        raise ValueError("请从已配置的模型中重新选择并生成操作预览")
    refs = _snapshot(db, action, p)
    preview_refs = json.loads(row["initial_state"])
    if "settings" in preview_refs:
        preview_refs["settings"].pop("report_profile", None)
    if action == "entry.save" and "id" in preview_refs:
        # Pre-migration entry snapshots predate the default-false milestone column.
        preview_refs["id"].setdefault("is_key", 0)
    # Fill defaults for task fields added after an existing preview was created.
    for key, current in refs.items():
        previous = preview_refs.get(key)
        if isinstance(previous, dict) and isinstance(current, dict) and "pinned" in current:
            previous.setdefault("pinned", 0)
            previous.setdefault("detail", "")
            previous.setdefault("attachments", "[]")
    if refs != preview_refs:
        raise ValueError("关联记录或设置已变化，请重新生成操作预览")
    if action == "collector.save" and sorted(set(map(collector.project_path, p["projects"]))) != p["projects"]:
        raise ValueError("项目目录已变化，请重新生成操作预览")
    return action, p, refs


def _execute_external(db, token):
    import assistant_service

    # Validate and load the exact approved destination(s) from one snapshot.
    # The network request or directory scan can then run outside a transaction.
    with db:
        db.execute("BEGIN")
        row = _operation(db, token)
        if row["receipt"]:
            return json.loads(row["receipt"])
        action, p, refs = _confirmed_params(db, row)
        if action == "model.test":
            profile = assistant_service._resolve_profile(db, p)
        else:
            inputs = collector.collection_inputs(db)
    if action == "model.test":
        result = assistant_service.test_connection(profile)
    else:
        result = collector.collect(db, p["day"], inputs)
    with db:
        return _record_receipt(db, token, action, p, refs, result)


def _execute(db, token):
    row = _operation(db, token)
    if row["receipt"]:
        return json.loads(row["receipt"])
    action, p, refs = _confirmed_params(db, row)
    result = _write(db, action, p, refs)
    return _record_receipt(db, token, action, p, refs, result)


def _record_receipt(db, token, action, p, refs, result):
    reply = "已" + WRITE_TITLES[action] + "。"
    if action in ("task.save", "entry.save"):
        title = p.get("title") or refs["id"]["title"]
        verb = "已更新" if "id" in p else ("已创建" if action == "task.save" else "已记下")
        noun = "任务" if action == "task.save" else "进展"
        reply = f"{verb}{noun}「{title}」。"
    elif action == "task.status":
        reply = f"已把「{_task_name(db, refs['id'])}」的状态改为{STATUS[p['status']]}。"
    elif action == "task.pin":
        title = refs["id"]["title"]
        reply = f"已将「{title}」置顶。" if p["pinned"] else f"已取消「{title}」的置顶。"
    elif action == "work.record":
        task = _task_name(db, refs["task"]) if refs["task"] else p["task_title"]
        subject = f"已在「{task}」下" if refs["task"] else f"已创建「{task}」，并"
        reply = f"{subject}记下{_date_label(p['day'])}的进展「{p['title']}」。"
        if p.get("complete_task"):
            reply += "这项任务也已标为完成。"
    elif action == "plan.save":
        week = _week_label(domain._date(p["week"]))
        if result.get("parent_id"):
            child_name = p["new_task"]["title"]
            if "new_parent" in p:
                reply = f"已创建父任务「{p['new_parent']['title']}」和子任务「{child_name}」"
            else:
                reply = f"已在「{refs['new_parent']['title']}」下创建子任务「{child_name}」"
            reply += f"，并把子任务加入了{week}的计划。"
        else:
            if "new_task" in p:
                reply = f"已创建「{p['new_task']['title']}」，并把它加入了{week}的计划。"
            else:
                reply = f"「{_task_name(db, refs['task_id'])}」已加入{week}的计划。"
    elif action == "collector.run":
        reply = result["message"]
    elif action == "model.test":
        reply = ("连接测试通过。" if result["ok"] else "连接测试失败。") + result["message"]
    # Receipt wording and inserted record names are plain text. Escape once at
    # the display boundary and leave the structured result available for follow-ups.
    receipt = {"reply": "  \n".join(markdown_text(line) for line in reply.splitlines()), "result": result}
    db.execute("UPDATE assistant_operations SET receipt=? WHERE token=?", (json.dumps(receipt), token))
    return receipt


def cancel(db, token):
    if not isinstance(token, str) or not token or len(token) > 128:
        raise ValueError("操作凭证无效")
    with _token_lock(token):
        return domain._transact(db, _cancel, token)


def _cancel(db, token):
    row = db.execute("SELECT receipt FROM assistant_operations WHERE token=?", (token,)).fetchone()
    if row and row["receipt"]:
        raise ValueError("这项操作已经执行")
    db.execute("DELETE FROM assistant_operations WHERE token=?", (token,))
    return {"reply": "已取消操作。"}
