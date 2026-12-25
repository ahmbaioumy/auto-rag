"""Any-data unseen check (test code only): the automatic builder on a database nobody tuned against. Passes 3 and 5 only. Results go to the job log (ANY* lines)."""

from autorag.testsupport import anydata


def test_anydata_codebase_community(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    result = anydata.run_database("codebase_community", emit, passes=("3", "5"))
    assert result["db"] == "codebase_community"
    assert len(result["passes"]) == 2
    assert not result["red"], result["red"]
