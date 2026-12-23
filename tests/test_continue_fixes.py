"""继续开发回归：评审遗留 Minor #17–#20 与 B 级 SKU 接口核对。"""
import json
import pytest

from scripts.align import apply, payload as payload_mod, snapshot
from scripts.common import config as config_mod
from scripts.draft import ticket, writeback as wb
from scripts.prep import cli as prep_cli
from scripts.rules import cli as rules_cli, fetch
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeCli, FakeRepo, sample_detail


def test_sku_write_endpoints_match_official_docs():
    eps = CONFIG["endpoints"]
    assert eps["sku_price"] == "/sku/editPrice"
    assert eps["sku_stock"] == "/sku/syncStock"     # 官方库存接口为 /sku/syncStock，无 /sku/editStock
    assert eps["sku_code"] == "/sku/editCode"
    assert "editstock" not in json.dumps(eps).lower()
    assert payload_mod.build_call({"kind": "sku_price", "sku_id": 7, "to": 123}, product_id="1", config=CONFIG) == {
        "method": "POST", "path": "/sku/editPrice", "data": {"sku_id": 7, "price": 123}}
    assert payload_mod.build_call({"kind": "sku_stock", "sku_id": 7, "to": 5}, product_id="1", config=CONFIG) == {
        "method": "POST", "path": "/sku/syncStock", "data": {"sku_id": 7, "stock_num": 5}}
    assert payload_mod.build_call({"kind": "sku_code", "sku_id": 7, "to": "c2"}, product_id="1", config=CONFIG) == {
        "method": "POST", "path": "/sku/editCode", "data": {"sku_id": 7, "code": "c2"}}


def test_shop_group_isolates_unknown_shop_from_default_group():
    assert config_mod.shop_group(CONFIG, "") == "深圳ANGE"
    assert config_mod.shop_group(CONFIG, "深圳ANGE服饰5号店") == "深圳ANGE"
    assert config_mod.shop_group({**CONFIG, "shops": {"店B": "组B"}}, "店B") == "组B"
    assert config_mod.shop_group(CONFIG, "另一家/店") == "另一家_店"   # 不得落到默认分组共享缓存


def test_prep_no_qualification_bumps_version_once(tmp_path, monkeypatch):
    def no_qual(*a, **k):
        raise fetch.RulesError("no_qualification", "本店无该类目资质")
    monkeypatch.setattr("scripts.rules.cache.resolve_snapshot", no_qual)
    repo = FakeRepo(columns=TABLE_COLUMNS, products=[{
        "record_id": "recP", "款式键": "wt1", "类目": "服装 > 女装 > 卫衣", "资料版本号": 0, "阻塞原因": "",
        "目标店铺": "深圳ANGE服饰5号店"}])
    cfg = {**CONFIG, "home_dir": str(tmp_path)}
    out = prep_cli.main(["--product", "recP"], cli=FakeCli(lambda *a: None), repo=repo, config=cfg,
                        mapping=MAPPING, today="2026-12-22")
    row = repo.get_record("products", "recP")
    assert out["products"][0]["changed"] is True and out["products"][0]["version"] == 1
    assert row["阻塞原因"] == "本店无该类目资质" and row["资料版本号"] == 1
    out2 = prep_cli.main(["--product", "recP"], cli=FakeCli(lambda *a: None), repo=repo, config=cfg,
                         mapping=MAPPING, today="2026-12-22")
    assert out2["products"][0]["changed"] is False and repo.get_record("products", "recP")["资料版本号"] == 1


def test_prep_uses_target_shop_group_for_rules_cache(tmp_path, monkeypatch):
    seen = {}
    cli = FakeCli(lambda *a: None)
    def fake_resolve(c, **kw):
        seen.update(kw)
        snap = fetch.build_snapshot(cli, cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="t")
        return {"snapshot": snap, "source": "cache", "changed": False, "warnings": []}
    monkeypatch.setattr("scripts.rules.cache.resolve_snapshot", fake_resolve)
    repo = FakeRepo(columns=TABLE_COLUMNS, products=[{
        "record_id": "recP", "款式键": "wt1", "类目": "服装 > 女装 > 卫衣", "资料版本号": 0,
        "目标店铺": "另一家店"}],
        fields=[{"record_id": "f1", "款": [{"id": "recP"}], "字段键": "类目", "值": "1000003351", "状态": "已填"}])
    cfg = {**CONFIG, "home_dir": str(tmp_path), "shops": {"另一家店": "另一组"}}
    prep_cli.main(["--product", "recP"], cli=cli, repo=repo, config=cfg, mapping=MAPPING, today="2026-12-22")
    assert seen["group"] == "另一组" and seen["shop"] == "另一家店"


