import copy
from scripts.align import plan, snapshot, target
from tests.fakes import SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, sample_detail

def _target_and_snap(**over):
    snap = snapshot.snapshot_detail(sample_detail(**over))
    facts = {"fields": {"品牌": "ANGE QUYANG", "货号": "wt26101392", "面料材质": "44.6%棉 55.4%低弹丝",
                        "里料材质": '["棉", "涤纶", "氨纶"]', "里料材质成分含量": "棉65% 涤纶30% 氨纶5%",
                        "弹力": "微弹力", "首次上新现货发货时间": '{"小时":48}', "草稿价": "99999", "初始库存": "0"},
             "skus": [{"code": "wt2610139201", "color": "蓝色", "size": "XS"},
                      {"code": "wt2610139202", "color": "蓝色", "size": "S"},
                      {"code": "wt2610139203", "color": "蓝色", "size": "M"},
                      {"code": "wt2610139204", "color": "蓝色", "size": "L"}],
             "product": {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": snap["title_group"]["name"], "类目": "服装 > 女装 > 卫衣", "资料版本号": 1}, "gaps": []}
    tg = target.build_target(facts, snap, SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG,
                             brand_lookup=lambda q: {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": q} if q == "ANGE QUYANG" else None)
    return tg, snap

def test_order_skus_first_and_product_fields_last():
    tg, snap = _target_and_snap()
    # 制造四类变更以验证顺序：SKU 价/库存/编码 + 标题组
    tg["skus"][0]["price"] = 1234500
    tg["skus"][0]["stock"] = 5
    tg["skus"][0]["code"] = "wt2610139201X"
    tg["title_group"]["name"] = "新标题"
    tg["format_new_ops"][784] = [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]
    p = plan.build_plan(tg, snap, MAPPING)
    kinds = [op["kind"] for op in p["ops"]]
    assert kinds.index("sku_price") < kinds.index("sku_stock") < kinds.index("sku_code") < kinds.index("title_group")
    assert kinds[-1] == "format_new"
    # 仅 784 有差异；785 与当前一致不进 changed，但全量 map 必须含 785 原值
    fmt_op = next(op for op in p["ops"] if op["kind"] == "format_new")
    assert fmt_op["changed"] == [784]
    assert fmt_op["data"]["785"] == [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")}
                                     for e in snap["format_new"] if e["property_id"] == 785]

def test_unchanged_sku_price_not_emitted():
    tg, snap = _target_and_snap()
    # 快照价 9999900 分 == Base 99999 元，同值不产生 op
    assert all(op["kind"] != "sku_price" for op in plan.build_plan(tg, snap, MAPPING)["ops"])
    tg["skus"][0]["price"] = 1234500
    p = plan.build_plan(tg, snap, MAPPING)
    op = next(op for op in p["ops"] if op["kind"] == "sku_price")
    assert op["sku_id"] == snap["skus"][0]["sku_id"] and op["to"] == 1234500 and op["sku_code"] == "wt2610139201"

def test_cleared_props_never_in_plan_even_if_target_has_them():
    tg, snap = _target_and_snap()
    tg["format_new_ops"][1869] = [{"value": 1, "name": "卡通", "diy_type": 0, "measure_info": None}]  # 图案在清场名单
    p = plan.build_plan(tg, snap, MAPPING)
    fmt = next(op for op in p["ops"] if op["kind"] == "format_new")
    assert 1869 not in fmt["changed"]
    assert fmt["data"].get("1869", []) == [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")}
                                           for e in snap["format_new"] if e["property_id"] == 1869]


def test_plan_blocks_when_cleared_field_still_has_ai_value():
    tg, snap = _target_and_snap()
    snap["format_new"].append({"property_id": 1869, "name": "卡通动漫", "value": 9001, "diy_type": 0, "measure_info": None})
    p = plan.build_plan(tg, snap, MAPPING)
    assert any(b["key"] == "clear:1869" and "图案" in b["reason"] for b in p["blocked"])


def test_plan_blocks_extra_draft_spec_combination():
    tg, snap = _target_and_snap()
    snap["skus"].append({"sku_id": 1, "price": 0, "stock": 0, "code": "",
                         "attrs": {"颜色分类": "浅蓝色", "尺码大小": "XXL"}})
    p = plan.build_plan(tg, snap, MAPPING)
    assert any(b["key"] == "specs:extra" and "浅蓝色" in b["reason"] for b in p["blocked"])

def test_title_group_brand_only_change_still_full_five_keys():
    tg, snap = _target_and_snap()
    # 当前品牌 1054236641 与目标一致 → 标题组无变化
    assert all(op["kind"] != "title_group" for op in plan.build_plan(tg, snap, MAPPING)["ops"])
    tg["title_group"]["standard_brand_id"] = 596120136
    op = next(op for op in plan.build_plan(tg, snap, MAPPING)["ops"] if op["kind"] == "title_group")
    assert set(op["to"]) == {"name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id"}

def test_sku_not_in_draft_is_blocked_not_guessed():
    tg, snap = _target_and_snap()
    tg["skus"][0]["attrs"] = {"颜色分类": "蓝色", "尺码大小": "XXL"}
    p = plan.build_plan(tg, snap, MAPPING)
    assert not [op for op in p["ops"] if op["kind"].startswith("sku_")]
    assert any(b["key"] == "sku:wt2610139201" for b in p["blocked"])

def test_no_change_plan_is_empty():
    tg, snap = _target_and_snap()
    tg["format_new_ops"] = {pid: [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")} for e in snap["format_new"] if e["property_id"] == pid]
                            for pid in {e["property_id"] for e in snap["format_new"]}}
    p = plan.build_plan(tg, snap, MAPPING)
    assert p["ops"] == [] and p["blocked"] == []
    assert plan.plan_hash(p) == plan.plan_hash({"ops": [], "unchanged": [], "blocked": []})
