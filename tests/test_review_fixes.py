import copy, json, pytest
from scripts.align import apply, facts, plan, snapshot, target
from scripts.draft import ticket, writeback as wb
from scripts.rules import fetch
from tests.fakes import CONFIG, MAPPING, SAMPLE_RULE, SAMPLE_SCHEMA, FakeCli, FakeRepo, TABLE_COLUMNS, _rule_cli, sample_detail


def test_cli_defaults_are_initialized(monkeypatch):
    from scripts.align import cli as align_cli
    from scripts.rules import cli as rules_cli
    from scripts.prep import cli as prep_cli
    fake = FakeCli(lambda *a: None)
    fake.auth_status = lambda: {"authorized": False, "kind": None, "expires_at": None}
    for mod in (align_cli, rules_cli, prep_cli):
        monkeypatch.setattr(mod, "DoudianCli", lambda *a, **k: fake, raising=False)
        monkeypatch.setattr(mod, "BaseRepo", lambda *a, **k: None, raising=False)
    assert align_cli.main(["--product", "x"])["error_code"] == "auth_error"
    assert rules_cli.main(["--category", "1", "--path", "x"])["error_code"] == "auth_error"
    assert prep_cli.main([])["error_code"] == "auth_error"


def test_cli_io_redacts_secrets(monkeypatch, capsys):
    from scripts.common import cli_io
    def fn(argv):
        raise RuntimeError("boom access_token=SECRET123 https://open.example/verification_url?token=ABC")
    code = cli_io.run_cli(fn, [])
    err = capsys.readouterr().err
    assert code == 1 and "SECRET123" not in err and "ABC" not in err


def test_cache_network_doudian_error_falls_back(tmp_path):
    from scripts.common.doudian_cli import DoudianError
    from scripts.rules import cache
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "1.json").write_text('{"saved_at":"2026-12-20T09:00:00+08:00","date":"2026-12-20","snapshot":{"fingerprint":"sha256:old"}}', encoding="utf-8")
    def boom(method, path, data):
        raise DoudianError("timeout", exit_code=124)
    out = cache.resolve_snapshot(FakeCli(boom), cid=1, path="p", shop="店", group="g", root=tmp_path, today="2026-12-22", now="2026-12-22T10:00:00+08:00")
    assert out["source"] == "stale_fallback"


def test_build_snapshot_rejects_path_cid_mismatch():
    with pytest.raises(fetch.RulesError) as ei:
        fetch.build_snapshot(_rule_cli(), cid=1000003351, path="服装 > 女装 > 夹克", shop="店", shop_group="组", now="t")
    assert ei.value.kind == "no_qualification"


def test_align_invalid_draft_id_is_hold(tmp_path):
    from scripts.align import cli as align_cli
    repo = FakeRepo(products=[{"record_id": "recP", "款式键": "x", "草稿ID": "abc", "草稿状态": "草稿已保存", "资料版本号": 1}])
    out = align_cli.main(["--product", "recP", "--dry-run"], cli=FakeCli(lambda *a: None), repo=repo,
                         config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out["products"][0]["action"] == "hold" and out["products"][0]["code"] == "invalid_draft_id"


def _plan_and_detail():
    detail = sample_detail(); snap = snapshot.snapshot_detail(detail)
    facts_in = {"fields": {"草稿价": "88888"}, "skus": [], "product": {}, "gaps": []}
    tg = target.build_target(facts_in, snap, SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG)
    tg["format_new_ops"] = {784: [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}
    return snap, plan.build_plan(tg, snap, MAPPING), detail


def test_readback_failure_records_save_unknown():
    from scripts.common.doudian_cli import DoudianError
    snap, pl, detail = _plan_and_detail()
    def handler(method, path, data):
        if path == "/product/detail":
            raise DoudianError("read timeout", exit_code=124)
        return None
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.ProductFailure) as ei:
        apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.status == "保存未知"
    assert repo.tables["草稿实验流水"][-1]["状态"] == "保存未知"


def test_count_reduction_checked_before_verify_mismatch():
    snap, pl, detail = _plan_and_detail()
    def handler(method, path, data):
        if path == "/product/detail":
            d = copy.deepcopy(detail); d["pic"] = []
            return d
        return None
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.BatchAbort) as ei:
        apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.code == "count_reduced"


