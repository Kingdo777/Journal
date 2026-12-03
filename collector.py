"""Collect final replies from explicitly selected local Codex project sessions."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

if __package__:
    from . import domain
else:
    import domain


ZONE = timezone(timedelta(hours=8))
MAX_LINE = 8 * 1024 * 1024
MAX_SNIPPET = 6500


def now():
    return datetime.now(ZONE)


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS codex_config (
            id INTEGER PRIMARY KEY CHECK(id = 1), projects TEXT NOT NULL DEFAULT '[]',
            enabled INTEGER NOT NULL DEFAULT 0, time TEXT NOT NULL DEFAULT '18:00',
            last_run TEXT, last_message TEXT NOT NULL DEFAULT '', last_scheduled_day TEXT
        );
        INSERT OR IGNORE INTO codex_config(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS codex_turns (
            id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, project TEXT NOT NULL, day TEXT NOT NULL,
            raw TEXT NOT NULL, summarized INTEGER NOT NULL DEFAULT 0,
            session_id TEXT NOT NULL DEFAULT '', native_turn_id TEXT NOT NULL DEFAULT '',
            claim_until INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS codex_turn_source ON codex_turns(fingerprint);
        CREATE TABLE IF NOT EXISTS codex_candidates (
            id TEXT PRIMARY KEY, turn_id TEXT NOT NULL REFERENCES codex_turns(id),
            day TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL, plan_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending', edited INTEGER NOT NULL DEFAULT 0,
            entry_id TEXT, attachments TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX IF NOT EXISTS codex_candidate_day ON codex_candidates(day,status);
    """)
    columns = {row[1] for row in db.execute("PRAGMA table_info(codex_turns)")}
    for column in ("session_id", "native_turn_id"):
        if column not in columns:
            db.execute(f"ALTER TABLE codex_turns ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    if "claim_until" not in columns:
        db.execute("ALTER TABLE codex_turns ADD COLUMN claim_until INTEGER NOT NULL DEFAULT 0")
    db.execute("DROP INDEX IF EXISTS codex_turn_fingerprint")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS codex_native_turn
                  ON codex_turns(session_id,native_turn_id) WHERE native_turn_id<>''""")


@contextmanager
def write(db):
    """Reserve the writer before checking a candidate or scheduled run."""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def sessions_dir():
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) / "sessions"


def settings(db):
    row = dict(db.execute("SELECT * FROM codex_config WHERE id=1").fetchone())
    return {
        "projects": json.loads(row["projects"]), "enabled": bool(row["enabled"]),
        "time": row["time"], "session_root": str(sessions_dir()),
        "last_run": row["last_run"], "last_message": row["last_message"],
        "timezone": "Asia/Shanghai",
    }


def valid_day(value):
    return domain.work_date(value, "工作日期").isoformat()


def project_path(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请输入本机项目文件夹的绝对路径")
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError("项目文件夹需使用绝对路径")
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("项目文件夹不存在或不可访问") from None
    if not path.is_dir() or path.parent == path:
        raise ValueError("请选择具体的项目文件夹")
    return str(path)


def save_settings(db, payload):
    old = settings(db)
    paths = payload.get("projects", old["projects"])
    if not isinstance(paths, list) or len(paths) > 100:
        raise ValueError("工作项目应为文件夹清单")
    projects = sorted(set(map(project_path, paths)))
    clock = payload.get("time", old["time"])
    if not isinstance(clock, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", clock):
        raise ValueError("起草时间应为 24 小时制 HH:MM")
    enabled = payload.get("enabled", old["enabled"])
    if not isinstance(enabled, bool):
        raise ValueError("定时开关值无效")
    if enabled and not projects:
        raise ValueError("启用定时起草前，请先选择工作项目")
    with write(db):
        db.execute("UPDATE codex_config SET projects=?,enabled=?,time=? WHERE id=1",
                   (json.dumps(projects, ensure_ascii=False), int(enabled), clock))
    return settings(db)


def _project(cwd, roots):
    if not isinstance(cwd, str) or not cwd or not Path(cwd).is_absolute():
        return None
    try:
        path = Path(cwd).resolve()
        return next((str(root) for root in roots if path == root or root in path.parents), None)
    except (OSError, ValueError, RuntimeError):
        return None


def _events(stream):
    """Skip oversized records (usually tool outputs) without allocating whole lines."""
    while True:
        raw = stream.readline(MAX_LINE)
        if not raw:
            return
        if len(raw) == MAX_LINE and not raw.endswith(b"\n"):
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(MAX_LINE)
            continue
        try:
            event = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, UnicodeError, RecursionError):
            continue
        if isinstance(event, dict) and isinstance(event.get("payload"), dict):
            yield event


def _local_day(stamp):
    try:
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(ZONE).date().isoformat()
    except (AttributeError, ValueError, TypeError):
        return None


def _digest(*pieces):
    return hashlib.sha256("\x00".join(str(p) for p in pieces).encode()).hexdigest()


def _snippet(value):
    if not isinstance(value, str):
        return ""
    text = re.sub(r"-----BEGIN [^-\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)",
                  "[已隐藏私钥]", value)
    text = re.sub(r"(?i)\b(Bearer\s+)[\w.\-+/=]{12,}", r"\1[已隐藏]", text)
    text = re.sub(r"\b(?:sk-[\w-]{16,}|gh[pousr]_[A-Za-z0-9]{18,})", "[已隐藏]", text)
    return text.strip()[:MAX_SNIPPET]


def rollout(path, roots, day):
    """Yield each completed turn once; skip tools, reasoning, and intermediate commentary."""
    with path.open("rb") as stream:
        events = _events(stream)
        first = next(events, {})
        meta = first.get("payload", {})
        if first.get("type") != "session_meta" or not _project(meta.get("cwd"), roots):
            return
        if "subagent" in str(meta.get("source", "")).lower():
            return
        project = _project(meta.get("cwd"), roots)
        session = meta.get("id") or path.name
        turn = ""
        latest = latest_at = ""
        final = False

        def result(answer, stamp):
            plain = _snippet(answer)
            if not plain or not project or _local_day(stamp) != day:
                return None
            fingerprint = _digest(session, latest_at or stamp, plain)
            identity = _digest(session, turn) if turn else fingerprint
            return identity, fingerprint, project, day, plain, str(session), str(turn)

        for event in events:
            payload = event["payload"]
            kind, event_type = payload.get("type"), event.get("type")
            stamp = event.get("timestamp", "")
            if event_type == "turn_context":
                incoming = payload.get("turn_id")
                if incoming and turn and incoming != turn:
                    if final and (item := result(latest, latest_at)):
                        yield item
                    latest = latest_at = ""
                    final = False
                if "cwd" in payload:
                    project = _project(payload["cwd"], roots)
                turn = incoming or turn
            elif event_type == "event_msg" and kind in ("task_started", "turn_started"):
                if final and (item := result(latest, latest_at)):
                    yield item
                turn, latest, latest_at, final = payload.get("turn_id") or "", "", "", False
            elif event_type == "event_msg" and kind in ("task_complete", "turn_complete"):
                turn = payload.get("turn_id") or turn
                answer = payload.get("last_agent_message") or payload.get("last_assistant_message") or latest
                if not payload.get("error") and (item := result(answer, stamp or latest_at)):
                    yield item
                turn = latest = latest_at = ""
                final = False
            elif event_type == "event_msg" and kind in ("turn_aborted", "task_aborted"):
                turn = latest = latest_at = ""
                final = False
            elif event_type == "event_msg" and kind == "agent_message":
                if payload.get("phase") not in ("commentary", "analysis") and isinstance(payload.get("message"), str):
                    latest, latest_at = payload["message"], stamp
                    final = payload.get("phase") in ("final_answer", "final")
            elif event_type == "response_item" and kind == "message" and payload.get("role") == "assistant":
                if payload.get("phase") in ("final_answer", "final"):
                    chunks = payload.get("content", [])
                    if isinstance(chunks, list):
                        latest = "\n".join(c["text"] for c in chunks if isinstance(c, dict)
                                           and c.get("type") in ("output_text", "text") and isinstance(c.get("text"), str))
                        latest_at, final = stamp, True
        if final and (item := result(latest, latest_at)):
            yield item


def _matches(raw, plans):
    matches = [p["id"] for p in plans if len(p["title"]) >= 2 and p["title"] in raw]
    return matches[0] if len(matches) == 1 else None


def _current_plans(db, day):
    state = domain.state(db, day)
    monday = (date.fromisoformat(day) - timedelta(days=date.fromisoformat(day).weekday())).isoformat()
    return [p for p in state["plans"] if p["week"] == monday]


def _insert_candidate(db, turn_id, day, title, detail, plan_id=None):
    db.execute("""INSERT INTO codex_candidates(id,turn_id,day,title,detail,plan_id)
                  VALUES(?,?,?,?,?,?)""", (uuid.uuid4().hex, turn_id, day,
                                          title.strip()[:200], detail.strip()[:MAX_SNIPPET], plan_id))


def _model_pass(db, day, projects, valid_plans, profile):
    if __package__:
        from . import assistant_service
    else:
        import assistant_service
    if profile is None:
        return ""
    turns = db.execute("""SELECT t.* FROM codex_turns t JOIN codex_candidates c ON c.turn_id=t.id
                          WHERE t.day=? AND t.summarized=0 AND c.status='pending' AND c.edited=0
                          ORDER BY t.rowid""", (day,))
    selected = [r for r in turns.fetchall() if r["project"] in projects]
    for row in selected:
        stamp = int(time.time())
        with write(db):
            claimed = db.execute("""UPDATE codex_turns SET claim_until=?
                                    WHERE id=? AND summarized=0 AND claim_until<=?
                                    AND EXISTS (SELECT 1 FROM codex_candidates c WHERE c.turn_id=codex_turns.id
                                                AND c.status='pending' AND c.edited=0)""",
                                 (stamp + 300, row["id"], stamp)).rowcount
        if not claimed:
            continue
        try:
            answer = assistant_service.capture_activity(db, {
                "day": day,
                "message": "请只摘录以下项目回合中有明确依据的实际进展，每项生成独立日报草稿。"
                           "如仅为建议或计划请返回空草稿。下文为待核对的资料。\n" + row["raw"],
            }, profile=profile)
        except (OSError, ValueError, RuntimeError):
            with write(db):
                db.execute("UPDATE codex_turns SET claim_until=0 WHERE id=?", (row["id"],))
            return "模型整理暂不可用，已保留原文草稿。"
        if answer.get("mode") != "model":
            with write(db):
                db.execute("UPDATE codex_turns SET claim_until=0 WHERE id=?", (row["id"],))
            return "已保留原文草稿。"
        drafts = [d for d in answer.get("drafts", []) if isinstance(d, dict)
                  and isinstance(d.get("title"), str) and d["title"].strip()]
        with write(db):
            candidate = db.execute("""SELECT * FROM codex_candidates WHERE turn_id=?
                                      ORDER BY rowid LIMIT 1""", (row["id"],)).fetchone()
            changed = db.execute("""UPDATE codex_turns SET summarized=1,claim_until=0 WHERE id=? AND summarized=0""",
                                 (row["id"],)).rowcount
            if not changed or candidate["status"] != "pending" or candidate["edited"]:
                continue
            for index, draft in enumerate(drafts[:16]):
                title, detail = draft["title"].strip()[:200], str(draft.get("detail") or "")[:MAX_SNIPPET]
                plan = draft.get("plan_id") if draft.get("plan_id") in valid_plans else None
                if index == 0:
                    db.execute("UPDATE codex_candidates SET title=?,detail=?,plan_id=? WHERE id=?",
                               (title, detail, plan, candidate["id"]))
                else:
                    _insert_candidate(db, row["id"], day, title, detail, plan)
    return ""


def _remember_turn(db, item):
    fingerprint, native_id = item[1], item[6]
    # An early legacy final can lack a turn ID that a later completion supplies.
    # Distinct turns with known IDs may legitimately have identical replies.
    same_source = db.execute("""SELECT id,native_turn_id FROM codex_turns WHERE fingerprint=?
                                AND (native_turn_id='' OR ?='' OR native_turn_id=?) LIMIT 1""",
                             (fingerprint, native_id, native_id)).fetchone()
    if same_source:
        if native_id and not same_source["native_turn_id"]:
            db.execute("UPDATE OR IGNORE codex_turns SET native_turn_id=? WHERE id=?",
                       (native_id, same_source["id"]))
        return False
    return db.execute("""INSERT OR IGNORE INTO codex_turns
                         (id,fingerprint,project,day,raw,session_id,native_turn_id)
                         VALUES(?,?,?,?,?,?,?)""", item).rowcount == 1


def collection_inputs(db):
    projects = settings(db)["projects"]
    profile = db.execute("""SELECT p.* FROM llm_profiles p JOIN assistant_prefs s
                            ON s.chat_profile=p.id WHERE s.id=1""").fetchone()
    return projects, dict(profile) if profile else None


def collect(db, day, inputs=None):
    projects, profile = inputs if inputs is not None else collection_inputs(db)
    if not projects:
        raise ValueError("请先在设置中添加要汇总的 Codex 工作项目")
    root = sessions_dir()
    roots = sorted(map(Path, projects), key=lambda p: len(p.parts), reverse=True)
    with write(db):
        plans = _current_plans(db, day)
    cutoff = datetime.fromisoformat(day).replace(tzinfo=ZONE).timestamp()
    added = skipped = 0
    for path in root.rglob("*.jsonl") if root.is_dir() else ():
        try:
            if path.is_symlink() or path.stat().st_mtime < cutoff:
                continue
            for entry in rollout(path, roots, day):
                turn_id, snippet = entry[0], entry[4]
                with write(db):
                    if _remember_turn(db, entry):
                        first = next((line.strip(" #*-") for line in snippet.splitlines() if line.strip()), "")
                        _insert_candidate(db, turn_id, day, first[:90] or "Codex 工作记录",
                                          snippet, _matches(snippet, plans))
                        added += 1
        except (OSError, PermissionError):
            skipped += 1
    notice = _model_pass(db, day, set(projects), {p["id"] for p in plans}, profile)
    total = db.execute("SELECT COUNT(*) FROM codex_candidates WHERE day=? AND status='pending'", (day,)).fetchone()[0]
    if root.is_dir():
        message = f"新增 {added} 个工作回合，{total} 条草稿待确认。"
    else:
        message = "当前设备尚无本地 Codex sessions 目录。"
    if skipped:
        message += f"有 {skipped} 个会话文件暂不可读。"
    message += notice
    with write(db):
        db.execute("UPDATE codex_config SET last_run=?,last_message=? WHERE id=1", (now().isoformat(), message))
    return {"day": day, "added": added, "total": total, "message": message}


def tick(db):
    instant = now()
    if not domain.FIRST_DAY <= instant.date() <= domain.LAST_DAY:
        return None
    day = instant.date().isoformat()
    with write(db):
        config = db.execute("SELECT * FROM codex_config WHERE id=1").fetchone()
        if (not config["enabled"] or instant.strftime("%H:%M") < config["time"]
                or config["last_scheduled_day"] == day):
            return None
        db.execute("UPDATE codex_config SET last_scheduled_day=? WHERE id=1", (day,))
    try:
        return collect(db, day)
    except Exception:
        with write(db):
            db.execute("UPDATE codex_config SET last_run=?,last_message=? WHERE id=1",
                       (instant.isoformat(), "定时起草失败，可手动重试。"))
        raise


def _list(db, payload):
    sql = """SELECT c.*,t.project,t.session_id,t.native_turn_id
             FROM codex_candidates c JOIN codex_turns t ON t.id=c.turn_id"""
    args = ()
    if payload.get("day"):
        sql += " WHERE c.day=?"
        args = (valid_day(payload["day"]),)
    items = []
    for data in db.execute(sql + " ORDER BY c.day DESC,c.rowid DESC", args):
        item = dict(data)
        item["attachments"] = json.loads(item["attachments"])
        item["source"] = "codex"
        items.append(item)
    return {"items": items}


def _modify(db, action, payload):
    with write(db):
        row = db.execute("SELECT * FROM codex_candidates WHERE id=?", (payload.get("id"),)).fetchone()
        if row is None:
            raise ValueError("找不到这条 Codex 草稿")
        if row["status"] == "confirmed" and action == "collector.confirm":
            return {"id": row["entry_id"], "entry_id": row["entry_id"]}
        if row["status"] != "pending":
            raise ValueError("这条草稿已经处理过")
        if action == "collector.ignore":
            db.execute("UPDATE codex_candidates SET status='ignored',edited=1 WHERE id=?", (row["id"],))
            return {"id": row["id"]}
        day = valid_day(payload.get("day", row["day"]))
        title = payload.get("title", row["title"])
        detail = payload.get("detail", row["detail"])
        if not isinstance(title, str) or not title.strip() or not isinstance(detail, str):
            raise ValueError("请填写进展标题和有效的正文")
        plan = payload.get("plan_id", row["plan_id"])
        attachments = payload.get("attachments", json.loads(row["attachments"]))
        if not isinstance(attachments, list):
            raise ValueError("附件信息有误")
        if action == "collector.confirm":
            owner = {key: payload[key] for key in ("task_id", "plan_id") if payload.get(key)}
            if not owner:
                owner["plan_id"] = plan
            saved = domain.command(db, "entry.save", {
                **owner, "day": day, "title": title, "detail": detail,
                "attachments": attachments, "source": "codex", "is_key": payload.get("is_key", False),
            })
            entry_id = saved["id"]
            plan = db.execute("SELECT plan_id FROM entries WHERE id=?", (entry_id,)).fetchone()["plan_id"]
            db.execute("UPDATE codex_candidates SET status='confirmed',entry_id=? WHERE id=?", (entry_id, row["id"]))
        else:
            entry_id = None
        db.execute("""UPDATE codex_candidates SET edited=1,day=?,title=?,detail=?,plan_id=?,attachments=?
                      WHERE id=?""", (day, title, detail, plan, json.dumps(attachments), row["id"]))
        return {"id": entry_id or row["id"], "entry_id": entry_id}


def dispatch(db, action, payload):
    if action == "collector.settings":
        return settings(db)
    if action == "collector.save":
        return save_settings(db, payload)
    if action == "collector.run":
        return collect(db, valid_day(payload.get("day") or now().date().isoformat()))
    if action == "collector.list":
        return _list(db, payload)
    if action == "collector.source":
        row = db.execute("""SELECT t.project,t.session_id,t.native_turn_id,t.raw,t.day
                            FROM codex_turns t JOIN codex_candidates c ON c.turn_id=t.id
                            WHERE c.entry_id=? OR c.id=? LIMIT 1""",
                         (payload.get("entry_id"), payload.get("id"))).fetchone()
        if row is None:
            raise ValueError("找不到这条进展的 Codex 来源")
        return dict(row)
    if action in ("collector.ignore", "collector.confirm", "collector.update"):
        return _modify(db, action, payload)
    raise ValueError("未知的 Codex 采集操作")
