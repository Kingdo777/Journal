"""Tasks, weekly goals and the confirmed progress journal."""
import json
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4


OPEN = ("active", "paused")
STATUSES = (*OPEN, "dropped", "done")
KINDS = ("short", "long", "ongoing", "recurring")
WEEK = timedelta(days=7)


def init(db):
    statements = [
        """CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
            status TEXT NOT NULL, parent_id TEXT REFERENCES tasks(id), due TEXT,
            repeat_days INTEGER, anchor TEXT, auto_plan INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS plans (
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
            week TEXT NOT NULL, title TEXT NOT NULL, due TEXT, status TEXT NOT NULL,
            origin TEXT NOT NULL, occurrence TEXT, lineage TEXT NOT NULL,
            updated_at TEXT NOT NULL, UNIQUE(week,lineage))""",
        """CREATE TABLE IF NOT EXISTS entries (
            id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id),
            day TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL,
            attachments TEXT NOT NULL, source TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS entry_requests (
            token TEXT PRIMARY KEY, entry_id TEXT NOT NULL REFERENCES entries(id))""",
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
        "CREATE INDEX IF NOT EXISTS idx_plans_week ON plans(week)",
        "CREATE INDEX IF NOT EXISTS idx_entries_plan_day ON entries(plan_id,day)",
        "CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id,day)",
    ]
    for sql in statements:
        db.execute(sql)


def _now(previous=None):
    instant = datetime.now(timezone.utc)
    if previous:
        last = datetime.fromisoformat(previous)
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
        raise ValueError("常设或周期任务请完成本周目标或本期执行")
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


def _save_task(db, data, status_only=False):
    old = _one(db, "tasks", data.get("id"), "任务") if data.get("id") or status_only else {}
    _check_version(old, data)
    if status_only:
        data = {"status": data.get("status")}
    values = {**old, **data}
    kind = values.get("kind", "short")
    if kind not in KINDS:
        raise ValueError("请选择有效的任务类型")
    task_id = old.get("id") or _id()
    parent = values.get("parent_id") or None
    current = parent
    seen = {task_id}
    while current:
        if not isinstance(current, str):
            raise ValueError("请选择有效父任务")
        if current in seen:
            raise ValueError("父子任务不能循环关联")
        seen.add(current)
        current = _one(db, "tasks", current, "父任务")["parent_id"]
    anchor, interval, auto = None, None, False
    if kind == "recurring":
        anchor = _iso(_date(values.get("anchor") or _iso(_today()), "重复起始日期"))
        try:
            raw_interval = values.get("repeat_days")
            if raw_interval is None or raw_interval == "":
                raw_interval = 7
            interval = int(raw_interval)
            if (isinstance(raw_interval, bool) or not 1 <= interval <= 2**63 - 1
                    or float(raw_interval) != interval):
                raise ValueError()
        except (ValueError, TypeError, OverflowError):
            raise ValueError("重复间隔须为正整数天数") from None
        auto = values.get("auto_plan", False)
        if auto not in (True, False, 0, 1):
            raise ValueError("自动加入周计划须为开关值")
    stamp = _now(old.get("updated_at"))
    new = dict(id=task_id, title=_text(values.get("title"), "任务名称"), kind=kind,
               status=_status(values.get("status", "active"), kind), parent_id=parent,
               due=_iso(_date(values.get("due"), "截止日期", True)),
               repeat_days=interval, anchor=anchor, auto_plan=int(auto),
               created_at=old.get("created_at", stamp), updated_at=stamp)
    _write(db, "tasks", new)
    if (old and old["status"] != new["status"]) or (not old and new["status"] == "done"):
        db.execute("""INSERT INTO events(id,task_id,day,before,after,created_at)
                      VALUES (?,?,?,?,?,?)""",
                   (_id(), task_id, _iso(_today()), old.get("status", ""), new["status"], stamp))
    _switch_schedule(db, old, new)
    return {"id": task_id, "updated_at": stamp}


def _plan_id(monday, lineage):
    return f"p:{monday}:{lineage}"


def _cycle_lineage(task_id, occurrence):
    return f"r:{task_id}:{occurrence}"


