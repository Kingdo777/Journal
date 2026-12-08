"""Build the Windows x64 desktop and website package with the running CPython."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


WEBVIEW_VERSION = "1.0.2903.40"
WEBVIEW_SHA256 = "ef128016dd1e51c59178c827ed5b8aa3322c57afa8675d930f8109505542ad74"
WEBVIEW_URL = (f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{WEBVIEW_VERSION}/"
               f"microsoft.web.webview2.{WEBVIEW_VERSION}.nupkg")
WEBVIEW_ASSETS = {
    "lib/net462/Microsoft.Web.WebView2.Core.dll": "Microsoft.Web.WebView2.Core.dll",
    "lib/net462/Microsoft.Web.WebView2.WinForms.dll": "Microsoft.Web.WebView2.WinForms.dll",
    "runtimes/win-x64/native/WebView2Loader.dll": "WebView2Loader.dll",
    "LICENSE.txt": "WebView2-LICENSE.txt",
}

FIXED_VERSION = "158.0.4370.45"
FIXED_NAME = f"Microsoft.WebView2.FixedVersionRuntime.{FIXED_VERSION}.x64"
FIXED_SHA256 = "a7d41bc8b51f5594130113c8e218742a2762fbc74c4ee4c2a4e59b9ec172aff5"


def unpack_browser(stage, cabinet):
    digest = hashlib.sha256()
    with cabinet.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != FIXED_SHA256:
        raise SystemExit(f"Expected the official {FIXED_NAME}.cab (SHA-256 {FIXED_SHA256}).")

    extracted = stage / "browser"
    extracted.mkdir()
    expand = Path(os.environ["SystemRoot"]) / "System32/expand.exe"
    subprocess.run([str(expand), str(cabinet.resolve()), "-F:*", str(extracted)], check=True,
                   stdout=subprocess.DEVNULL)
    browser = extracted / FIXED_NAME
    if not browser.is_dir():
        browser = extracted
    if not (browser / "msedgewebview2.exe").is_file():
        raise SystemExit("The extracted Fixed Version Runtime is incomplete.")
    return browser


def prepare_sdk(stage, sdk):
    if sdk:
        package = sdk.read_bytes()
    else:
        with urlopen(WEBVIEW_URL, timeout=60) as response:
            package = response.read()
    if hashlib.sha256(package).hexdigest() != WEBVIEW_SHA256:
        raise SystemExit(f"Expected the official Microsoft.Web.WebView2 {WEBVIEW_VERSION} NuGet package.")
    with ZipFile(io.BytesIO(package)) as archive:
        for source, filename in WEBVIEW_ASSETS.items():
            (stage / filename).write_bytes(archive.read(source))


def compile_desktop(root, stage, use_system_webview2, output_name):
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        raise SystemExit("Install .NET Framework 4.8 to build the desktop launcher.")
    subprocess.run([
        str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
        *(["/define:SYSTEM_WEBVIEW2"] if use_system_webview2 else []),
        f"/out:{output_name}", "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
        "/reference:Microsoft.Web.WebView2.Core.dll", "/reference:Microsoft.Web.WebView2.WinForms.dll",
        f"/win32icon:{root / 'desktop/WorkJournal.ico'}",
        f"/win32manifest:{root / 'desktop/app.manifest'}", str(root / "desktop/WorkJournal.cs"),
    ], cwd=stage, check=True)


def write_resources(archive, root, folders):
    for folder in folders:
        for path in sorted((root / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                archive.write(path, path.relative_to(root).as_posix())


def write_update(root, stage, target):
    # Both editions reuse the interpreter and browser runtime in the user's install.
    with ZipFile(target, "w", ZIP_DEFLATED) as output:
        for name in ("WorkJournal-lite.exe", "WorkJournal-offline.exe", *WEBVIEW_ASSETS.values()):
            output.write(stage / name, name)
        for path in sorted(root.glob("*.py")):
            if path.name not in {"sample.py", "build_windows.py"}:
                output.write(path, path.name)
        output.write(root / "system_prompt.txt", "system_prompt.txt")
        write_resources(output, root, ("web", "skills/work-journal"))


def write_package(root, stage, target, python, browser, build_number):
    version = f"{sys.version_info.major}{sys.version_info.minor}"
    lib = python / "Lib"
    excluded = {"__pycache__", "test", "tests", "site-packages", "tkinter", "idlelib", "ensurepip",
                "turtledemo", "venv", "lib2to3", "curses", "__phello__"}
    pure = io.BytesIO()
    with ZipFile(pure, "w", ZIP_DEFLATED) as std:
        for path in sorted(lib.rglob("*.py")):
            rel = path.relative_to(lib)
            if rel != Path("ssl.py") and not set(rel.parts) & excluded:
                std.write(path, rel.as_posix())
    with ZipFile(target, "w", ZIP_DEFLATED) as output:
        edition = "offline" if browser is not None else "lite"
        output.writestr("journal-install.json", json.dumps({"edition": edition, "build": build_number}))
        for name in ("WorkJournal.exe", *WEBVIEW_ASSETS.values()):
            output.write(stage / name, name)
        if browser is not None:
            for path in sorted(browser.rglob("*")):
                if path.is_file():
                    output.write(path, "runtime/webview2/" + path.relative_to(browser).as_posix())
        for path in sorted(root.iterdir()):
            if path.is_file() and path.name != "sample.py" and path.suffix in {".py", ".ps1", ".md", ".txt", ".cmd"}:
                if path.suffix == ".cmd":
                    output.writestr(path.name, path.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
                else:
                    output.write(path, path.name)
        write_resources(output, root, ("desktop", "web", "tests", "skills/work-journal"))
        for name in ("python.exe", "pythonw.exe", "python3.dll", f"python{version}.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
            output.write(python / name, "runtime/" + name)
        output.writestr(f"runtime/python{version}.zip", pure.getvalue(), compress_type=ZIP_STORED)
        # Some Windows runtimes load their CA policy beside ssl.py via a real filesystem path.
        output.write(lib / "ssl.py", "runtime/Lib/ssl.py")
        ca_policy = lib / "codex-rejected-cas.pem"
        if ca_policy.is_file():
            output.write(ca_policy, "runtime/Lib/" + ca_policy.name)
        output.writestr(f"runtime/python{version}._pth", f"python{version}.zip\nLib\nDLLs\n.\n..\n")
        for path in sorted((python / "DLLs").iterdir()):
            if path.suffix.lower() in {".dll", ".pyd"} and not path.name.startswith(("_test", "_ctypes_test", "_tkinter", "tcl", "tk86")):
                output.write(path, "runtime/DLLs/" + path.name)


def build(target, sdk, cabinet, update_payload=False, build_number=0):
    root = Path(__file__).resolve().parent
    python = Path(sys.base_prefix)
    if sysconfig.get_platform() != "win-amd64" or not (python / "Lib").is_dir():
        raise SystemExit("Use a full Windows x64 CPython installation to build.")
    if not (root / "windows_host.py").is_file():
        raise SystemExit("Missing windows_host.py for the Windows launchers.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        stage = Path(directory)
        prepare_sdk(stage, sdk)
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as tmp:
            archive = Path(tmp.name)
        try:
            if update_payload:
                for edition in ("lite", "offline"):
                    compile_desktop(root, stage, edition == "lite", f"WorkJournal-{edition}.exe")
                write_update(root, stage, archive)
            else:
                compile_desktop(root, stage, cabinet is None, "WorkJournal.exe")
                browser = unpack_browser(stage, cabinet) if cabinet is not None else None
                write_package(root, stage, archive, python, browser, build_number)
            archive.replace(target)
        finally:
            archive.unlink(missing_ok=True)


def build_installer(package, target, compiler=None):
    if compiler is None:
        candidates = [shutil.which("ISCC.exe")]
        for env, folder in (("ProgramFiles(x86)", "Inno Setup 6"), ("LOCALAPPDATA", "Programs/Inno Setup 6")):
            if env in os.environ:
                candidates.append(Path(os.environ[env]) / folder / "ISCC.exe")
        compiler = next((path for path in candidates if path and Path(path).is_file()), None)
    if not compiler or not Path(compiler).is_file():
        raise SystemExit("Install Inno Setup 6.7 or specify --iscc with the path to ISCC.exe.")

    script = Path(__file__).resolve().parent / "desktop/installer.iss"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as staging, tempfile.TemporaryDirectory(dir=target.parent) as output:
        payload = Path(staging)
        with ZipFile(package) as archive:
            info = json.loads(archive.read("journal-install.json"))
            number = info["build"]
            if info.get("edition") != "lite" or type(number) is not int or number < 0:
                raise SystemExit("The installer requires a lite package with a nonnegative build number.")
            archive.extractall(payload)
        subprocess.run([str(compiler), "/Qp", f"/DPayload={payload}", f"/DBuildNumber={number}",
                        f"/O{Path(output).resolve()}", f"/F{target.stem}", str(script)], check=True)
        (Path(output) / target.name).replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--webview2-sdk", type=Path, metavar="NUPKG",
                        help=f"build offline using Microsoft.Web.WebView2 {WEBVIEW_VERSION}")
    parser.add_argument("--build-number", type=int, default=0, metavar="N",
                        help="installed release build ID (GitHub Actions run ID), default 0")
    parser.add_argument("--iscc", type=Path, metavar="EXE", help="Inno Setup compiler for .exe output")
    runtime = parser.add_mutually_exclusive_group(required=True)
    runtime.add_argument("--webview2-runtime", type=Path, metavar="CAB",
                         help=f"bundle the Microsoft WebView2 Fixed Version {FIXED_VERSION} x64 cabinet")
    runtime.add_argument("--system-webview2", action="store_true",
                         help="build the smaller desktop and website package using Windows' WebView2 Runtime")
    runtime.add_argument("--update-payload", action="store_true",
                         help="build a shared app-only update for existing desktop and website installations")
    args = parser.parse_args()
    if args.build_number < 0:
        parser.error("--build-number must be nonnegative")
    target = args.output.resolve()
    if target.suffix.lower() == ".exe":
        if not args.system_webview2:
            parser.error("building the Windows installer requires --system-webview2")
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "package.zip"
            build(package, args.webview2_sdk, None, build_number=args.build_number)
            build_installer(package, target, compiler=args.iscc)
    else:
        build(target, args.webview2_sdk, args.webview2_runtime, args.update_payload, args.build_number)
