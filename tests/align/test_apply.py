import copy, json, pytest
from scripts.align import apply, plan as plan_mod, snapshot, target
from tests.fakes import CONFIG, MAPPING, SAMPLE_RULE, SAMPLE_SCHEMA, FakeCli, FakeRepo, sample_detail

def _setup_and_plan(tmp_path):
    detail = sample_detail()
    snap = snapshot.snapshot_detail(detail)
    facts = {"fields": {"品牌": "ANGE QUYANG", "货号": "wt26101392", "面料材质": "44.6%棉 55.4%低弹丝",
                        "里料材质": '["棉", "涤纶", "氨纶"]', "里料材质成分含量": "棉65% 涤纶30% 氨纶5%",
                        "弹力": "微弹力", "首次上新现货发货时间": '{"小时":48}', "草稿价": "88888", "初始库存": "0"},
             "skus": [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}],
             "product": {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": snap["title_group"]["name"], "类目": "服装 > 女装 > 卫衣", "资料版本号": 1}, "gaps": []}
    tg = target.build_target(facts, snap, SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG,
                             brand_lookup=lambda q: {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": q} if q == "ANGE QUYANG" else None)
    tg["format_new_ops"] = {784: [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}
    return snap, plan_mod.build_plan(tg, snap, MAPPING), detail

def _patching_cli(detail, reducer=None):
    state = {"detail": copy.deepcopy(detail), "calls": []}
    def handler(method, path, data):
        state["calls"].append((path, data))
        d = state["detail"]
        if path == "/product/detail":
            return copy.deepcopy(reducer(d) if reducer else d)
        if path == "/sku/editPrice":
            for sp in d["spec_prices"]:
                if sp["sku_id"] == data["sku_id"]: sp["price"] = data["price"]
            return None
        if path == "/product/editV2":
            assert data["commit"] is False
            if "product_format_new" in data:
                fmt = json.loads(data["product_format_new"])
                d["product_format_new"] = json.dumps({k: [{**{"Value": e["value"], "Name": e["name"], "PropertyId": int(k), "PropertyName": "x"}, "diy_type": e["diy_type"], "measure_info": e["measure_info"]} for e in v] for k, v in fmt.items()})
            return None
        raise AssertionError(path)
    return FakeCli(handler), state

def test_flow_orders_writes_and_verifies(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    cli, state = _patching_cli(detail)
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    res = apply.apply_plan(cli, repo, product_rid="recP", product_id="3860049392476226009", plan=pl, snapshot=snap,
                           mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert res["status"] == "已对齐" and res["ops_applied"] == len(pl["ops"]) and res["ops_applied"] >= 1
    assert state["calls"][0][0] == "/sku/editPrice"   # SKU 先写
    paths = [p for p, _ in state["calls"]]
    assert paths[-1] == "/product/detail" and paths.count("/product/detail") == 1   # 全部写完后只回读一次
    assert paths[1] == "/product/editV2" and paths.count("/product/editV2") == 1    # 多个 editV2 字段合并成单次调用
    assert state["calls"][-1][1] == {"product_id": "3860049392476226009", "show_draft": "true"}
    assert res["write_calls"] == 2 and res["readbacks"] == 1
    written = repo.tables["草稿实验流水"]
    assert len(written) == 1 and written[0]["状态"] == "已存草稿"
    assert repo.get_record("products", "recP")["字段差异摘要"].startswith("已对齐")

def test_noop_platform_is_detected_as_diff_not_success(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    def handler(method, path, data):
        if path == "/product/detail":
            return copy.deepcopy(detail)          # 回读永远不变 = 平台 no-op
        return None                             # 写接口回 ok
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.ProductFailure) as ei:
        apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.status == "已存有差异"
    row = repo.tables["草稿实验流水"][-1]
    assert row["状态"] == "已存有差异" and row["核对结果JSON"]

def test_count_reduction_aborts_batch(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    def reducer(d):
        d["pic"] = []   # 回读图片数 3→0（即便被改字段本身已生效）
        return d
    cli, _ = _patching_cli(detail, reducer)
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.BatchAbort) as ei:
        apply.apply_plan(cli, repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.code == "count_reduced"
    assert repo.tables["草稿实验流水"][-1]["状态"] == "保存未知"

def test_version_conflict_aborts_before_base_write(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    cli, _ = _patching_cli(detail)
    # 写期间资料版本号被段 1 改成 2
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 2}])
    with pytest.raises(apply.BatchAbort) as ei:
        apply.apply_plan(cli, repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.code == "version_conflict"
    assert repo.tables.get("草稿实验流水", []) == []

def test_auth_error_propagates_as_batch_abort(tmp_path):
    from scripts.common.doudian_cli import AuthError
    snap, pl, detail = _setup_and_plan(tmp_path)
    def handler(method, path, data):
        raise AuthError("授权过期", exit_code=3)
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.BatchAbort) as ei:
        apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.code == "auth_error"

def test_empty_plan_records_noop_run_without_writes(tmp_path):
    detail = sample_detail(); snap = snapshot.snapshot_detail(detail)
    calls = []
    def handler(method, path, data):
        calls.append(path); return None
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    res = apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009",
                           plan={"ops": [], "unchanged": ["title_group"], "blocked": []}, snapshot=snap,
                           mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert res["status"] == "无差异" and calls == []
    assert repo.tables["草稿实验流水"][-1]["状态"] == "已存草稿"
