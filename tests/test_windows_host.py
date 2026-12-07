"""Exercise the portable Windows launchers with real processes and a temporary journal."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]


def exclusive_socket(port):
    sock = socket.socket()
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("0.0.0.0", port))
    except OSError:
        sock.close()
        raise
    return sock


@unittest.skipUnless(sys.platform == "win32", "Windows launcher integration")
class WindowsHostTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        def cleanup_temp():
            # A detached broker can release its port just before Windows unloads its runtime DLLs.
            deadline = time.monotonic() + 10
            while True:
                try:
                    temp.cleanup()
                    return
                except PermissionError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.1)

        self.addCleanup(cleanup_temp)
        self.data = Path(temp.name) / "journal with spaces"
        # Exercise the same fixed-port and process contract without touching a user's service.
        with exclusive_socket(0) as available:
            self.port = available.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/"
        self.app = Path(temp.name) / "app"
        self.app.mkdir()
        self.python = Path(sys.executable)
        if any(self.python.parent.glob("python*._pth")):
            # The portable interpreter resolves application imports relative to its own runtime.
            shutil.copytree(self.python.parent, self.app / "runtime", ignore=shutil.ignore_patterns("webview2"))
            self.python = self.app / "runtime" / self.python.name
        for source in ROOT.glob("*.py"):
            shutil.copyfile(source, self.app / source.name)
        shutil.copyfile(ROOT / "system_prompt.txt", self.app / "system_prompt.txt")
        shutil.copytree(ROOT / "skills", self.app / "skills")
        server = self.app / "server.py"
        source = server.read_text(encoding="utf-8")
        self.assertEqual(source.count("\nPORT = 3002\n"), 1)
        server.write_text(source.replace("\nPORT = 3002\n", f"\nPORT = {self.port}\n"), encoding="utf-8")

    def start(self, *args):
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        env.pop("WORKLOG_DATA_DIR", None)
        process = subprocess.Popen(
            [str(self.python), "-B", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env=env,
            text=True, encoding="utf-8", errors="replace",
        )

        def cleanup():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            process.stdin.close()
            process.stdout.close()

        self.addCleanup(cleanup)
        first_line = Queue()
        Thread(target=lambda: first_line.put(process.stdout.readline().strip()), daemon=True).start()
        try:
            line = first_line.get(timeout=25)
        except Empty:
            self.fail(f"{args} did not report a startup result")
        if line.startswith("Traceback "):
            process.wait(timeout=10)
            self.fail(line + "\n" + process.stdout.read())
        return process, line

    def launch(self, mode, data=None):
        args = [self.app / "windows_host.py", mode]
        if data is not None:
            args.extend(["--data-dir", str(data)])
        if mode == "desktop":
            args.extend(["--parent", str(os.getpid())])
        return self.start(*args)

    def desktop_command(self, client, command):
        client.stdin.write(command + "\n")
        client.stdin.flush()
        reply = Queue()
        Thread(target=lambda: reply.put(client.stdout.readline().rstrip("\r\n")), daemon=True).start()
        return reply.get(timeout=10)

    def assert_released(self):
        deadline = time.monotonic() + 10
        while True:
            try:
                exclusive_socket(self.port).close()
                return
            except OSError:
                if time.monotonic() >= deadline:
                    self.fail("the service port remained occupied after the last client exited")
                time.sleep(.1)

    def test_web_and_desktop_share_a_journal_in_either_launch_order(self):
        http = build_opener(ProxyHandler({}))
        for first in ("website", "desktop"):
            with self.subTest(first=first):
                clients = {}
                for mode in (first, "desktop" if first == "website" else "website"):
                    process, line = self.launch(mode, self.data)
                    self.assertIsNone(process.poll(), line)
                    if mode == "desktop":
                        self.assertEqual(line, "READY " + self.url)
                    else:
                        self.assertIn(self.url, line)
                    clients[mode] = process

                db_path = self.data / "personal.sqlite3"
                self.assertTrue(db_path.is_file())
                title = "Shared journal from " + first
                request = Request(self.url + "api/task.save", json.dumps({"title": title}).encode(),
                                  {"Content-Type": "application/json"})
                with http.open(request, timeout=3) as response:
                    task_id = json.load(response)["id"]
                db = sqlite3.connect(db_path)
                try:
                    self.assertEqual(db.execute("SELECT title FROM tasks WHERE id=?", (task_id,)).fetchone(),
                                     (title,))
                finally:
                    db.close()

                def close(mode):
                    if mode == "website":
                        clients[mode].terminate()  # Also covers a closed console releasing its lease.
                    else:
                        clients[mode].stdin.close()
                    clients[mode].wait(timeout=10)

                close(first)
                with http.open(self.url + "api/health", timeout=3) as response:
                    self.assertEqual(json.load(response)["app"], "work-journal")
                close("desktop" if first == "website" else "website")
                self.assert_released()

    def test_desktop_office_callback_works_through_its_lan_address(self):
        delivered = Queue()

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                delivered.put((self.path, self.headers["x-app-id"], self.headers["x-app-token"], body))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_):
                pass

        office = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(office.server_close)
        Thread(target=office.serve_forever, args=(.03,), daemon=True).start()
        self.addCleanup(office.shutdown)
        desktop, ready = self.launch("desktop", self.data)
        self.assertEqual(ready, "READY " + self.url)
        http = build_opener(ProxyHandler({}))

        def post(url, body):
            request = Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
            with http.open(request, timeout=5) as response:
                return json.load(response)

        config = post(self.url + "api/office.save", {"url": f"http://127.0.0.1:{office.server_port}",
                                                    "app_id": "office-e2e", "token": "isolated-token"})
        if not config["lan_host"]:
            try:
                ipv4 = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
            except socket.gaierror:
                ipv4 = []
            if any(not ip_address(item[4][0]).is_loopback for item in ipv4):
                self.fail("desktop has a network interface but did not offer a LAN callback address")
            self.skipTest("Windows has no non-loopback IPv4 address for the office callback")
        address = ip_address(config["lan_host"])
        self.assertEqual(address.version, 4)
        self.assertFalse(address.is_loopback)
        callback = f"http://{address}:{self.port}" + config["callback_path"]
        session = "desktop-room:验收/002"
        self.assertEqual(post(callback, {"sessionId": session, "text": "本周有哪些计划"}), {"ok": True})
        try:
            path, app_id, token, reply = delivered.get(timeout=10)
        except Empty:
            self.fail("the Windows background worker did not send a reply to the office gateway")
        self.assertEqual((path, app_id, token), ("/v1/messages", "office-e2e", "isolated-token"))
        self.assertEqual((reply["format"], reply["sessionId"]), ("markdown", session))
        self.assertIn("模型不可用", reply["text"])
        desktop.stdin.close()
        self.assertEqual(desktop.wait(timeout=10), 0)
        self.assert_released()

    def test_conflicts_do_not_attach_to_or_disrupt_other_windows(self):
        with exclusive_socket(self.port) as foreign:
            foreign.listen()
            process, line = self.launch("desktop", self.data)
            self.assertTrue(line.startswith("ERROR "), line)
            self.assertNotEqual(process.wait(timeout=5), 0)
            self.assertFalse((self.data / "personal.sqlite3").exists())

        desktop, ready = self.launch("desktop", self.data)
        self.assertEqual(ready, "READY " + self.url)
        second, ready = self.launch("desktop", self.data)
        self.assertEqual(ready, "READY " + self.url)
        other = self.data.parent / "different journal"
        rejected, line = self.launch("desktop", other)
        self.assertTrue(line.startswith("ERROR "), line)
        self.assertNotEqual(rejected.wait(timeout=5), 0)
        self.assertFalse((other / "personal.sqlite3").exists())
        self.assertIsNone(desktop.poll())
        desktop.stdin.close()
        desktop.wait(timeout=10)
        # Allow the broker to observe the first client leaving before checking the survivor.
        time.sleep(1)
        self.assertIsNone(second.poll())
        http = build_opener(ProxyHandler({}))
        with http.open(self.url + "api/health", timeout=3) as response:
            self.assertEqual(json.load(response)["app"], "work-journal")
        second.stdin.close()
        second.wait(timeout=10)
        self.assert_released()

    def test_default_desktop_uses_an_independent_journal_website(self):
        website, ready = self.start(self.app / "server.py", "--data-dir", self.data)
        self.assertIn(str(self.port), ready)
        desktop, ready = self.launch("desktop")
        self.assertEqual(ready, "READY " + self.url)
        desktop.stdin.close()
        self.assertEqual(desktop.wait(timeout=10), 0)
        http = build_opener(ProxyHandler({}))
        with http.open(self.url + "api/health", timeout=3) as response:
            self.assertEqual(json.load(response)["app"], "work-journal")
        self.assertIsNone(website.poll())
        self.assertTrue((self.data / "personal.sqlite3").is_file())
        self.assertFalse((self.app / "data" / "personal.sqlite3").exists())

    def test_external_packaged_desktop_has_a_private_update_control(self):
        website, _ = self.start(self.app / "server.py", "--data-dir", self.data)
        args = (self.app / "windows_host.py", "desktop", "--parent", str(os.getpid()), "--update-control")
        source, ready = self.start(*args)
        self.assertEqual(ready, "READY " + self.url)
        source.stdin.close()
        self.assertEqual(source.wait(timeout=10), 0)

        (self.app / "journal-install.json").write_text('{"build":1,"edition":"lite"}')
        with (self.app / "journal_update.py").open("a", encoding="utf-8") as updater:
            updater.write("\ngithub_token = lambda: None\nrelease_info = lambda token, opener: (1, [])\n")
        with patch.dict(os.environ, {"WORKJOURNAL_INSTALL_ROOT": str(self.app)}):
            desktop, ready = self.start(*args)
        self.assertEqual(ready, "EXTERNAL " + self.url)
        status = self.app / ".journal-updates/status.json"
        deadline = time.monotonic() + 5
        while not status.exists() or json.loads(status.read_text(encoding="utf-8")).get("status") != "current":
            if time.monotonic() >= deadline:
                self.fail("automatic update did not finish")
            time.sleep(.05)
        for command in ("GETPROXY", "SETPROXY "):
            self.assertTrue(self.desktop_command(desktop, command).startswith("ERROR "))
        self.assertEqual(self.desktop_command(desktop, "CHECK"), "UPDATE 桌面应用已是最新版本。")
        desktop.stdin.close()
        self.assertEqual(desktop.wait(timeout=10), 0)
        self.assertIsNone(website.poll())
        self.assertFalse((self.app / "data").exists())

    def test_desktop_auto_restart_waits_for_shared_clients_and_reopens_selected_build(self):
        import ctypes
        # Windows can hand a desktop helper the short spelling of the very same install.
        short_path = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(self.app), short_path, len(short_path))
        inherited_root = short_path.value if 0 < length < len(short_path) else str(self.app)
        self.enterContext(patch.dict(os.environ, {"WORKJOURNAL_INSTALL_ROOT": inherited_root}))
        (self.app / "journal-install.json").write_text('{"build":1,"edition":"lite"}')
        with (self.app / "journal_update.py").open("a", encoding="utf-8") as updater:
            updater.write("\ndef check_for_update(root): return {'status':'current'}\n")
        # Exercise the installed bootstrap and selected executable without opening visible test windows.
        bootstrap = self.app / "windows_launcher.py"
        bootstrap.rename(self.app / "installed_launcher.py")
        bootstrap.write_text("""from installed_launcher import *
