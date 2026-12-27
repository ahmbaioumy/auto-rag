"""Start and stop only the Auto-RAG process recorded in the current user's data folder."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import psutil
import yaml

from autorag.engine.config import ConfigService
from autorag.app_main import settings_path, settings_service


def _settings() -> dict:
    path = Path(__file__).resolve().parents[1] / "config" / "package_defaults.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {group: {name: item["default"] for name, item in values.items()} for group, values in document.items()}


def _runtime() -> tuple[Path, Path, dict, str, int, ConfigService]:
    package = Path(__file__).resolve().parents[2]
    defaults = _settings()
    data_root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / str(ConfigService().engine_setting("app_main", "app_folder"))
    data_root.mkdir(parents=True, exist_ok=True)
    config_service = settings_service(settings_path(None, ConfigService()))
    config = config_service.load()
    host = str(config.get("network.engine_host"))
    port = int(config.get("network.engine_port"))
    return package, data_root, defaults, host, port, config_service


def _state_path(data_root: Path, defaults: dict) -> Path:
    return data_root / defaults["launcher"]["state_file"]


def _message(defaults: dict, key: str, **values: str) -> str:
    return defaults["strings"][key].format(**values)


def _python_module_command(package: Path, defaults: dict, module: str) -> list[str]:
    executable = package / defaults["package"]["runtime_folder"] / defaults["package"]["python_executable"]
    return [str(executable), *defaults["launcher"]["python_flags"], "-m", module]


def packaged_command(package: Path, defaults: dict, action: str) -> list[str]:
    return [*_python_module_command(package, defaults, defaults["launcher"]["launcher_module"]), action]


def _read_state(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _owned_process(state: dict | None, package: Path, defaults: dict) -> psutil.Process | None:
    if not state:
        return None
    try:
        process = psutil.Process(int(state["pid"]))
        if abs(process.create_time() - float(state["created"])) > defaults["launcher"]["pid_creation_tolerance_seconds"]:
            return None
        if Path(process.exe()).resolve() != (package / defaults["package"]["runtime_folder"] / defaults["package"]["python_executable"]).resolve():
            return None
        command = process.cmdline()
        if "-m" not in command or defaults["launcher"]["application_module"] not in command or Path(process.cwd()).resolve() != package:
            return None
        return process
    except (KeyError, OSError, psutil.Error, TypeError, ValueError):
        return None


def _open_running(host: str, port: int, defaults: dict) -> bool:
    url = f"http://{host}:{port}{defaults['launcher']['health_path']}"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # own page on this PC: never through a proxy
        with opener.open(url, timeout=defaults["launcher"]["poll_interval_seconds"]):
            webbrowser.open(url)
            return True
    except (OSError, urllib.error.URLError, ValueError):
        return False


def _available_port(host: str, port: int, defaults: dict, config_service: ConfigService) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind((host, port))
            return port
        except OSError:
            listener.bind((host, defaults["launcher"]["ephemeral_port"]))
            selected = int(listener.getsockname()[1])
    config_service.save({"network": {"engine_port": selected}})
    return selected


def start() -> int:
    package, data_root, defaults, host, port, config_service = _runtime()
    state_path = _state_path(data_root, defaults)
    process = _owned_process(_read_state(state_path), package, defaults)
    if process is not None and _open_running(host, port, defaults):
        return 0
    if process is not None:
        raise RuntimeError(_message(defaults, "startup_unresponsive"))
    port = _available_port(host, port, defaults, config_service)
    state_path.unlink(missing_ok=True)
    model_folder = data_root / str(ConfigService().engine_setting("app_model", "model_folder"))
    model_folder.mkdir(exist_ok=True)  # where READ ME FIRST tells the admin to put the model file
    log_path = data_root / defaults["launcher"]["log_file"]
    environment = os.environ.copy()
    environment["LOCALAPPDATA"] = str(data_root.parent)
    with log_path.open("ab") as log:
        child = subprocess.Popen(
            _python_module_command(package, defaults, defaults["launcher"]["application_module"]),
            cwd=package,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    state_path.write_text(json.dumps({"pid": child.pid, "created": psutil.Process(child.pid).create_time(), "port": port}), encoding="utf-8")
    deadline = time.monotonic() + defaults["launcher"]["start_wait_seconds"]
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(_message(defaults, "startup_stopped", log_path=str(log_path)))
        if _open_running(host, port, defaults):
            return 0
        time.sleep(defaults["launcher"]["poll_interval_seconds"])
    raise RuntimeError(_message(defaults, "startup_timeout", log_path=str(log_path)))


# Windows sends Ctrl+Break only inside one console: a helper without a window joins the app's hidden console and sends it there
_BREAK = ("import ctypes,sys;k=ctypes.windll.kernel32;k.FreeConsole();p=int(sys.argv[1]);"
          "sys.exit(0 if k.AttachConsole(p) and k.GenerateConsoleCtrlEvent(1,p) else 1)")


def _ask_to_close(process: psutil.Process) -> None:
    if os.name == "nt":
        subprocess.run([sys.executable, "-E", "-s", "-c", _BREAK, str(process.pid)], check=False,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        process.send_signal(signal.SIGINT)


def stop() -> int:
    package, data_root, defaults, _host, _port, _config_service = _runtime()
    state_path = _state_path(data_root, defaults)
    process = _owned_process(_read_state(state_path), package, defaults)
    if process is None:
        state_path.unlink(missing_ok=True)
        return 0
    try:
        _ask_to_close(process)
        process.wait(timeout=defaults["launcher"]["stop_wait_seconds"])
    except psutil.TimeoutExpired as exc:
        raise RuntimeError(_message(defaults, "stop_timeout")) from exc
    state_path.unlink(missing_ok=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        defaults = _settings()
        if arguments == [defaults["launcher"]["start_action"]]:
            return start()
        if arguments == [defaults["launcher"]["stop_action"]]:
            return stop()
        raise RuntimeError(_message(defaults, "command_usage"))
    except (OSError, RuntimeError, psutil.Error) as exc:
        print(_message(_settings(), "message_prefix") + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
