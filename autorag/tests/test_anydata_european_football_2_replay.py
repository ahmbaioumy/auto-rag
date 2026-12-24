"""Any-data test (test code only): the automatic builder on a database it has never seen. Results go to the job log (ANY* lines)."""

from autorag.testsupport import anydata


def test_anydata_european_football_2(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    result = anydata.run_database("european_football_2", emit)
    assert result["db"] == "european_football_2"
    assert len(result["passes"]) == 4
    assert not result["red"], result["red"]
