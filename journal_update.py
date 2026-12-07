"""Stage verified Work Journal releases beside a portable Windows installation."""
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hashlib
from ipaddress import IPv6Address
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


REPO_API = "https://api.github.com/repos/Kingdo777/Journal"
ASSET_NAME = "WorkJournal-app-update.zip"
MAX_DOWNLOAD = 64 * 1024 * 1024
MAX_EXTRACTED = 128 * 1024 * 1024
DOWNLOAD_HOSTS = {"api.github.com", "release-assets.githubusercontent.com",
                  "objects.githubusercontent.com", "github-releases.githubusercontent.com"}
ROOT_ASSETS = {"WorkJournal-lite.exe", "WorkJournal-offline.exe", "Microsoft.Web.WebView2.Core.dll",
               "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll", "WebView2-LICENSE.txt",
               "system_prompt.txt"}
REQUIRED = (ROOT_ASSETS - {"WebView2-LICENSE.txt"}) | {
    "windows_host.py", "windows_launcher.py", "windows_kernel.py", "windows_restart.py", "journal_update.py", "server.py",
    "web/index.html", "web/app.js", "skills/work-journal/SKILL.md",
}


class UpdateError(Exception):
    """A message suitable for showing to the user without disclosing request details."""


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in DOWNLOAD_HOSTS:
            raise UpdateError("更新下载地址无效。")
        # Authorization is an unredirected header, only sent to the original API endpoint.
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        # System proxy credentials apply only if the next host also uses that proxy.
        redirected.remove_header("Proxy-authorization")
        return redirected


class UpdateProxy(ProxyHandler):
    def __init__(self, address):
        super().__init__({})
        url = urlsplit(address)
        # HTTPSConnection would otherwise assume 443 for the HTTP proxy itself.
        self.hostport = url.netloc if url.port is not None else url.netloc + ":80"

    def https_open(self, req):
        # Always tunnel update traffic through the explicitly selected HTTP proxy,
        # even when the system bypass list includes GitHub.
        req.set_proxy(self.hostport, "http")


