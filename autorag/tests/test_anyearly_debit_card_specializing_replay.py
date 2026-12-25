"""Early reading of the table links (test code only)."""

from autorag.testsupport import anydata_early


def test_anyearly_debit_card_specializing(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    red = anydata_early.run("debit_card_specializing", emit)
    assert not red, red