def test_empty_sku_code_never_emits_code_clear():
    snap = snapshot.snapshot_detail(sample_detail())
    tg = {"title_group": None, "images": None, "freight_id": None, "delivery_delay_day": None,
          "size_info_template_id": None, "property_pics": None, "format_new_ops": {}, "cleared_pids": set(),
          "skus": [{"code": "", "color": "蓝色", "size": "XS", "attrs": {"颜色分类": "蓝色", "尺码大小": "XS"}, "price": None, "stock": None}],
          "gaps": []}
    p = plan.build_plan(tg, snap, MAPPING)
    assert all(op["kind"] != "sku_code" for op in p["ops"])


def test_load_material_urls_skips_runs_without_urls():
    from scripts.align import cli as align_cli
    runs = [{"状态": "已存草稿", "草稿ID": "123", "技术证据": json.dumps({"stage": "draft_created", "material_urls": {"main": ["https://a/1.jpg"]}})},
            {"状态": "已存草稿", "草稿ID": "123", "技术证据": json.dumps({"backup": "x", "verified": True})}]
    repo = FakeRepo(runs=runs, columns=TABLE_COLUMNS)
    assert align_cli._load_material_urls(repo, "123") == {"main": ["https://a/1.jpg"]}


def test_writeback_idempotent_preserves_urls_and_restores_status():
    repo = FakeRepo(columns=TABLE_COLUMNS,
                    products=[{"record_id": "recP", "草稿ID": "123", "草稿状态": "阻塞", "资料版本号": 2, "目标店铺": "店"}],
                    runs=[{"record_id": "run1", "流水键": wb._run_key("recP", "123"), "草稿ID": "123", "状态": "已存草稿",
                           "技术证据": json.dumps({"stage": "draft_created", "material_urls": {"main": ["https://a/1.jpg"]}})}])
    out = wb.writeback(repo, "recP", draft_id="123", material_urls={}, now="t", config=CONFIG, mapping=MAPPING)
    assert out["idempotent"] is True and out["version"] == 2
    assert json.loads(repo.tables["草稿实验流水"][0]["技术证据"])["material_urls"] == {"main": ["https://a/1.jpg"]}
    assert repo.get_record("products", "recP")["草稿状态"] == "草稿已保存"


def test_ticket_accepts_extensionless_cdn_url_and_product_overrides():
    url = sample_detail()["pic"][0]
    t = ticket.build_ticket(None, "recP", field_rows={"标题": {"值": "T", "状态": "已填"}}, sku_rows=[], schema_props=[],
                            snapshot={"category_leaf_id": 1, "category_path": "p"}, mapping=MAPPING, config=CONFIG,
                            material_urls={"main": [url], "detail": [url]}, product={"运费模板ID": 5356646530})
    assert t["slots"]["main"] == [url] and t["slots"]["detail"] == [url]
    assert t["expect"]["freight_id"] == 5356646530 and t["expect"]["title"] == "T"


def test_target_preserves_facts_gaps():
    snap = snapshot.snapshot_detail(sample_detail())
    facts_in = {"fields": {}, "skus": [], "product": {}, "gaps": [{"key": "SKU", "reason": "空"}]}
    out = target.build_target(facts_in, snap, SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG)
    assert any(g["key"] == "SKU" for g in out["gaps"])


def test_facts_parse_price_rejects_nan_and_inf():
    for bad in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(facts.FactError):
            facts.parse_price(bad)


def test_target_rejects_negative_size_template():
    snap = snapshot.snapshot_detail(sample_detail())
    facts_in = {"fields": {"尺码表模板ID": "-5"}, "skus": [], "product": {}, "gaps": []}
    out = target.build_target(facts_in, snap, SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG)
    assert out["size_info_template_id"] is None
    assert any(g["key"] == "尺码表模板" for g in out["gaps"])
