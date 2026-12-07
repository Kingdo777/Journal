"""Tasks, weekly plan memberships and the confirmed progress journal."""
import json
from datetime import date, datetime, timedelta, timezone
from operator import itemgetter
from uuid import uuid4

import journal_calendar

OPEN = ("active", "paused")
STATUSES = (*OPEN, "dropped", "done")
KINDS = ("short", "long", "ongoing", "recurring")
FIRST_DAY = date(2025, 1, 1)
LAST_DAY = date(2036, 12, 31)
MAX_TASK_LEVEL = 3


def init(db):
    _transact(db, _init_schema)


def _init_schema(db):
    statements = [
        """CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
            status TEXT NOT NULL, parent_id TEXT REFERENCES tasks(id), due TEXT,
            repeat_days INTEGER, anchor TEXT, auto_plan INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)),
            detail TEXT NOT NULL DEFAULT '', attachments TEXT NOT NULL DEFAULT '[]')""",
        """CREATE TABLE IF NOT EXISTS plans (
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
            week TEXT NOT NULL, title TEXT NOT NULL, due TEXT, status TEXT NOT NULL,
            origin TEXT NOT NULL, occurrence TEXT, lineage TEXT NOT NULL,
            updated_at TEXT NOT NULL, UNIQUE(week,lineage))""",
        """CREATE TABLE IF NOT EXISTS entries (
            id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id),
            day TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL,
            attachments TEXT NOT NULL, source TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            is_key INTEGER NOT NULL DEFAULT 0 CHECK(is_key IN (0,1)))""",
        """CREATE TABLE IF NOT EXISTS plan_requests (
            token TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id))""",
        """CREATE TABLE IF NOT EXISTS plan_rollover (
            id INTEGER PRIMARY KEY CHECK(id=1), week TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS entry_requests (
            token TEXT PRIMARY KEY, entry_id TEXT NOT NULL REFERENCES entries(id))""",
        """CREATE TABLE IF NOT EXISTS day_marks (
            day TEXT PRIMARY KEY NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('rest','overtime')))""",
        """CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
            day TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
            created_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS plan_events (
            id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id),
            day TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
            created_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS recurrence_windows (
            id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
            start_day TEXT NOT NULL, end_day TEXT, anchor TEXT NOT NULL,
            repeat_days INTEGER NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_plans_task_week ON plans(task_id,week)",
        "CREATE INDEX IF NOT EXISTS idx_recurrence_task_start ON recurrence_windows(task_id,start_day)",
        "CREATE INDEX IF NOT EXISTS idx_entries_plan_day ON entries(plan_id,day)",
        "CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id,day)",
    ]
    for sql in statements:
        db.execute(sql)
    task_columns = {column[1] for column in db.execute("PRAGMA table_info(tasks)")}
    if "pinned" not in task_columns:
        db.execute("ALTER TABLE tasks ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1))")
    legacy_pins = db.execute("SELECT id, updated_at FROM tasks WHERE parent_id IS NOT NULL AND pinned=1").fetchall()
    db.executemany("UPDATE tasks SET pinned=0, updated_at=? WHERE id=?",
                   ((_now(stamp), task_id) for task_id, stamp in legacy_pins))
    if "detail" not in task_columns:
        db.execute("ALTER TABLE tasks ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
    if "attachments" not in task_columns:
        db.execute("ALTER TABLE tasks ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]'")
    if "is_key" not in {column[1] for column in db.execute("PRAGMA table_info(entries)")}:
        db.execute("ALTER TABLE entries ADD COLUMN is_key INTEGER NOT NULL DEFAULT 0 CHECK(is_key IN (0,1))")


def _utc_timestamp(value):
    """Legacy timestamps without an offset were recorded in UTC."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        return instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(timezone.utc)


def _now(previous=None):
    instant = datetime.now(timezone.utc)
    if previous:
        last = _utc_timestamp(previous)
        if instant <= last:
            instant = last + timedelta(microseconds=1)
    return instant.isoformat(timespec="microseconds")


def _today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def _id():
    return uuid4().hex


def _text(value, label, required=True):
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"请填写{label}")
    return value.strip()