if __name__ == '__main__':
    from uuid import uuid4
    def record_window(command, *, env, cwd):
        (cwd / ('opened-' + uuid4().hex + '.txt')).write_text(json.dumps(command), encoding='utf-8')
        return 0
    subprocess.call = record_window
    sys.exit(launch(Path(__file__).resolve().parent, sys.argv[1], sys.argv[2:]))
""")
        staged = self.app / ".journal-updates/versions/2"
        (staged / "web").mkdir(parents=True)
        for name in ("server.py", "windows_host.py", "web/index.html", "WorkJournal-lite.exe"):
            (staged / name).touch()

        def desktop():
            process, ready = self.start(self.app / "windows_host.py", "desktop", "--parent",
                                        str(os.getpid()), "--update-control", "--data-dir", self.data)
            self.assertEqual(ready, "READY " + self.url)
            return process

        one, two = desktop(), desktop()
        website, _ = self.launch("website", self.data)
        (self.app / ".journal-updates/current").write_text("2")
        self.assertEqual(self.desktop_command(one, "STATUS"), "PENDING 0")
        self.assertTrue(self.desktop_command(one, "RESTART").startswith("ERROR "))
        website.terminate()
        website.wait(timeout=5)
        for client in (one, two):
            self.assertEqual(self.desktop_command(client, "STATUS"), "PENDING 2")
            self.assertEqual(self.desktop_command(client, "RESTART"), "RESTARTING 2")
        self.assertEqual(self.desktop_command(one, "RESTART"), "RESTARTING 2")
        one.stdin.close()
        one.wait(timeout=10)
        self.assertFalse(list(staged.glob("opened-*.txt")))
        two.stdin.close()
        two.wait(timeout=10)
        deadline = time.monotonic() + 15
        while len(list(staged.glob("opened-*.txt"))) != 2 and time.monotonic() < deadline:
            time.sleep(.1)
        windows = list(staged.glob("opened-*.txt"))
        self.assertEqual(len(windows), 2)
        for window in windows:
            exe, flag, directory = json.loads(window.read_text(encoding="utf-8"))
            self.assertEqual((Path(exe), flag, Path(directory)),
                             ((staged / "WorkJournal-lite.exe").resolve(), "--data-dir", self.data.resolve()))
        self.assert_released()

    def test_default_desktop_rejects_an_unrelated_http_service(self):
        class UnrelatedService(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"app":"other","version":"1.0","today":"2026-12-03"}')

            def log_message(self, *_args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", self.port), UnrelatedService) as foreign:
            Thread(target=foreign.serve_forever, daemon=True).start()
            try:
                desktop, line = self.launch("desktop")
                self.assertTrue(line.startswith("ERROR "), line)
                self.assertNotEqual(desktop.wait(timeout=5), 0)
            finally:
                foreign.shutdown()
        self.assertFalse((self.app / "data" / "personal.sqlite3").exists())

    def test_packaged_launch_applies_pending_build_after_last_client_and_keeps_data(self):
        (self.app / "journal-install.json").write_text('{"build": 1, "edition": "lite"}')
        # Exercise local selection and application imports with no external network calls.
        (self.app / "journal_update.py").write_text("def check_for_update(root): pass\n")
        (self.app / "web").mkdir()
        (self.app / "web/index.html").write_text("base page")
        updates = self.app / ".journal-updates"
        staged = updates / "versions/2"
        staged.mkdir(parents=True)
        for source in self.app.glob("*.py"):
            shutil.copyfile(source, staged / source.name)
        shutil.copyfile(self.app / "system_prompt.txt", staged / "system_prompt.txt")
        shutil.copytree(self.app / "skills", staged / "skills")
        (staged / "web").mkdir()
        (staged / "web/index.html").write_text("updated page")
        (staged / "WorkJournal-lite.exe").touch()
        (self.app / "retired_journal_module.py").touch()
        with (staged / "domain.py").open("a", encoding="utf-8") as file:
            file.write("\nimport importlib.util\n"
                       "assert importlib.util.find_spec('retired_journal_module') is None\n"
                       "def _today():\n    from datetime import date\n    return date(2030, 1, 1)\n")

        def website():
            process, ready = self.start(self.app / "windows_launcher.py", "website")
            self.assertIn(self.url, ready)
            return process

        http = build_opener(ProxyHandler({}))
        def page():
            with http.open(self.url, timeout=3) as response:
                return response.read()

        original = website()
        self.assertEqual(page(), b"base page")
        request = Request(self.url + "api/task.save", b'{"title":"Before update"}',
                          {"Content-Type": "application/json"})
        with http.open(request, timeout=3) as response:
            existing = json.load(response)["id"]
        (updates / "current").write_text("2")
        second = website()
        original.terminate()
        original.wait(timeout=10)
        self.assertEqual(page(), b"base page")
        second.terminate()
        second.wait(timeout=10)
        self.assert_released()

        website()
        self.assertEqual(page(), b"updated page")
        with http.open(self.url + "api/health", timeout=3) as response:
            self.assertEqual(json.load(response)["today"], "2030-01-01")
        request = Request(self.url + "api/state", b'{}', {"Content-Type": "application/json"})
        with http.open(request, timeout=3) as response:
            self.assertIn(existing, [task["id"] for task in json.load(response)["tasks"]])
        self.assertFalse((staged / "data").exists())
