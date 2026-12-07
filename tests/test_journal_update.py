"""Exercise GitHub update staging without using an account or touching a real journal."""
from contextlib import contextmanager
from email.message import Message
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import HTTPSHandler, ProxyHandler, Request
from urllib.response import addinfourl
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import journal_update as updates


def archive_with(extra=None):
    result = io.BytesIO()
    with ZipFile(result, "w") as archive:
        for name in sorted(updates.REQUIRED):
            archive.writestr(name, name.encode())
        if extra:
            archive.writestr(extra, b"untrusted entry")
    return result.getvalue()


@contextmanager
def github(build, payload, *, digest=None, body=None, on_download=None):
    sha = digest or hashlib.sha256(payload).hexdigest()
    release = {"tag_name": f"journal-v{build}", "draft": False, "prerelease": False,
               "assets": [{"id": 19, "name": updates.ASSET_NAME, "digest": "sha256:" + sha,
                           "size": len(payload), "state": "uploaded"}]}
    def request(path, accept, token, opener):
        if path == "/releases/latest":
            return io.BytesIO(json.dumps(release).encode())
        if path != "/releases/assets/19":
            raise AssertionError(path)
        if on_download:
            on_download()
        return io.BytesIO(payload if body is None else body)
    with patch.object(updates, "github_token", return_value=None), patch.object(updates, "api_request", side_effect=request) as api:
        yield api


