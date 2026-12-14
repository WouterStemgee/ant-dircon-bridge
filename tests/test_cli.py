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
