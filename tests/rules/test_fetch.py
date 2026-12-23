import pytest
from scripts.common.doudian_cli import AuthError
from scripts.rules import fetch
from tests.fakes import FakeCli, SCHEMA_RESPONSE, RULE_RESPONSE, SHOPCAT_TREE, FREIGHT_RESPONSE

def _cli():
    return FakeCli({
        ("POST", "/shop/getShopCategory"): lambda d: SHOPCAT_TREE.get(d["cid"], []),
        ("POST", "/product/getCatePropertyV2"): lambda d: SCHEMA_RESPONSE,
        ("POST", "/product/getProductUpdateRule"): lambda d: RULE_RESPONSE,
        ("GET", "/freightTemplate/list"): lambda d: FREIGHT_RESPONSE,
    })

def test_find_leaf_category_walks_tree():
    assert fetch.find_leaf_category(_cli(), "服装 > 女装 > 卫衣") == {"id": 1000003351, "path": "服装 > 女装 > 卫衣"}
    with pytest.raises(fetch.RulesError) as ei:
        fetch.find_leaf_category(_cli(), "服装 > 男装 > 卫衣")
    assert ei.value.kind == "no_qualification"

def test_build_snapshot_normalizes_fields_and_rules():
    snap = fetch.build_snapshot(_cli(), cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")
    assert snap["fingerprint"].startswith("sha256:")
    by = {f["property_id"]: f for f in snap["fields"]}
    assert by[1687]["type"] == "search" and by[1687]["required"] is True
    assert by[785]["type"] == "composition" and by[785]["allow_custom"] is True and by[785]["measure_templates"][0]["template_id"] == 873
    assert by[784]["type"] == "multi_enum" and by[784]["multi_max"] == 5 and {"value_id": 678071, "name": "聚氨酯弹性纤维（氨纶）"} in by[784]["options"]
    assert by[3171]["type"] == "text" and by[3171]["allow_custom"] is False
    assert by[1687]["affects_title_prefix"] is False
    assert snap["spec"]["limits"] == {"max_spec_num": 3, "spec_combination_limit": 450, "spec_single_limit": 200}
    assert snap["delivery"]["options"] == [9999, 1, 2]
    assert snap["title_rule"] == {"satisfy_prefix": False, "property_ids": [], "min_length": 15, "max_length": 60}
    assert snap["size_dimensions"]["useful"][:2] == ["身高(cm)", "体重(斤)"]
    assert snap["shop_category_allowed"] is True

def test_fingerprint_stable_and_roundtrip_helpers():
    a = fetch.build_snapshot(_cli(), cid=1000003351, path="p", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")
    b = fetch.build_snapshot(_cli(), cid=1000003351, path="p", shop="店", shop_group="组", now="2026-12-23T10:00:00+08:00")
    assert fetch.snapshot_fingerprint(a) == fetch.snapshot_fingerprint(b) == a["fingerprint"]
    props = fetch.snapshot_to_schema_props(a)
    assert next(p for p in props if p["property_id"] == 784)["type"] == "multi_select"
    assert fetch.snapshot_to_rule(a)["fulfillment_rule"]["normal_rule"]["delay_options"] == [9999, 1, 2]

def test_auth_error_is_not_swallowed():
    def boom(method, path, data): raise AuthError("过期", exit_code=3)
    with pytest.raises(AuthError):
        fetch.build_snapshot(FakeCli(boom), cid=1000003351, path="p", shop="店", shop_group="组", now="t")
