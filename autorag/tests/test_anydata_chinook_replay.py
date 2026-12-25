"""Any-data test (test code only): the automatic builder on a database it has never seen. Results go to the job log (ANY* lines)."""

from autorag.testsupport import anydata


def test_anydata_chinook(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    result = anydata.run_database("chinook", emit)
    assert result["db"] == "chinook"
    assert len(result["passes"]) == 3
    assert not result["red"], result["red"]
