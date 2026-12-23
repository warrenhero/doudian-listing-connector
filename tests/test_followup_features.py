"""后续需求回归：多选按含量降序、段 0 指纹未变快路径、段 3 五款分批、--timing/进度日志。"""
import json

from scripts.align import cli as align_cli, target
from scripts.common.config import load_config
from scripts.common.timing import Timer
from scripts.rules import cli as rules_cli, store_rules
from tests.fakes import (CONFIG, MAPPING, SAMPLE_RULE, SAMPLE_SCHEMA, FakeCli, FakeRepo, TABLE_COLUMNS,
                         _rule_cli)


def _facts(**overrides):
    base = {"品牌": "ANGE QUYANG", "货号": "wt26101392", "面料材质": "44.6%棉 55.4%低弹丝",
            "里料材质": json.dumps(["氨纶", "涤纶", "棉"], ensure_ascii=False),
            "里料材质成分含量": "棉65% 涤纶30% 氨纶5%",
            "弹力": "微弹力", "首次上新现货发货时间": '{"小时":48}'}
    base.update(overrides)
    return {"fields": base, "skus": [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}],
            "product": {"草稿ID": "3860049392476226009", "运费模板ID": None,
                        "标题": "曲阳 ANGE SUNNY 火柴人刺绣卫衣", "类目": "服装 > 女装 > 卫衣", "资料版本号": 1},
            "gaps": []}


def _snap():
    return {"title_group": {"name": "旧标题", "name_prefix": "", "name_suffix": "", "use_brand_name": False,
                            "standard_brand_id": 596120136},
            "size_info_template_id": 7720105927739654426, "freight_id": 0, "delivery_delay_day": 2,
            "images": {}, "format_new": [], "property_pics": {}}


