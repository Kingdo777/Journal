"""工作手记的本机 HTTP 服务。仅使用 Python 标准库。"""
import argparse
import errno
import hashlib
from ipaddress import ip_address
from contextlib import closing, contextmanager, nullcontext
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
import os
from pathlib import Path
import socket
import sqlite3
import sys
from threading import Event, Lock, Thread, Timer
from urllib.parse import parse_qs, quote, unquote, urlsplit
import uuid
import webbrowser

# Previously installed scheduled tasks and shortcuts still invoke this stable file.
if (__name__ == "__main__" and os.name == "nt" and not os.environ.get("WORKJOURNAL_INSTALL_ROOT")
        and Path(__file__).with_name("journal-install.json").is_file()):
    from windows_launcher import launch
    raise SystemExit(launch(Path(__file__).resolve().parent, "server", sys.argv[1:]))

import assistant_service
import collector
import domain
import journal_calendar
import office_bot
import reports


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = ROOT / "data"
PORT = 3002
MAX_ATTACHMENT = 32 * 1024 * 1024
INIT_LOCK = Lock()
INITIALIZED = set()


def data_directory(root, override=None):
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt" and os.environ.get("WORKJOURNAL_INSTALL_ROOT"):
        root = Path(os.environ["WORKJOURNAL_INSTALL_ROOT"])
    portable = root / "data"
    if os.name != "nt" or not root.drive.startswith("\\\\"):
        return portable
    # Windows SQLite cannot rely on file locks through a WSL/network share.
    key = str(root).casefold().replace("\\\\wsl.localhost\\", "\\\\wsl$\\", 1)
    installation = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    local = Path(os.environ["LOCALAPPDATA"]) / "WorkJournal" / installation / "data"
    if any(db.stat().st_size for db in portable.glob("personal.sqlite3*")):
        raise SystemExit(f"共享目录中已有数据库，请在原环境使用 {portable}，或关闭服务后将整个数据目录复制到本机磁盘并用 --data-dir 指定。")
    return local


def update_install_root():
    install = os.environ.get("WORKJOURNAL_INSTALL_ROOT")
    return Path(install) if os.name == "nt" and install else None


def connection():
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / "personal.sqlite3"
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=20000")
    try:
        with INIT_LOCK:
            if path not in INITIALIZED:
                db.execute("PRAGMA journal_mode=WAL")
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL, body BLOB NOT NULL)")
                    for module in (domain, reports, assistant_service, collector, office_bot):
                        module.init(db)
                INITIALIZED.add(path)
        return db
    except Exception:
        db.close()
        raise


def state(db, day, include_plan_calendar=False):
    with db:
        db.execute("BEGIN IMMEDIATE")
        result = domain.state(db, day)
        if include_plan_calendar:
            result["projected_plan_weeks"] = domain.projected_plan_weeks(db)
    result.update(today=domain._today().isoformat(), calendar_days=journal_calendar.SPECIAL_DAYS,
                  calendar_years=sorted(journal_calendar.ANNOUNCED_YEARS),
                  settings=assistant_service.settings(db), collector=collector.settings(db))
    return result


def dispatch(db, action, data):
    if action == "office.settings":
        return office_bot.settings(db)
    if action == "office.save":
        return office_bot.save(db, data)
    if action == "state":
        day = data.get("day") or min(max(domain._today(), domain.FIRST_DAY), domain.LAST_DAY).isoformat()
        return state(db, day, include_plan_calendar=data.get("include_plan_calendar") is True)
    group = action.partition(".")[0]
    if group in {"task", "plan", "entry", "day"}:
        with db:
            db.execute("BEGIN IMMEDIATE")
            result = domain.command(db, action, data)
            if action == "entry.save" and data.get("include_changes") is True:
                result.update(domain.entry_changes(db, result["id"], data.get("view_day")))
            return result
    if action == "report.generate":
        return assistant_service.dispatch(db, action, data)
    if group == "report":
        return reports.dispatch(db, action, data)
    if group in {"assistant", "model"}:
        return assistant_service.dispatch(db, action, data)
    if group == "collector":
        return collector.dispatch(db, action, data)
    raise ValueError("未知操作")


class JournalHTTPServer(ThreadingHTTPServer):
    allow_reuse_port = False
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        connection, address = super().get_request()
        if not self.daemon_threads:
            # Idle browser preconnections must not hold an outgoing desktop build open indefinitely.
            connection.settimeout(30)
        return connection, address


