"""Any-data test (test code only): the automatic builder on a database it has never seen. Results go to the job log (ANY* lines)."""

from autorag.testsupport import anydata


def test_anydata_debit_card_specializing(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    result = anydata.run_database("debit_card_specializing", emit)
    assert result["db"] == "debit_card_specializing"
    assert len(result["passes"]) == 4
    assert not result["red"], result["red"]
