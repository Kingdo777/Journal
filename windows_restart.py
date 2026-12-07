"""Hand a running desktop window over to an updated portable Windows build."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if __name__ == "__main__":
    # The embedded interpreter's ._pth includes the base install, not the staged app.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from windows_kernel import create_event, event_exists, handle, lifecycle_lock
from windows_launcher import release_session, selected_build


def _key(root):
    install = os.path.normcase(str(Path(root).resolve()))
    return "Local\\WorkJournal-Restart-" + hashlib.sha256(install.encode()).hexdigest()


def website_session(root):
    """A packaged website console intentionally keeps its selected build running."""
    return handle(create_event(None, True, False, _key(root) + "-website"))


def website_is_running(root):
    return event_exists(_key(root) + "-website")


def pending_restart(root, app):
    root, app = Path(root).resolve(), Path(app).resolve()
    try:
        install = json.loads((root / "journal-install.json").read_text(encoding="utf-8"))
        base, edition = install["build"], install["edition"]
        if type(base) is not int or not 0 <= base <= 10**18 or edition not in {"lite", "offline"}:
            return None
        if app == root:
            running = base
        elif app.parent == root / ".journal-updates" / "versions" and app.name.isascii() and app.name.isdecimal():
            running = int(app.name)
        else:
            return None
        target = selected_build(root, base, edition)
        if target > running and not website_is_running(root):
            return target
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        return None
    return None


def request_restart(root, app, data_override=None):
    """Start a waiter before the window releases its lease; the caller then closes that window."""
    root = Path(root).resolve()
    target = pending_restart(root, app)
    if target is None:
        raise ValueError("暂时无法重启，请检查新版是否就绪，以及网站模式的启动终端是否已关闭。")
    args = [str(Path(sys.executable).with_name("pythonw.exe")), "-B", str(Path(__file__).resolve()),
            str(root), str(target)]
    if data_override is not None:
        args.extend(["--data-dir", str(Path(data_override).resolve())])
    env = os.environ.copy()
    env.pop("WORKJOURNAL_GUI_SELECTED", None)
    child = subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    with child.stdout:
        if child.stdout.readline().strip() != b"READY":
            raise RuntimeError("无法启动更新重启程序，请重试。")
    return target


def _wait_and_launch(root, base, target, command):
    key = _key(root)
    started = time.monotonic()
    while True:
        # Only one waiter probes at a time, so waiting windows cannot indefinitely
        # keep an old mapping alive by simultaneously opening it to check its value.
        with lifecycle_lock(key):
            with release_session(root) as (app, edition):
                # If a staged update was removed while another window was open,
                # give the user their window back on the available version.
                if (app != root and int(app.name) >= target) or selected_build(root, base, edition) < target:
                    subprocess.Popen(command, cwd=root,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
                    return
        time.sleep(0.4 if time.monotonic() - started < 10 else 2)


if __name__ == "__main__":
    import ctypes

    root = Path(sys.argv[1]).resolve()
    target = int(sys.argv[2])
    runtime = Path(sys.executable).with_name("pythonw.exe")
    bootstrap = root / "windows_launcher.py"
    if not runtime.is_file() or not bootstrap.is_file():
        sys.exit(1)
    base = json.loads((root / "journal-install.json").read_text(encoding="utf-8"))["build"]
    command = [str(runtime), "-B", str(bootstrap), "gui", *sys.argv[3:]]
    print("READY", flush=True)
    try:
        _wait_and_launch(root, base, target, command)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        ctypes.windll.user32.MessageBoxW(None, "自动重启失败，请重新打开工作手记。\n" + str(error), "工作手记", 0x10)
