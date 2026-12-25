"""Any-data profile (test code only): time spent in the link search, corrected code. Results go to the job log (ANYPROF* lines)."""

from autorag.testsupport import anyprofile_runner


def test_anyprofile_european_football_2_corrected(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    codes = anyprofile_runner.run_variant("european_football_2", "corrected", emit)
    assert all(c in (0, 3) for c in codes.values()), codes  # 3 = not finished inside the test budget (a result, not a crash)
