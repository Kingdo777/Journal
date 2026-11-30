"""工作手记的本机 HTTP 服务。仅使用 Python 标准库。"""
import argparse
import hashlib
from contextlib import closing
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
import os
from pathlib import Path
import sqlite3
from threading import Event, Lock, Thread, Timer
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import ProxyHandler, build_opener
import uuid
import webbrowser

import assistant_service
import collector
import domain
import reports
import sample


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = ROOT / "data"
MAX_ATTACHMENT = 32 * 1024 * 1024
INIT_LOCK = Lock()
INITIALIZED = set()


def data_directory(root, override=None):
    if override:
        return Path(override).expanduser().resolve()
    portable = root / "data"
    if os.name != "nt" or not root.drive.startswith("\\\\"):
        return portable
    # Windows SQLite cannot rely on file locks through a WSL/network share.
    key = str(root).casefold().replace("\\\\wsl.localhost\\", "\\\\wsl$\\", 1)
    installation = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    local = Path(os.environ["LOCALAPPDATA"]) / "WorkJournal" / installation / "data"
    if any(db.stat().st_size for db in portable.glob("*.sqlite3*")):
        raise SystemExit(f"共享目录中已有数据库，请在原环境使用 {portable}，或关闭服务后将整个数据目录复制到本机磁盘并用 --data-dir 指定。")
    return local


def connection(space="personal"):
    if space not in {"personal", "demo"}:
        raise ValueError("未知工作区")
    DATA.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA / f"{space}.sqlite3", timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=20000")
    try:
        with INIT_LOCK:
            if space not in INITIALIZED:
                db.execute("PRAGMA journal_mode=WAL")
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL, body BLOB NOT NULL)")
                    for module in (domain, reports, assistant_service, collector):
                        module.init(db)
                if space == "demo":
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        sample.populate(db)
                INITIALIZED.add(space)
        return db
    except Exception:
        db.close()
        raise


def state(db, day, space):
    with db:
        db.execute("BEGIN IMMEDIATE")
        result = domain.state(db, day)
    result.update(today=domain._today().isoformat(), workspace=space,
                  settings=assistant_service.settings(db), collector=collector.settings(db))
    return result


def dispatch(db, action, data, space):
    if action == "state":
        return state(db, data.get("day") or domain._today().isoformat(), space)
    group = action.partition(".")[0]
    if group in {"task", "plan", "entry"}:
        with db:
            db.execute("BEGIN IMMEDIATE")
            return domain.command(db, action, data)
    if group == "report":
        return reports.dispatch(db, action, data)
    if group in {"assistant", "model"}:
        return assistant_service.dispatch(db, action, data)
    if group == "collector":
        return collector.dispatch(db, action, data)
    raise ValueError("未知操作")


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
        return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

    def get_body(self, maximum):
        length = int(self.headers.get("Content-Length", "-1"))
        if length < 0 or length > maximum:
            raise ValueError("提交的文件或内容超出大小限制")
        return self.rfile.read(length)

    def do_GET(self):
        if not self.valid_host():
            return self.respond(403, {"error": "请从本机地址访问"})
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        if path == "/api/health":
            return self.respond(200, {"app": "work-journal", "today": domain._today().isoformat(), "version": "1.0"})
        if path.startswith("/files/"):
            space = parse_qs(parts.query).get("space", ["personal"])[0]
            if space not in {"demo", "personal"}:
                return self.respond(400, {"error": "未知工作区"})
            with closing(connection(space)) as db:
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

    def do_POST(self):
        try:
            if not self.valid_host() or self.headers.get("Origin", "http://" + self.headers.get("Host", "")) != "http://" + self.headers.get("Host", ""):
                return self.respond(403, {"error": "仅支持本机同源请求"})
            parts = urlsplit(self.path)
            if not parts.path.startswith("/api/"):
                return self.respond(404, {"error": "接口不存在"})
            space = self.headers.get("X-Workspace", "")
            with closing(connection(space)) as db:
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
                result = dispatch(db, parts.path[5:], data, space)
                db.commit()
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


def main():
    parser = argparse.ArgumentParser(description="工作手记本机服务")
    parser.add_argument("--port", type=int, default=8765)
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
    url = f"http://127.0.0.1:{args.port}"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Request)
    except OSError:
        try:
            with build_opener(ProxyHandler({})).open(url + "/api/health", timeout=2) as result:
                running = json.load(result).get("app") == "work-journal"
        except Exception:
            running = False
        if args.open and running:
            webbrowser.open(url)
            return
        raise
    try:
        with closing(connection()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
    except (OSError, sqlite3.Error) as error:
        server.server_close()
        raise SystemExit(f"数据库无法读写：{DATA}（{error}）") from error
    stop = Event()
    Thread(target=run_scheduler, args=(stop,), daemon=True).start()
    print(f"工作手记  {url}\n数据目录  {DATA}", flush=True)
    if args.open:
        Timer(0.4, partial(webbrowser.open, url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
