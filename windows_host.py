"""Share one Windows HTTP service between the console and desktop windows."""
import argparse
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import webbrowser

import server


# Named kernel objects disappear when their last handle closes, including on a
# crash. Each launcher holds a client handle; only the serving process holds ready.
kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def function(name, result, *arguments):
    fn = getattr(kernel, name)
    fn.argtypes, fn.restype = arguments, result
    return fn


create_event = function("CreateEventW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
open_event = function("OpenEventW", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
create_mutex = function("CreateMutexW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
release_mutex = function("ReleaseMutex", wintypes.BOOL, wintypes.HANDLE)
close_handle = function("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
wait = function("WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
open_process = function("OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 258


@contextmanager
def handle(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield value
    finally:
        close_handle(value)


def event_exists(name):
    value = open_event(SYNCHRONIZE, False, name)
    if not value and ctypes.get_last_error() == 2:  # ERROR_FILE_NOT_FOUND
        return False
    with handle(value):
        return True


@contextmanager
def lifecycle_lock(key):
    with handle(create_mutex(None, False, key + "-lock")) as mutex:
        result = wait(mutex, 60000)
        if result == WAIT_TIMEOUT:
            raise TimeoutError("等待工作手记服务超时，请重试。")
        if result not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            release_mutex(mutex)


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
        httpd = resources.enter_context(server.running_server())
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


def run_client(data, *, desktop_parent=None, browser=False, reuse_website=False):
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
        closed = Event()
        if desktop_parent is not None:
            def read_until_closed():
                try:
                    sys.stdin.buffer.read()
                finally:
                    closed.set()
            Thread(target=read_until_closed, daemon=True).start()
            print("READY " + address(), flush=True)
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
    elif mode != "serve":
        parser.error("未知的启动模式")
    args = parser.parse_args()
    override = args.data_dir or os.environ.get("WORKLOG_DATA_DIR")
    data = server.data_directory(server.ROOT, override)
    if mode == "serve":
        serve(data, service_key(data))
    else:
        run_client(data, desktop_parent=args.parent, reuse_website=not override)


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