class Request(BaseHTTPRequestHandler):
    server_version = "WorkJournal/1.0"

    def log_message(self, *_args):
        pass

    def respond(self, code, payload, content_type="application/json; charset=utf-8", extra=None):
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        for key, val in (extra or {}).items():
            self.send_header(key, val)
        self.end_headers()
        self.wfile.write(payload)

    def valid_host(self):
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1:
            return False
        # The accepted socket identifies the local interface used by this client.
        names = {"localhost", "127.0.0.1", "0.0.0.0", self.connection.getsockname()[0],
                 socket.gethostname(), self.server.server_name}
        return hosts[0].lower() in {f"{name.lower()}:{self.server.server_port}" for name in names}

    def get_body(self, maximum):
        length = int(self.headers.get("Content-Length", "-1"))
        if length < 0 or length > maximum:
            raise ValueError("提交的文件或内容超出大小限制")
        return self.rfile.read(length)

    def app_updates(self, action):
        root = update_install_root()
        if not root:
            if action == "status":
                return self.respond(200, {"enabled": False, "can_check": False})
            return self.respond(409, {"error": "此启动方式不支持 Windows 应用更新"})
        from journal_update import check_for_update, get_update_status
        port = self.server.server_port
        local = (ip_address(self.client_address[0]).is_loopback and
                 self.headers["Host"].lower() in {f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}"})
        if action == "status":
            return self.respond(200, {**get_update_status(root, ROOT), "can_check": local})

        if not local or self.headers.get_all("Origin", []) != ["http://" + self.headers["Host"]]:
            return self.respond(403, {"error": "请从本机工作手记检查更新"})
        if self.headers.get_content_type() != "application/json":
            return self.respond(415, {"error": "请求格式应为 JSON"})
        if json.loads(self.get_body(4096)) != {}:
            raise ValueError("检查更新无需参数")
        result = check_for_update(root)
        return self.respond(200, {**get_update_status(root, ROOT, last_check=result), "can_check": local})

    def do_GET(self):
        if not self.valid_host():
            return self.respond(403, {"error": "请使用工作手记服务器的地址和端口访问"})
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        if path == "/api/health":
            return self.respond(200, {"app": "work-journal", "today": domain._today().isoformat(), "version": "1.0"})
        if path == "/api/update-status":
            return self.app_updates("status")
        if path.startswith("/files/"):
            if parse_qs(parts.query).get("space", ["personal"])[0] != "personal":
                return self.respond(404, {"error": "附件不存在"})
            with closing(connection()) as db:
                f = db.execute("SELECT * FROM files WHERE id=?", (path.removeprefix("/files/"),)).fetchone()
                if not f:
                    return self.respond(404, {"error": "附件不存在"})
                inline = f["mime"] in {"image/png", "image/jpeg", "image/gif", "image/webp"}
                mode = "inline" if inline else "attachment"
                return self.respond(200, f["body"], f["mime"] if inline else "application/octet-stream",
                                    {"Content-Disposition": f"{mode}; filename*=UTF-8''{quote(f['name'], safe='')}"})
        relative = path.lstrip("/") or "index.html"
        target = (WEB / relative).resolve()
        if WEB not in target.parents or not target.is_file():
            return self.respond(404, {"error": "页面不存在"})
        kind = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml"}.get(target.suffix, "application/octet-stream")
        self.respond(200, target.read_bytes(), kind + ("; charset=utf-8" if kind.startswith("text/") else ""))

    def office_callback(self, key):
        # A platform or reverse proxy need only expose this capability URL.
        # Its Host and Origin are independent of the browser used to configure it.
        with closing(connection()) as db:
            if not office_bot.authorized(db, key):
                return self.respond(404, {"error": "回调地址无效"})
            if self.headers.get_content_type() != "application/json":
                return self.respond(415, {"error": "回调须使用 application/json"})
            payload = json.loads(self.get_body(320 * 1024))
            if not office_bot.enqueue(db, key, payload):
                return self.respond(404, {"error": "回调地址无效"})
        wake = getattr(self.server, "office_messages_ready", None)
        if wake is not None:
            wake.set()
        return self.respond(200, {"ok": True})

    def do_POST(self):
        try:
            parts = urlsplit(self.path)
            if parts.path.startswith(office_bot.CALLBACK_PREFIX):
                return self.office_callback(parts.path[len(office_bot.CALLBACK_PREFIX):])
            origins = self.headers.get_all("Origin", [])
            if not self.valid_host() or (origins and origins != ["http://" + self.headers["Host"]]):
                return self.respond(403, {"error": "请从工作手记服务器同源访问"})
            if not parts.path.startswith("/api/"):
                return self.respond(404, {"error": "接口不存在"})
            # A stale example tab must not write to the journal after an upgrade.
            if self.headers.get("X-Workspace", "personal") != "personal":
                return self.respond(409, {"error": "请刷新工作手记后重试"})
            if parts.path == "/api/update-check":
                return self.app_updates("check")
            with closing(connection()) as db:
                if parts.path == "/api/upload":
                    name = parse_qs(parts.query).get("name", [""])[0].replace("\\", "/").split("/")[-1]
                    if not name.strip() or len(name) > 240 or any(ord(c) < 32 for c in name):
                        raise ValueError("附件名称无效")
                    body = self.get_body(MAX_ATTACHMENT)
                    file_id = uuid.uuid4().hex
                    with db:
                        db.execute("INSERT INTO files(id,name,mime,body) VALUES (?,?,?,?)",
                                   (file_id, name, mimetypes.guess_type(name)[0] or "application/octet-stream", body))
                    return self.respond(201, {"id": file_id, "name": name})
                if self.headers.get_content_type() != "application/json":
                    return self.respond(415, {"error": "请求格式应为 JSON"})
                data = json.loads(self.get_body(1536 * 1024))
                if not isinstance(data, dict):
                    raise ValueError("请求格式无效")
                result = dispatch(db, parts.path[5:], data)
                db.commit()
            if parts.path == "/api/office.save" and hasattr(self.server, "office_messages_ready"):
                self.server.office_messages_ready.set()
            self.respond(200, result)
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError) as error:
            self.respond(400, {"error": str(error)})
        except (ConnectionError, BrokenPipeError):
            pass
        except Exception:
            logging.exception("Request failed")
            self.respond(500, {"error": "操作未能完成，请查看本机服务终端中的错误。"})