def github_token():
    token = os.environ.get("WORKJOURNAL_UPDATE_TOKEN")
    if token:
        return token.strip()
    git = shutil.which("git")
    if not git:
        return None
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_ASKPASS="", SSH_ASKPASS="")
    try:
        response = subprocess.run(
            [git, "-c", "credential.interactive=never", "-c", "core.askPass=", "credential", "fill"],
            input=b"protocol=https\nhost=github.com\npath=Kingdo777/Journal.git\n\n",
            env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if response.returncode == 0:
        for line in response.stdout.splitlines():
            if line.startswith(b"password="):
                return line[9:].decode("utf-8")
    return None


def api_request(endpoint, accept, token, opener):
    req = Request(REPO_API + endpoint, headers={"Accept": accept, "User-Agent": "WorkJournal-Updater"})
    if token:
        req.add_unredirected_header("Authorization", "Bearer " + token)
    return opener.open(req, timeout=15)


def release_info(token, opener):
    with api_request("/releases/latest", "application/vnd.github+json", token, opener) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise UpdateError("版本资料过大。")
    release = json.loads(raw)
    if not isinstance(release, dict) or release.get("draft") is not False or release.get("prerelease") is not False:
        raise UpdateError("未取得正式版本资料。")
    match = re.fullmatch(r"journal-v([1-9][0-9]{0,17})", str(release.get("tag_name", "")))
    if not match:
        raise UpdateError("当前发布的版本标签无效。")
    return int(match[1]), release.get("assets")


def update_asset(assets):
    if not isinstance(assets, list):
        raise UpdateError("版本中缺少更新包。")
    found = [a for a in assets if isinstance(a, dict) and a.get("name") == ASSET_NAME]
    if len(found) != 1:
        raise UpdateError("版本中缺少唯一的应用更新包。")
    asset = found[0]
    size, asset_id = asset.get("size"), asset.get("id")
    sha = re.fullmatch(r"sha256:([0-9a-f]{64})", str(asset.get("digest", "")))
    if (not sha or type(size) is not int or not 0 < size <= MAX_DOWNLOAD
            or type(asset_id) is not int or asset_id <= 0 or asset.get("state") != "uploaded"):
        raise UpdateError("更新包缺少有效的校验信息。")
    return asset_id, size, sha[1]


def download_asset(target, asset_id, size, expected_sha, token, opener):
    digest = hashlib.sha256()
    received = 0
    with api_request(f"/releases/assets/{asset_id}", "application/octet-stream", token, opener) as response, target.open("xb") as out:
        while True:
            chunk = response.read(min(1024 * 1024, size + 1 - received))
            if not chunk:
                break
            received += len(chunk)
            if received > size:
                raise UpdateError("更新包超过发布大小。")
            digest.update(chunk)
            out.write(chunk)
    if received != size or digest.hexdigest() != expected_sha:
        raise UpdateError("更新包校验失败，请稍后重试。")


def unpack_app(archive, dest):
    with ZipFile(archive) as package:
        members = package.infolist()
        if len(members) > 2048 or sum(info.file_size for info in members) > MAX_EXTRACTED:
            raise UpdateError("更新包解压大小超出限制。")
        names = set()
        files = set()
        for info in members:
            name = info.filename.rstrip("/")
            parts = name.split("/")
            mode = stat.S_IFMT(info.external_attr >> 16)
            if (info.orig_filename != info.filename or len(name) > 200
                    or not all(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", p) and not p.endswith(".")
                               and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", p.split(".")[0], re.I)
                               for p in parts)
                    or mode not in (0, stat.S_IFDIR, stat.S_IFREG)
                    or info.external_attr & 0x400 or info.flag_bits & 1
                    or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or name.casefold() in names):
                raise UpdateError("更新包包含无效的文件路径或条目。")
            names.add(name.casefold())
            inside_resources = name.startswith(("web/", "skills/work-journal/"))
            if info.is_dir():
                if not inside_resources and name not in {"web", "skills", "skills/work-journal"}:
                    raise UpdateError("更新包包含未知目录。")
                continue
            if not (inside_resources or name in ROOT_ASSETS or len(parts) == 1 and name.endswith(".py")):
                raise UpdateError("更新包包含未知文件。")
            files.add(name)
            output = dest.joinpath(*parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            with package.open(info) as src, output.open("xb") as handle:
                shutil.copyfileobj(src, handle, 256 * 1024)
        if not REQUIRED <= files:
            raise UpdateError("更新包缺少应用文件。")


@contextmanager
def update_lock(state, *, create=True):
    """OS-owned byte/file lock, automatically released on process exit."""
    with (state / "update.lock").open("a+b" if create else "r+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                    raise
                yield False
                return
        else:
            import fcntl
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
        yield True


def atomic_text(path, contents):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(contents)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            tmp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def normalize_proxy_url(value):
    invalid = "请输入 HTTP 代理地址，例如 http://127.0.0.1:7890，地址中请勿包含账号、密码或路径。"
    if not isinstance(value, str) or len(value) > 512:
        raise ValueError(invalid)
    value = value.strip(" ")
    if not value:
        return ""
    address = re.fullmatch(r"(?i:http://)?(\[[0-9a-fA-F:.]+\]|[\w.-]+)(?::([0-9]{1,5}))?/?", value)
    if not address:
        raise ValueError(invalid)
    host, port = address.groups()
    try:
        if host.startswith("["):
            host = f"[{IPv6Address(host[1:-1])}]"
        else:
            host = host.encode("idna").decode("ascii").lower()
            label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
            if len(host.rstrip(".")) > 253 or not all(re.fullmatch(label, part) for part in host.removesuffix(".").split(".")):
                raise ValueError
    except ValueError:
        raise ValueError(invalid) from None
    if port is not None and not 1 <= int(port) <= 65535:
        raise ValueError(invalid)
    return "http://" + host + (f":{int(port)}" if port is not None else "")


def get_update_proxy(root):
    path = Path(root) / ".journal-updates" / "proxy.json"
    try:
        return normalize_proxy_url(json.loads(path.read_text(encoding="utf-8"))["url"])
    except FileNotFoundError:
        return ""
    except (ValueError, KeyError, TypeError):
        raise ValueError("更新代理配置无效，请在设置中重新保存。") from None


def set_update_proxy(root, value):
    url = normalize_proxy_url(value)
    state = Path(root) / ".journal-updates"
    state.mkdir(exist_ok=True)
    atomic_text(state / "proxy.json", json.dumps({"url": url}))
    return url


def installed_build(root):
    install = json.loads((root / "journal-install.json").read_text(encoding="utf-8"))
    base = install["build"]
    if type(base) is not int or base < 0 or install.get("edition") not in {"lite", "offline"}:
        raise UpdateError("安装版本资料无效。")
    return base


def parse_build(text):
    if not re.fullmatch(r"[1-9][0-9]{0,17}", text):
        raise UpdateError("本机更新版本记录无效。")
    return int(text)


def active_build(state, base):
    current = state / "current"
    if not current.exists():
        return base
    return max(base, parse_build(current.read_text(encoding="ascii").strip()))


def saved_check(state):
    try:
        status = json.loads((state / "status.json").read_text(encoding="utf-8"))
        if status.get("status") == "busy":
            # Ignore an interrupted check once its process no longer owns the lock.
            with update_lock(state, create=False) as available:
                if available:
                    return {}
        return status
    except FileNotFoundError:
        return {}


def get_update_status(root, running_directory, *, last_check=None):
    """Read the running service version and staged update without contacting the channel."""
    result = {"enabled": True, "running": 0, "pending": None, "status": "idle"}
    try:
        root = Path(root).resolve()
        folder = Path(running_directory).resolve()
        state = root / ".journal-updates"
        base = installed_build(root)
        if folder == root:
            result["running"] = base
        elif folder.parent == (state / "versions").resolve() and folder.is_dir():
            result["running"] = parse_build(folder.name)
        else:
            raise UpdateError("无法识别当前程序版本。")
        active = active_build(state, base)
        if active > result["running"]:
            if not (state / "versions" / str(active) / "server.py").is_file():
                raise UpdateError("已暂存的版本文件不完整。")
            result.update(status="ready", pending=active)
        status = saved_check(state) if last_check is None else last_check
        if status.get("status") == "error":
            message = status.get("message")
            if not isinstance(message, str) or len(message) > 200 or not message.isprintable():
                message = "上次更新检查失败。"
            result.update(status="error", message=message)
        elif status.get("status") == "busy":
            result["status"] = "busy"
        elif status.get("status") in {"current", "ready"} and result["pending"] is None:
            result["status"] = "current"
    except UpdateError as exc:
        result.update(status="error", message=str(exc))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        result.update(status="error", message="无法读取本机更新状态。")
    return result


def staged_update(root, state):
    base = installed_build(root)
    active = active_build(state, base)
    try:
        address = get_update_proxy(root)
    except ValueError as exc:
        raise UpdateError(str(exc)) from exc
    opener = build_opener(UpdateProxy(address) if address else ProxyHandler(), GitHubRedirect())
    token = github_token()
    build, assets = release_info(token, opener)
    if build < active or build == active and (active == base or (state / "versions" / str(active)).is_dir()):
        return {"status": "current", "build": active}
    asset_id, size, digest = update_asset(assets)
    versions = state / "versions"
    versions.mkdir(exist_ok=True)
    dest = versions / str(build)
    if dest.exists():
        # A previous process may have exited after moving a complete version but before activation.
        receipt = dest / ".archive-sha256"
        if not receipt.is_file() or receipt.read_text(encoding="ascii") != digest:
            raise UpdateError("已有的版本目录与发布记录不一致。")
    else:
        with tempfile.TemporaryDirectory(dir=state, prefix="stage-") as folder:
            work = Path(folder)
            download_asset(work / "app.zip", asset_id, size, digest, token, opener)
            app = work / "app"
            app.mkdir()
            unpack_app(work / "app.zip", app)
            (app / ".archive-sha256").write_text(digest, encoding="ascii")
            app.rename(dest)
    atomic_text(state / "current", str(build) + "\n")
    return {"status": "ready", "build": build}


def check_for_update(root):
    """Check once, staging changes only for a future launch. Safe to run in the background."""
    root = Path(root)
    state = root / ".journal-updates"
    try:
        state.mkdir(exist_ok=True)
        with update_lock(state) as acquired:
            if not acquired:
                return {"status": "busy"}
            try:
                atomic_text(state / "status.json", '{"status":"busy"}')
                result = staged_update(root, state)
            except HTTPError as exc:
                if exc.code in {401, 403, 404}:
                    message = "未能读取正式版本。请检查 GitHub 仓库读取权限和已登录的 Git 凭据，或配置 WORKJOURNAL_UPDATE_TOKEN。"
                else:
                    message = f"GitHub 暂时不可用（HTTP {exc.code}）。"
                result = {"status": "error", "message": message}
            except UpdateError as exc:
                result = {"status": "error", "message": str(exc)}
            except (URLError, TimeoutError, ConnectionError):
                result = {"status": "error", "message": "无法连接更新服务，请检查网络和更新代理设置后重试。"}
            except Exception:
                # Corrupt archives, interrupted HTTP reads and disk failures must leave the running app usable.
                result = {"status": "error", "message": "无法验证或保存更新，请检查安装目录和可用磁盘空间。"}
            result["checked_at"] = datetime.now(timezone.utc).isoformat()
            try:
                atomic_text(state / "status.json", json.dumps(result, ensure_ascii=False))
            except OSError:
                pass
            return result
    except OSError:
        return {"status": "error", "message": "安装目录不可写，无法暂存更新。"}
