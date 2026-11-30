"""Calendar reports drawn from confirmed progress and immutable sent editions."""

import calendar
import datetime as dt
import uuid
from collections import defaultdict

import domain


PERIODS = {"day": "日报", "week": "周报", "month": "月报", "year": "年报"}
STATES = {"active": "进行中", "paused": "挂起", "dropped": "放弃", "done": "完成"}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS report_archive (
        id TEXT PRIMARY KEY, period TEXT NOT NULL, start_day TEXT NOT NULL,
        end_day TEXT NOT NULL, title TEXT NOT NULL, markdown TEXT NOT NULL,
        created_at TEXT NOT NULL, request_id TEXT UNIQUE
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS report_archive_period ON report_archive(period,start_day,created_at)")


def date_range(period, day):
    if period not in PERIODS:
        raise ValueError("报告周期无效")
    try:
        date = dt.date.fromisoformat(str(day))
    except (TypeError, ValueError):
        raise ValueError("请选择有效的报告日期") from None
    if str(day) != date.isoformat():
        raise ValueError("报告日期须为 YYYY-MM-DD")
    if period == "week":
        start = date - dt.timedelta(days=date.weekday())
        end = dt.date.fromordinal(min(start.toordinal() + 6, dt.date.max.toordinal()))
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
           FROM report_archive WHERE period=? AND start_day=?
           ORDER BY created_at DESC, rowid DESC""",
        (period, start.isoformat()),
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


def _representatives(group, annual):
    unique = list({(e["task_id"], e["title"], e["detail"]): e for e in reversed(group)}.values())
    unique.sort(key=lambda e: (e["day"], e["created_at"]), reverse=True)
    if not annual or len(unique) <= 8:
        return unique[:8], len(unique)
    quarters = defaultdict(list)
    for entry in unique:
        quarters[(int(entry["day"][5:7]) - 1) // 3].append(entry)
    chosen = []
    for group_in_quarter in quarters.values():
        chosen.extend(group_in_quarter[:2])
    chosen_ids = {entry["id"] for entry in chosen}
    chosen.extend(entry for entry in unique if entry["id"] not in chosen_ids)
    return sorted(chosen[:8], key=lambda e:(e["day"],e["created_at"]), reverse=True), len(unique)


def _compose(data):
    period, entries, plans = data["period"], data["entries"], data["plans"]
    lines = ["# " + data["title"], ""]
    by_plan = defaultdict(list)
    by_project = defaultdict(list)
    for entry in entries:
        by_plan[entry["plan_id"]].append(entry)
        by_project[entry["root_id"]].append(entry)

    if period == "day":
        due_today = [plan for plan in plans if data["day"] in (plan.get("due"),plan.get("occurrence"))]
        if due_today:
            lines.append("## 当日到期目标")
            for plan in due_today:
                lines.append(f"- {plan['task_path']} · {plan['title']}（{_status(plan)}）")
            lines.append("")
        lines.append("## 当日进展")
        if not entries:
            lines.append("当天暂无已确认进展。")
        for group in by_plan.values():
            lines.extend(["", f"### {group[0]['task_path']} · {group[0]['plan_title']}"])
            for entry in group:
                lines.extend(_entry_lines(entry))
    elif period == "week":
        lines.append(f"本周安排 {len(plans)} 项周目标，已完成 {sum(p['status'] == 'done' for p in plans)} 项，记录 {len(entries)} 条进展。")
        lines.append("")
        lines.append("## 本周目标与结果")
        if not plans:
            lines.append("本周暂无已排入的周目标。")
        for plan in plans:
            lines.extend(["", f"### {plan['title']} · {_status(plan)}", plan["task_path"]])
            if plan.get("due"):
                lines[-1] += " · 到期 " + plan["due"]
            if not by_plan[plan["id"]]:
                lines.append("- 本周暂无已确认进展。")
            for entry in by_plan[plan["id"]]:
                lines.extend(_entry_lines(entry, include_date=True))
    else:
        label = "本月" if period == "month" else "本年"
        lines.extend(["## " + label + "成果", f"记录了 {len(entries)} 条进展，覆盖 {len(by_project)} 个主任务。"])
        if not entries:
            lines.append("本期暂无已确认进展。")
        for group in by_project.values():
            lines.extend(["", f"### {group[0]['root_title']}"])
            highlights, total = _representatives(group, period == "year")
            for entry in highlights:
                lines.extend(_entry_lines(entry, include_date=True, detail=False))
            if total > len(highlights):
                lines.append(f"- 另有 {total-len(highlights)} 项进展，可在本报告的关联记录中查看。")

    if data["completions"]:
        lines.extend(["", "## 任务交付"])
        for task in data["completions"]:
            lines.append(f"- {task['day']} · {task['task_path']} 完成")
    if data["reopened"]:
        lines.extend(["", "## 重新开启"])
        for task in data["reopened"]:
            lines.append(f"- {task['day']} · {task['task_path']}（{STATES.get(task['before'],task['before'])} → 进行中）")

    if period != "day":
        if data["occurrences"]:
            counts = data["occurrences"]
            lines.extend(["", "## 周期执行", f"本期安排 {counts['total']} 次，完成 {counts['done']} 次，放弃 {counts['dropped']} 次，到期待处理 {counts['due_open']} 次，尚未到期 {counts['scheduled_open']} 次。"])
        if data["ongoing"]:
            lines.extend(["", "## 常设工作"])
            for name, count in data["ongoing"]:
                lines.append(f"- {name} · {count} 条处理记录")
        # Weekly details already list each goal with its status and deadline.
        follow_up = data["open_plans"] if period != "week" else [p for p in data["open_plans"] if p["status"] == "paused"]
        if follow_up:
            lines.extend(["", "## " + ("挂起待跟进" if period == "week" else "待跟进事项")])
            for plan in follow_up:
                due = f"，到期 {plan['due']}" if plan.get("due") else ""
                lines.append(f"- {plan['task_path']} · {plan['title']}（{_status(plan)}{due}）")
        if data["upcoming"]:
            lines.extend(["", "## 下期已排计划"])
            for plan in data["upcoming"]:
                lines.append(f"- {plan['task_path']} · {plan['title']}")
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
    data = domain.state(db, str(day))
    tasks = {task["id"]: task for task in data["tasks"]}
    all_plans = {plan["id"]: plan for plan in data["plans"]}
    paths = {tid: _ancestors(tid, tasks) for tid in tasks}

    def describe_plan(plan):
        path = paths[plan["task_id"]]
        return {**plan, "task_path": " / ".join(tasks[i]["title"] for i in path),
                "root_id": path[0], "root_title": tasks[path[0]]["title"]}

    entries = []
    for entry in data["entries"]:
        if not first <= entry["day"] <= last:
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
    # A week can span two reporting months. Undo later transitions in reverse order
    # to recover the cutoff status for an occurrence that belongs to the earlier month.
    later = sorted((event for event in data.get("plan_events", []) if event["day"] > last),
                   key=lambda event: (event["created_at"], event["id"]), reverse=True)
    cutoff_status = {}
    for event in later:
        cutoff_status[event["plan_id"]] = event["before"]
    last_by_lineage = {}
    for plan in plans:
        if plan["id"] in cutoff_status:
            plan["status"] = cutoff_status[plan["id"]]
        last_by_lineage[plan.get("lineage") or plan["id"]] = plan

    events = sorted((e for e in data["events"] if first <= e["day"] <= last),
                    key=lambda e: (e["day"], e["created_at"], e["id"]), reverse=True)
    completions, reopened = {}, []
    for event in events:
        tid = event["task_id"]
        named = {**event, "task_path": " / ".join(tasks[i]["title"] for i in paths[tid])}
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
        created = dt.datetime.fromisoformat(task["created_at"]).astimezone(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        if first <= created <= last:
            completions.setdefault(tid, {"task_id":tid, "day":created,
                                          "task_path":" / ".join(tasks[i]["title"] for i in paths[tid])})

    recurring = {}
    for plan in last_by_lineage.values():
        if plan.get("occurrence") and first <= plan["occurrence"] <= last:
            recurring[plan["task_id"], plan["occurrence"]] = plan["status"]
    counts = {}
    if recurring:
        cutoff = min(domain._today(), end).isoformat()
        open_dates = [date for (_, date), status in recurring.items() if status in ("active", "paused")]
        counts = {"total": len(recurring), "done": list(recurring.values()).count("done"),
                  "dropped": list(recurring.values()).count("dropped"),
                  "open": len(open_dates), "due_open": sum(day <= cutoff for day in open_dates),
                  "scheduled_open": sum(day > cutoff for day in open_dates)}
    ongoing = defaultdict(int)
    for entry in entries:
        owner = next((i for i in reversed(paths[entry["task_id"]]) if tasks[i]["kind"] == "ongoing"), None)
        if owner:
            ongoing[owner] += 1
    next_start = dt.date.fromordinal(min(end.toordinal() + 1, dt.date.max.toordinal()))
    _, next_end = date_range(period, next_start)
    next_first, next_last = next_start.isoformat(), next_end.isoformat()
    def in_next_period(plan):
        if plan["status"] not in ("active", "paused"):
            return False
        if next_first <= plan["week"] <= next_last:
            return plan["origin"] != "carried"
        # A Friday deadline can fall in the next month while the weekly goal
        # is filed under a Monday in the current month.
        crosses_week = period in ("month", "year") and first_week <= plan["week"] <= last
        due = plan.get("occurrence") or plan.get("due") or ""
        return crosses_week and next_first <= due <= next_last

    upcoming_by_lineage = {}
    for p in sorted(all_plans.values(), key=lambda p: p["week"]):
        if p["id"] in cutoff_status:
            p = {**p, "status": cutoff_status[p["id"]]}
        if end < next_start and in_next_period(p):
            upcoming_by_lineage.setdefault(p["lineage"], describe_plan(p))
    upcoming = list(upcoming_by_lineage.values())
    upcoming.sort(key=lambda p: (p["week"], p["title"]))
    root_ids = {entry["root_id"] for entry in entries}
    today = domain._today()
    report = {"period": period, "day": str(day), "start": first, "end": last,
              "through": today.isoformat() if start <= today < end else None,
              "title": _range_title(period, start, end), "entries": entries, "plans": plans,
              "tasks": [tasks[i] for i in sorted(root_ids)], "completions": list(completions.values()),
              "reopened": reopened, "upcoming": upcoming, "occurrences": counts,
              "ongoing": [(tasks[k]["title"], v) for k, v in ongoing.items()],
              "open_plans": [p for p in last_by_lineage.values() if p["status"] in ("active","paused")
                             and p["lineage"] not in upcoming_by_lineage],
              "stats": {"entries": len(entries), "tasks": len(root_ids),
                        "completed": len(completions), "attachments": sum(len(e["attachments"]) for e in entries)},
              "archives": _archive_list(db, period, start)}
    report["markdown"] = _compose(report)
    return report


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