def _scheduled(db, start, end):
    """Yield anchored occurrences only during periods when a template was enabled."""
    lower = _iso(start) if start else "0001-01-01"
    rows = db.execute("""SELECT w.*,t.title,t.updated_at FROM recurrence_windows w
                         JOIN tasks t ON t.id=w.task_id
                         WHERE w.start_day<=? AND (w.end_day IS NULL OR w.end_day>?)""",
                      (_iso(end), lower))
    for row in rows:
        anchor = _date(row["anchor"])
        first = max(_date(row["start_day"]), anchor, start or date.min)
        last = end.toordinal()
        if row["end_day"]:
            last = min(last, _date(row["end_day"]).toordinal() - 1)
        step = row["repeat_days"]
        first_ordinal = first.toordinal() + (-(first - anchor).days % step)
        for ordinal in range(first_ordinal, last + 1, step):
            day = date.fromordinal(ordinal)
            occurrence = _iso(day)
            week = _iso(_monday(day))
            lineage = _cycle_lineage(row["task_id"], occurrence)
            yield dict(id=_plan_id(week, lineage), task_id=row["task_id"], week=week,
                       title=row["title"], due=occurrence, status="active", origin="recurring",
                       occurrence=occurrence, lineage=lineage, updated_at=row["updated_at"])


def _carry(plan, week):
    return {**plan, "id": _plan_id(week, plan["lineage"]), "week": week, "origin": "carried"}


def _sync(db):
    """Record actual weeks. Earlier rows keep their own title, deadline and status."""
    today = _today()
    cutoff = _monday(today)
    rows = [dict(r) for r in db.execute("SELECT * FROM plans ORDER BY week")]
    ids = {r["id"] for r in rows}
    for plan in _scheduled(db, None, today):
        if plan["id"] not in ids:
            _write(db, "plans", plan)
            rows.append(plan)
            ids.add(plan["id"])
    lineages = {}
    for plan in rows:
        if plan["week"] <= _iso(cutoff):
            lineages.setdefault(plan["lineage"], []).append(plan)
    for series in lineages.values():
        ordered = sorted(series, key=lambda p: p["week"])
        for index, plan in enumerate(ordered):
            if plan["status"] not in OPEN:
                continue
            stop = _date(ordered[index+1]["week"]) if index + 1 < len(ordered) else None
            day_number = _date(plan["week"]).toordinal() + 7
            last = cutoff.toordinal() if not stop else min(cutoff.toordinal(), stop.toordinal()-1)
            for ordinal in range(day_number, last + 1, 7):
                inherited = _carry(plan, _iso(date.fromordinal(ordinal)))
                _write(db, "plans", inherited)


def _projection(db, week):
    """Preview future weeks without committing a premature copy of an open goal."""
    today = _today()
    start = _date(week)
    if start < _monday(today):
        return {}
    end = date.fromordinal(min(start.toordinal()+6, date.max.toordinal()))
    rows = db.execute("SELECT * FROM plans WHERE week<=? ORDER BY week", (week,))
    latest = {row["lineage"]: dict(row) for row in rows}
    projected = {}
    if start > _monday(today):
        for row in latest.values():
            if row["week"] < week and row["status"] in OPEN:
                carried = _carry(row, week)
                projected[carried["id"]] = carried
    for row in _scheduled(db, start, end):
        if row["lineage"] not in latest:
            projected[row["id"]] = row
    return projected


def _get_plan(db, plan_id):
    if not isinstance(plan_id, str):
        raise ValueError("请选择周计划项")
    row = db.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
    if row:
        return dict(row)
    parts = plan_id.split(":", 2)
    if len(parts) == 3 and parts[0] == "p":
        week = _iso(_monday(_date(parts[1])))
        plan = _projection(db, week).get(plan_id)
        if plan:
            _write(db, "plans", plan)
            return plan
    raise ValueError("找不到周计划项，请刷新并重新选择")


