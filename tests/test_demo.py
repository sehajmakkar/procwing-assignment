import pytest

from scripts.demo_rules import main


def test_the_demo_runs_and_ends_as_described(capsys: pytest.CaptureFixture[str]) -> None:
    main()

    endings = [line.strip() for line in capsys.readouterr().out.splitlines() if "Now:" in line]
    assert endings == [
        "Now: needs review",
        "Now: chasing",
        "Now: needs review",  # the balance was promised by 31 December, and it is now 1 January
        "Now: paid",
        "Now: needs review",
    ]
