import pytest
from scripts.draft import ticket
from scripts.rules import fetch
from tests.fakes import CONFIG, MAPPING, _rule_cli

def _schema():
    return fetch.snapshot_to_schema_props(fetch.build_snapshot(_rule_cli(), cid=1000003351, path="p", shop="店", shop_group="组", now="t"))

def _fields():
    return {"品牌": {"值": "ANGE QUYANG", "状态": "已填"}, "面料材质": {"值": "44.6%棉 55.4%低弹丝", "状态": "已填"},
            "弹力": {"值": "微弹力", "状态": "已填"}, "图案": {"值": "卡通", "状态": "已填"},
            "身高": {"值": '{"最小":155,"最大":175}', "状态": "已填"},
            "体重区间": {"值": '{"XS":{"最小":80,"最大":95},"S":{"最小":95,"最大":105}}', "状态": "已填"},
            "首次上新现货发货时间": {"值": '{"小时":48}', "状态": "已填"}, "包邮": {"值": "包邮", "状态": "已填"}}

def test_ticket_slots_caps_and_clear_and_size_rows():
    skus = [{"颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}, {"颜色": "蓝色", "尺码": "S", "商品编码": "wt2610139202"}]
    urls = {"main": [f"https://x/{i}.jpg" for i in range(5)], "white_bg": "https://x/w.jpg", "detail": [f"https://x/d{i}.jpg" for i in range(2)]}
    t = ticket.build_ticket(None, "recP", field_rows=_fields(), sku_rows=skus, schema_props=_schema(), snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG, material_urls=urls)
    assert len(t["slots"]["main"]) == 5 and "https://x/w.jpg" not in t["slots"]["main"]  # 已满 5 不再加白底
    assert t["expect"]["brand"] == "ANGE QUYANG" and t["expect"]["delivery_delay_day"] == 2 and t["expect"]["freight_id"] == 0
    assert t["expect"]["size_rows"][0] == {"尺码": "XS", "身高": {"min": 155, "max": 175}, "体重": {"min": 80, "max": 95}}
    assert t["expect"]["size_rows"][1]["体重"] == {"min": 95, "max": 105}
    assert t["clear"] == MAPPING["cleared_keys"] and "图案" not in t["expect"]["attributes"]
    assert len(t["steps"]) == 7
    bad = {"main": [f"https://x/{i}.jpg" for i in range(6)]}
    with pytest.raises(ticket.TicketError):
        ticket.build_ticket(None, "recP", field_rows=_fields(), sku_rows=skus, schema_props=_schema(), snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG, material_urls=bad)
    bad2 = {"detail": ["https://x/a.gif"]}
    with pytest.raises(ticket.TicketError):
        ticket.build_ticket(None, "recP", field_rows=_fields(), sku_rows=skus, schema_props=_schema(), snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG, material_urls=bad2)


def test_ticket_attribute_meta_marks_custom_values():
    schema = _schema() + [{
        "property_id": 9999, "property_name": "适用年龄", "type": "select", "required": 0,
        "diy_type": 1, "options": [{"value_id": 1, "name": "18岁-58岁"}], "multi_select_max": 0,
    }]
    fields = {"适用年龄": {"值": "18岁以上", "状态": "已填"}, "里料材质": {"值": '["棉", "涤纶"]', "状态": "已填"}}
    t = ticket.build_ticket(None, "recP", field_rows=fields, sku_rows=[], schema_props=schema,
                            snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG)
    assert t["attribute_meta"]["适用年龄"]["custom_values"] == ["18岁以上"]
    assert t["attribute_meta"]["适用年龄"]["allow_custom"] is True
    assert t["attribute_meta"]["里料材质"]["type"] == "multi_select"
    assert t["attribute_meta"]["里料材质"]["custom_values"] == []


def test_build_job_is_single_source_and_scans_local_images(tmp_path):
    skus = [{"颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}, {"颜色": "蓝色", "尺码": "S", "商品编码": "wt2610139202"}]
    fields = dict(_fields())
    fields["草稿价"] = {"值": "99999", "状态": "已填"}
    fields["初始库存"] = {"值": "0", "状态": "已填"}
    fields["里料材质"] = {"值": '["棉", "涤纶", "氨纶"]', "状态": "已填"}
    t = ticket.build_ticket(None, "recP", field_rows=fields, sku_rows=skus, schema_props=_schema(),
                            snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG)
    img = tmp_path / "images"
    img.mkdir()
    for n in ("main01.jpg", "main02.jpg", "detail01.jpg", "main_3_4.jpg", "white_bg.jpg"):
        (img / n).write_bytes(b"x")
    job = ticket.build_job(t, images_dir=str(img))
    assert job["clear"] == MAPPING["cleared_keys"] and "图案" not in job["attributes"]
    assert job["attributes"]["里料材质"] == ["棉", "涤纶", "氨纶"]
    assert job["skus"][0]["price"] == "99999" and job["skus"][0]["stock"] == "0"
    assert job["size_rows"][0]["身高"] == {"min": 155, "max": 175}
    assert len(job["images"]["main"]) == 2 and job["images"]["white_bg"].endswith("white_bg.jpg")
    assert job["images"]["main_3_4"][0].endswith("main_3_4.jpg")
    assert job["ticket_hash"] and job["strategy"] == "browser_minimal_then_connector_align"
    assert len(job["steps"]) == 7 and "Ego Browser" in job["steps"][0]