def run_scheduler(stop):
    while not stop.wait(30):
        try:
            with closing(connection()) as db:
                collector.tick(db)
                db.commit()
        except Exception:
            logging.exception("Scheduled collection failed")


@contextmanager
def running_server():
    try:
        server = JournalHTTPServer(("0.0.0.0", PORT), Request)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            raise SystemExit(f"端口 {PORT} 已被占用，工作手记未启动。") from None
        if getattr(exc, "winerror", None) == 10013:
            raise SystemExit(f"端口 {PORT} 已被占用或系统拒绝绑定，工作手记未启动。") from None
        raise SystemExit(f"无法监听 0.0.0.0:{PORT}：{exc}") from None
    try:
        with closing(connection()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
    except (OSError, sqlite3.Error) as error:
        server.server_close()
        raise SystemExit(f"数据库无法读写：{DATA}（{error}）") from error
    stop = Event()
    Thread(target=run_scheduler, args=(stop,), daemon=True).start()
    wake = server.office_messages_ready = Event()
    worker = Thread(target=office_bot.run, args=(connection, stop, wake), daemon=True)
    worker.start()
    try:
        yield server
    finally:
        stop.set()
        wake.set()
        server.server_close()
        # The accepted turn can include a confirmed write; finish it before changing builds.
        worker.join()


def main(website_launcher=None):
    parser = argparse.ArgumentParser(description="工作手记本机服务")
    parser.add_argument("--port", type=int, choices=(PORT,), default=PORT, help="服务端口固定为 3002")
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--collect", action="store_true", help="按设置中的 Codex 项目起草日报")
    parser.add_argument("--collect-if-due", action="store_true", help="按保存的计划时间判断是否需要起草")
    parser.add_argument("--day", default=domain._today().isoformat())
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    global DATA
    DATA = data_directory(ROOT, args.data_dir or os.environ.get("WORKLOG_DATA_DIR"))
    if args.collect or args.collect_if_due:
        with closing(connection()) as db:
            outcome = collector.tick(db) if args.collect_if_due else collector.dispatch(db, "collector.run", {"day": args.day})
            print(json.dumps(outcome, ensure_ascii=False))
            db.commit()
        return
    if website_launcher is not None:
        website_launcher(DATA, args.open)
        return
    url = f"http://127.0.0.1:{PORT}"
    install = update_install_root()
    session = nullcontext()
    if install:
        from windows_restart import website_session
        session = website_session(install)
    with session, running_server() as httpd:
        print(f"监听地址  0.0.0.0:{PORT}\n本机访问  {url}\n数据目录  {DATA}", flush=True)
        if args.open:
            Timer(0.4, partial(webbrowser.open, url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
