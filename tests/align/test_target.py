from scripts.align import target
from tests.fakes import SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG

def _facts(**fields):
    base = {"品牌": "ANGE QUYANG", "货号": "wt26101392", "面料材质": "44.6%棉 55.4%低弹丝",
            "里料材质": '["棉", "涤纶", "氨纶"]', "里料材质成分含量": "棉65% 涤纶30% 氨纶5%",
            "弹力": "微弹力", "首次上新现货发货时间": '{"小时":48}'}
    base.update(fields)
    return {"fields": base, "skus": [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}],
            "product": {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": "曲阳 ANGE SUNNY 火柴人刺绣卫衣", "类目": "服装 > 女装 > 卫衣", "资料版本号": 1}, "gaps": []}

def _snap():
    return {"title_group": {"name": "旧标题", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 596120136},
            "size_info_template_id": 7720105927739654426, "freight_id": 0, "delivery_delay_day": 2, "images": {}, "format_new": [], "property_pics": {}}

def _brand(q):
    return {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": q} if q == "ANGE QUYANG" else None

def test_format_new_785_measure_equals_verified_t5_shape():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    e = out["format_new_ops"][785]
    assert [x["name"] for x in e] == ["棉44.6%", "低弹丝55.4%"]
    assert e[0]["diy_type"] == 1 and e[0]["value"] == 0
    mi = e[0]["measure_info"]
    assert mi["template_id"] == 873 and mi["values"][0]["module_id"] == 1854 and mi["values"][0]["value"] == "棉"
    assert mi["values"][1] == {"module_id": 1855, "value": "44.6", "unit_id": 15, "unit_name": "%", "prefix": "", "suffix": "", "prefix_id": 0, "suffix_id": 0, "value_id": 0}
    assert set(e[0]) == {"value", "name", "diy_type", "measure_info"}

def test_784_alias_and_clear_via_abstract():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    vals = {x["name"]: x["value"] for x in out["format_new_ops"][784]}
    assert vals == {"棉": 19165, "涤纶": 25708, "聚氨酯弹性纤维（氨纶）": 678071}
    assert all(x["diy_type"] == 0 for x in out["format_new_ops"][784])
    assert out["cleared_pids"] == {1869, 810, 2707, 5820, 2909, 5894, 3989, 1766}

def test_text_property_and_select():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    assert out["format_new_ops"][3171] == [{"value": 0, "name": "wt26101392", "diy_type": 0, "measure_info": None}]
    assert out["format_new_ops"][2549] == [{"value": 0, "name": "棉65% 涤纶30% 氨纶5%", "diy_type": 0, "measure_info": None}]
    opt = SAMPLE_SCHEMA[[p["property_id"] for p in SAMPLE_SCHEMA].index(660)]
    want = next(o["value_id"] for o in opt["options"] if o["name"] == "微弹力")
    assert out["format_new_ops"][660] == [{"value": want, "name": "微弹力", "diy_type": 0, "measure_info": None}]

def test_bundle_brand_with_title_group_even_if_only_brand_changed():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    tg = out["title_group"]
    assert tg == {"name": "曲阳 ANGE SUNNY 火柴人刺绣卫衣", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 1054236641}

def test_brand_not_found_is_gap_not_guess():
    out = target.build_target(_facts(品牌="不存在"), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=lambda q: None)
    assert out["title_group"] is None
    assert any(g["key"] == "品牌" for g in out["gaps"])

def test_prefix_rule_blocks_missing_prefix():
    rule = {"recommend_name_rule": {"satisfy_prefix": True, "property_ids": [1687], "title_limit_rule": {"min_length": "15", "max_length": "60"}}}
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, rule, MAPPING, CONFIG, brand_lookup=_brand)
    assert out["title_group"] is None and any(g["key"] == "标题前缀" for g in out["gaps"])
    assert target.title_prefix_ok("ANGE QUYANG 卫衣", "ANGE QUYANG", rule) is True

def test_delivery_size_and_skus():
    out = target.build_target(_facts(草稿价="99999", 初始库存="0"), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    assert out["freight_id"] == 0 and out["delivery_delay_day"] == 2 and out["size_info_template_id"] is None
    assert out["skus"][0]["price"] == 9999900 and out["skus"][0]["stock"] == 0
    # 无价格/库存字段时不生成目标、不猜 0
    out2 = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    assert out2["skus"][0]["price"] is None and out2["skus"][0]["stock"] is None

def test_prefix_missing_fact_gap_text_and_weighted_len():
    assert target.weighted_len("卫衣abc") == 2 * 2 + 3
