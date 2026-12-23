"""UNTESTED early-slice checks for temp-root backup/restore and uninstall planning."""

import hashlib

from autorag.packaging.lifecycle import backup_tree, plan_uninstall, restore_tree


def test_backup_restore_round_trip_uses_protection_callbacks(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "nested").mkdir()
    (source / "nested" / "state.bin").write_bytes(b"state")
    backup = tmp_path / "backup"
    restored = tmp_path / "restored"
    key = b"test-only-wrap"

    def protect(payload):
        return bytes(byte ^ key[index % len(key)] for index, byte in enumerate(payload))

    def unprotect(payload):
        return protect(payload)

    manifest = backup_tree(source, backup, protect=protect)
    restore_tree(backup, restored, unprotect=unprotect)

    assert manifest == {"nested/state.bin": hashlib.sha256(b"state").hexdigest()}
    assert (restored / "nested" / "state.bin").read_bytes() == b"state"


def test_uninstall_plan_never_deletes_and_respects_retain_choice(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.bin").write_bytes(b"app")
    data = app / "data"
    data.mkdir()
    (data / "user.bin").write_bytes(b"user")
    canary = tmp_path / "sibling.txt"
    canary.write_text("keep")

    plan = plan_uninstall(app, owned_paths=("app.bin", "data/user.bin"), retain_data=True)

    assert plan == ("app.bin",)
    assert (app / "app.bin").exists()
    assert (data / "user.bin").exists()
    assert canary.read_text() == "keep"


def test_uninstall_plan_rejects_paths_outside_root(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    assert plan_uninstall(app, owned_paths=("../sibling.txt",), retain_data=False) == ()
