import json, pytest
from scripts.draft import writeback as wb
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeRepo

def _repo(**p):
    base = {"record_id": "recP", "草稿ID": "", "草稿状态": "填充中", "资料版本号": 1, "目标店铺": "深圳ANGE服饰5号店"}
    base.update(p)
    return FakeRepo(products=[base], columns=TABLE_COLUMNS)

def test_writeback_first_time_sets_fields_and_material_urls():
    repo = _repo()
    urls = {"main": ["https://a/1.jpg"], "detail": ["https://a/d1.jpg"], "property_pics": {"785": ["https://a/w.jpg"]}}
    out = wb.writeback(repo, "recP", draft_id="3860049392476226009", material_urls=urls, now="2026-12-22T20:00:00+08:00", config=CONFIG, mapping=MAPPING)
    assert out["ok"] and out["version"] == 2 and out["idempotent"] is False
    p = repo.get_record("products", "recP")
    assert p["草稿ID"] == "3860049392476226009" and p["草稿状态"] == "草稿已保存"
    run = repo.tables["草稿实验流水"][0]
    assert run["状态"] == "已存草稿" and run["草稿ID"] == "3860049392476226009"
    assert json.loads(run["技术证据"])["material_urls"] == urls
    # 幂等重放不重复 bump、不新增行
    again = wb.writeback(repo, "recP", draft_id="3860049392476226009", material_urls=urls, now="2026-12-22T20:05:00+08:00", config=CONFIG, mapping=MAPPING)
    assert again["idempotent"] is True and again["version"] == 2 and len(repo.tables["草稿实验流水"]) == 1

def test_writeback_refuses_overwrite_and_bad_inputs():
    repo = _repo(草稿ID="3860049392476226009", 草稿状态="草稿已保存")
    with pytest.raises(wb.WritebackError):
        wb.writeback(repo, "recP", draft_id="1111111111111111111", material_urls={}, now="t", config=CONFIG, mapping=MAPPING)
    with pytest.raises(wb.WritebackError):
        wb.writeback(repo, "recP", draft_id="abc", material_urls={}, now="t", config=CONFIG, mapping=MAPPING)
    with pytest.raises(wb.WritebackError):
        wb.validate_material_urls({"main": ["http://insecure/1.jpg"]})
    with pytest.raises(wb.WritebackError):
        wb.validate_material_urls({"main": [f"https://a/{i}.jpg" for i in range(6)]})