def _date(value, label="日期", optional=False):
    if optional and value in (None, ""):
        return None
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError(f"{label}须为 YYYY-MM-DD 格式") from None
    if parsed.isoformat() != value:
        raise ValueError(f"{label}须为 YYYY-MM-DD 格式")
    return parsed


def _iso(value):
    return value.isoformat() if value else None


def _monday(day):
    return day - timedelta(days=day.weekday())


def work_date(value, label="日期", optional=False, *, week_key=False):
    day = _date(value, label, optional)
    if day is None or FIRST_DAY <= day <= LAST_DAY:
        return day
    if week_key and day == _monday(FIRST_DAY):
        return day
    raise ValueError(f"{label}须在 {FIRST_DAY} 至 {LAST_DAY} 之间")


def _sunday(week_start):
    return date.fromordinal(min(week_start.toordinal() + 6, date.max.toordinal()))


def _one(db, table, record_id, label):
    if not isinstance(record_id, str):
        raise ValueError(f"请选择{label}")
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (record_id,)).fetchone()
    if row is None:
        raise ValueError(f"找不到{label}，请刷新")
    return dict(row)


def _check_version(old, payload):
    if old and payload.get("expected_updated_at") and old["updated_at"] != payload["expected_updated_at"]:
        raise ValueError("这条记录已被更新，请刷新后再修改")


def _status(value, kind=None):
    if value not in STATUSES:
        raise ValueError("无效的任务状态")
    if value == "done" and kind in ("ongoing", "recurring"):
        raise ValueError("常设或周期任务支持进行中、挂起和放弃；完成的工作可记入进展")
    return value


def _write(db, table, record):
    # Column names originate exclusively from the complete records built here.
    cols = list(record)
    updates = ",".join(f"{col}=excluded.{col}" for col in cols if col != "id")
    sql = (f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)}) "
           f"ON CONFLICT(id) DO UPDATE SET {updates}")
    db.execute(sql, [record[col] for col in cols])


def _switch_schedule(db, old, task):
    def schedule(t):
        if t and t["kind"] == "recurring" and t["auto_plan"] and t["status"] == "active":
            return (t["anchor"], t["repeat_days"])
        return None
    if schedule(old) == schedule(task):
        return
    today = _today().isoformat()
    db.execute("UPDATE recurrence_windows SET end_day=? WHERE task_id=? AND end_day IS NULL",
               (today, task["id"]))
    if schedule(task):
        db.execute("""INSERT INTO recurrence_windows(task_id,start_day,anchor,repeat_days)
                      VALUES (?,?,?,?)""", (task["id"], today, *schedule(task)))


def _check_task_parent(db, old, parent_id):
    # Editing an existing task does not change its historical placement.
    if parent_id == old.get("parent_id"):
        return
    if parent_id is not None and not isinstance(parent_id, str):
        raise ValueError("请选择有效父任务")
    level = 1
    seen = {old.get("id")}
    while parent_id:
        if parent_id in seen:
            raise ValueError("父子任务不能循环关联")
        seen.add(parent_id)
        level += 1
        if level > MAX_TASK_LEVEL:
            raise ValueError("任务最多支持到二级子任务")
        parent = _one(db, "tasks", parent_id, "上级任务")
        if parent["status"] != "active":
            raise ValueError("所选上级及其上级任务都须处于进行中状态")
        parent_id = parent["parent_id"]
    if old:
        # Moving a branch also moves all of its descendants down or up.
        too_deep = db.execute("""WITH RECURSIVE branch(id, level) AS (
                SELECT ?, ?
                UNION ALL
                SELECT t.id, b.level + 1 FROM tasks t JOIN branch b ON t.parent_id=b.id
                WHERE b.level <= ?
            ) SELECT 1 FROM branch WHERE level > ? LIMIT 1""",
            (old["id"], level, MAX_TASK_LEVEL, MAX_TASK_LEVEL)).fetchone()
        if too_deep:
            raise ValueError("移动后会超过二级子任务的层级限制")


