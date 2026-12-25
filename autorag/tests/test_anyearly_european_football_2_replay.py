"""Early reading of the table links (test code only)."""

from autorag.testsupport import anydata_early


def test_anyearly_european_football_2(capsys):
    def emit(line: str) -> None:
        with capsys.disabled():
            print(line, flush=True)

    red = anydata_early.run("european_football_2", emit)
    assert not red, red
