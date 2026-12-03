"""Share one Windows HTTP service between the console and desktop windows."""
import argparse
import base64
from contextlib import ExitStack
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import webbrowser

# The portable python._pth normally searches the base install. Always import
# app modules beside this exact host, including in the detached service process.
sys.path.insert(0, str(Path(__file__).resolve().parent))
if os.environ.get("WORKJOURNAL_INSTALL_ROOT"):
    from windows_launcher import use_release_modules
    use_release_modules(Path(os.environ["WORKJOURNAL_INSTALL_ROOT"]), Path(__file__).resolve().parent)
import server
from windows_kernel import (SYNCHRONIZE, WAIT_TIMEOUT, create_event, event_exists, handle,
                            lifecycle_lock, open_process, wait)


def service_key(data):
    identity = os.path.normcase(str(data.resolve())) + "|" + str(server.PORT)
    return "Local\\WorkJournal-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()


def address():
    return f"http://127.0.0.1:{server.PORT}/"


def existing_website():
    # Only the default desktop window may attach to an independently started site.
    # Use the loopback connection directly, without following proxies or redirects.
    connection = HTTPConnection("127.0.0.1", server.PORT, timeout=1.5)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            return False
        status = json.loads(response.read(4096))
        return isinstance(status, dict) and status.get("app") == "work-journal" and status.get("version") == "1.0"
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()


def serve(data, key):
    server.DATA = data
    with ExitStack() as resources:
        install = os.environ.get("WORKJOURNAL_INSTALL_ROOT")
        if install:
            # The service can briefly outlive the last GUI or console client.
            from windows_launcher import release_session, start_update_checks
            resources.enter_context(release_session(Path(install)))
        httpd = resources.enter_context(server.running_server())
        if install:
            start_update_checks(Path(install))
        resources.enter_context(handle(create_event(None, True, False, key + "-ready")))
        # The launching client only reads our startup result, then disconnects.
        print("READY", flush=True)
        httpd.timeout = 0.4
        while True:
            httpd.handle_request()
            if not event_exists(key + "-client"):
                with lifecycle_lock(key):
                    if not event_exists(key + "-client"):
                        # Release the port and readiness handle together before a new launch.
                        resources.close()
                        return


def start_service(data):
    runtime = Path(sys.executable).with_name("pythonw.exe")
    command = [str(runtime), "-B", str(Path(__file__).resolve()), "serve", "--data-dir", str(data)]
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    with child.stdout:
        line = child.stdout.readline().decode("utf-8", errors="replace").strip()
    if line != "READY":
        raise RuntimeError(line.removeprefix("ERROR ") or "本地服务启动失败。")


def desktop_update_message(install):
    from journal_update import check_for_update, get_update_status
    check = check_for_update(install)
    view = get_update_status(install, server.ROOT, last_check=check)
    if view["status"] == "error":
        return view["message"]
    if view["status"] == "busy":
        return "正在后台检查桌面更新。"
    if view["pending"]:
        return f"桌面版本 {view['pending']} 已就绪，关闭所有工作手记窗口后重新打开即可更新。"
    return "桌面应用已是最新版本。"


def desktop_update_command(install, line):
    from journal_update import get_update_proxy, set_update_proxy

    if line == b"CHECK":
        return "UPDATE " + desktop_update_message(install)
    try:
        if line == b"GETPROXY":
            return "PROXY " + get_update_proxy(install)
        if line.startswith(b"SETPROXY "):
            address = base64.b64decode(line[9:], validate=True).decode("utf-8")
            return "PROXY " + set_update_proxy(install, address)
    except ValueError:
        if line == b"GETPROXY":
            return "ERROR 已保存的更新代理地址无效，请重新设置。"
        return "ERROR 请输入有效的 HTTP 代理地址，例如 http://127.0.0.1:7890。留空可使用系统代理。"
    except OSError:
        return "ERROR 无法读写更新代理设置，请检查安装目录的权限。"
    return "ERROR 无法识别桌面更新命令。"


def run_client(data, *, desktop_parent=None, browser=False, reuse_website=False, update_control=False):
    key = service_key(data)
    with ExitStack() as resources:
        resources.enter_context(handle(create_event(None, True, False, key + "-client")))
        if desktop_parent is not None:
            parent = resources.enter_context(handle(open_process(SYNCHRONIZE, False, desktop_parent)))
        external = False
        with lifecycle_lock(key):
            if not event_exists(key + "-ready"):
                external = reuse_website and existing_website()
                if not external:
                    start_service(data)
        install = server.update_install_root() if external else None
        if install:
            # Independent websites (including Docker) do not check for desktop updates.
            from windows_launcher import start_update_checks
            start_update_checks(install)
        closed = Event()
        if desktop_parent is not None:
            native_updates = update_control and install and (install / "journal-install.json").is_file()
            def read_until_closed():
                try:
                    if native_updates:
                        for line in sys.stdin.buffer:
                            print(desktop_update_command(install, line.rstrip(b"\r\n")), flush=True)
                    else:
                        sys.stdin.buffer.read()
                finally:
                    closed.set()
            print(("EXTERNAL " if native_updates else "READY ") + address(), flush=True)
            Thread(target=read_until_closed, daemon=True).start()
        else:
            print(f"本机访问  {address()}\n数据目录  {data}\n按 Ctrl+C 停止网站模式。", flush=True)
            if browser:
                webbrowser.open(address())
        while not closed.wait(3 if external else 0.4):
            if desktop_parent is not None and wait(parent, 0) != WAIT_TIMEOUT:
                break
            if not (existing_website() if external else event_exists(key + "-ready")):
                raise RuntimeError("工作手记后台服务已退出。")


def main():
    mode = sys.argv.pop(1)
    if mode == "website":
        server.main(website_launcher=lambda data, browser: run_client(data, browser=browser))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path)
    if mode == "desktop":
        parser.add_argument("--parent", type=int, required=True)
        parser.add_argument("--update-control", action="store_true")
    elif mode != "serve":
        parser.error("未知的启动模式")
    args = parser.parse_args()
    override = args.data_dir or os.environ.get("WORKLOG_DATA_DIR")
    data = server.data_directory(server.ROOT, override)
    if mode == "serve":
        serve(data, service_key(data))
    else:
        run_client(data, desktop_parent=args.parent, reuse_website=not override, update_control=args.update_control)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, SystemExit) as error:
        if isinstance(error, SystemExit) and isinstance(error.code, (int, type(None))):
            raise
        print("ERROR " + str(error), flush=True)
        sys.exit(1)
