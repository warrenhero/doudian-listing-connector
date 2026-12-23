import pytest
from scripts.align import facts

def test_price_and_stock_decimal_safe():
    assert facts.parse_price("99999") == 9999900
    assert facts.parse_price("99.9") == 9990
    assert facts.parse_price(0.1) == 10  # 浮点不经手，Decimal(str(0.1))
    for bad in ("0", "-1", "1.234", "abc", ""):
        with pytest.raises(facts.FactError):
            facts.parse_price(bad)
    assert facts.parse_stock("0") == 0 and facts.parse_stock(5) == 5
    for bad in ("-1", "1.5", ""):
        with pytest.raises(facts.FactError):
            facts.parse_stock(bad)

def test_delay_mapping():
    assert facts.parse_delay({"小时": 48}, [9999, 1, 2]) == 2
    assert facts.parse_delay({"小时": 24}, [9999, 1, 2]) == 1
    assert facts.parse_delay({"小时": 0}, [9999, 1, 2]) == 9999
    with pytest.raises(facts.FactError):
        facts.parse_delay({"小时": 12}, [9999, 1, 2])

def test_composition_both_orders_sum_100():
    a = facts.parse_composition("44.6%棉 55.4%低弹丝")
    assert a == [{"name": "棉", "pct": "44.6"}, {"name": "低弹丝", "pct": "55.4"}]
    b = facts.parse_composition("棉65% 涤纶30% 氨纶5%")
    assert [x["name"] for x in b] == ["棉", "涤纶", "氨纶"] and b[2]["pct"] == "5"
    with pytest.raises(facts.FactError):
        facts.parse_composition("44%棉 55.4%低弹丝")

def test_option_alias_resolves_polyurethane():
    opts = [{"value_id": 25708, "name": "涤纶"}, {"value_id": 678071, "name": "聚氨酯弹性纤维（氨纶）"},
            {"value_id": 19165, "name": "棉"}]
    assert facts.option_lookup(opts, "氨纶") == {"value_id": 678071, "name": "聚氨酯弹性纤维（氨纶）"}
    assert facts.option_lookup(opts, "涤纶")["value_id"] == 25708
    assert facts.option_lookup(opts, "锦纶") is None   # 不在选项 ≠ 猜

def test_option_ambiguous_alias_returns_none():
    opts = [{"value_id": 1, "name": "棉（A）"}, {"value_id": 2, "name": "麻（A）"}]
    assert facts.option_lookup(opts, "A") is None

def test_brand_lookup_full_name_then_variants():
    pool = {"ANGE QUYANG": [{"brand_id": 1054236641, "name_en": "ANGE QUYANG"}],
            "ANGE": [{"brand_id": 9, "name_cn": "安歌"}]}
    calls = []
    def lookup(q):
        calls.append(q)
        return pool.get(q, [])
    hit = facts.lookup_brand_id(lookup, "ANGE QUYANG")
    assert hit == {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": "ANGE QUYANG"}
    assert calls == ["ANGE QUYANG"]
    # 变体：完整名查不到时去空格/截词
    calls.clear()
    def lookup2(q):
        calls.append(q)
        return [{"brand_id": 5, "name_en": "ANGE QUYANG"}] if q == "ANGE QUYANG" else []
    hit = facts.lookup_brand_id(lookup2, "ANGE  QUYANG")
    assert hit["brand_id"] == 5 and calls[0] == "ANGE  QUYANG"
    assert facts.lookup_brand_id(lambda q: [], "不存在的品牌") is None
    assert facts.lookup_brand_id(lambda q: [], "无品牌")["brand_id"] == 596120136

def test_build_facts_only_confirmed_and_skus():
    rows = {"品牌": {"值": "ANGE QUYANG", "状态": "已填"}, "图案": {"值": "卡通", "状态": "待确认"},
            "身高": {"值": '{"最小":155,"最大":175}', "状态": "已填"}, "空值": {"值": "", "状态": "已填"}}
    skus = [{"颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}]
    out = facts.build_facts(rows, skus, {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": "T", "类目": "服装 > 女装 > 卫衣", "资料版本号": 3},
                            {"sku_columns": {"color": "颜色", "size": "尺码", "code": "商品编码"}})
    assert out["fields"] == {"品牌": "ANGE QUYANG", "身高": '{"最小":155,"最大":175}'}
    assert out["skus"] == [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}]
    assert out["product"]["草稿ID"] == "3860049392476226009"
