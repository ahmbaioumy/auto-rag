"""UNTESTED early-slice checks for G10 file inventory."""

from autorag.packaging.inventory import inspect_inventory


def test_inventory_reports_missing_changed_extra_and_hashes(tmp_path):
    root = tmp_path / "package"
    root.mkdir()
    (root / "same.bin").write_bytes(b"same")
    (root / "changed.bin").write_bytes(b"changed now")
    (root / "extra.bin").write_bytes(b"unexpected")

    result = inspect_inventory(
        root,
        {"same.bin": "0967115f2813a3541eaef77de9d9d5773f1c0c04314b0bbfe4ff3b3b1c55b5d5",
         "changed.bin": "8edb2f294b7e66dcb11264137ef9eb7311f9c5a6fca578c3d4b0f736aa2923cc",
         "missing.bin": "0" * 64},
    )

    assert result.missing == ("missing.bin",)
    assert result.changed == ("changed.bin",)
    assert result.extra == ("extra.bin",)
    assert result.actual_sha256["same.bin"] == "0967115f2813a3541eaef77de9d9d5773f1c0c04314b0bbfe4ff3b3b1c55b5d5"
    assert result.actual_sha256["changed.bin"] == "6cf99a3a54b8c07aa021cf29ac2a98388215eadc9db15e67c46b259307549aa6"
