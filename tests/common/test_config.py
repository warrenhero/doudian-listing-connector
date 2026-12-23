import json

from scripts.common import config


def test_load_config_contract(tmp_path):
    """connector.json 只含技能级配置；未初始化时 base/tables 为空，由 bootstrap 自建。"""
    cfg = config.load_config(state_file=tmp_path / "missing_state.json")
    assert cfg["base_token"] == ""
    assert cfg["tables"] == {}
    assert config.base_ready(cfg) is False
    assert cfg["endpoints"]["product_edit"] == "/product/editV2"
    assert cfg["endpoints"]["product_detail"] == "/product/detail"
    assert cfg["sku_fields"] == {"price": "price", "stock": "stock_num", "code": "code"}
    assert "delete" not in json.dumps(cfg["endpoints"]).lower()
    raw = json.loads((config.CONFIG_DIR / "connector.json").read_text(encoding="utf-8"))
    assert "base_token" not in raw and "tables" not in raw


def test_load_config_merges_state(tmp_path):
    tables = {k: f"tbl_{k}" for k in config.REQUIRED_TABLES}
    sp = tmp_path / "base_state.json"
    sp.write_text(json.dumps({"base_token": "B1", "base_url": "https://x/base/B1", "tables": tables}),
                  encoding="utf-8")
    cfg = config.load_config(state_file=sp)
    assert cfg["base_token"] == "B1"
    assert cfg["tables"] == tables
    assert config.base_ready(cfg) is True


def test_load_config_missing_key_raises(tmp_path):
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps({"tables": {}}), encoding="utf-8")
    try:
        config.load_config(bad, state_file=tmp_path / "none.json")
    except config.ConfigError as exc:
        assert "endpoints" in str(exc)
    else:
        raise AssertionError("应抛 ConfigError")


def test_load_mapping_cleared_keys():
    m = config.load_mapping()
    assert len(m["cleared_keys"]) == 8 and "图案" in m["cleared_keys"]