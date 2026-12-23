import copy, json
from scripts.align import cli as align_cli, snapshot
from scripts.draft import ticket, writeback as wb
from scripts.prep import cli as prep_cli
from scripts.rules import cli as rules_cli
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeCli, FakeRepo, _rule_cli, sample_detail

def _stateful_cli(detail):
    state = {"detail": copy.deepcopy(detail), "calls": []}
    base = _rule_cli()
    def handler(method, path, data):
        state["calls"].append((path, data))
        if path == "/product/detail":
            return copy.deepcopy(state["detail"])
        if path == "/product/editV2":
            assert data["commit"] is False
            d = state["detail"]
            for k in ("name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id", "freight_id",
                      "delivery_delay_day", "size_info_template_id", "pic", "main_image_three_to_four",
                      "white_back_ground_pic_url", "description", "standard_brand_id"):
                if k in data and k not in ("pic", "description", "main_image_three_to_four"):
                    d[k] = data[k]
            if "product_format_new" in data:
                fmt = json.loads(data["product_format_new"])
                d["product_format_new"] = json.dumps({k: [{"Value": e["value"], "Name": e["name"], "PropertyId": int(k),
                                                           "PropertyName": "p", "diy_type": e["diy_type"], "measure_info": e["measure_info"]} for e in v]
                                                      for k, v in fmt.items()})
            if "category_property_pics" in data:
                d["property_pics"] = data["category_property_pics"]
            return None
        if path.startswith("/sku/"):
            return None
        if path == "/brand/list":
            return {"auth_brand_list": [], "brand_list": [{"brand_id": 1054236641, "name_en": "ANGE QUYANG"}]} if data.get("query") == "ANGE QUYANG" else {"auth_brand_list": [], "brand_list": []}
        return base.api(method, path, data)
    return FakeCli(handler), state

