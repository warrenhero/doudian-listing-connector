"""配置加载：connector.json（Base/端点/默认店铺）与 mapping.json（Base 字段映射）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = SKILL_ROOT / "resources" / "config"

REQUIRED_ENDPOINTS = (
    "shop_category", "cate_property", "update_rule", "brand_list", "freight_list",
    "product_detail", "product_edit", "sku_price", "sku_stock", "sku_code",
)
REQUIRED_TABLES = (
    "products", "field_rows", "skus", "runs", "batches",
    "platform_fields", "platform_options", "field_rules", "rule_candidates", "rule_gaps", "observations",
)


class ConfigError(ValueError):
    pass


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"配置文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件不是合法 JSON: {path}: {exc}") from exc


def state_path(cfg: dict, state_file: Path | None = None) -> Path:
    """部署专属状态文件：保存首次初始化生成的 base_token / tables / views 等 ID。"""
    if state_file is not None:
        return Path(state_file)
    home = Path(cfg.get("home_dir", "~/.doudian-listing-connector")).expanduser()
    return home / "base_state.json"


def base_ready(cfg: dict) -> bool:
    tables = cfg.get("tables") if isinstance(cfg.get("tables"), dict) else {}
    return bool(cfg.get("base_token")) and all(k in tables for k in REQUIRED_TABLES)


def load_config(path: Path | None = None, state_file: Path | None = None) -> dict:
    """读取 connector.json，并合并 ~/.doudian-listing-connector/base_state.json 中的部署 ID。

    connector.json 只放技能级配置；base_token/tables 由首次初始化生成并保存在本地状态文件。
    未初始化时 base_token 为空、tables 为空，由 base_bootstrap.ensure_base 按 schema 自建。
    旧版 connector.json 若仍内嵌完整 base_token/tables，在无状态文件时兼容沿用。
    """
    cfg = _load(path or CONFIG_DIR / "connector.json")
    if not isinstance(cfg, dict):
        raise ConfigError("connector.json 顶层必须是对象")
    if not isinstance(cfg.get("endpoints"), dict):
        raise ConfigError("配置缺少键: endpoints")
    missing = [f"endpoints.{k}" for k in REQUIRED_ENDPOINTS if k not in cfg["endpoints"]]
    if missing:
        raise ConfigError("配置缺少键: " + ", ".join(missing))

    sp = state_path(cfg, state_file)
    state: dict = {}
    if sp.exists():
        try:
            obj = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Base 状态文件损坏，请修复或删除后重试: {sp}: {exc}") from exc
        if isinstance(obj, dict):
            state = obj
    if state.get("base_token"):
        cfg["base_token"] = str(state["base_token"])
        cfg["base_url"] = str(state.get("base_url") or "")
        tables = state.get("tables")
        cfg["tables"] = dict(tables) if isinstance(tables, dict) else {}
    else:
        legacy_ok = bool(cfg.get("base_token")) and isinstance(cfg.get("tables"), dict) \
            and all(k in cfg["tables"] for k in REQUIRED_TABLES)
        if not legacy_ok:
            cfg["base_token"] = ""
            cfg["tables"] = {}
    cfg["base_state_path"] = str(sp)
    return cfg


def load_mapping(path: Path | None = None) -> dict:
    m = _load(path or CONFIG_DIR / "mapping.json")
    if not isinstance(m, dict):
        raise ConfigError("mapping.json 顶层必须是对象")
    for key in ("cleared_keys", "base_fact_keys", "sku_columns", "new_product_fields", "measure_templates"):
        if key not in m:
            raise ConfigError(f"mapping.json 缺少键: {key}")
    return m


def _safe_segment(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", text.strip())
    return cleaned.strip(". ") or "default"


def shop_group(config: dict, shop: str) -> str:
    """店铺 → 规则缓存分组。同主体多店可共用分组；未知店铺不得落到默认分组，按店名隔离。"""
    cfg = config or {}
    default = cfg.get("default_shop") or {}
    name = (shop or "").strip()
    if not name or name == str(default.get("name") or "").strip():
        return _safe_segment(str(default.get("group") or "default"))
    shops = cfg.get("shops")
    if isinstance(shops, dict) and name in shops and shops[name]:
        return _safe_segment(str(shops[name]))
    if isinstance(shops, list):
        for item in shops:
            if isinstance(item, dict) and str(item.get("name") or "").strip() == name:
                return _safe_segment(str(item.get("group") or name))
    return _safe_segment(name)
