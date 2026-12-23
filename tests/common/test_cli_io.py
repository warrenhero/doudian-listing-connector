import json

from scripts.common import cli_io


def test_run_cli_emits_single_line_and_returns_0(capsys):
    rc = cli_io.run_cli(lambda argv: {"ok": True, "n": 1}, [])
    assert rc == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and json.loads(out)["n"] == 1


def test_usage_error_exit_2(capsys):
    def boom(argv):
        raise cli_io.UsageError("缺 --product")

    rc = cli_io.run_cli(boom, [])
    assert rc == 2 and json.loads(capsys.readouterr().err)["ok"] is False


def test_error_with_exit_code_attr_exit_3(capsys):
    class E(Exception):
        exit_code = 3

    def boom(argv):
        raise E("未授权")

    assert cli_io.run_cli(boom, []) == 3
