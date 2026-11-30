"""Build an offline Windows x64 package with the running CPython distribution."""
import argparse
import io
from pathlib import Path
import struct
import sys
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


def build(target):
    root = Path(__file__).resolve().parent
    python = Path(sys.base_prefix)
    version = f"{sys.version_info.major}{sys.version_info.minor}"
    lib = python / "Lib"
    if sys.platform != "win32" or struct.calcsize("P") != 8 or not lib.is_dir():
        raise SystemExit("Use a full Windows x64 CPython installation to build.")
    excluded = {"__pycache__", "test", "tests", "site-packages", "tkinter", "idlelib", "ensurepip",
                "turtledemo", "venv", "lib2to3", "curses", "__phello__"}
    pure = io.BytesIO()
    with ZipFile(pure, "w", ZIP_DEFLATED) as std:
        for path in sorted(lib.rglob("*.py")):
            rel = path.relative_to(lib)
            if not set(rel.parts) & excluded:
                std.write(path, rel.as_posix())
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "w", ZIP_DEFLATED) as output:
        for path in sorted(root.iterdir()):
            if path.is_file() and path.name != "sample.py" and path.suffix in {".py", ".ps1", ".md", ".txt", ".cmd"}:
                if path.suffix == ".cmd":
                    output.writestr(path.name, path.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
                else:
                    output.write(path, path.name)
        for folder in ("web", "tests", "skills/work-journal"):
            for path in sorted((root / folder).rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    output.write(path, path.relative_to(root).as_posix())
        for name in ("python.exe", "pythonw.exe", "python3.dll", f"python{version}.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
            output.write(python / name, "runtime/" + name)
        output.writestr(f"runtime/python{version}.zip", pure.getvalue(), compress_type=ZIP_STORED)
        output.writestr(f"runtime/python{version}._pth", f"python{version}.zip\nDLLs\n.\n..\n")
        for path in sorted((python / "DLLs").iterdir()):
            if path.suffix.lower() in {".dll", ".pyd"} and not path.name.startswith(("_test", "_ctypes_test", "_tkinter", "tcl", "tk86")):
                output.write(path, "runtime/DLLs/" + path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output.resolve())
