"""Settings and texts are parsed once per file CONTENT; a changed file applies on the very next call, as before."""

from __future__ import annotations

import collections
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import yaml

from autorag.engine import config as ec
from autorag.engine.config import ConfigError, ConfigService
from autorag.tests import test_g4_engine as te
from autorag.tools import config_loader

setUpModule = te.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = te.tearDownModule  # noqa: N816


def _forget() -> None:
    config_loader._CACHE.clear()  # noqa: SLF001
    getattr(config_loader, "_YAML_CACHE", {}).clear()


class _Parses:
    """Every YAML parse, counted by the text parsed."""

    def __init__(self, case: unittest.TestCase) -> None:
        self.seen: collections.Counter[str] = collections.Counter()
        real = yaml.load

        def counted(stream, Loader):  # noqa: N803, ANN001, ANN202
            text = stream if isinstance(stream, str) else stream.read()
            self.seen[text] += 1
            return real(text, Loader)

        patcher = mock.patch.object(yaml, "load", counted)
        patcher.start()
        case.addCleanup(patcher.stop)


class _Folder(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        base = ConfigService()
        self.strings = self.root / "strings.yaml"
        shutil.copyfile(base.strings_path, self.strings)
        self.g1 = self.root / "g1_config.yaml"
        shutil.copyfile(ec._G1_PATHS_CONFIG, self.g1)  # noqa: SLF001
        patcher = mock.patch.object(ec, "_G1_PATHS_CONFIG", self.g1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = self.root / "user.yaml"

    def rewrite(self, path: Path, old: str, new: str) -> None:
        """Same length, same modification time: only the content differs."""
        self.assertEqual(len(old.encode("utf-8")), len(new.encode("utf-8")))
        stamp, size = path.stat().st_mtime_ns, path.stat().st_size
        data = path.read_bytes()
        self.assertIn(old.encode("utf-8"), data)
        path.write_bytes(data.replace(old.encode("utf-8"), new.encode("utf-8"), 1))
        os.utime(path, ns=(stamp, stamp))
        self.assertEqual((path.stat().st_mtime_ns, path.stat().st_size), (stamp, size))


class TestChangesApplyOnTheNextCall(_Folder):
    def test_message_engine_value_mask_setting_and_safety_value(self) -> None:
        self.strings.write_text("messages:\n  M-1: aaaa\n", encoding="utf-8")
        svc = ConfigService(strings_path=self.strings, user_config_path=self.user)
        self.assertEqual(svc.get_message("M-1"), "aaaa")
        self.rewrite(self.strings, "aaaa", "bbbb")
        self.assertEqual(svc.get_message("M-1"), "bbbb")

        self.assertEqual(svc.engine_setting("discovery_catalog", "catalog_page_rows"), 1000)
        self.rewrite(self.g1, "catalog_page_rows: 1000", "catalog_page_rows: 2500")
        self.assertEqual(svc.engine_setting("discovery_catalog", "catalog_page_rows"), 2500)

        self.user.write_text("privacy:\n  mask_customer_data: true \n", encoding="utf-8")
        shutil.copyfile(ConfigService().strings_path, self.strings)
        self.assertIs(svc.load().get("privacy.mask_customer_data"), True)
        self.rewrite(self.user, "true ", "false")
        self.assertIs(svc.load().get("privacy.mask_customer_data"), False)

        schema = self.root / "schema.yaml"
        shutil.copyfile(svc.schema_path, schema)
        first = ConfigService(schema_path=schema).safety_floor("network.engine_host")
        self.assertEqual(first, "127.0.0.1")
        line = "  engine_host:\n    type: string\n    default: 127.0.0.1"
        if b"\r\n" in schema.read_bytes():
            line = line.replace("\n", "\r\n")
        self.rewrite(schema, line, line[:-1] + "2")
        self.assertEqual(ConfigService(schema_path=schema).safety_floor("network.engine_host"), "127.0.0.2")


class TestBrokenAndDeletedFiles(_Folder):
    def test_broken_strings_file_fails_each_time_and_never_shows_the_old_text(self) -> None:
        svc = ConfigService(strings_path=self.strings)
        self.strings.write_text("messages:\n  M-1: old\n", encoding="utf-8")
        self.assertEqual(svc.get_message("M-1"), "old")
        self.strings.write_text("messages: [\n", encoding="utf-8")
        for _ in range(2):
            with self.assertRaises(yaml.YAMLError):
                svc.get_message("M-1")
        self.strings.write_text("- a list\n", encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "invalid_yaml_root:strings:"):
            svc.get_message("M-1")

    def test_broken_engine_settings_file(self) -> None:
        svc = ConfigService()
        svc.engine_setting("discovery_catalog", "catalog_page_rows")
        self.g1.write_text("discovery_catalog: [\n", encoding="utf-8")
        for _ in range(2):
            with self.assertRaises(yaml.YAMLError):
                svc.engine_setting("discovery_catalog", "catalog_page_rows")

    def test_deleted_files_fail_as_before(self) -> None:
        svc = ConfigService(strings_path=self.strings)
        svc.get_message("MSG-CFG-18")
        svc.engine_setting("discovery_catalog", "catalog_page_rows")
        self.strings.unlink()
        with self.assertRaisesRegex(ConfigError, "missing:strings:"):
            svc.get_message("MSG-CFG-18")
        self.g1.unlink()
        with self.assertRaises(FileNotFoundError):
            svc.engine_setting("discovery_catalog", "catalog_page_rows")


class TestCallersCannotChangeTheStoredValue(_Folder):
    def test_returned_dicts_and_lists_are_the_callers_own(self) -> None:
        path = self.root / "a.yaml"
        path.write_text("sec:\n  k: [1, {x: 2}]\n", encoding="utf-8")
        one = ConfigService._read_yaml_dict(path, "a")  # noqa: SLF001
        one["sec"]["k"][1]["x"] = 9
        one["sec"]["k"].append(3)
        one["new"] = 1
        self.assertEqual(ConfigService._read_yaml_dict(path, "a"), {"sec": {"k": [1, {"x": 2}]}})  # noqa: SLF001
        config_loader.load_proof_config(path)["sec"]["k"].clear()
        self.assertEqual(config_loader.load_proof_config(path)["sec"]["k"], [1, {"x": 2}])
        with mock.patch.object(ec, "_G1_PATHS_CONFIG", path):
            svc = ConfigService.__new__(ConfigService)
            svc.engine_setting("sec", "k").append(4)
            self.assertEqual(svc.engine_setting("sec", "k"), [1, {"x": 2}])

    def test_two_threads_see_the_file_as_it_is(self) -> None:
        path = self.root / "a.yaml"
        path.write_text("v: 1\n", encoding="utf-8")
        _forget()
        parses = _Parses(self)
        wrong: list[object] = []

        def read(expected: int) -> None:
            for _ in range(200):
                got = ConfigService._read_yaml_dict(path, "a")  # noqa: SLF001
                if got != {"v": expected}:
                    wrong.append(got)

        for expected in (1, 2):
            path.write_text(f"v: {expected}\n", encoding="utf-8")
            threads = [threading.Thread(target=read, args=(expected,)) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(wrong, [])
        self.assertEqual(sorted(parses.seen.values()), [1, 1])


class TestParsedOnce(_Folder):
    def test_many_reads_one_parse_per_file(self) -> None:
        svc = ConfigService(strings_path=self.strings)
        _forget()
        parses = _Parses(self)
        for _ in range(20):
            svc.get_message("MSG-CFG-18")
            svc.engine_setting("discovery_catalog", "catalog_page_rows")
            svc.load()
        self.assertEqual(set(parses.seen.values()), {1})


class TestOneQuestion(unittest.TestCase):
    def test_one_question_parses_each_file_at_most_once(self) -> None:
        world = te.World(self)
        _forget()
        parses = _Parses(self)
        self.assertEqual(world.ask("What is AHT?").text, "Average handle time: 82.00 seconds")
        self.assertEqual([count for count in parses.seen.values() if count > 1], [])
        parses.seen.clear()
        world.ask("What is AHT?")
        self.assertEqual(sum(parses.seen.values()), 0)


if __name__ == "__main__":
    unittest.main()