def _save_task(db, data):
    old = _one(db, "tasks", data.get("id"), "任务") if data.get("id") else {}
    _check_version(old, data)
    values = {**old, **data}
    kind = values.get("kind", "short")
    if kind not in KINDS:
        raise ValueError("请选择有效的任务类型")
    task_id = old.get("id") or _id()
    parent = values.get("parent_id")
    if parent == "":
        parent = None
    _check_task_parent(db, old, parent)
    anchor, interval, auto = None, None, False
    if kind == "recurring":
        auto = values.get("auto_plan", False)
        if auto not in (True, False, 0, 1):
            raise ValueError("自动加入周计划须为开关值")
        anchor = values.get("anchor")
        if not old or anchor != old["anchor"] or (auto and not old["auto_plan"]):
            anchor = _iso(work_date(anchor, "首次执行日期", optional=not auto))
        raw_interval = values.get("repeat_days")
        if auto or raw_interval not in (None, ""):
            try:
                interval = int(raw_interval)
                if (isinstance(raw_interval, bool) or not 1 <= interval <= 2**63 - 1
                        or float(raw_interval) != interval):
                    raise ValueError()
            except (ValueError, TypeError, OverflowError):
                raise ValueError("重复间隔须为正整数天数") from None
    due = values.get("due")
    if not old or due != old["due"]:
        due = _iso(work_date(due, "截止日期", optional=True))
    stamp = _now(old.get("updated_at"))
    new = dict(id=task_id, title=_text(values.get("title"), "任务名称"), kind=kind,
               status=_status(values.get("status", "active"), kind), parent_id=parent,
               due=due, pinned=old.get("pinned", 0) if parent is None else 0,
               repeat_days=interval, anchor=anchor, auto_plan=int(auto),
               created_at=old.get("created_at", stamp), updated_at=stamp)
    if "detail" in data:
        new["detail"] = _text(data["detail"], "任务详情", required=False)
    if "attachments" in data:
        new["attachments"] = _attachments(db, data["attachments"])
    if old and old["kind"] == "recurring" and old["auto_plan"] and old["status"] == "active":
        _sync(db, task_id=task_id)
    _write(db, "tasks", new)
    return _task_saved(db, old, new)


def _task_saved(db, old, new):
    if (old and old["status"] != new["status"]) or (not old and new["status"] == "done"):
        db.execute("""INSERT INTO events(id,task_id,day,before,after,created_at)
                      VALUES (?,?,?,?,?,?)""",
                   (_id(), new["id"], _iso(_today()), old.get("status", ""), new["status"], new["updated_at"]))
    _switch_schedule(db, old, new)
    return {"id": new["id"], "updated_at": new["updated_at"]}


def _change_task_status(db, data):
    day = work_date(data["calendar_day"]) if "calendar_day" in data else None
    task = _one(db, "tasks", data.get("id"), "任务")
    _check_version(task, data)
    status = _status(data.get("status"), task["kind"])
    # Preserve due occurrences before closing an active schedule. Other tasks
    # are independent and their historical occurrences can be synced on read.
    if task["kind"] == "recurring" and task["auto_plan"] and task["status"] == "active":
        _sync(db, task_id=task["id"])
    new = {**task, "status": status, "updated_at": _now(task["updated_at"])}
    db.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=?", (status, new["updated_at"], task["id"]))
    result = _task_saved(db, task, new)
    if day is not None:
        if task["auto_plan"] and status == "active" and task["status"] != "active":
            _sync(db, task_id=task["id"], start=_today())
        plans, _ = _plan_views(db, day, {task["id"]: new}, task_id=task["id"])
        result["plans"] = plans
        result["projected_plan_weeks"] = projected_plan_weeks(db, task_id=task["id"]).get(task["id"], [])
    return result


def _pin_task(db, data):
    pinned = data.get("pinned")
    if not isinstance(pinned, bool):
        raise ValueError("置顶须为布尔值")
    task = _one(db, "tasks", data.get("id"), "任务")
    _check_version(task, data)
    if pinned and task["parent_id"] is not None:
        raise ValueError("只有一级任务可以置顶")
    stamp = task["updated_at"]
    if bool(task["pinned"]) != pinned:
        stamp = _now(stamp)
        db.execute("UPDATE tasks SET pinned=?, updated_at=? WHERE id=?", (pinned, stamp, task["id"]))
    return {"id": task["id"], "pinned": pinned, "updated_at": stamp}


