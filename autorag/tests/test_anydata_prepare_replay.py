"""Preparation only (test code): download the candidate databases for the later unseen check and print hash, size and declaration counts.
No builder run, no scoring, no questions."""

from autorag.testsupport import anydata


def test_anydata_prepare_candidates(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    for name in anydata.CANDIDATES:
        anydata.prepare_candidate(name, emit)
