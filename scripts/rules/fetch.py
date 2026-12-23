"""段 0 规则接口拉取、快照归一化与指纹。"""
from __future__ import annotations

import hashlib
import json

from scripts.common.doudian_cli import AuthError, DoudianError, error_text


class RulesError(RuntimeError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def _api(cli, method: str, path: str, data: dict | None = None):
    try:
        return cli.api(method, path, data)
    except AuthError:
        raise
    except DoudianError as exc:
        if exc.exit_code in (4, 124, 127):
            raise RulesError("network", error_text(exc)) from exc
        raise


def _nodes(resp) -> list:
    if isinstance(resp, list):
        return resp
    if isinstance(resp, dict):
        for k in ("category_list", "list", "categories", "data", "items"):
            v = resp.get(k)
            if isinstance(v, list):
                return v
    return []


def _flag(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes")
    return False


def find_leaf_category(cli, path: str) -> dict:
    segments = [s.strip() for s in str(path or "").split(">") if s.strip()]
    if not segments:
        raise RulesError("no_qualification", f"类目路径为空: {path!r}")
    cid = 0
    matched_name = ""
    for seg in segments:
        nodes = _nodes(_api(cli, "POST", "/shop/getShopCategory", {"cid": cid}))
        hits = [n for n in nodes if isinstance(n, dict) and str(n.get("name") or "").strip() == seg and n.get("enable") is not False]
        if not hits:
            raise RulesError("no_qualification", f"店铺可选类目未命中: {path}")
        node = hits[0]
        cid = int(node["id"])
        matched_name = str(node.get("name") or "")
        if len(hits) > 1:
            matched_name += f"（多个同名命中，取第一个 id={cid}）"
    last = node
    if not last.get("is_leaf"):
        raise RulesError("no_qualification", f"店铺可选类目不是叶子类目: {path}")
    return {"id": cid, "path": str(path)}


def _has_leaf(cli, cid: int, node_id: int, seen: set[int] | None = None) -> bool:
    seen = seen or set()
    if node_id in seen:
        return False
    seen.add(node_id)
    nodes = _nodes(_api(cli, "POST", "/shop/getShopCategory", {"cid": node_id}))
    for n in nodes:
        if not isinstance(n, dict) or n.get("enable") is False:
            continue
        nid = int(n["id"])
        if nid == cid and n.get("is_leaf"):
            return True
        if not n.get("is_leaf") and _has_leaf(cli, cid, nid, seen):
            return True
    return False


def _check_qualification(cli, cid: int, path: str) -> None:
    try:
        leaf = find_leaf_category(cli, path)
    except RulesError as exc:
        if exc.kind != "no_qualification":
            raise
        if _has_leaf(cli, int(cid), 0):
            return
        raise
    if int(leaf["id"]) != int(cid):
        raise RulesError("no_qualification", f"类目路径 {path} 解析为 {leaf['id']}，与叶子类目 {cid} 不一致")


def fetch_schema(cli, cid: int) -> list[dict]:
    res = _api(cli, "POST", "/product/getCatePropertyV2", {"category_leaf_id": int(cid)})
    if isinstance(res, list):
        return res
    if isinstance(res, dict):
        data = res.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            return data["data"]
    raise RulesError("schema", f"类目属性接口返回形态异常: cid={cid}")


def fetch_update_rule(cli, cid: int) -> dict:
    res = _api(cli, "POST", "/product/getProductUpdateRule", {"category_id": int(cid)})
    if not isinstance(res, dict):
        raise RulesError("schema", f"更新规则接口返回非对象: cid={cid}")
    return res


def fetch_freight_ids(cli) -> list[int]:
    ids: list[int] = []
    page = 1
    while True:
        res = _api(cli, "GET", "/freightTemplate/list", {"page": page, "size": 100})
        if not isinstance(res, dict):
            break
        rows = res.get("List") or []
        count = int(res.get("Count") or 0)
        for row in rows:
            tpl = row.get("template") if isinstance(row, dict) else None
            if isinstance(tpl, dict) and tpl.get("id") is not None:
                ids.append(int(tpl["id"]))
        if not rows or len(ids) >= count:
            break
        page += 1
    return ids


_TYPE_TO_SNAP = {
    "select": "enum", "enum": "enum",
    "multi_select": "multi_enum", "multi_enum": "multi_enum",
    "text": "text",
    "multi_value_measure": "composition", "composition": "composition",
    "measure": "measure",
    "search": "search",
}
_SNAP_TO_SCHEMA = {
    "enum": "select", "multi_enum": "multi_select", "text": "text",
    "composition": "multi_value_measure", "measure": "measure", "search": "select",
}


def _to_int(v, default: int = 0) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def _normalize_fields(schema: list[dict], prefix_ids: list[int]) -> list[dict]:
    out = []
    for prop in schema or []:
        if not isinstance(prop, dict):
            continue
        pid = int(prop.get("property_id"))
        pname = str(prop.get("property_name") or "")
        raw_type = str(prop.get("type") or "")
        if pname == "品牌":
            ptype = "search"
        else:
            ptype = _TYPE_TO_SNAP.get(raw_type, raw_type)
        options = []
        for o in prop.get("options") or []:
            if not isinstance(o, dict) or o.get("value_id") is None:
                continue
            options.append({"value_id": int(o["value_id"]), "name": str(o.get("name") or "")})
        out.append({
            "property_id": pid,
            "name": pname,
            "type": ptype,
            "required": bool(prop.get("required")),
            "allow_custom": _flag(prop.get("diy_type")),
            "multi_max": _to_int(prop.get("multi_select_max"), 0),
            "options": options,
            "measure_templates": list(prop.get("measure_templates") or []),
            "affects_title_prefix": pid in prefix_ids,
        })
    return out


def snapshot_fingerprint(snapshot: dict) -> str:
    body = {k: v for k, v in snapshot.items() if k not in ("fingerprint", "fetched_at")}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_snapshot(cli, *, cid: int, path: str, shop: str, shop_group: str, now: str) -> dict:
    _check_qualification(cli, cid, path)
    schema = fetch_schema(cli, cid)
    rule = fetch_update_rule(cli, cid)
    rec = rule.get("recommend_name_rule") or {}
    title_limit = rec.get("title_limit_rule") or {}
    prefix_ids = [int(x) for x in rec.get("property_ids") or []]
    title_rule = {
        "satisfy_prefix": bool(rec.get("satisfy_prefix")),
        "property_ids": prefix_ids,
        "min_length": _to_int(title_limit.get("min_length"), 0),
        "max_length": _to_int(title_limit.get("max_length"), 0),
    }
    psr = rule.get("product_spec_rule") or {}
    dims = []
    for d in psr.get("required_spec_details") or []:
        dims.append({
            "name": str(d.get("sell_property_name") or ""),
            "allow_custom": bool(d.get("support_diy")),
            "values": [str(v.get("sell_property_value_name") or "") for v in d.get("property_values") or []],
        })
    spec = {
        "dimensions": dims,
        "limits": {
            "max_spec_num": _to_int(psr.get("max_spec_num_limit"), 0),
            "spec_combination_limit": _to_int(psr.get("spec_combination_limit"), 0),
            "spec_single_limit": _to_int(psr.get("spec_single_limit"), 0),
        },
    }
    delay = (((rule.get("fulfillment_rule") or {}).get("normal_rule") or {}).get("delay_options")) or []
    delivery = {"options": [int(x) for x in delay]}
    sd = ((rule.get("component_template_rule") or {}).get("size_dimensions")) or {}
    size_dimensions = {
        "useful": [str(x) for x in sd.get("useful_dimensions") or []],
        "other": [str(x) for x in sd.get("other_dimensions") or []],
    }
    snapshot = {
        "shop": shop,
        "shop_group": shop_group,
        "category_path": path,
        "category_leaf_id": int(cid),
        "fetched_at": now,
        "shop_category_allowed": True,
        "fields": _normalize_fields(schema, prefix_ids),
        "spec": spec,
        "delivery": delivery,
        "title_rule": title_rule,
        "size_dimensions": size_dimensions,
    }
    snapshot["fingerprint"] = snapshot_fingerprint(snapshot)
    return snapshot


def snapshot_to_schema_props(snapshot: dict) -> list[dict]:
    out = []
    for f in snapshot.get("fields") or []:
        out.append({
            "property_id": int(f["property_id"]),
            "property_name": f.get("name") or "",
            "type": _SNAP_TO_SCHEMA.get(f.get("type"), f.get("type")),
            "required": 1 if f.get("required") else 0,
            "diy_type": 1 if f.get("allow_custom") else 0,
            "options": [dict(o) for o in f.get("options") or []],
            "multi_select_max": int(f.get("multi_max") or 0),
            "measure_templates": list(f.get("measure_templates") or []),
        })
    return out


def snapshot_to_rule(snapshot: dict) -> dict:
    tr = snapshot.get("title_rule") or {}
    dims = (snapshot.get("spec") or {}).get("dimensions") or []
    limits = (snapshot.get("spec") or {}).get("limits") or {}
    delivery = snapshot.get("delivery") or {}
    sd = snapshot.get("size_dimensions") or {}
    return {
        "recommend_name_rule": {
            "satisfy_prefix": bool(tr.get("satisfy_prefix")),
            "property_ids": list(tr.get("property_ids") or []),
            "title_limit_rule": {"min_length": _to_int(tr.get("min_length"), 0), "max_length": _to_int(tr.get("max_length"), 0)},
        },
        "fulfillment_rule": {"normal_rule": {"delay_options": list(delivery.get("options") or [])}},
        "product_spec_rule": {
            "required_spec_details": [{
                "sell_property_name": d.get("name") or "",
                "support_diy": bool(d.get("allow_custom")),
                "property_values": [{"sell_property_value_name": v} for v in d.get("values") or []],
            } for d in dims],
            "max_spec_num_limit": _to_int(limits.get("max_spec_num"), 0),
            "spec_combination_limit": _to_int(limits.get("spec_combination_limit"), 0),
            "spec_single_limit": _to_int(limits.get("spec_single_limit"), 0),
        },
        "component_template_rule": {
            "size_dimensions": {
                "useful_dimensions": list(sd.get("useful") or []),
                "other_dimensions": list(sd.get("other") or []),
            },
        },
    }