def _plan_id(monday, lineage):
    return f"p:{monday}:{lineage}"


def _cycle_lineage(task_id, occurrence):
    return f"r:{task_id}:{occurrence}"


def _carry_plans(db, monday, task_id=None):
    """Carry active memberships from exactly the preceding week into unoccupied slots."""
    week = _iso(monday)
    previous = _iso(monday - timedelta(weeks=1))
    sql = """SELECT t.id,t.title,t.due,t.updated_at FROM plans p JOIN tasks t ON t.id=p.task_id
             WHERE p.week=? AND p.origin!='recurring' AND p.occurrence IS NULL
               AND t.status='active' AND t.auto_plan=0
               AND NOT EXISTS (SELECT 1 FROM plans dest WHERE dest.task_id=t.id AND dest.week=?)"""
    args = [previous, week]
    if task_id is not None:
        sql += " AND t.id=?"
        args.append(task_id)
    for task in db.execute(sql + " GROUP BY t.id ORDER BY min(p.rowid)", args):
        ident = task["id"]
        yield dict(id=_plan_id(week, ident), task_id=ident, week=week, title=task["title"],
                   due=task["due"], status="active", origin="carried", occurrence=None,
                   lineage=ident, updated_at=task["updated_at"])


def _sync_carry(db):
    current = _monday(min(_today(), LAST_DAY))
    if current < _monday(FIRST_DAY):
        return
    row = db.execute("SELECT week FROM plan_rollover WHERE id=1").fetchone()
    if row and row[0] >= _iso(current):
        return
    # On upgrade, start with this week's transition. Existing historical plans stay intact.
    monday = _date(row[0]) + timedelta(weeks=1) if row else current
    while monday <= current:
        for plan in _carry_plans(db, monday):
            _write(db, "plans", plan)
        monday += timedelta(weeks=1)
    db.execute("""INSERT INTO plan_rollover(id,week) VALUES(1,?)
                  ON CONFLICT(id) DO UPDATE SET week=excluded.week""", (_iso(current),))


def _scheduled_ranges(db, start, end, task_id=None):
    """Yield each enabled recurrence window and its matching date ordinals."""
    start = max(start or FIRST_DAY, FIRST_DAY)
    end = min(end, LAST_DAY)
    sql = """SELECT w.*,t.title,t.updated_at FROM recurrence_windows w
             JOIN tasks t ON t.id=w.task_id
             WHERE w.start_day<=? AND (w.end_day IS NULL OR w.end_day>?)"""
    args = [_iso(end), _iso(start)]
    if task_id is not None:
        sql += " AND w.task_id=?"
        args.append(task_id)
    # Full and task-scoped reads must consider historical schedule changes in
    # the same order when several occurrences belong to one weekly membership.
    for row in db.execute(sql + " ORDER BY w.id", args):
        anchor = _date(row["anchor"])
        first = max(_date(row["start_day"]), anchor, start)
        last = end.toordinal()
        if row["end_day"]:
            last = min(last, _date(row["end_day"]).toordinal() - 1)
        step = row["repeat_days"]
        first_ordinal = first.toordinal() + (-(first - anchor).days % step)
        occurrences = range(first_ordinal, last + 1, step)
        if occurrences:
            yield row, occurrences


def projected_plan_weeks(db, task_id=None):
    """Index the weekly plan's current and future automatic memberships without writing them."""
    by_task = {}
    for row, occurrences in _scheduled_ranges(db, _monday(_today()), LAST_DAY, task_id):
        if occurrences.step <= 7:
            # Every week between the first and last occurrence contains a scheduled day.
            first_week = _monday(date.fromordinal(occurrences[0]))
            occurrences = range(first_week.toordinal(), occurrences[-1] + 1, 7)
        weeks = by_task.setdefault(row["task_id"], set())
        weeks.update(_monday(date.fromordinal(ordinal)).isoformat() for ordinal in occurrences)
    next_week = _monday(_today()) + timedelta(weeks=1)
    if _monday(FIRST_DAY) <= next_week <= LAST_DAY:
        for plan in _carry_plans(db, next_week, task_id):
            by_task.setdefault(plan["task_id"], set()).add(plan["week"])
    return {task_id: sorted(weeks) for task_id, weeks in by_task.items()}


