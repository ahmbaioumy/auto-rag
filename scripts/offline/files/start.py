"""Starts (or stops: argument "stop") the copied Auto-RAG folder for the signed-in person. No administrator rights, no
fixed path: everything is found from where this file lies. The app itself listens on 127.0.0.1 only.

Taken from scripts/web/start_auto_rag.cmd (one start at a time, only our own process is stopped). Settings and texts:
start.json beside this file. AUTORAG_QUIET=1: no browser, no setup-code window, never waits for Enter.
"""
from __future__ import annotations

import hashlib
import json
import msvcrt
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

APP = Path(__file__).resolve().parent
HOME = APP.parent
PYTHON = Path(sys.executable)
sys.path.insert(0, str(APP))

_FILE = json.loads((APP / "start.json").read_text(encoding="utf-8"))
QUIET = bool(os.environ.get("AUTORAG_QUIET"))


def value(key: str):
    return _FILE["settings"][key]["default"]


def say(key: str, **values) -> None:
    print(_FILE["strings"][key].format(**values), flush=True)


def fail(key: str, **values):
    print()
    say(key, **values)
    if not QUIET:
        input(_FILE["strings"]["close"])
    sys.exit(1)


def check_files(data: Path) -> None:
    """Every start: every file of the package is there with its size. First start of this copy: also its content."""
    try:
        listed = json.loads((APP / "files.sha256.json").read_text(encoding="utf-8"))
        files, version = listed["files"], listed["version"]
    except (OSError, ValueError, KeyError):
        fail("list_missing")
    mark = data / value("checked_record")
    here = f"{version} {HOME}"
    deep = not mark.is_file() or mark.read_text(encoding="utf-8") != here
    if deep:
        say("checking")
    for name, (size, digest) in files.items():
        path = HOME / name
        try:
            if path.stat().st_size != size:
                fail("missing", file=path)
            if deep:
                with path.open("rb") as handle:
                    if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                        fail("missing", file=path)
        except OSError:
            fail("missing", file=path)
    if deep:
        mark.write_text(here, encoding="utf-8")


def running(state: Path):
    """The process this file started earlier, only if it is still the very same one."""
    import psutil

    try:
        kept = json.loads(state.read_text(encoding="utf-8"))
        proc = psutil.Process(kept["pid"])
        if abs(proc.create_time() - kept["created"]) < 1:
            return proc
    except (OSError, ValueError, KeyError, psutil.Error):
        pass
    return None


def stop(state: Path) -> None:
    import psutil

    proc = running(state)
    limit = value("stop_limit_seconds")
    if proc is None:
        say("not_running")
    else:
        family = [proc, *proc.children(recursive=True)]
        # "close the window" signal, sent from a helper that joins the app's hidden console
        helper = ("import ctypes,sys; k=ctypes.windll.kernel32; p=int(sys.argv[1]); k.FreeConsole(); "
                  "k.AttachConsole(p) and k.GenerateConsoleCtrlEvent(1, p)")
        subprocess.run([str(PYTHON), "-I", "-B", "-c", helper, str(proc.pid)], timeout=limit)
        _, alive = psutil.wait_procs(family, timeout=limit)
        for one in alive:
            one.kill()
        if psutil.wait_procs(alive, timeout=limit)[1]:
            fail("stuck")
        say("stopped")
    state.unlink(missing_ok=True)


def use_packed_models(settings: Path, svc) -> None:
    """The app's model page lists one folder. Until the admin chooses another, it is the models folder of this copy."""
    record = settings.with_name(str(svc.engine_setting("w2.ai", "folder_file_name") or "model-folder.json"))
    packed = APP / "autorag_staging" / "models"
    try:
        kept = Path(json.loads(record.read_text(encoding="utf-8"))["model_folder"])
        if kept.is_dir():
            return
    except (OSError, ValueError, KeyError, TypeError):
        pass
    record.write_text(json.dumps({"model_folder": str(packed)}), encoding="utf-8")


def page_answers(url: str) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(url + "/login", timeout=value("page_wait_seconds"))
    except urllib.error.HTTPError:
        pass
    except OSError:
        return False
    return True


def main(arguments: list[str]) -> None:
    say("wait")
    if not os.environ.get("LOCALAPPDATA"):
        fail("no_profile")
    import yaml  # noqa: F401 - a package that is not there is named by check_files first

    from autorag.engine.config import ConfigService
    from autorag import app_main

    root = app_main.app_root(ConfigService())
    root.mkdir(parents=True, exist_ok=True)
    state = root / value("data_record")
    if arguments == ["stop"]:
        stop(state)
        if not QUIET:
            time.sleep(value("close_window_seconds"))
        return
    check_files(root)
    settings = app_main.settings_path(None, ConfigService())
    try:
        if not settings.exists():
            app_main.write_default_settings(ConfigService(), settings)
        cfg = ConfigService(user_config_path=settings).load()
    except Exception as exc:  # noqa: BLE001 - the app's own start names the line; here a plain sentence
        fail("settings", file=settings, kind=type(exc).__name__)
    use_packed_models(settings, ConfigService())
    port = int(cfg.get("network.engine_port"))
    url = f"http://127.0.0.1:{port}"
    log_path = root / value("log_file")

    import psutil

    with (root / "start.lock").open("a") as lock:  # one start at a time: a quick second double click waits here
        while True:
            try:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(0.3)
        proc = running(state)
        if proc is None:
            with socket.socket() as probe:
                probe.settimeout(value("page_wait_seconds"))
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    fail("port", url=url)
            hidden = subprocess.STARTUPINFO()
            hidden.dwFlags, hidden.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 0
            environment = dict(os.environ, PYTHONPATH=str(APP), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                               PYTHONUNBUFFERED="1", PYTHONUTF8="1")
            environment.pop("PYTHONHOME", None)
            with log_path.open("ab") as log:
                # started IN the Python folder: the model server finds the C runtime there on a PC that has none
                began = subprocess.Popen([str(PYTHON), "-B", "-m", "autorag.app_main"], cwd=PYTHON.parent, env=environment,
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, startupinfo=hidden,
                                         creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP)
            proc = psutil.Process(began.pid)
            state.write_text(json.dumps({"pid": proc.pid, "created": proc.create_time()}), encoding="utf-8")
            say("starting")
        else:
            say("running")

    since = time.monotonic()
    while not page_answers(url):
        if not proc.is_running():
            state.unlink(missing_ok=True)
            fail("failed", file=log_path)
        if time.monotonic() - since > value("start_limit_seconds"):
            stop(state)
            fail("late", file=log_path)
        time.sleep(0.3)
    say("ready", seconds=round(time.monotonic() - since), url=url)
    token = root / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    if not QUIET:
        if token.exists():  # first start only: the page asks for the setup code in this file
            subprocess.Popen(["notepad.exe", str(token)], creationflags=subprocess.DETACHED_PROCESS)
        if not webbrowser.open(url + "/"):
            say("browser", url=url)
            input(_FILE["strings"]["close"])
        time.sleep(value("close_window_seconds"))


main(sys.argv[1:])
