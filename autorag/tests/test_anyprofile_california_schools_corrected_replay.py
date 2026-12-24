"""Any-data profile (test code only): time spent in the link search, corrected code. Results go to the job log (ANYPROF* lines)."""

from autorag.testsupport import anyprofile_runner


def test_anyprofile_california_schools_corrected(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    codes = anyprofile_runner.run_variant("california_schools", "corrected", emit)
    assert all(c in (0, 3) for c in codes.values()), codes  # 3 = not finished inside the test budget (a result, not a crash)