def _scheduled(db, start, end, task_id=None):
    for row, occurrences in _scheduled_ranges(db, start, end, task_id):
        for ordinal in occurrences:
            day = date.fromordinal(ordinal)
            occurrence = _iso(day)
            week = _iso(_monday(day))
            lineage = _cycle_lineage(row["task_id"], occurrence)
            yield dict(id=_plan_id(week, lineage), task_id=row["task_id"], week=week,
                       title=row["title"], due=occurrence, status="active", origin="recurring",
                       occurrence=occurrence, lineage=lineage, updated_at=row["updated_at"])


def _sync(db, task_id=None, start=None, end=None):
    """Materialize recurring occurrences through today."""
    today = _today()
    until = min(end, today) if end else today
    if start and start > until:
        return
    for plan in _scheduled(db, start, until, task_id):
        if not db.execute("SELECT 1 FROM plans WHERE id=?", (plan["id"],)).fetchone():
            _write(db, "plans", plan)


def _sync_week(db, task_id, week):
    start = _date(week)
    _sync(db, task_id=task_id, start=start, end=_sunday(start))


def _projection(db, week, task_id=None):
    """Preview scheduled occurrences and next week's carried tasks without writing."""
    start = _date(week)
    current = _monday(_today())
    if start < current:
        return {}
    end = _sunday(start)
    sql = "SELECT id FROM plans WHERE week=?"
    args = (week,)
    if task_id is not None:
        sql += " AND task_id=?"
        args = (week, task_id)
    saved = {row[0] for row in db.execute(sql, args)}
    previews = {row["id"]: row for row in _scheduled(db, start, end, task_id) if row["id"] not in saved}
    if start == current + timedelta(weeks=1) and start <= LAST_DAY:
        previews.update((row["id"], row) for row in _carry_plans(db, start, task_id))
    return previews


def _membership_views(rows, tasks):
    """Use the oldest stored ID for a task/week; retain original IDs as input aliases."""
    memberships, aliases = {}, {}
    for row in rows:
        key = row["task_id"], row["week"]
        if key not in memberships:
            task = tasks[row["task_id"]]
            memberships[key] = dict(row, title=task["title"], due=task["due"], status=task["status"],
                                    updated_at=max(row["updated_at"], task["updated_at"], key=_utc_timestamp),
                                    occurrence=None, occurrences=[])
        member = memberships[key]
        aliases[row["id"]] = member["id"]
        occurrence = row["occurrence"]
        if occurrence and _iso(_monday(_date(occurrence))) == row["week"] and occurrence not in member["occurrences"]:
            member["occurrences"].append(occurrence)
    for member in memberships.values():
        if member["occurrences"]:
            member["occurrences"].sort()
            member["occurrence"] = member["occurrences"][0]
    return list(memberships.values()), aliases


def _find_membership(db, task, week, preview_week=None):
    rows = [dict(row) for row in db.execute("SELECT * FROM plans WHERE task_id=? AND week=? ORDER BY rowid",
                                             (task["id"], week))]
    if week == preview_week:
        rows.extend(_projection(db, week, task["id"]).values())
    if not rows:
        return None
    return _membership_views(rows, {task["id"]: task})[0][0]


