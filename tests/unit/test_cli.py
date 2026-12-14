from typer.testing import CliRunner

from sentinel import __version__
from sentinel.interfaces.cli.app import app

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_doctor_renders_a_table() -> None:
    result = runner.invoke(app, ["doctor"])
    assert "Python" in result.output
    assert result.exit_code in (0, 1)
