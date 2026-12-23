import json
from scripts.align import snapshot
from tests.fakes import sample_detail

def test_normalize_format_new_accepts_json_string_upper_keys_and_string_measure_info():
    raw = json.dumps({"785": [{"Value": 0, "Name": "棉44.6%", "PropertyId": 785, "PropertyName": "面料材质",
                               "diy_type": 1, "measure_info": json.dumps({"template_id": 873, "values": []})}]})
    out = snapshot.normalize_format_new(raw)
    assert out == [{"property_id": 785, "name": "棉44.6%", "value": 0, "diy_type": 1,
                    "measure_info": {"template_id": 873, "values": []}}]
    assert "PropertyId" not in json.dumps(out)

def test_snapshot_detail_reads_real_readback_shapes():
    snap = snapshot.snapshot_detail(sample_detail())
    assert snap["title_group"]["standard_brand_id"] == 1054236641
    assert snap["size_info_template_id"] == 7720105927739654426
    assert snap["images"]["main"] and len(snap["images"]["main"]) == 3
    assert snap["images"]["main_3_4"] == ["https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_2c481e9401bc7d42efa1d59591e2368e_sx_275209_www2000-2666"]
    assert len(snap["images"]["detail"]) == 11
    assert [s["code"] for s in snap["skus"]] == ["wt2610139201", "wt2610139202", "wt2610139203", "wt2610139204"]
    assert snap["skus"][0]["attrs"] == {"颜色分类": "蓝色", "尺码大小": "XS"}
    assert snap["skus"][0]["remarks"]["尺码大小"] == "80-95斤 卡码往小拍"
    assert {e["property_id"] for e in snap["format_new"]} >= {785, 784}
    assert snap["format_new"][-1].keys() == {"property_id", "name", "value", "diy_type", "measure_info"}

def test_merge_preserves_cleared_and_unmanaged_entries():
    cur = snapshot.normalize_format_new(sample_detail()["product_format_new"])
    ov = {784: [{"property_id": 784, "name": "棉", "value": 19165, "diy_type": 0, "measure_info": None}]}
    merged = snapshot.merge_format_new(cur, ov, protected={2592})
    assert merged["784"] == [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]
    assert merged["2592"] == [{"value": e["value"], "name": e["name"], "diy_type": e["diy_type"], "measure_info": e["measure_info"]}
                              for e in cur if e["property_id"] == 2592]
    assert "PropertyId" not in json.dumps(merged)
    try:
        snapshot.merge_format_new(cur, {2592: []}, protected={2592})
    except snapshot.SnapshotError:
        pass
    else:
        raise AssertionError("改动受保护属性应报错")

def test_fingerprint_ignores_update_time_but_detects_content():
    a = snapshot.snapshot_detail(sample_detail()); b = snapshot.snapshot_detail(sample_detail())
    b["update_time"] = "2030-01-01T00:00:00+08:00"
    assert snapshot.fingerprint(a) == snapshot.fingerprint(b)
    b["title_group"]["name"] += "X"
    assert snapshot.fingerprint(a) != snapshot.fingerprint(b)
