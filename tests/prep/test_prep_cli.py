from scripts.prep import cli as prep_cli
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeCli, FakeRepo, _rule_cli

def test_prep_cli_ensure_fields_and_versions(tmp_path, monkeypatch):
    cli = _rule_cli()
    def fake_resolve(*a, **k):
        from scripts.rules import fetch
        snap = fetch.build_snapshot(cli, cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")
        return {"snapshot": snap, "source": "cache", "changed": False, "warnings": []}
    monkeypatch.setattr("scripts.rules.cache.resolve_snapshot", fake_resolve)
    repo = FakeRepo(columns=TABLE_COLUMNS, products=[{"record_id": "recP", "款式键": "wt26101392", "类目": "服装 > 女装 > 卫衣", "标题": "一个合规长度范围内的测试商品标题", "目标店铺": "", "规则快照指纹": "", "资料版本号": 0}],
                    fields=[{"record_id": "f1", "款": [{"id": "recP"}], "字段键": "品牌", "值": "ANGE QUYANG", "状态": "已填"},
                            {"record_id": "f2", "款": [{"id": "recP"}], "字段键": "类目", "值": "1000003351", "状态": "已填"}])
    out = prep_cli.main(["--ensure-fields", "--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out["products"][0]["changed"] is True
    row = repo.get_record("products", "recP")
    assert row["资料版本号"] == 1 and row["规则快照指纹"].startswith("sha256:") and row["目标店铺"] == "深圳ANGE服饰5号店"
    assert "缺 1（面料材质）" in row["阻塞原因"] and row["缺项数"] == 1
    out2 = prep_cli.main(["--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out2["products"][0]["changed"] is False and repo.get_record("products", "recP")["资料版本号"] == 1