class AppUpdates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / ".journal-updates"
        (self.root / "journal-install.json").write_text('{"build":1,"edition":"lite"}', encoding="utf-8")
        self.record = self.root / "data/personal.sqlite3"
        self.record.parent.mkdir()
        self.record.write_bytes(b"keep these records")
        self.payload = archive_with()

    def check(self):
        return updates.check_for_update(self.root)

    def test_verified_update_is_activated_once_and_never_downgraded(self):
        self.assertEqual(updates.get_update_status(self.root, self.root),
                         {"enabled": True, "running": 1, "pending": None, "status": "idle"})
        self.assertFalse(self.state.exists())
        with github(2, self.payload) as api:
            self.assertEqual(self.check()["status"], "ready")
            self.assertEqual(self.check()["status"], "current")
            self.assertEqual(api.call_count, 3)
        with github(1, self.payload) as api:
            self.assertEqual(self.check()["build"], 2)
            self.assertEqual(api.call_count, 1)
        self.assertEqual((self.state / "current").read_text().strip(), "2")
        self.assertEqual((self.state / "versions/2/server.py").read_bytes(), b"server.py")
        self.assertEqual(self.record.read_bytes(), b"keep these records")
        self.assertEqual(updates.get_update_status(self.root, self.root),
                         {"enabled": True, "running": 1, "pending": 2, "status": "ready"})
        self.assertEqual(updates.get_update_status(self.root, self.state / "versions/2"),
                         {"enabled": True, "running": 2, "pending": None, "status": "current"})
        self.assertEqual(updates.get_update_status(self.root, self.root / "data")["status"], "error")

    def test_failure_preserves_running_version_and_data(self):
        with github(2, self.payload):
            self.check()
        for extra, kwargs in [(None, {"digest": "a" * 64}), (None, {"body": self.payload[:-1]}),
                              ("../data/personal.sqlite3", {}), ("data/personal.sqlite3", {}),
                              ("web/CON.txt", {}), ("web/x:payload", {}), ("web/JS/../../server.py", {})]:
            with self.subTest(extra=extra, inputs=list(kwargs)), github(3, archive_with(extra), **kwargs):
                self.assertEqual(self.check()["status"], "error")
                self.assertEqual((self.state / "current").read_text().strip(), "2")
                self.assertFalse((self.state / "versions/3").exists())
                self.assertEqual(self.record.read_bytes(), b"keep these records")
        self.assertEqual(json.loads((self.state / "status.json").read_text(encoding="utf-8"))["status"], "error")
        status = updates.get_update_status(self.root, self.root)
        self.assertEqual((status["status"], status["pending"]), ("error", 2))
        with github(3, self.payload):
            self.assertEqual(self.check()["status"], "ready")

    def test_concurrent_launcher_cannot_activate_a_partial_version(self):
        started = threading.Event()
        resume = threading.Event()
        def pause():
            started.set()
            if not resume.wait(5):
                raise AssertionError("download never resumed")
        result = []
        with github(7, self.payload, on_download=pause):
            worker = threading.Thread(target=lambda: result.append(self.check()))
            worker.start()
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.check()["status"], "busy")
                self.assertEqual(updates.get_update_status(self.root, self.root)["status"], "busy")
                self.assertFalse((self.state / "current").exists())
                self.assertFalse((self.state / "versions/7").exists())
            finally:
                resume.set()
                worker.join(5)
        self.assertEqual(result[0]["status"], "ready")

    def test_crashed_worker_does_not_leave_check_permanently_busy(self):
        self.state.mkdir()
        (self.state / "status.json").write_text('{"status":"busy"}')
        (self.state / "update.lock").touch()
        self.assertEqual(updates.get_update_status(self.root, self.root)["status"], "idle")

    def test_redirect_never_sends_token_to_asset_storage(self):
        req = Request(updates.REPO_API + "/releases/assets/19")
        req.add_unredirected_header("Authorization", "Bearer placeholder")
        req.add_header("Proxy-Authorization", "Basic placeholder")
        handler = updates.GitHubRedirect()
        result = handler.redirect_request(req, None, 302, "", {}, "https://release-assets.githubusercontent.com/file")
        self.assertFalse(result.has_header("Authorization"))
        self.assertFalse(result.has_header("Proxy-authorization"))
        for url in ("http://release-assets.githubusercontent.com/file", "https://release-assets.githubusercontent.com.test/file"):
            with self.assertRaises(updates.UpdateError):
                handler.redirect_request(req, None, 302, "", {}, url)

    def test_metadata_and_redirected_download_ignore_legacy_update_proxy(self):
        self.state.mkdir()
        (self.state / "proxy.json").write_text('{"url":"http://retired.example.test:7890"}', encoding="utf-8")
        token = "placeholder"
        tunnels = []
        def respond(handler, req):
            tunnels.append((req.host, req._tunnel_host, req.get_header("Authorization")))
            headers = Message()
            code = 200
            if req.full_url == updates.REPO_API + "/releases/latest":
                release = {"tag_name": "journal-v2", "draft": False, "prerelease": False, "assets": [{
                    "id": 19, "name": updates.ASSET_NAME, "state": "uploaded", "size": len(self.payload),
                    "digest": "sha256:" + hashlib.sha256(self.payload).hexdigest()}]}
                body = json.dumps(release).encode()
            elif req.full_url == updates.REPO_API + "/releases/assets/19":
                code = 302
                headers["Location"] = "https://release-assets.githubusercontent.com/app.zip"
                body = b""
            else:
                self.assertEqual(req.full_url, "https://release-assets.githubusercontent.com/app.zip")
                body = self.payload
            response = addinfourl(io.BytesIO(body), headers, req.full_url, code)
            response.msg = "Found" if code == 302 else "OK"
            return response

        with patch("urllib.request.getproxies", return_value={}), \
             patch.object(updates, "github_token", return_value=token), \
             patch.object(HTTPSHandler, "https_open", respond):
            self.assertEqual(self.check()["status"], "ready")
        self.assertEqual(tunnels, [
            ("api.github.com", None, "Bearer placeholder"),
            ("api.github.com", None, "Bearer placeholder"),
            ("release-assets.githubusercontent.com", None, None),
        ])

    def test_malformed_legacy_proxy_file_does_not_block_the_system_proxy(self):
        self.state.mkdir()
        (self.state / "proxy.json").write_text("{", encoding="utf-8")
        system_proxies = {"https": "http://proxy.example.test:3128"}
        with patch("urllib.request.getproxies", return_value=system_proxies), github(2, self.payload) as api:
            self.assertEqual(self.check()["status"], "ready")
        metadata, download = api.call_args_list
        opener = metadata.args[-1]
        self.assertIs(opener, download.args[-1])
        handler = next(h for h in opener.handlers if type(h) is ProxyHandler)
        self.assertEqual(handler.proxies, system_proxies)
