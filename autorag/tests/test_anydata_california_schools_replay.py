"""Any-data test (test code only): the automatic builder on a database it has never seen. Results go to the job log (ANY* lines)."""

from autorag.testsupport import anydata


def test_anydata_california_schools(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    result = anydata.run_database("california_schools", emit)
    assert result["db"] == "california_schools"
    assert len(result["passes"]) == 3
    assert not result["red"], result["red"]
