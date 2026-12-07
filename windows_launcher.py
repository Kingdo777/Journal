"""Select one immutable Windows application build for the lifetime of a journal session."""
from contextlib import contextmanager
import ctypes
import hashlib
import json
import mmap
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
from threading import Thread
import time


def selected_build(root, base, edition):
    updates = root / ".journal-updates"
    try:
        raw = (updates / "current").read_text(encoding="ascii").strip()
        if not raw.isascii() or not raw.isdecimal() or raw.startswith("0") or len(raw) > 18:
            return base
        candidate = int(raw)
        app = updates / "versions" / str(candidate)
        required = ("server.py", "windows_host.py", "web/index.html", f"WorkJournal-{edition}.exe")
        if candidate > base and all((app / name).is_file() for name in required):
            return candidate
    except (OSError, UnicodeError):
        pass
    return base


@contextmanager
def release_session(root):
    """The shared mapping vanishes after the last launcher and server have exited."""
    from windows_kernel import lifecycle_lock

    # The broker can inherit an 8.3 path while the bootstrap and restart waiter see its long name.
    root = Path(root).resolve()
    install = json.loads((root / "journal-install.json").read_text(encoding="utf-8"))
    base, edition = install["build"], install["edition"]
    if type(base) is not int or not 0 <= base <= 10**18 or edition not in {"offline", "lite"}:
        raise ValueError("安装包的版本信息无效。")
    key = "Local\\WorkJournal-Version-" + hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()
    with mmap.mmap(-1, 8, tagname=key) as session:
        with lifecycle_lock(key):
            encoded, = struct.unpack("<Q", session[:])
            if encoded == 0:
                build = selected_build(root, base, edition)
                session[:] = struct.pack("<Q", build + 1)
            else:
                build = encoded - 1
        app = root if build == base else root / ".journal-updates" / "versions" / str(build)
        yield app, edition


def start_update_checks(root):
    def check_regularly():
        from journal_update import check_for_update
        while True:
            check_for_update(root)
            time.sleep(6 * 60 * 60)

    Thread(target=check_regularly, daemon=True).start()


def use_release_modules(root, app):
    # Embedded Python adds the install root through its python._pth file. An
    # updated release must not pick up an old or removed module from that path.
    # TEMP and sys.path can use an 8.3 alias for the same Windows directory.
    sys.path[:] = [str(app)] + [path for path in sys.path if Path(path).resolve() not in (root, app)]
    if app != root:
        for name in ("windows_launcher", "windows_kernel"):
            loaded = sys.modules.get(name)
            if loaded is not None and Path(loaded.__file__).resolve().parent == root:
                del sys.modules[name]


def launch(root, mode, args):
    with release_session(root) as (app, edition):
        os.environ["WORKJOURNAL_INSTALL_ROOT"] = str(root)
        use_release_modules(root, app)
        if mode == "gui":
            executable = app / ("WorkJournal.exe" if app == root else f"WorkJournal-{edition}.exe")
            env = {**os.environ, "WORKJOURNAL_GUI_SELECTED": "1"}
            return subprocess.call([str(executable), *args], env=env, cwd=app)
        if mode == "website":
            script = app / "windows_host.py"
            args = ["website", *args]
        elif mode == "server":
            script = app / "server.py"
        else:
            raise ValueError("未知的启动模式")
        sys.argv = [str(script), *args]
        runpy.run_path(str(script), run_name="__main__")
        return 0


if __name__ == "__main__":
    mode = sys.argv[1]
    try:
        sys.exit(launch(Path(__file__).resolve().parent, mode, sys.argv[2:]))
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        if mode != "gui":
            raise
        ctypes.windll.user32.MessageBoxW(None, "工作手记无法启动：" + str(error), "工作手记", 0x10)
        sys.exit(1)