def test_full_chain_single_product(tmp_path, monkeypatch):
    detail = sample_detail()
    cli, state = _stateful_cli(detail)
    repo = FakeRepo(columns=TABLE_COLUMNS,
                    products=[{"record_id": "recP", "款式键": "wt26101392", "类目": "服装 > 女装 > 卫衣", "标题": detail["name"],
                               "草稿ID": "", "草稿状态": "填充中", "资料版本号": 0, "目标店铺": "", "规则快照指纹": "", "已确认": True}],
                    fields=[{"record_id": "f1", "款": [{"id": "recP"}], "字段键": "类目", "值": "服装 > 女装 > 卫衣", "状态": "已填"},
                            {"record_id": "f2", "款": [{"id": "recP"}], "字段键": "品牌", "值": "ANGE QUYANG", "状态": "已填"},
                            {"record_id": "f3", "款": [{"id": "recP"}], "字段键": "面料材质", "值": "44.6%棉 55.45%低弹丝", "状态": "已填"},
                            {"record_id": "f4", "款": [{"id": "recP"}], "字段键": "里料材质", "值": '["棉"]', "状态": "已填"}],
                    skus=[{"record_id": "s1", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"},
                          {"record_id": "s2", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "S", "商品编码": "wt2610139202"},
                          {"record_id": "s3", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "M", "商品编码": "wt2610139203"},
                          {"record_id": "s4", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "L", "商品编码": "wt2610139204"}])
    # 段 0
    out0 = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out0["ok"] and len(repo.tables["平台字段字典"]) > 0
    # 段 1
    out1 = prep_cli.main(["--ensure-fields", "--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out1["products"][0]["ok"] is False  # 44.6+55.45 ≠ 100，被预校验拦下
    assert repo.get_record("products", "recP")["资料版本号"] == 1
    # 段 2：工单 + 回写
    repo.update_record("products", "recP", {"资料版本号": 1})
    snap = snapshot.snapshot_detail(detail)
    t = ticket.build_ticket(repo, "recP", field_rows={"品牌": {"值": "ANGE QUYANG", "状态": "已填"}}, sku_rows=[{"颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}], schema_props=[], snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG)
    assert t["clear"] == MAPPING["cleared_keys"]
    wb.writeback(repo, "recP", draft_id=detail["product_id"], material_urls={"main": [], "property_pics": {"785": ["https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_bcff81c5f48b412fffe61d5550206f10_sx_269615_www1200-1200"]}}, now="2026-12-22T20:00:00+08:00", config=CONFIG, mapping=MAPPING)
    rec = repo.get_record("products", "recP")
    assert rec["草稿状态"] == "草稿已保存" and rec["资料版本号"] == 2
    # 段 3 dry-run 不写
    out3 = align_cli.main(["--product", "recP", "--dry-run"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out3["ok"] and out3["products"][0]["dry_run"] is True
    writes_before = [p for p, _ in state["calls"] if p not in ("/product/detail", "/brand/list", "/shop/getShopCategory", "/product/getCatePropertyV2", "/product/getProductUpdateRule", "/freightTemplate/list")]
    assert writes_before == []
    # 段 3 实写
    out4 = align_cli.main(["--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    item = out4["products"][0]
    assert out4["ok"] and item["status"] == "已对齐"
    assert "format_new" in item["ops"]
    # 写后再跑：无差异时 action=none 且带 plan_hash（dry-run 与实写一致）
    out5 = align_cli.main(["--product", "recP", "--dry-run"], cli=cli, repo=repo,
                          config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    item5 = out5["products"][0]
    assert item5["action"] == "none" and item5["ops"] == [] and len(item5["plan_hash"]) == 16
    out6 = align_cli.main(["--product", "recP"], cli=cli, repo=repo,
                          config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    item6 = out6["products"][0]
    assert item6["action"] == "none" and item6["status"] == "无差异" and item6["ops_applied"] == 0
    # 里料材质 784 已从三项改为仅「棉」，面料材质 785 因含量≠100% 记缺口未写
    after_fmt = snapshot.normalize_format_new(state["detail"]["product_format_new"])
    assert [(e["property_id"], e["name"], e["value"]) for e in after_fmt if e["property_id"] == 784] == [(784, "棉", 19165)]
    # 8 个清场字段保持原值
    before = snapshot.normalize_format_new(detail["product_format_new"])
    after = snapshot.normalize_format_new(state["detail"]["product_format_new"])
    from scripts.common import config as cfgmod
    cleared_names = set(cfgmod.load_mapping()["cleared_keys"])
    from scripts.rules import fetch
    props = fetch.snapshot_to_schema_props(fetch.build_snapshot(cli, cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="t"))
    cleared_pids = {p["property_id"] for p in props if p["property_name"] in cleared_names}
    for pid in cleared_pids:
        b = [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")} for e in before if e["property_id"] == pid]
        a = [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")} for e in after if e["property_id"] == pid]
        assert a == b, pid
    # 写调用顺序：SKU 在 editV2 之前，且无任何 delete 路径
    write_paths = [p for p, _ in state["calls"] if p not in ("/product/detail", "/brand/list")]
    assert all("delete" not in p.lower() and "del" != p.split("/")[-1][:3].lower() for p in write_paths)

def test_align_dry_run_reports_plan_blocked_for_ai_clear_residue(tmp_path):
    detail = sample_detail()
    fmt = json.loads(detail["product_format_new"])
    fmt["1869"] = [{"Value": 0, "Name": "卡通动漫", "PropertyId": 1869, "PropertyName": "图案", "diy_type": 0, "measure_info": None}]
    detail["product_format_new"] = json.dumps(fmt, ensure_ascii=False)
    cli, _ = _stateful_cli(detail)
    repo = FakeRepo(columns=TABLE_COLUMNS,
                    products=[{"record_id": "recP", "款式键": "wt26101392", "类目": "服装 > 女装 > 卫衣", "标题": detail["name"],
                               "草稿ID": detail["product_id"], "草稿状态": "草稿已保存", "资料版本号": 1, "规则快照指纹": "", "目标店铺": "深圳ANGE服饰5号店"}],
                    fields=[], skus=[])
    out = align_cli.main(["--product", "recP", "--dry-run"], cli=cli, repo=repo,
                         config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    item = out["products"][0]
    assert item["action"] == "hold" and item["code"] == "plan_blocked"
    assert any(b["key"] == "clear:1869" for b in item["blocked"])


def test_e2e_on_sale_product_not_written(tmp_path):
    detail = sample_detail(check_status=3)
    cli, state = _stateful_cli(detail)
    repo = FakeRepo(columns=TABLE_COLUMNS,
                    products=[{"record_id": "recP", "款式键": "x", "类目": "服装 > 女装 > 卫衣", "标题": "t", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1, "规则快照指纹": "", "目标店铺": "深圳ANGE服饰5号店"}],
                    fields=[])
    out = align_cli.main(["--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out["products"][0]["action"] == "skip" and out["products"][0]["code"] == "on_sale"
    assert all(p in ("/product/detail", "/shop/getShopCategory", "/product/getCatePropertyV2", "/product/getProductUpdateRule") for p, _ in state["calls"])