def test_rules_cli_unknown_shop_caches_under_shop_name(tmp_path):
    cfg = {**CONFIG, "home_dir": str(tmp_path)}
    out = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣", "--no-write", "--shop", "陌生店"],
                         cli=__import__("tests.fakes", fromlist=["_rule_cli"])._rule_cli(), repo=FakeRepo(columns=TABLE_COLUMNS),
                         config=cfg, today="2026-12-22")
    assert out["ok"] is True
    assert (tmp_path / "rules-cache" / "陌生店" / "1000003351.json").exists()


def test_backup_same_second_does_not_overwrite(tmp_path):
    snap = snapshot.snapshot_detail(sample_detail())
    p1 = snapshot.save_backup(snap, tmp_path, "3860049392476226009", "2026-12-22T20:00:00+08:00")
    snap2 = dict(snap, size_info_template_id=0)
    p2 = snapshot.save_backup(snap2, tmp_path, "3860049392476226009", "2026-12-22T20:00:00+08:00")
    assert p1 != p2 and p1.exists() and p2.exists()
    assert json.loads(p2.read_text(encoding="utf-8"))["size_info_template_id"] == 0
    assert json.loads(p1.read_text(encoding="utf-8"))["size_info_template_id"] != 0


def test_writeback_accepts_water_label_alias_and_rejects_conflict():
    url = "https://a/w.jpg"
    assert wb.validate_material_urls({"water_label": [url]}) == {"more": [url]}
    assert wb.validate_material_urls({"more": [url], "water_label": [url]}) == {"more": [url]}
    with pytest.raises(wb.WritebackError):
        wb.validate_material_urls({"more": [url], "water_label": ["https://a/other.jpg"]})
    with pytest.raises(wb.WritebackError):
        wb.validate_material_urls({"main_3_4": ["https://a/1.jpg", "https://a/2.jpg"]})


def test_ticket_slots_include_main_3_4_and_step_mentions_it():
    url = "https://a/3x4.jpg"
    t = ticket.build_ticket(None, "recP", field_rows={}, sku_rows=[], schema_props=[],
                            snapshot={"category_leaf_id": 1, "category_path": "p"}, mapping=MAPPING, config=CONFIG,
                            material_urls={"main": ["https://a/1.jpg"], "main_3_4": [url]})
    assert t["slots"]["main_3_4"] == [url]
    assert any("main_3_4" in s for s in t["steps"])
    with pytest.raises(ticket.TicketError):
        ticket.build_ticket(None, "recP", field_rows={}, sku_rows=[], schema_props=[],
                            snapshot={"category_leaf_id": 1, "category_path": "p"}, mapping=MAPPING, config=CONFIG,
                            material_urls={"main_3_4": [url, "https://a/2.jpg"]})


def test_apply_records_target_shop_in_run():
    snap = snapshot.snapshot_detail(sample_detail())
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    res = apply.apply_plan(FakeCli(lambda *a: None), repo, product_rid="recP", product_id="3860049392476226009",
                           plan={"ops": [], "unchanged": [], "blocked": []}, snapshot=snap, mapping=MAPPING,
                           config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00", shop="另一家店")
    assert res["status"] == "无差异"
    assert repo.tables["草稿实验流水"][-1]["店铺"] == "另一家店"


def test_base_repo_payload_dir_is_inside_lark_cli_allowlist(tmp_path):
    import tempfile
    from pathlib import Path
    from scripts.common import base_repo
    allowed = Path(tempfile.gettempdir()).resolve()
    assert allowed in base_repo.DEFAULT_PAYLOAD_DIR.resolve().parents
    assert "lark_payload" in str(base_repo.DEFAULT_PAYLOAD_DIR)


def test_lark_runner_surfaces_json_error_message():
    from scripts.common.base_repo import BaseRepoError, LarkRunner
    def ex(argv):
        return 2, "", json.dumps({"ok": False, "error": {"type": "validation",
                                                         "message": "--json is outside the built-in allowlist"}})
    runner = LarkRunner(ex)
    with pytest.raises(BaseRepoError) as ei:
        runner.run(["base", "+record-list"])
    msg = str(ei.value)
    assert "outside the built-in allowlist" in msg and '"type"' not in msg