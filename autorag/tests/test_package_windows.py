"""Portable Windows package assembly contract; runs on the Windows CI builder."""
from __future__ import annotations

import tempfile
import unittest
import zipfile
import socket
from pathlib import Path
from unittest.mock import Mock

import yaml

from autorag.packaging.build_windows import build_release


class PackageWindowsTests(unittest.TestCase):
    @staticmethod
    def _checkout(root: Path) -> Path:
        checkout = root / "checkout"
        package = Path(__file__).parents[1]
        (checkout / "autorag" / "ui").mkdir(parents=True)
        (checkout / "autorag" / "app_main.py").write_text("", encoding="utf-8")
        (checkout / "autorag" / "config").mkdir()
        name = "package_defaults.yaml"
        (checkout / "autorag" / "config" / name).write_bytes((package / "config" / name).read_bytes())
        (checkout / "autorag" / "manifests" / "LICENCES").mkdir(parents=True)
        settings = yaml.safe_load((package / "config" / name).read_text(encoding="utf-8"))
        support = checkout / settings["package"]["support_folder"]["default"]
        (support / "config").mkdir(parents=True)
        (support / "config" / "default.yaml").write_text("settings: {}\n", encoding="utf-8")
        (support / "domain" / "packs").mkdir(parents=True)
        (support / "docs").mkdir()
        (support / "docs" / "builder-only.md").write_text("not needed at runtime", encoding="utf-8")
        return checkout

    def test_builds_one_offline_archive_with_runtime_app_and_launchers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = self._checkout(root)
            stage = root / "stage"
            output = root / "output"
            (checkout / "autorag" / "manifests" / "LICENCES" / "NOTICE.txt").write_text("license inventory", encoding="utf-8")
            (checkout / "autorag" / "ui" / "__init__.py").write_text("", encoding="utf-8")
            (checkout / "autorag" / "ui" / "__pycache__").mkdir()
            (checkout / "autorag" / "ui" / "__pycache__" / "unused.pyc").write_bytes(b"cache")
            (stage / "python").mkdir(parents=True)
            (stage / "python" / "python.exe").write_bytes(b"runtime")
            (stage / "python" / "__pycache__").mkdir()
            (stage / "python" / "__pycache__" / "unused.pyc").write_bytes(b"cache")
            (stage / "autorag_staging" / "llama_cpp").mkdir(parents=True)
            (stage / "models" / "embedding").mkdir(parents=True)
            (stage / "autorag_staging" / "llama_cpp" / "llama-server.exe").write_bytes(b"runner")

            archive = build_release(checkout, stage, output)

            self.assertEqual(archive, output.resolve() / "Auto-RAG.zip")
            with zipfile.ZipFile(archive) as package:
                names = set(package.namelist())
                readme_lines = package.read("Auto-RAG/READ ME FIRST.txt").decode("utf-8").splitlines()
                start_command = package.read("Auto-RAG/Start Auto-RAG.cmd").decode("utf-8")
                stop_command = package.read("Auto-RAG/Stop Auto-RAG.cmd").decode("utf-8")
            self.assertIn("Auto-RAG/python/python.exe", names)
            self.assertIn("Auto-RAG/autorag_staging/llama_cpp/llama-server.exe", names)
            self.assertIn("Auto-RAG/autorag/ui/__init__.py", names)
            self.assertIn("Auto-RAG/Start Auto-RAG.cmd", names)
            self.assertIn("Auto-RAG/Stop Auto-RAG.cmd", names)
            self.assertIn("Auto-RAG/READ ME FIRST.txt", names)
            self.assertIn("Auto-RAG/FILE-LICENCES.tsv", names)
            self.assertIn("Auto-RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/default.yaml", names)
            self.assertFalse(any("builder-only.md" in name for name in names))
            self.assertFalse(any("__pycache__" in name or name.endswith(".pyc") for name in names))
            self.assertEqual(len(readme_lines), 10)
            self.assertIn("python\\python.exe", start_command)
            self.assertIn("autorag.packaging.launcher start", start_command)
            self.assertIn("autorag.packaging.launcher stop", stop_command)
            self.assertFalse(any("model" in name.casefold() and name.casefold().endswith(".gguf") for name in names))
            self.assertEqual({path.name for path in output.iterdir()}, {archive.name})

    def test_missing_staged_runtime_fails_before_creating_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = self._checkout(root)
            stage = root / "stage"
            output = root / "output"
            stage.mkdir()
            with self.assertRaises(FileNotFoundError):
                build_release(checkout, stage, output)
            self.assertFalse(output.exists())

    def test_build_rejects_runtime_text_that_contains_staging_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = self._checkout(root)
            stage = root / "stage"
            output = root / "output"
            (stage / "python").mkdir(parents=True)
            (stage / "python" / "python.exe").write_bytes(b"runtime")
            (stage / "python" / "pyvenv.cfg").write_text(f"home = {stage}\n", encoding="utf-8")
            (stage / "autorag_staging" / "llama_cpp").mkdir(parents=True)
            (stage / "models" / "embedding").mkdir(parents=True)
            (stage / "autorag_staging" / "llama_cpp" / "llama-server.exe").write_bytes(b"runner")
            with self.assertRaisesRegex(ValueError, "build-machine path"):
                build_release(checkout, stage, output)
            self.assertFalse((output / "Auto-RAG.zip").exists())

    def test_busy_loopback_port_is_replaced_and_saved(self) -> None:
        from autorag.packaging.launcher import _available_port

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
            occupied.bind(("127.0.0.1", 0))
            busy_port = occupied.getsockname()[1]
            config_service = Mock()
            chosen = _available_port("127.0.0.1", busy_port, {"launcher": {"ephemeral_port": 0}}, config_service)
        self.assertNotEqual(chosen, busy_port)
        config_service.save.assert_called_once_with({"network": {"engine_port": chosen}})

    def test_packaged_launcher_command_uses_embedded_python_and_named_action(self) -> None:
        from autorag.packaging.launcher import packaged_command

        defaults = yaml.safe_load((Path(__file__).parents[1] / "config" / "package_defaults.yaml").read_text(encoding="utf-8"))
        package = Path("C:/Auto RAG/Portable Folder")
        values = {group: {name: item["default"] for name, item in section.items()} for group, section in defaults.items()}
        command = packaged_command(package, values, values["launcher"]["start_action"])
        self.assertEqual(command[0], str(package / values["package"]["runtime_folder"] / values["package"]["python_executable"]))
        self.assertEqual(command[-2:], [values["launcher"]["launcher_module"], values["launcher"]["start_action"]])


if __name__ == "__main__":
    unittest.main()
