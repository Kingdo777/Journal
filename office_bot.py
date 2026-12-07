"""Receive office messages durably and send assistant replies to their original conversations."""
from contextlib import closing
from http.client import HTTPException
from ipaddress import ip_address
import json
import logging
import re
import secrets
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

import assistant_service
import office_conversation


CALLBACK_PREFIX = "/api/office/callback/"


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS office_bot (
        id INTEGER PRIMARY KEY CHECK(id=1), url TEXT NOT NULL, app_id TEXT NOT NULL,
        secret BLOB NOT NULL, binding TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS office_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, binding TEXT NOT NULL,
        session_id TEXT NOT NULL, text TEXT NOT NULL, reply TEXT,
        attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0,
        last_error TEXT NOT NULL DEFAULT '')""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_office_session ON office_messages(binding,session_id,id)")
    office_conversation.init(db)


def lan_host():
    # Ask the OS which interface it would route through. UDP connect sends no packet.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(("192.0.2.1", 9))
            address = route.getsockname()[0]
            if not ip_address(address).is_loopback:
                return address
    except OSError:
        pass
    try:
        return next((a for a in socket.gethostbyname_ex(socket.gethostname())[2]
                     if not ip_address(a).is_loopback), "")
    except OSError:
        return ""


def settings(db):
    row = db.execute("SELECT url,app_id,binding FROM office_bot WHERE id=1").fetchone()
    error = db.execute("SELECT last_error FROM office_messages WHERE last_error!='' ORDER BY id DESC LIMIT 1").fetchone()
    return {"url": row["url"] if row else "", "app_id": row["app_id"] if row else "",
            "has_token": row is not None, "callback_path": CALLBACK_PREFIX + row["binding"] if row else "",
            "lan_host": lan_host(), "delivery_error": error[0] if error else ""}


def _header(value, limit, name):
    if not isinstance(value, str) or not 1 <= len(value) <= limit or not re.fullmatch(r"[!-~]+", value):
        raise ValueError(f"请填写有效的 {name}，使用可见的 ASCII 字符。")
    return value


def save(db, data):
    raw = data.get("url")
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 2048:
        raise ValueError("请填写办公机器人的 HTTP(S) 服务 URL。")
    url = raw.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        valid = (url.isascii() and parts.scheme in ("http", "https") and parts.hostname and
                 parts.port != 0 and parts.username is None and parts.password is None and
                 not re.search(r"[\x00-\x20\x7f\\?#]", url))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("服务 URL 须为 HTTP(S) 地址，可包含路径，请勿包含账号、查询参数或片段。")
    app_id = _header(data.get("app_id"), 256, "APP ID")
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM office_bot WHERE id=1").fetchone()
        same = old and (old["url"], old["app_id"]) == (url, app_id)
        if data.get("token"):
            secret = assistant_service._protect(db, _header(data["token"], 8192, "Token"))
        elif same:
            secret = old["secret"]
        else:
            raise ValueError("首次配置或更改服务 URL、APP ID 时，请填写 Token。")
        binding = old["binding"] if same else secrets.token_urlsafe(32)
        db.execute("""INSERT INTO office_bot(id,url,app_id,secret,binding) VALUES(1,?,?,?,?)
                      ON CONFLICT(id) DO UPDATE SET url=excluded.url,app_id=excluded.app_id,
                      secret=excluded.secret,binding=excluded.binding""", (url, app_id, secret, binding))
        if old and not same:
            db.execute("DELETE FROM office_messages WHERE binding=?", (old["binding"],))
            db.execute("DELETE FROM office_bot_sessions WHERE binding=?", (old["binding"],))
        elif same and data.get("token"):
            db.execute("UPDATE office_messages SET retry_at=0 WHERE binding=?", (binding,))
    return settings(db)


def authorized(db, key):
    binding = db.execute("SELECT binding FROM office_bot WHERE id=1").fetchone()
    return bool(binding and key.isascii() and secrets.compare_digest(key, binding[0]))