def _save_plan(db, data, status_only=False):
    old = _get_plan(db, data.get("id")) if data.get("id") or status_only else {}
    _check_version(old, data)
    if status_only:
        data = {"status": data.get("status")}
    values = {**old, **data}
    task = _one(db, "tasks", values.get("task_id"), "任务")
    week = _iso(_monday(_date(values.get("week"), "周计划日期")))
    occurrence = _iso(_date(values.get("occurrence"), "执行期日期", True))
    if old and (old["week"], old["task_id"], old["occurrence"]) != (week, task["id"], occurrence):
        raise ValueError("已有周目标的归属不可移动，请在目标周添加新的计划项")
    if occurrence and ((not old and task["kind"] != "recurring") or _iso(_monday(_date(occurrence))) > week):
        raise ValueError("请选择本周或更早的周期执行日期")
    lineage = old.get("lineage") or (_cycle_lineage(task["id"], occurrence) if occurrence else _id())
    plan_id = _plan_id(week, lineage)
    if not old and db.execute("SELECT 1 FROM plans WHERE id=?", (plan_id,)).fetchone():
        raise ValueError("本周已关联该期执行记录")
    if old:
        origin = old["origin"]
    elif occurrence:
        origin = "recurring"
    elif _iso(_monday(_today())) == week and _today().weekday() > 0:
        origin = "added"
    else:
        origin = "planned"
    stamp = _now(old.get("updated_at"))
    plan = dict(id=plan_id, task_id=task["id"], title=_text(values.get("title"), "周目标"),
                week=week, lineage=lineage, status=_status(values.get("status", "active")),
                occurrence=occurrence, due=_iso(_date(values.get("due") or (occurrence if not old else None), "目标截止日", True)),
                origin=origin, updated_at=stamp)
    _write(db, "plans", plan)
    if old and old["status"] != plan["status"]:
        db.execute("""INSERT INTO plan_events(id,plan_id,day,before,after,created_at)
                      VALUES (?,?,?,?,?,?)""",
                   (_id(), plan_id, _iso(_today()), old["status"], plan["status"], stamp))
    return {"id": plan_id, "updated_at": stamp}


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
    day = _date(values.get("day"), "实际工作日期")
    plan = _get_plan(db, values.get("plan_id"))
    if plan["week"] != _iso(_monday(day)):
        raise ValueError("进展必须关联实际工作日期所在周的一个目标")
    attach = old.get("attachments", "[]")
    if "attachments" in data:
        attach = _attachments(db, data["attachments"])
    stamp = _now(old.get("updated_at"))
    row = dict(id=old.get("id") or _id(), plan_id=plan["id"], day=_iso(day),
               title=_text(values.get("title"), "进展标题"),
               detail=_text(values.get("detail", ""), "进展内容", required=False),
               attachments=attach, source=_text(values.get("source", "manual"), "进展来源"),
               created_at=old.get("created_at", stamp), updated_at=stamp)
    _write(db, "entries", row)
    if token and not old:
        db.execute("INSERT INTO entry_requests(token,entry_id) VALUES (?,?)", (token, row["id"]))
    return {"id": row["id"], "updated_at": stamp}


def _state(db, day):
    selected_week = _iso(_monday(_date(day)))
    _sync(db)
    tasks = [dict(row) for row in db.execute("SELECT * FROM tasks ORDER BY created_at")]
    for task in tasks:
        task["auto_plan"] = bool(task["auto_plan"])
    plans = [dict(row) for row in db.execute("SELECT * FROM plans ORDER BY week,title")]
    plans.extend(_projection(db, selected_week).values())
    entries = [dict(row) for row in db.execute("SELECT * FROM entries ORDER BY day DESC,created_at DESC")]
    for entry in entries:
        entry["attachments"] = json.loads(entry["attachments"])
    events = [dict(row) for row in db.execute("SELECT * FROM events ORDER BY created_at DESC")]
    plan_events = [dict(r) for r in db.execute("SELECT * FROM plan_events ORDER BY created_at DESC")]
    return dict(tasks=tasks, plans=plans, entries=entries, events=events, plan_events=plan_events)


def _command(db, action, payload):
    if not isinstance(payload, dict):
        raise ValueError("无效的表单数据")
    _sync(db)
    if action in ("task.save", "task.status"):
        return _save_task(db, payload, status_only=action == "task.status")
    if action in ("plan.save", "plan.status"):
        return _save_plan(db, payload, status_only=action == "plan.status")
    if action == "entry.save":
        return _save_entry(db, payload)
    raise ValueError("未知的操作")


def _transact(db, operation, *args):
    if db.in_transaction:
        return operation(db, *args)
    # Report/assistant reads can also materialize a week. Acquire the writer
    # before inspecting lineage, so a concurrent edit cannot be overwritten.
    with db:
        db.execute("BEGIN IMMEDIATE")
        return operation(db, *args)


def state(db, day):
    return _transact(db, _state, day)


def command(db, action, payload):
    return _transact(db, _command, action, payload)