def _get_plan(db, plan_id, preview_week=None, *, sync_week=False):
    if not isinstance(plan_id, str):
        raise ValueError("请选择周计划中的任务")
    row = db.execute("SELECT task_id,week FROM plans WHERE id=?", (plan_id,)).fetchone()
    if row:
        task_id, week = row["task_id"], row["week"]
    else:
        # A client can hold a recurring occurrence or a carried membership preview.
        parts = plan_id.split(":", 3)
        if parts[0] != "p" or not (len(parts) == 3 or (len(parts) == 4 and parts[2] == "r")):
            raise ValueError("找不到周计划项，请刷新并重新选择")
        week = parts[1]
        task_id = parts[2] if len(parts) == 3 else parts[3].rpartition(":")[0]
        if work_date(week, week_key=True).weekday() != 0:
            raise ValueError("找不到周计划项，请刷新并重新选择")
    if sync_week or not row:
        _sync_week(db, task_id, week)
    if not row and not db.execute("SELECT 1 FROM plans WHERE id=?", (plan_id,)).fetchone():
        projection = _projection(db, week, task_id).get(plan_id)
        if not projection:
            raise ValueError("找不到周计划项，请刷新并重新选择")
        _write(db, "plans", projection)
    task = _one(db, "tasks", task_id, "任务")
    return _find_membership(db, task, week, preview_week)


def _join_week(db, task, week):
    # Use the same oldest membership ID as a full calendar read, including
    # when a historical recurrence has not yet been materialized.
    _sync_week(db, task["id"], week)
    existing = _find_membership(db, task, week)
    if existing:
        return existing
    if task["status"] != "active":
        raise ValueError("只有进行中的任务可以加入周计划")
    # Materialize the same ID already offered in the weekly preview.
    scheduled = next(iter(_projection(db, week, task["id"]).values()), None)
    if scheduled:
        _write(db, "plans", scheduled)
        return scheduled
    today = _today()
    origin = "added" if _iso(_monday(today)) == week and today.weekday() > 0 else "planned"
    row = dict(id=_plan_id(week, task["id"]), task_id=task["id"], week=week, title=task["title"],
               due=task["due"], status=task["status"], origin=origin, occurrence=None,
               lineage=task["id"], updated_at=_now())
    _write(db, "plans", row)
    return row


def _save_plan(db, data):
    token = data.get("client_token")
    if token is not None:
        if not isinstance(token, str) or not 1 <= len(token) <= 256:
            raise ValueError("无效的提交标识")
        saved = db.execute("SELECT plan_id FROM plan_requests WHERE token=?", (token,)).fetchone()
        if saved:
            member = _get_plan(db, saved["plan_id"])
            return {key: member[key] for key in ("id", "task_id", "updated_at")}

    if data.get("id"):
        if any(k in data for k in ("title", "due", "status", "occurrence", "new_task")):
            raise ValueError("请在任务详情中编辑任务")
        member = _get_plan(db, data["id"])
        if (("week" in data and _iso(_monday(work_date(data["week"], week_key=True))) != member["week"]) or
                ("task_id" in data and data["task_id"] != member["task_id"])):
            raise ValueError("周计划项的任务或周次不可更改")
    else:
        week = _iso(_monday(work_date(data.get("week", _iso(_today())), "周计划日期", week_key=True)))
        if "new_task" in data:
            new = data["new_task"]
            if (data.get("task_id") or not isinstance(new, dict) or "id" in new or
                    new.get("status", "active") != "active"):
                raise ValueError("请选择进行中的任务，或创建新任务")
            task_id = _save_task(db, new)["id"]
        else:
            task_id = data.get("task_id")
        member = _join_week(db, _one(db, "tasks", task_id, "任务"), week)
    if token:
        db.execute("INSERT INTO plan_requests(token,plan_id) VALUES (?,?)", (token, member["id"]))
    return {key: member[key] for key in ("id", "task_id", "updated_at")}


def _attachments(db, data):
    if not isinstance(data, list):
        raise ValueError("附件列表格式错误")
    result, used = [], set()
    for item in data:
        ident = item.get("id") if isinstance(item, dict) else item
        if not isinstance(ident, str):
            raise ValueError("无效的附件标识")
        if ident in used:
            continue
        row = db.execute("SELECT id,name FROM files WHERE id=?", (ident,)).fetchone()
        if not row:
            raise ValueError("附件不存在，请重新上传")
        result.append(dict(row))
        used.add(ident)
    return json.dumps(result, ensure_ascii=False)