def enqueue(db, key, payload):
    if not isinstance(payload, dict):
        raise ValueError("回调消息须为 JSON 对象。")
    session, text = payload.get("sessionId"), payload.get("text")
    if not isinstance(session, str) or not session.strip() or len(session) > 512:
        raise ValueError("sessionId 须为非空字符串，最多 512 个字符。")
    if not isinstance(text, str) or not text.strip() or len(text) > 22000:
        raise ValueError("text 须为非空字符串，最多 22000 个字符。")
    # Reject isolated JSON surrogate code points before SQLite attempts UTF-8 encoding.
    try:
        session.encode("utf-8")
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("sessionId 和 text 须为有效的 Unicode 文本。") from None
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not authorized(db, key):
            return False
        db.execute("INSERT INTO office_messages(binding,session_id,text) VALUES(?,?,?)", (key, session, text))
    return True


def _send(config, session, reply):
    token = assistant_service._unlock(config["secret"])
    body = json.dumps({"sessionId": session, "text": reply, "format": "markdown"}, ensure_ascii=False).encode("utf-8")
    request = Request(config["url"] + "/v1/messages", data=body,
                      headers={"Content-Type": "application/json; charset=utf-8",
                               "x-app-id": config["app_id"], "x-app-token": token})
    # The Token is for precisely this server; decline redirects including 307/308.
    opener = build_opener(assistant_service._NoRedirect())
    with opener.open(request, timeout=20):
        pass


def process_next(connection_factory):
    """One service worker owns the queue. A failed delivery blocks only later turns of that session."""
    with closing(connection_factory()) as db:
        message = db.execute("""SELECT m.* FROM office_messages m JOIN office_bot b ON b.binding=m.binding
            WHERE m.retry_at<=? AND NOT EXISTS (
                SELECT 1 FROM office_messages older WHERE older.binding=m.binding
                AND older.session_id=m.session_id AND older.id<m.id) ORDER BY m.id LIMIT 1""", (time.time(),)).fetchone()
        if message is None:
            return False
        ident, binding, session = message["id"], message["binding"], message["session_id"]
        reply = message["reply"]
        if reply is None:
            reply = office_conversation.respond(db, binding, session, message["text"], ident)
            with db:
                db.execute("UPDATE office_messages SET reply=? WHERE id=?", (reply, ident))
        # Read credentials after inference: a reconfigured bot must never receive the old conversation.
        config = db.execute("SELECT * FROM office_bot WHERE binding=?", (binding,)).fetchone()
        if config is None:
            return True
        try:
            _send(config, session, reply)
        except HTTPError as exc:
            exc.close()
            issue = f"办公平台回复接口返回 HTTP {exc.code}，请核对连接配置。消息将自动重试。"
        except (URLError, OSError, HTTPException, ValueError):
            issue = "暂时无法回发到办公平台，请检查连接配置和网络。消息将自动重试。"
        else:
            with db:
                db.execute("DELETE FROM office_messages WHERE id=?", (ident,))
            return True
        delay = min(300, 2 ** min(message["attempts"] + 1, 9))
        with db:
            db.execute("UPDATE office_messages SET attempts=attempts+1,retry_at=?,last_error=? WHERE id=?",
                       (time.time() + delay, issue, ident))
        return True


def run(connection_factory, stop, wake):
    while True:
        wake.clear()
        if stop.is_set():
            return
        try:
            if process_next(connection_factory):
                continue
            # With no messages, sleep until the next callback or shutdown. Only the
            # oldest turn in each conversation is eligible for delivery/retry.
            with closing(connection_factory()) as db:
                due = db.execute("""SELECT min(retry_at) FROM office_messages WHERE id IN
                    (SELECT min(id) FROM office_messages GROUP BY binding,session_id)""").fetchone()[0]
            timeout = max(0, due - time.time()) if due is not None else None
        except Exception:
            logging.exception("Office message processing failed")
            timeout = 5
        wake.wait(timeout)
