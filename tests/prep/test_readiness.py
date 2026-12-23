from scripts.rules import fetch
from scripts.prep import readiness
from tests.fakes import MAPPING, _rule_cli

def _snap():
    return fetch.build_snapshot(_rule_cli(), cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")

def test_required_missing_and_summary_text():
    rows = {"品牌": {"值": "ANGE QUYANG", "状态": "已填"}}
    res = readiness.evaluate(rows, _snap(), MAPPING)
    assert res["required_total"] == 2 and res["required_ready"] == 1
    assert res["required_missing"][0]["key"] == "面料材质"
    assert res["summary"] == "必填字段 2 个 ｜ 已就绪 1 ｜ 缺 1（面料材质）；可选字段 4 个 ｜ 已填 0"
    assert res["ok"] is False

def test_composition_sum_and_multi_max_and_title_len():
    rows = {"品牌": {"值": "X", "状态": "已填"}, "面料材质": {"值": "44%棉 55.4%低弹丝", "状态": "已填"},
            "里料材质": {"值": '["棉","涤纶","氨纶","锦纶","羊毛","真丝"]', "状态": "已填"}}
    res = readiness.evaluate(rows, _snap(), MAPPING, title="短标题")
    reasons = {e["key"]: e["reason"] for e in res["errors"]}
    assert "含量合计" in reasons["面料材质"]
    assert "多选上限" in reasons["里料材质"]
    assert "标题长度" in reasons["title"]
    assert "面料材质" in {m["key"] for m in res["required_missing"]}  # 合计不合规不算就绪

def test_cleared_keys_ignored_even_if_filled():
    rows = {"品牌": {"值": "X", "状态": "已填"}, "面料材质": {"值": "44.6%棉 55.4%低弹丝", "状态": "已填"},
            "图案": {"值": "卡通", "状态": "已填"}}
    res = readiness.evaluate(rows, _snap(), MAPPING)
    assert "图案" not in {m["key"] for m in res["required_missing"]}
    assert res["optional_filled"] == 0   # 清场字段即使已填也不计入可选已填；面料材质是必填不计可选
