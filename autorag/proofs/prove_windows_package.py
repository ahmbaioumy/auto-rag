"""Build, extract to a spaced path, and drive the packaged app through first admin and real SQLite questions on Windows CI."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile

import psutil
import yaml

from autorag.engine.config import ConfigService
from autorag.packaging.build_windows import build_release
from autorag.packaging.launcher import packaged_command


def _settings(checkout: Path) -> dict:
    document = yaml.safe_load((checkout / "autorag" / "config" / "package_defaults.yaml").read_text(encoding="utf-8"))
    return {group: {name: item["default"] for name, item in values.items()} for group, values in document.items()}


class PackagedProcess:
    def __init__(self, root: Path, data_root: Path, settings: dict) -> None:
        self.root, self.data_root, self.settings = root, data_root, settings
        self.proc: psutil.Process | None = None
        self.url = ""

    @property
    def state_path(self) -> Path:
        return self.data_root / self.settings["launcher"]["state_file"]

    def _state(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def start(self) -> float:
        began = time.monotonic()
        result = subprocess.run(
            packaged_command(self.root, self.settings, self.settings["launcher"]["start_action"]), cwd=self.root, check=False
        )
        if result.returncode:
            raise RuntimeError("the packaged start command failed")
        state = self._state()
        self.proc = psutil.Process(int(state["pid"]))
        self.url = f"http://127.0.0.1:{state['port']}{self.settings['launcher']['health_path']}"
        return time.monotonic() - began

    def stop(self) -> None:
        state = self._state() if self.state_path.exists() else None
        result = subprocess.run(
            packaged_command(self.root, self.settings, self.settings["launcher"]["stop_action"]), cwd=self.root, check=False
        )
        if result.returncode:
            raise RuntimeError("the packaged stop command failed")
        if state:
            process = psutil.Process(int(state["pid"]))
            process.wait(timeout=self.settings["launcher"]["stop_wait_seconds"])
        if self.state_path.exists():
            raise AssertionError("the packaged process record remained after stop")

    def close(self, limit: float) -> float:
        if self.proc is None:
            raise RuntimeError("the packaged app has not started")
        began = time.monotonic()
        self.proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        self.proc.wait(timeout=limit)
        return time.monotonic() - began

    def kill(self) -> None:
        if self.proc is None:
            raise RuntimeError("the packaged app has not started")
        self.proc.kill()
        self.proc.wait(timeout=self.settings["launcher"]["stop_wait_seconds"])


def _load_real_start(checkout: Path):
    checkout_text = str(checkout)
    if checkout_text not in sys.path:
        sys.path.insert(0, checkout_text)
    from scripts.web import real_start

    return real_start


def prove(checkout: Path, staging: Path, output: Path, extraction: Path) -> None:
    checkout, output, extraction = Path(checkout).resolve(), Path(output).resolve(), Path(extraction).resolve()
    settings = _settings(checkout)
    if " " not in str(extraction):
        raise ValueError("the extraction target must contain a space")
    if extraction.exists():
        raise FileExistsError(extraction)
    archive = build_release(checkout, staging, output)
    extraction.mkdir(parents=True)
    with zipfile.ZipFile(archive) as package:
        members = package.namelist()
        if any(name.casefold().endswith(".gguf") for name in members):
            raise AssertionError("the model file must not be embedded")
        package.extractall(extraction)
    root = extraction / settings["package"]["folder_name"]
    inventory_path = root / settings["package"]["inventory_file"]
    inventory_lines = inventory_path.read_text(encoding="utf-8").splitlines()
    if len(inventory_lines) - 1 != len(members):
        raise AssertionError("the file licence inventory does not enumerate every package file")

    proof_root = output / settings["package"]["proof_folder"]
    if proof_root.exists():
        raise FileExistsError(proof_root)
    proof_root.mkdir()
    data_root = proof_root / settings["package"]["proof_data_folder"]
    data_root.mkdir()
    old_local_app_data = os.environ.get("LOCALAPPDATA")
    old_runner_temp = os.environ.get("RUNNER_TEMP")
    os.environ["LOCALAPPDATA"] = str(data_root)
    os.environ["RUNNER_TEMP"] = str(proof_root)
    real_start = _load_real_start(checkout)
    run = real_start.Run(proof_root)
    app: PackagedProcess | None = None
    try:
        with tempfile.TemporaryDirectory(dir=proof_root) as temporary:
            work = Path(temporary)
            database = work / "depot.sqlite"
            real_start.make_database(database)
            packs = work / "packs"
            real_start.make_pack(packs / real_start.PACK_ID)
            real_start.write_settings(real_start.pack_settings(packs))
            app_data_root = data_root / str(ConfigService().engine_setting("app_main", "app_folder"))
            app = PackagedProcess(root, app_data_root, settings)
            app.start()
            running_pid = app.proc.pid if app.proc is not None else None
            app.start()
            if app.proc is None or app.proc.pid != running_pid:
                raise AssertionError("a second start did not reuse the running packaged process")
            token_file = app_data_root / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
            passwords = {key: real_start.secrets.token_urlsafe() for key in ("admin", "first", "chosen")}
            real_start.SECRETS.extend(passwords.values())
            real_start.browse(run, app, app.url, database, token_file, passwords)
        if run.external:
            raise AssertionError(f"the browser requested non-local hosts: {run.external}")
        block_record = real_start.network_block()
        if block_record:
            raise AssertionError(f"the app network guard recorded an attempted non-local connection: {block_record}")
        if not run.questions or not all(question["equal"] for question in run.questions):
            raise AssertionError("the packaged page question answers did not all match the independent SQLite results")
        if app is not None and app.proc is not None:
            descendants = {child.pid for child in app.proc.children(recursive=True)}
            owned_pid = app.proc.pid
            app.stop()
            if psutil.pid_exists(owned_pid) or any(psutil.pid_exists(pid) for pid in descendants):
                raise AssertionError("the packaged app or one of its children remained running")
        run.write()
    finally:
        if app is not None:
            try:
                app.stop()
            except (OSError, RuntimeError, psutil.Error, ValueError):
                pass
        if old_local_app_data is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old_local_app_data
        if old_runner_temp is None:
            os.environ.pop("RUNNER_TEMP", None)
        else:
            os.environ["RUNNER_TEMP"] = old_runner_temp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extract-to", type=Path, required=True)
    options = parser.parse_args(argv)
    prove(options.checkout, options.staging, options.output, options.extract_to)
    print("PACKAGE_START_QUESTIONS_STOP_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
