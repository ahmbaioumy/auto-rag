"""Mutation check for the SQL fixture core module (WO-G1-SQL S2).

Copies the tools + captured fixtures to a temp dir, applies each mutant to
sql_test_fixture_core.psm1 and runs the behaviour test. A mutant is KILLED when the
behaviour test exits non-zero. Exit 1 if any mutant SURVIVES or its pattern is missing.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
TOOLS = REPO / "PROJECT_HQ" / "tools"
sys.path.insert(0, str(REPO))
from autorag.testsupport.native_tools import powershell_path  # noqa: E402
FIXTURES = REPO / "autorag" / "tests" / "fixtures" / "real_outputs"

MUTANTS = {
    "M2": ("Test-RestoredRegistrySnapshots -Ops $Ops -Snapshots @($savedState.registry_snapshots)", "# M2"),
    "M3": ("[void](Restore-DependentServices -Ops $Ops -DependentStates $dependentServices -Steps $steps)", "# M3"),
    "M7": ("if ($ev26018.Count -gt 0 -or $log26018.Count -gt 0) {", "if ($false) {"),
    "M8": (
        "$aclPattern = [regex]::Escape($script:ServiceAccount) + ':(?:\\(I\\))*\\([^)]*[RF][^)]*\\)'",
        "$aclPattern = [regex]::Escape($script:ServiceAccount)",
    ),
    "M10": ("$_.Message.ToLowerInvariant().Contains($thumbLower)", "$true"),
    "M13": (
        "if ($addrs.Count -eq 1 -and $addrs[0] -eq $script:TargetIp) {",
        "if ($addrs -contains $script:TargetIp) {",
    ),
    "N2": (
        "Wait-SqlRestartAndVerify -Ops $Ops -BaseSqlKey $BaseSqlKey -RestartStart $rbStart -ExpectedThumbprint '' -IsRestore | Out-Null\n                    [void]",
        "[void]",
    ),
    "N3": (
        "$_.ToLowerInvariant().Contains($thumbLower)\n            })\n\n            # Check 26022",
        "$true\n            })\n\n            # Check 26022",
    ),
    "N4": ("$logOtherTcp = @($log26022All | Where-Object {", "$logOtherTcp = @(@() | Where-Object {"),
    "N6": ("Test-RestoredRegistrySnapshots -Ops $Ops -Snapshots @($savedStateForUndo.registry_snapshots)", "# N6"),
    "N7": (
        "$restartedDeps = Restore-DependentServices -Ops $Ops -DependentStates $dependentServices -Steps $steps\n            $steps.Add('service_restarted_and_verified')\n\n            Remove-Imported",
        "$restartedDeps=@()\n            $steps.Add('service_restarted_and_verified')\n\n            Remove-Imported",
    ),
    "N8": ("if ($importedCert.is_cng) {", "if ($false) {"),
    "N10": ('throw "Failed to delete MachineKeys private key file: $UniqueKeyContainerName"', "$null=1"),
    "N11": ("127\\.0\\.0\\.1\\s+<ipv4>", "[0-9.]+\\s+<ipv4>"),
    "N14": ("$_ -match 'Server is listening on \\[' -or", ""),
}


def run_one(name: str) -> tuple[str, str]:
    old, new = MUTANTS[name]
    with tempfile.TemporaryDirectory(prefix=f"mut_{name}_") as tmp:
        root = Path(tmp)
        tools = root / "PROJECT_HQ" / "tools"
        shutil.copytree(TOOLS, tools, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(FIXTURES, root / "autorag" / "tests" / "fixtures" / "real_outputs")
        core = tools / "sql_test_fixture_core.psm1"
        text = core.read_text(encoding="utf-8").replace("\r\n", "\n")
        if old not in text:
            return name, "PATTERN_NOT_FOUND"
        core.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
        proc = subprocess.run(
            [powershell_path(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tools / "test_sql_fixture_behavior.ps1")],
            capture_output=True,
            text=True,
        )
        return name, ("KILLED" if proc.returncode != 0 else "SURVIVED")


def main() -> int:
    names = sys.argv[1:] or list(MUTANTS)
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(run_one, names))
    for name, verdict in results:
        print(f"{name}\t{verdict}")
    return 0 if all(v == "KILLED" for _, v in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
