"""Early reading of the table links (test code only)."""

from autorag.testsupport import anydata_early


def test_anyearly_northwind(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    red = anydata_early.run("northwind", emit)
    assert not red, red