def _brand(q):
    return {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": q} if q == "ANGE QUYANG" else None


def test_multi_select_ordered_by_composition_desc():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    names = [e["name"] for e in out["format_new_ops"][784]]
    assert names == ["棉", "涤纶", "聚氨酯弹性纤维（氨纶）"]       # 按成分含量 65/30/5 降序
    # 计量多值 785 维持既有口径
    assert [e["name"] for e in out["format_new_ops"][785]] == ["棉44.6%", "低弹丝55.4%"]


def test_multi_select_without_composition_keeps_original_order():
    f = _facts(**{"里料材质": json.dumps(["氨纶", "棉"], ensure_ascii=False)})
    f["fields"].pop("里料材质成分含量")
    out = target.build_target(f, _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    assert [e["name"] for e in out["format_new_ops"][784]] == ["聚氨酯弹性纤维（氨纶）", "棉"]


def test_rules_store_fast_path_and_force(tmp_path, monkeypatch, capsys):
    cli = _rule_cli()
    repo = FakeRepo(columns=TABLE_COLUMNS)
    cfg = {**CONFIG, "home_dir": str(tmp_path)}
    argv = ["--category", "1000003351", "--path", "服装 > 女装 > 卫衣", "--timing"]
    out1 = rules_cli.main(argv, cli=cli, repo=repo, config=cfg, today="2026-12-22")
    assert out1["ok"] is True and out1["store"]["skipped"] is False
    assert out1["rows"]["platform_fields"] > 0
    stderr1 = capsys.readouterr().err
    assert "[段0]" in stderr1 and "platform_options" in stderr1 and '"timing"' in stderr1
    assert out1["timing"]["enabled"] is True
    assert any(s["stage"] == "store.write_snapshot" for s in out1["timing"]["stages"])
    assert (tmp_path / "rules-store-state.json").exists()

    # 指纹未变：跳过写库
    real = store_rules.write_snapshot

    def boom(*a, **k):
        raise AssertionError("指纹未变不应重写字典表")
    monkeypatch.setattr(store_rules, "write_snapshot", boom)
    rows_before = {k: len(v) for k, v in repo.tables.items()}
    out2 = rules_cli.main(argv, cli=cli, repo=repo, config=cfg, today="2026-12-22")
    assert out2["store"]["skipped"] is True and out2["store"]["reason"] == "fingerprint_unchanged"
    assert out2["rows"] == out1["rows"]
    assert {k: len(v) for k, v in repo.tables.items()} == rows_before

    # --force：强制重写
    called = []
    monkeypatch.setattr(store_rules, "write_snapshot", lambda *a, **k: (called.append(1), real(*a, **k))[1])
    out3 = rules_cli.main(argv + ["--force"], cli=cli, repo=repo, config=cfg, today="2026-12-22")
    assert called == [1] and out3["store"]["skipped"] is False

    # 指纹变化：重新写库
    state_path = tmp_path / "rules-store-state.json"
    st = json.loads(state_path.read_text(encoding="utf-8"))
    key = next(iter(st["entries"]))
    st["entries"][key]["fingerprint"] = "sha256:old"
    state_path.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    called.clear()
    out4 = rules_cli.main(argv, cli=cli, repo=repo, config=cfg, today="2026-12-22")
    assert called == [1] and out4["store"]["skipped"] is False


def test_rules_no_write_has_no_store_info(tmp_path):
    out = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣", "--no-write"],
                         cli=_rule_cli(), repo=FakeRepo(columns=TABLE_COLUMNS),
                         config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out["ok"] is True and "store" not in out and out["rows"] == {}


def test_align_batches_five_products_with_logs(tmp_path, capsys):
    cards = [{"record_id": f"recP{i:02d}", "款式键": f"wt{i:02d}", "草稿ID": "", "草稿状态": "草稿已保存",
              "资料版本号": 1} for i in range(12)]
    repo = FakeRepo(products=cards)
    argv = []
    for c in cards:
        argv += ["--product", c["record_id"]]
    out = align_cli.main(argv + ["--dry-run", "--timing"], cli=FakeCli(lambda *a: None), repo=repo,
                         config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert len(out["products"]) == 12 and all(p["code"] == "missing_draft_id" for p in out["products"])
    assert [b["count"] for b in out["batches"]] == [5, 5, 2]
    assert [b["products"] for b in out["batches"]] == [5, 5, 2]
    assert all(b["status"] == "done" for b in out["batches"])
    err = capsys.readouterr().err
    assert "批次 1/3 开始：5 款" in err and "批次 3/3 完成：2 款" in err
    assert out["timing"]["enabled"] is True


def test_timer_disabled_is_silent(capsys):
    t = Timer(enabled=False)
    with t.stage("x"):
        pass
    t.count("k")
    t.record("y", 1.0)
    assert t.summary() == {"enabled": False, "total_sec": t.summary()["total_sec"], "calls": {}, "stages": []}
    assert capsys.readouterr().err == ""


def test_config_has_align_batch_size():
    assert load_config()["align_batch_size"] == 5


def test_prep_rerun_does_not_bump_version_when_empty_text_reads_back_none(tmp_path, monkeypatch):
    from scripts.prep import cli as prep_cli, readiness
    monkeypatch.setattr(readiness, "evaluate", lambda *a, **k: {
        "summary": "就绪", "ok": True, "required_missing": [], "errors": [], "warnings": []})
    snap = {"fingerprint": "fp1", "fields": [], "rules": [], "options": []}
    monkeypatch.setattr("scripts.rules.cache.resolve_snapshot", lambda c, **kw: {
        "snapshot": snap, "source": "cache", "changed": False, "warnings": []})
    repo = FakeRepo(columns=TABLE_COLUMNS, products=[{
        "record_id": "recP", "款式键": "wt1", "类目": "服装 > 女装 > 卫衣", "资料版本号": 0,
        "目标店铺": "深圳ANGE服饰5号店"}], fields=[
            {"record_id": "f1", "款": [{"id": "recP"}], "字段键": "类目", "值": "1000003351", "状态": "已填"}])
    cfg = {**CONFIG, "home_dir": str(tmp_path)}
    out1 = prep_cli.main(["--product", "recP"], cli=FakeCli(lambda *a: None), repo=repo, config=cfg,
                         mapping=MAPPING, today="2026-12-22")
    assert out1["products"][0]["changed"] is True and out1["products"][0]["version"] == 1
    # 模拟 Base 读回：空文本单元格返回 None
    repo.update_record("products", "recP", {"阻塞原因": None})
    out2 = prep_cli.main(["--product", "recP"], cli=FakeCli(lambda *a: None), repo=repo, config=cfg,
                         mapping=MAPPING, today="2026-12-22")
    assert out2["products"][0]["changed"] is False and out2["products"][0]["version"] == 1
    assert repo.get_record("products", "recP")["资料版本号"] == 1


def test_align_real_cli_dispatches_chunks_as_separate_commands(monkeypatch, tmp_path, capsys):
    cards = [{"record_id": f"recP{i:02d}", "款式键": f"wt{i:02d}", "草稿ID": f"3860049392476{i:05d}",
              "草稿状态": "草稿已保存", "资料版本号": 1} for i in range(12)]

    class StubRepo:
        def __init__(self, *a, **k):
            pass

        def list_records(self, table_key, filter=None):
            return [dict(c) for c in cards] if table_key == "products" else []

    class StubCli:
        def __init__(self, *a, **k):
            pass

        def auth_status(self):
            return {"authorized": True, "kind": "authorized", "expires_at": "2026-12-24T14:18:11Z"}

    monkeypatch.setattr(align_cli, "BaseRepo", StubRepo)
    monkeypatch.setattr(align_cli, "DoudianCli", StubCli)
    from scripts.common import base_bootstrap
    monkeypatch.setattr(base_bootstrap, "ensure_base", lambda cfg, **k: cfg)
    seen = []

    def fake_child(argv, cwd, timeout):
        seen.append(argv)
        rids = [argv[i + 1] for i, a in enumerate(argv) if a == "--product"]
        products = [{"rid": rid, "action": "none", "ops": [], "dry_run": True} for rid in rids]
        return 0, json.dumps({
            "ok": True, "products": products, "auth": {"expires_at": "x"},
            "batches": [{"index": 1, "count": len(rids), "products": len(rids), "elapsed_sec": 0.1, "status": "done"}],
            "timing": {"enabled": True, "total_sec": 0.2, "calls": {"lark_cli": 4}, "stages": []},
        }, ensure_ascii=False), ""

    monkeypatch.setattr(align_cli, "_run_child_command", fake_child)
    argv = []
    for c in cards:
        argv += ["--product", c["record_id"]]
    out = align_cli.main(argv + ["--dry-run", "--timing"], config={**CONFIG, "home_dir": str(tmp_path)},
                         mapping=MAPPING, today="2026-12-22")
    assert len(seen) == 3
    sizes = [a.count("--product") for a in seen]
    assert sizes == [5, 5, 2]
    assert all("--no-dispatch" in a and "--dry-run" in a and "--timing" in a for a in seen)
    assert [b["count"] for b in out["batches"]] == [5, 5, 2]
    assert [b["index"] for b in out["batches"]] == [1, 2, 3]
    assert len(out["products"]) == 12 and all(p["rid"].startswith("recP") for p in out["products"])
    assert out["timing"]["enabled"] is True and len(out["timing"]["children"]) == 3
    assert out["timing"]["calls"]["lark_cli"] == 12
    assert "子命令 1/3 开始：5 款" in capsys.readouterr().err


def test_align_dispatch_stops_on_child_abort(monkeypatch, tmp_path):
    cards = [{"record_id": f"recP{i:02d}", "款式键": f"wt{i:02d}", "草稿ID": f"3860049392476{i:05d}",
              "草稿状态": "草稿已保存", "资料版本号": 1} for i in range(12)]

    class StubRepo:
        def __init__(self, *a, **k):
            pass

        def list_records(self, table_key, filter=None):
            return [dict(c) for c in cards] if table_key == "products" else []

    class StubCli:
        def __init__(self, *a, **k):
            pass

        def auth_status(self):
            return {"authorized": True, "kind": "authorized", "expires_at": "x"}

    monkeypatch.setattr(align_cli, "BaseRepo", StubRepo)
    monkeypatch.setattr(align_cli, "DoudianCli", StubCli)
    from scripts.common import base_bootstrap
    monkeypatch.setattr(base_bootstrap, "ensure_base", lambda cfg, **k: cfg)
    calls = {"n": 0}

    def fake_child(argv, cwd, timeout):
        calls["n"] += 1
        rids = [argv[i + 1] for i, a in enumerate(argv) if a == "--product"]
        if calls["n"] == 1:
            products = [{"rid": rid, "action": "none", "ops": []} for rid in rids]
            return 0, json.dumps({"ok": True, "products": products, "auth": {"expires_at": "x"},
                                  "batches": [{"index": 1, "count": 5, "products": 5, "elapsed_sec": 0.1, "status": "done"}]},
                                 ensure_ascii=False), ""
        products = [{"rid": rid, "action": "aborted", "code": "auth_error", "reason": "授权失效"} for rid in rids]
        return 3, json.dumps({"ok": False, "error_code": "auth_error", "hint": "h", "products": products,
                              "auth": {"expires_at": "x"},
                              "batches": [{"index": 1, "count": 5, "products": 5, "elapsed_sec": 0.1, "status": "aborted"}]},
                             ensure_ascii=False), ""

    monkeypatch.setattr(align_cli, "_run_child_command", fake_child)
    argv = []
    for c in cards:
        argv += ["--product", c["record_id"]]
    out = align_cli.main(argv + ["--dry-run"], config={**CONFIG, "home_dir": str(tmp_path)},
                         mapping=MAPPING, today="2026-12-22")
    assert calls["n"] == 2                   # 第 2 个子命令失败后不再启动第 3 个
    assert out["ok"] is False and out["error_code"] == "auth_error"
    assert len(out["products"]) == 12
    assert [p["action"] for p in out["products"][-2:]] == ["aborted", "aborted"]
    assert [b["status"] for b in out["batches"]] == ["done", "aborted"]


def test_align_base_token_expired_marks_hold_and_aborts_rest(tmp_path):
    from scripts.common.base_repo import TokenExpiredError
    cards = [{"record_id": f"recP{i}", "款式键": f"wt{i}", "草稿ID": "3860049392476226009",
              "草稿状态": "草稿已保存", "资料版本号": 1, "规则快照指纹": ""} for i in range(2)]

    class ExpiredRepo(FakeRepo):
        def list_records(self, table_key, filter=None):
            if table_key == "field_rows":
                raise TokenExpiredError("lark-cli 退出码 5: temporary token expired")
            return super().list_records(table_key, filter)

    out = align_cli.main(["--product", "recP0", "--product", "recP1", "--dry-run"],
                         cli=FakeCli(lambda *a: None), repo=ExpiredRepo(products=cards),
                         config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out["ok"] is False and out["error_code"] == "base_token_expired"
    assert out["products"][0]["action"] == "hold" and out["products"][0]["code"] == "base_token_expired"
    assert out["products"][1]["action"] == "aborted" and out["products"][1]["code"] == "base_token_expired"
    assert "读命令已自动重试" in out["hint"]