def _save_entry(db, data):
    token = data.get("client_token")
    if token is not None:
        if not isinstance(token, str) or not 1 <= len(token) <= 256:
            raise ValueError("无效的提交标识")
        if not data.get("id"):
            saved = db.execute("""SELECT e.id,e.updated_at FROM entry_requests r
                                  JOIN entries e ON e.id=r.entry_id WHERE r.token=?""", (token,)).fetchone()
            if saved is not None:
                return dict(saved)
    old = _one(db, "entries", data["id"], "进展") if data.get("id") else {}
    _check_version(old, data)
    values = {**old, **data}
    day = work_date(values.get("day"), "实际工作日期")
    week = _iso(_monday(day))
    if "task_id" in data and "plan_id" not in data:
        plan = _join_week(db, _one(db, "tasks", data["task_id"], "任务"), week)
    else:
        plan = _get_plan(db, values.get("plan_id"), sync_week=True)
        if "task_id" in data and plan["task_id"] != data["task_id"]:
            raise ValueError("进展与周计划项的任务不一致")
    if plan["week"] != week:
        raise ValueError("进展必须关联实际工作日期所在周的任务")
    attach = old.get("attachments", "[]")
    if "attachments" in data:
        attach = _attachments(db, data["attachments"])
    is_key = data.get("is_key", bool(old.get("is_key")))
    if not isinstance(is_key, bool):
        raise ValueError("关键进展标记须为布尔值")
    plan_id = plan["id"]
    if old and old["plan_id"] != plan_id and _get_plan(db, old["plan_id"])["id"] == plan_id:
        plan_id = old["plan_id"]  # Retain the original historical link on in-place edits.
    stamp = _now(old.get("updated_at"))
    row = dict(id=old.get("id") or _id(), plan_id=plan_id, day=_iso(day),
               title=_text(values.get("title"), "进展标题"),
               detail=_text(values.get("detail", ""), "进展内容", required=False),
               attachments=attach, is_key=int(is_key), source=_text(values.get("source", "manual"), "进展来源"),
               created_at=old.get("created_at", stamp), updated_at=stamp)
    _write(db, "entries", row)
    db.execute("DELETE FROM day_marks WHERE day=? AND kind='rest'", (row["day"],))
    if token and not old:
        db.execute("INSERT INTO entry_requests(token,entry_id) VALUES (?,?)", (token, row["id"]))
    return {"id": row["id"], "updated_at": stamp}


def _mark_day(db, data):
    day = work_date(data.get("day"))
    if day > _today():
        raise ValueError("只能标记今天或过去的日期")
    if "kind" not in data or data["kind"] not in (None, "rest", "overtime"):
        raise ValueError("请选择休息、加班或撤销标记")
    kind = data["kind"]
    day_key = day.isoformat()
    if kind is not None and not journal_calendar.is_rest_day(day):
        raise ValueError("当天是工作日，只能在休息日标记休息或加班。")
    if kind == "rest" and db.execute("SELECT 1 FROM entries WHERE day=? LIMIT 1", (day_key,)).fetchone():
        raise ValueError("当天已有进展，无法标记为休息")
    if kind is None:
        db.execute("DELETE FROM day_marks WHERE day=?", (day_key,))
    else:
        db.execute("""INSERT INTO day_marks(day,kind) VALUES(?,?)
                      ON CONFLICT(day) DO UPDATE SET kind=excluded.kind""", (day_key, kind))
    return {"day": day_key, "kind": kind}


def week_marks(db, day, *, effective=False):
    monday = _monday(day)
    start, end = max(monday, FIRST_DAY), min(_sunday(monday), LAST_DAY, _today())
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    eligible = [d.isoformat() for d in days if journal_calendar.is_rest_day(d)]
    if not eligible:
        return []
    bounds = (eligible[0], eligible[-1])
    manual = dict(db.execute("SELECT day,kind FROM day_marks WHERE day BETWEEN ? AND ?", bounds))
    if not effective:
        return [{"day": d, "kind": manual[d]} for d in eligible if d in manual]
    recorded = {row[0] for row in db.execute("SELECT DISTINCT day FROM entries WHERE day BETWEEN ? AND ?", bounds)}
    marks = []
    for d in eligible:
        if d in recorded:
            marks.append({"day": d, "kind": "overtime", "source": "progress"})
        elif d in manual:
            marks.append({"day": d, "kind": manual[d], "source": "manual"})
        else:
            marks.append({"day": d, "kind": "rest", "source": "default"})
    return marks


