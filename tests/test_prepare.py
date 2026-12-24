import copy, json, pytest
from scripts import prepare
from scripts.common.cli_io import UsageError
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeCli, FakeRepo, sample_detail, _rule_cli
from tests.test_e2e import _stateful_cli


def _repo(detail, **product_overrides):
    row = {"record_id": "recP", "款式键": "wt26101392", "类目": "服装 > 女装 > 卫衣", "标题": detail["name"],
           "草稿ID": detail["product_id"], "草稿状态": "草稿已保存", "资料版本号": 1, "目标店铺": "深圳ANGE服饰5号店",
           "规则快照指纹": "", "已确认": True, "运费模板ID": 5356646530}
    row.update(product_overrides)
    return FakeRepo(
        columns=TABLE_COLUMNS,
        products=[row],
        fields=[{"record_id": "f1", "款": [{"id": "recP"}], "字段键": "类目", "值": "1000003351", "状态": "已填"},
                {"record_id": "f2", "款": [{"id": "recP"}], "字段键": "品牌", "值": "ANGE QUYANG", "状态": "已填"},
                {"record_id": "f3", "款": [{"id": "recP"}], "字段键": "面料材质", "值": "100%棉", "状态": "已填"},
                {"record_id": "f4", "款": [{"id": "recP"}], "字段键": "里料材质", "值": '["棉"]', "状态": "已填"},
                {"record_id": "f5", "款": [{"id": "recP"}], "字段键": "里料材质成分含量", "值": "棉100%", "状态": "已填"},
                {"record_id": "f6", "款": [{"id": "recP"}], "字段键": "弹力", "值": "微弹力", "状态": "已填"},
                {"record_id": "f7", "款": [{"id": "recP"}], "字段键": "首次上新现货发货时间", "值": '{"小时":48}', "状态": "已填"},
                {"record_id": "f8", "款": [{"id": "recP"}], "字段键": "草稿价", "值": "88888", "状态": "已填"},
                {"record_id": "f9", "款": [{"id": "recP"}], "字段键": "初始库存", "值": "0", "状态": "已填"}],
        skus=[{"record_id": "s1", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"},
              {"record_id": "s2", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "S", "商品编码": "wt2610139202"}])


def test_prepare_runs_four_stages_in_one_process(tmp_path):
    detail = sample_detail()
    cli, state = _stateful_cli(detail)
    repo = _repo(detail)
    cfg = {**CONFIG, "home_dir": str(tmp_path)}
    out = prepare.main(["--product", "recP"], cli=cli, repo=repo, config=cfg, mapping=MAPPING, today="2026-12-22")
    assert out["ok"] is True
    assert set(out["stage_seconds"]) >= {"select", "rules", "prep", "ticket", "align", "total"}
    assert out["rules"]["ok"] is True and len(out["rules"]["fingerprint"]) > 10
    assert out["prep"]["version"] >= 1 and out["prep"]["ok"] is True
    assert out["ticket"]["slots"] and out["ticket"]["steps"]
    assert out["align"]["dry_run"] is True and out["align"]["action"] in ("write", "none")
    assert out["ready"] is True and out["blockers"] == []
    # 同一进程内复用表缓存：products/field_rows 各只读一次，不重复整表拉取
    assert out["base_reads"].get("products") == 1
    assert out["base_reads"].get("field_rows") == 1
    # dry-run 零写调用
    writes = [p for p, _ in state["calls"] if p.startswith("/sku/") or p == "/product/editV2"]
    assert writes == []


def test_prepare_unknown_product_raises_usage_error(tmp_path):
    detail = sample_detail()
    cli, _ = _stateful_cli(detail)
    with pytest.raises(UsageError):
        prepare.main(["--product", "无此款"], cli=cli, repo=_repo(detail), config={**CONFIG, "home_dir": str(tmp_path)},
                     mapping=MAPPING, today="2026-12-22")


def test_prepare_reports_blockers_when_draft_not_ready(tmp_path):
    detail = sample_detail()
    cli, _ = _stateful_cli(detail)
    repo = _repo(detail, 草稿状态="填充中", 草稿ID="")
    out = prepare.main(["--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)},
                       mapping=MAPPING, today="2026-12-22")
    assert out["ok"] is True and out["ready"] is False
    assert any(b["stage"] == "align" and b["code"] in ("missing_draft_id", "draft_not_ready") for b in out["blockers"])


def test_cached_repo_patches_row_after_update():
    class Inner:
        def __init__(self):
            self.calls = 0
        def list_records(self, t, filter=None):
            self.calls += 1
            return [{"record_id": "r1", "资料版本号": 1, "x": ""}]
        def update_record(self, t, rid, fields):
            pass
    inner = Inner()
    cr = prepare.CachedRepo(inner)
    cr.list_records("products")
    cr.update_record("products", "r1", {"资料版本号": 2})
    assert cr.get_record("products", "r1")["资料版本号"] == 2
    assert cr.list_records("products")[0]["资料版本号"] == 2
    assert inner.calls == 1