import copy, json, tempfile
from scripts.align import cli as align_cli, snapshot
from tests.fakes import CONFIG, MAPPING, SAMPLE_RULE, SAMPLE_SCHEMA, FakeCli, FakeRepo, sample_detail, _rule_cli

FIELDS = [{"record_id": "f1", "字段键": "品牌", "值": "ANGE QUYANG", "状态": "已填"},
          {"record_id": "f2", "字段键": "类目", "值": "1000003351", "状态": "已填"},
          {"record_id": "f3", "字段键": "货号", "值": "wt26101392", "状态": "已填"}]
PRODUCT = {"record_id": "recP", "款式键": "wt26101392", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存",
           "资料版本号": 1, "规则快照指纹": "", "已确认": True, "类目": "服装 > 女装 > 卫衣", "标题": "旧标题", "目标店铺": "深圳ANGE服饰5号店"}

def _run(handler, products=None, argv=None):
    repo = FakeRepo(products=products or [PRODUCT], fields=FIELDS, skus=[{"record_id": "s1", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}])
    cfg = {**CONFIG, "home_dir": tempfile.mkdtemp(prefix="connector-test-")}
    return align_cli.main(argv or ["--product", "recP", "--dry-run"], cli=FakeCli(handler), repo=repo, config=cfg, mapping=MAPPING, today="2026-12-22")

def _routes(detail, on_write):
    rules_cli = _rule_cli()
    def h(method, path, data):
        if path in ("/shop/getShopCategory", "/product/getCatePropertyV2", "/product/getProductUpdateRule", "/freightTemplate/list"):
            return rules_cli.api(method, path, data)
        if path == "/product/detail":
            return copy.deepcopy(detail)
        return on_write(method, path, data)
    return h

def test_dry_run_never_writes():
    calls = []
    detail = sample_detail()
    def on_write(method, path, data):
        calls.append(path); raise AssertionError("dry-run 不应写: " + path)
    out = _run(_routes(detail, on_write))
    assert out["ok"] is True and out["products"][0]["action"] == "write" and out["products"][0]["dry_run"] is True and calls == []

def test_on_sale_product_skipped_recorded_and_no_write():
    calls = []
    detail = sample_detail(status=0, check_status=3, draft_status=1)
    def on_write(method, path, data):
        calls.append(path); raise AssertionError("已上架不得写")
    out = _run(_routes(detail, on_write))
    item = out["products"][0]
    assert item["action"] == "skip" and item["code"] == "on_sale" and calls == []

def test_missing_draft_id_or_unconfirmed_is_hold():
    p = {**PRODUCT, "草稿ID": "", "草稿状态": "填充中"}
    out = _run(lambda *a: None, products=[p])
    assert out["products"][0]["action"] == "hold" and out["products"][0]["code"] in ("missing_draft_id", "draft_not_ready")

def test_auth_error_stops_batch_exit_3(monkeypatch):
    from scripts.common.doudian_cli import AuthError
    def h(method, path, data): raise AuthError("授权过期", exit_code=3)
    repo = FakeRepo(products=[PRODUCT], fields=FIELDS, skus=[])
    out = align_cli.main(["--product", "recP"], cli=FakeCli(h), repo=repo, config=CONFIG, mapping=MAPPING, today="2026-12-22")
    assert out["ok"] is False and out.get("error_code") == "auth_error"

def test_no_qualification_category_held():
    # resolve_snapshot 抛 RulesError(no_qualification) → 该款 hold，不写
    def h(method, path, data):
        if path == "/shop/getShopCategory": return []
        raise AssertionError("不应继续")
    out = _run(h)
    assert out["products"][0]["action"] == "hold" and out["products"][0]["code"] in ("no_qualification", "snapshot_unavailable")