def _plan_views(db, day, tasks, task_id=None):
    predicate = " WHERE task_id=?" if task_id is not None else ""
    args = (task_id,) if task_id is not None else ()
    rows = [dict(row) for row in db.execute("SELECT * FROM plans" + predicate + " ORDER BY week,rowid", args)]
    rows.extend(_projection(db, _iso(_monday(day)), task_id).values())
    return _membership_views(rows, tasks)


def _with_utc_creation(rows):
    for row in rows:
        record = dict(row)
        # Keep the stored updated_at string intact for optimistic locking.
        record["created_at"] = _utc_timestamp(record["created_at"]).isoformat(timespec="microseconds")
        yield record


def _entry_view(row, plan_id):
    entry = dict(row)
    entry["created_at"] = _utc_timestamp(entry["created_at"]).isoformat(timespec="microseconds")
    entry.update(plan_id=plan_id, attachments=json.loads(entry["attachments"]), is_key=bool(entry["is_key"]))
    return entry


def entry_changes(db, entry_id, view_day=None):
    row = _one(db, "entries", entry_id, "进展")
    week = _iso(_monday(work_date(view_day or row["day"])))
    plan = _get_plan(db, row["plan_id"], preview_week=week, sync_week=True)
    return {"entry": _entry_view(row, plan["id"]), "plan": plan}


def _state(db, day):
    day = work_date(day)
    _sync_carry(db)
    _sync(db)
    tasks = sorted(_with_utc_creation(db.execute("SELECT * FROM tasks")), key=itemgetter("created_at"))
    events = sorted(_with_utc_creation(db.execute("SELECT * FROM events ORDER BY rowid DESC")),
                    key=itemgetter("created_at"), reverse=True)
    latest_events = {event["task_id"]: event for event in reversed(events)}
    for task in tasks:
        task["auto_plan"] = bool(task["auto_plan"])
        task["pinned"] = bool(task["pinned"])
        task["attachments"] = json.loads(task["attachments"])
        latest = latest_events.get(task["id"])
        task["completed_at"] = (latest["created_at"]
                                if task["status"] == "done" and latest and latest["after"] == "done" else None)
    plans, aliases = _plan_views(db, day, {task["id"]: task for task in tasks})
    entries = sorted((_entry_view(row, aliases[row["plan_id"]]) for row in db.execute("SELECT * FROM entries")),
                     key=itemgetter("day", "created_at"), reverse=True)
    return dict(tasks=tasks, plans=plans, entries=entries, events=events, plan_events=[], day_marks=week_marks(db, day))


def _command(db, action, payload):
    if not isinstance(payload, dict):
        raise ValueError("无效的表单数据")
    # Capture Monday's memberships before the first edit of a new week changes eligibility.
    _sync_carry(db)
    if action == "task.status":
        return _change_task_status(db, payload)
    if action == "task.save":
        return _save_task(db, payload)
    if action == "task.pin":
        return _pin_task(db, payload)
    if action == "plan.save":
        return _save_plan(db, payload)
    if action == "plan.status":
        raise ValueError("请在任务详情中更改任务状态")
    if action == "entry.save":
        return _save_entry(db, payload)
    if action == "day.mark":
        return _mark_day(db, payload)
    raise ValueError("未知的操作")


def _transact(db, operation, *args):
    if db.in_transaction:
        return operation(db, *args)
    # A read can materialize scheduled tasks. Serialize lookup and insert so
    # concurrent submissions reuse the same task/week membership.
    with db:
        db.execute("BEGIN IMMEDIATE")
        return operation(db, *args)


def state(db, day):
    return _transact(db, _state, day)


def command(db, action, payload):
    return _transact(db, _command, action, payload)
