import pytest

from ant_dircon_bridge import __version__
from ant_dircon_bridge.cli import parse_args


def test_defaults():
    args = parse_args([])
    assert (args.fec_id, args.hr_id, args.port, args.wait, args.no_hr) == (0, 0, 36866, False, False)
    assert args.scan is None


def test_scan_default_duration():
    assert parse_args(["--scan"]).scan == 20.0
    assert parse_args(["--scan", "5"]).scan == 5.0


def test_hr_options_are_exclusive():
    with pytest.raises(SystemExit):
        parse_args(["--no-hr", "--hr-id", "5"])


def test_version(capsys):
    with pytest.raises(SystemExit):
        parse_args(["--version"])
    assert __version__ in capsys.readouterr().out


class FakeLink:
    def __init__(self, *args):
        self.args = args


def opener_with(monkeypatch, error, *argv):
    from ant_dircon_bridge import ant
    from ant_dircon_bridge.cli import StickOpener

    def make(*args):
        if error is not None:
            raise error
        return FakeLink(*args)

    monkeypatch.setattr(ant, "AntLink", make)
    return StickOpener(parse_args(list(argv)), sleep=lambda s: None)


def test_opener_returns_link(monkeypatch):
    opened = opener_with(monkeypatch, None, "--fec-id", "7", "--no-hr").open("state", "controls")
    assert isinstance(opened, FakeLink) and opened.args == ("state", "controls", 7, None)


def test_opener_retries_an_unanswering_stick_then_gives_up(monkeypatch):
    from openant.easy.exception import AntException

    opener = opener_with(monkeypatch, AntException("timed out"))
    results = [opener.open(None, None) for _ in range(opener.MAX_UNANSWERED)]
    assert results[:-1] == [None] * (opener.MAX_UNANSWERED - 1)
    assert results[-1] == 1


def test_opener_gives_up_on_missing_stick_unless_waiting(monkeypatch):
    from openant.base.driver import DriverNotFound

    assert opener_with(monkeypatch, DriverNotFound()).open(None, None) == 1
    assert opener_with(monkeypatch, DriverNotFound(), "--wait").open(None, None) is None
