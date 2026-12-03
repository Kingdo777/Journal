"""Calendar reports drawn from confirmed progress and immutable sent editions."""

import calendar
import datetime as dt
import uuid
from collections import defaultdict

import domain


PERIODS = {"day": "日报", "week": "周报", "month": "月报", "year": "年报"}
AI_PERIODS = ("month", "year")
STATES = {"active": "进行中", "paused": "挂起", "dropped": "放弃", "done": "完成"}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS report_archive (
        id TEXT PRIMARY KEY, period TEXT NOT NULL, start_day TEXT NOT NULL,
        end_day TEXT NOT NULL, title TEXT NOT NULL, markdown TEXT NOT NULL,
        created_at TEXT NOT NULL, request_id TEXT UNIQUE
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS report_archive_period ON report_archive(period,start_day,created_at)")
    db.execute("""CREATE TABLE IF NOT EXISTS generated_reports (
        period TEXT NOT NULL, start_day TEXT NOT NULL, markdown TEXT NOT NULL,
        generated_at TEXT NOT NULL, requested_at TEXT NOT NULL,
        PRIMARY KEY (period, start_day)
    )""")


def date_range(period, day):
    if period not in PERIODS:
        raise ValueError("报告周期无效")
    date = domain.work_date(str(day), "报告日期")
    if period == "week":
        monday = domain._monday(date)
        start = max(monday, domain.FIRST_DAY)
        end = min(domain._sunday(monday), domain.LAST_DAY)
    elif period == "month":
        start = date.replace(day=1)
        end = date.replace(day=calendar.monthrange(date.year, date.month)[1])
    elif period == "year":
        start, end = date.replace(month=1, day=1), date.replace(month=12, day=31)
    else:
        start = end = date
    return start, end


def _range_title(period, start, end):
    if period == "year":
        label = f"{start.year} 年"
    elif period == "month":
        label = f"{start.year} 年 {start.month} 月"
    elif period == "week":
        label = f"{start.isoformat()} — {end.isoformat()}"
    else:
        label = start.isoformat()
    return f"{label} 工作{PERIODS[period]}"


def _ancestors(task_id, tasks):
    path = []
    while task_id in tasks and task_id not in path:
        path.append(task_id)
        task_id = tasks[task_id].get("parent_id")
    return list(reversed(path))


def _archive_list(db, period, start):
    return [dict(row) for row in db.execute(
        """SELECT id,period,start_day AS start,end_day AS end,title,created_at
           FROM report_archive WHERE period=? AND start_day IN (?,?)
           ORDER BY created_at DESC, rowid DESC""",
        (period, start.isoformat(), domain._monday(start).isoformat() if period == "week" else start.isoformat()),
    )]


def _entry_lines(entry, include_date=False, detail=True):
    prefix = entry["day"][5:] + " · " if include_date else ""
    lines = [f"- {prefix}{entry['title']}"]
    body = (entry.get("detail") or "").strip()
    if detail and body and body != entry["title"]:
        lines.extend("  " + line for line in body.splitlines() if line.strip())
    if detail and entry.get("attachments"):
        lines.append("  附件：" + "、".join(file["name"] for file in entry["attachments"]))
    return lines


def _status(plan):
    return STATES.get(plan["status"], plan["status"])


def _compose(data):
    period, entries, plans = data["period"], data["entries"], data["plans"]
    lines = ["# " + data["title"], ""]
    by_plan = defaultdict(list)
    for entry in entries:
        by_plan[entry["plan_id"]].append(entry)

    if period == "day":
        due_today = [plan for plan in plans if data["day"] == plan.get("due")]
        if due_today:
            lines.append("## 当日到期任务")
            for plan in due_today:
                lines.append(f"- {plan['task_path']}（{_status(plan)}）")
            lines.append("")
        lines.append("## 当日进展")
        if not entries:
            lines.append("当天暂无已确认进展。")
        for group in by_plan.values():
            lines.extend(["", f"### {group[0]['task_path']}"])
            for entry in group:
                lines.extend(_entry_lines(entry))
    elif period == "week":
        lines.append(f"本周安排 {len(plans)} 项任务，已完成 {sum(p['status'] == 'done' for p in plans)} 项，记录 {len(entries)} 条进展。")
        lines.append("")
        lines.append("## 本周计划与进展")
        if not plans:
            lines.append("本周尚未安排任务。")
        for plan in plans:
            lines.extend(["", f"### {plan['task_path']} · {_status(plan)}"])
            if plan.get("due"):
                lines.append("任务截止日 " + plan["due"])
            if not by_plan[plan["id"]]:
                lines.append("- 本周暂无已确认进展。")
            for entry in by_plan[plan["id"]]:
                lines.extend(_entry_lines(entry, include_date=True))
    if data["completions"]:
        lines.extend(["", "## 任务交付"])
        for task in data["completions"]:
            lines.append(f"- {task['day']} · {task['task_path']} 完成")
    if data["reopened"]:
        lines.extend(["", "## 重新开启"])
        for task in data["reopened"]:
            lines.append(f"- {task['day']} · {task['task_path']}（{STATES.get(task['before'],task['before'])} → 进行中）")

    if period == "week":
        if data["occurrences"]:
            counts = data["occurrences"]
            lines.extend(["", "## 周期执行", f"本期共安排 {counts['total']} 次周期执行。"])
        if data["ongoing"]:
            lines.extend(["", "## 常设工作"])
            for name, count in data["ongoing"]:
                lines.append(f"- {name} · {count} 条处理记录")
        follow_up = [p for p in data["open_plans"] if p["status"] == "paused"]
        if follow_up:
            lines.extend(["", "## 挂起待跟进"])
            for plan in follow_up:
                due = f"，到期 {plan['due']}" if plan.get("due") else ""
                lines.append(f"- {plan['task_path']}（{_status(plan)}{due}）")
        if data["upcoming"]:
            lines.extend(["", "## 下期已排计划"])
            for plan in data["upcoming"]:
                lines.append(f"- {plan['task_path']}")
    if data.get("through") and period != "day":
        lines[2:2] = ["统计截至 " + data["through"] + "。", ""]
    return "\n".join(lines)


def build(db, period, day):
    outer = db.in_transaction
    if not outer:
        db.execute("BEGIN IMMEDIATE")
    try:
        result = _build(db, period, day)
        if not outer:
            db.commit()
        return result
    except Exception:
        if not outer:
            db.rollback()
        raise


def _build(db, period, day):
    start, end = date_range(period, day)
    first, last = start.isoformat(), end.isoformat()
    today = domain._today()
    # Forecasts and future-dated progress are not delivered work.
    cutoff = min(today, end).isoformat() if period in AI_PERIODS else last
    data = domain.state(db, str(day))
    tasks = {task["id"]: task for task in data["tasks"]}
    all_plans = {plan["id"]: plan for plan in data["plans"]}
    paths = {tid: _ancestors(tid, tasks) for tid in tasks}

    # A report for a past period uses the task's status at the end of that period.
    cutoff_status = {}
    for event in sorted(data["events"], key=lambda e: (e["created_at"], e["id"]), reverse=True):
        if event["day"] > cutoff and event["before"]:
            cutoff_status[event["task_id"]] = event["before"]

    def describe_plan(plan):
        path = paths[plan["task_id"]]
        return {**plan, "task_path": " / ".join(tasks[i]["title"] for i in path),
                "status": cutoff_status.get(plan["task_id"], plan["status"]),
                "root_id": path[0], "root_title": tasks[path[0]]["title"]}

    entries = []
    for entry in data["entries"]:
        if not first <= entry["day"] <= cutoff:
            continue
        plan = all_plans[entry["plan_id"]]
        task = describe_plan(plan)
        entries.append({**entry, "plan_title": plan["title"], "task_id": plan["task_id"],
                        "task_path": task["task_path"], "root_id": task["root_id"], "root_title": task["root_title"]})
    entries.sort(key=lambda row: (row["day"], row["created_at"], row["id"]), reverse=True)
    first_week = (start - dt.timedelta(days=start.weekday())).isoformat()
    plans = sorted(
        (describe_plan(p) for p in all_plans.values() if first_week <= p["week"] <= last),
        key=lambda p: (p["week"], p.get("due") or "9999", p["title"], p["id"]),
    )
    last_by_task = {plan["task_id"]: plan for plan in plans}

    events = sorted((e for e in data["events"] if first <= e["day"] <= cutoff),
                    key=lambda e: (e["day"], e["created_at"], e["id"]), reverse=True)
    completions, reopened, status_changes = {}, [], []
    for event in events:
        tid = event["task_id"]
        named = {**event, "task_path": " / ".join(tasks[i]["title"] for i in paths[tid])}
        if event["before"] and event["before"] != event["after"]:
            status_changes.append(named)
        if event["after"] == "done" and tasks[tid]["kind"] in ("short", "long"):
            completions.setdefault(tid, named)
        if event["before"] in ("dropped", "done", "paused") and event["after"] == "active":
            reopened.append(named)
    # Imported or manually created tasks may already be complete on creation.
    # The earliest transition's "before" value recovers their initial state.
    earliest = {}
    for event in sorted(data["events"], key=lambda e: (e["created_at"], e["id"])):
        earliest.setdefault(event["task_id"], event["before"])
    for tid, task in tasks.items():
        if task["kind"] not in ("short","long") or earliest.get(tid, task["status"]) != "done":
            continue
        created = domain._utc_timestamp(task["created_at"]).astimezone(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        if first <= created <= cutoff:
            completions.setdefault(tid, {"task_id":tid, "day":created,
                                          "task_path":" / ".join(tasks[i]["title"] for i in paths[tid])})

    recurring = {(plan["task_id"], day) for plan in plans for day in plan["occurrences"]
                 if first <= day <= last}
    counts = {"total": len(recurring)} if recurring else {}
    ongoing = defaultdict(int)
    for entry in entries:
        owner = next((i for i in reversed(paths[entry["task_id"]]) if tasks[i]["kind"] == "ongoing"), None)
        if owner:
            ongoing[owner] += 1
    next_start = min(end + dt.timedelta(days=1), domain.LAST_DAY)
    _, next_end = date_range(period, next_start)
    next_first, next_last = next_start.isoformat(), next_end.isoformat()
    def in_next_period(plan):
        if plan["status"] not in ("active", "paused"):
            return False
        if next_first <= plan["week"] <= next_last:
            return True
        # One membership can span two months at a calendar boundary.
        crosses_week = period in ("month", "year") and first_week <= plan["week"] <= last
        dates = [*plan["occurrences"], plan.get("due") or ""]
        return crosses_week and any(next_first <= date <= next_last for date in dates)

    upcoming_by_task = {}
    for raw in sorted(all_plans.values(), key=lambda p: p["week"]):
        p = describe_plan(raw)
        if end < next_start and in_next_period(p):
            upcoming_by_task.setdefault(p["task_id"], p)
    upcoming = list(upcoming_by_task.values())
    upcoming.sort(key=lambda p: (p["week"], p["title"]))
    root_ids = {entry["root_id"] for entry in entries}
    report = {"period": period, "day": str(day), "start": first, "end": last,
              "through": today.isoformat() if start <= today < end else None,
              "title": _range_title(period, start, end), "entries": entries, "plans": plans,
              "tasks": [tasks[i] for i in sorted(root_ids)], "completions": list(completions.values()),
              "reopened": reopened, "status_changes": status_changes, "upcoming": upcoming, "occurrences": counts,
              "ongoing": [(tasks[k]["title"], v) for k, v in ongoing.items()],
              "open_plans": [p for tid,p in last_by_task.items() if p["status"] in ("active","paused")
                             and tid not in upcoming_by_task],
              "stats": {"entries": len(entries), "tasks": len(root_ids),
                        "completed": len(completions), "attachments": sum(len(e["attachments"]) for e in entries)},
              "archives": _archive_list(db, period, start)}
    if period in AI_PERIODS:
        saved = db.execute("SELECT markdown,generated_at FROM generated_reports WHERE period=? AND start_day=?",
                           (period, first)).fetchone()
        report.update(markdown=saved["markdown"] if saved else "", generated_at=saved["generated_at"] if saved else None,
                      can_generate=start <= today and bool(entries or completions or status_changes or
                                                            any(p["week"] <= cutoff for p in plans)))
    else:
        report["markdown"] = _compose(report)
    return report


def save_generated(db, report, markdown, requested_at):
    """A slower request cannot replace a newer successful generation for this period."""
    generated_at = domain._now()
    db.execute("""INSERT INTO generated_reports(period,start_day,markdown,generated_at,requested_at)
                  VALUES (?,?,?,?,?) ON CONFLICT(period,start_day) DO UPDATE SET
                  markdown=excluded.markdown, generated_at=excluded.generated_at, requested_at=excluded.requested_at
                  WHERE excluded.requested_at > generated_reports.requested_at""",
               (report["period"], report["start"], markdown, generated_at, requested_at))
    current = db.execute("SELECT markdown,generated_at FROM generated_reports WHERE period=? AND start_day=?",
                         (report["period"], report["start"])).fetchone()
    return {**{key: report[key] for key in ("period","day","start","end","title")}, **dict(current)}


def dispatch(db, action, payload):
    if action == "report.snapshot":
        row = db.execute("""SELECT id,period,start_day AS start,end_day AS end,title,markdown,created_at
                            FROM report_archive WHERE id=?""", (str(payload.get("id", "")),)).fetchone()
        if not row:
            raise ValueError("找不到该发送版本")
        return dict(row)
    period, day = payload.get("period"), payload.get("day")
    start, end = date_range(period, day)
    if action == "report.list":
        return {"archives": _archive_list(db, period, start)}
    if action == "report.get":
        return build(db, period, day)
    if action != "report.archive":
        raise ValueError("未知的报告操作")
    markdown = payload.get("markdown")
    if markdown is None:
        markdown = build(db, period, day)["markdown"]
    if not isinstance(markdown, str) or not markdown.strip():
        raise ValueError("请先生成报告正文")
    request_id = str(payload.get("request_id") or uuid.uuid4().hex)
    key = uuid.uuid4().hex
    title = str(payload.get("title") or _range_title(period, start, end)).strip()
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    db.execute("""INSERT INTO report_archive(id,period,start_day,end_day,title,markdown,created_at,request_id)
                  VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(request_id) DO NOTHING""",
               (key, period, start.isoformat(), end.isoformat(), title, markdown, now, request_id))
    saved = db.execute("SELECT id FROM report_archive WHERE request_id=?", (request_id,)).fetchone()
    return dispatch(db, "report.snapshot", {"id": saved["id"]})
