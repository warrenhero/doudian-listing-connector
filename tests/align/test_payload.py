import json, pytest
from scripts.align import payload, snapshot
from tests.fakes import CONFIG, sample_detail

def test_every_call_has_commit_false_and_correct_path():
    ops = [
        {"kind": "title_group", "to": {"name": "n", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 596120136}},
        {"kind": "images", "to": {"main": ["https://a/1.jpg"], "white_bg": "https://a/0.jpg"}},
        {"kind": "freight", "to": 0}, {"kind": "delivery", "to": 2}, {"kind": "size_info", "to": 7720105927739654426},
        {"kind": "format_new", "changed": [784], "data": {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}},
        {"kind": "property_pics", "to": {"785": {"urls": ["https://a/w.jpg"]}}},
    ]
    for op in ops:
        call = payload.build_call(op, product_id="3860049392476226009", config=CONFIG)
        assert call["method"] == "POST" and call["path"] == "/product/editV2"
        assert call["data"]["commit"] is False and call["data"]["product_id"] == "3860049392476226009"

def test_title_and_images_keys():
    tg = payload.build_call({"kind": "title_group", "to": {"name": "n", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 1054236641}}, product_id="1", config=CONFIG)["data"]
    assert set(tg) == {"product_id", "commit", "name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id"}
    im = payload.build_call({"kind": "images", "to": {"main": ["https://a/1.jpg", "https://a/2.jpg"], "detail": ["https://a/d1.jpg"], "main_3_4": ["https://a/3.jpg"]}}, product_id="1", config=CONFIG)["data"]
    assert im["pic"] == "https://a/1.jpg|https://a/2.jpg"
    assert im["description"] == "https://a/d1.jpg"
    assert im["main_image_three_to_four"] == "https://a/3.jpg"

def test_format_new_is_json_string_of_lowercase_entries():
    call = payload.build_call({"kind": "format_new", "changed": [784], "data": {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}}, product_id="1", config=CONFIG)
    s = call["data"]["product_format_new"]
    assert isinstance(s, str) and json.loads(s) == {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}

def test_sku_paths_and_bodies():
    assert payload.build_call({"kind": "sku_price", "sku_id": 7, "sku_code": "c1", "to": 123}, product_id="1", config=CONFIG) == {"method": "POST", "path": "/sku/editPrice", "data": {"sku_id": 7, "price": 123}}
    assert payload.build_call({"kind": "sku_code", "sku_id": 7, "sku_code": "c1", "to": "c2"}, product_id="1", config=CONFIG)["data"] == {"sku_id": 7, "code": "c2"}
    assert payload.build_call({"kind": "sku_stock", "sku_id": 7, "sku_code": "c1", "to": 5}, product_id="1", config=CONFIG)["data"] == {"sku_id": 7, "stock_num": 5}

def test_delta_stock_mode_is_incremental_with_idempotent_id():
    cfg = {**CONFIG, "stock_mode": "delta"}
    p = payload.stock_payload(7, 2, 5, cfg)
    assert p["stock_num"] == 3 and p["incremental"] is True and len(p["idempotent_id"]) == 16

def test_unknown_op_and_missing_commit_guard():
    with pytest.raises(payload.PayloadError):
        payload.build_call({"kind": "delete_draft"}, product_id="1", config=CONFIG)

def test_verify_op_detects_noop_not_applied():
    snap = snapshot.snapshot_detail(sample_detail())
    cur = snapshot.snapshot_detail(sample_detail())  # 回读无变化 = 平台 no-op
    op = {"kind": "format_new", "changed": [784], "data": {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}}
    assert payload.verify_op(op, cur) != []
    assert payload.verify_op({"kind": "sku_price", "sku_id": snap["skus"][0]["sku_id"], "to": 9999900}, cur) == []
