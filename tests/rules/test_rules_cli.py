from scripts.rules import cli as rules_cli
from tests.fakes import CONFIG, FakeRepo, TABLE_COLUMNS, _rule_cli

def test_rules_cli_no_write_and_write(tmp_path):
    cli = _rule_cli()
    repo = FakeRepo(columns=TABLE_COLUMNS)
    out = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣", "--no-write"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out["ok"] is True and out["fingerprint"].startswith("sha256:") and repo.tables == {}
    out2 = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out2["rows"]["platform_fields"] > 0 and len(repo.tables["平台字段字典"]) > 0

def test_rules_cli_unauthorized(tmp_path):
    from tests.fakes import FakeCli
    cli = FakeCli(lambda *a: None); cli.auth_status = lambda: {"authorized": False, "kind": None, "expires_at": None}
    out = rules_cli.main(["--category", "1", "--path", "x"], cli=cli, repo=FakeRepo(columns=TABLE_COLUMNS), config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out["ok"] is False and out["error_code"] == "auth_error"
