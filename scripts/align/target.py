"""目标态构建：标题组 / 属性条目 / 图片 / 时效 / 尺码 / SKU。"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from scripts.align import facts as facts_mod


class TargetError(ValueError):
    pass


def weighted_len(text: str, hanzi_weight: int = 2) -> int:
    return sum(hanzi_weight if ord(ch) > 127 else 1 for ch in str(text))


def _mod(module_id: int, value: str, unit_id: int = 0, unit_name: str = "") -> dict:
    return {
        "module_id": module_id, "value": value, "unit_id": unit_id, "unit_name": unit_name,
        "prefix": "", "suffix": "", "prefix_id": 0, "suffix_id": 0, "value_id": 0,
    }


def _as_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("["):
            try:
                parsed = json.loads(s)
            except ValueError:
                return [value]
            if isinstance(parsed, list):
                return parsed
        return [value]
    return [value]


def _composition_pcts(fields: dict | None, pname: str) -> dict[str, Decimal]:
    """从同款 Base 事实里找 <属性名>成分/含量 的成分文本，解析 成分名→百分比（如 里料材质成分含量）。"""
    if not isinstance(fields, dict) or not pname:
        return {}
    for key, raw in fields.items():
        key_s = str(key)
        if pname not in key_s or ("成分" not in key_s and "含量" not in key_s):
            continue
        if not isinstance(raw, str):
            continue
        try:
            parts = facts_mod.parse_composition(raw)
        except facts_mod.FactError:
            continue
        out: dict[str, Decimal] = {}
        for part in parts:
            try:
                out[str(part["name"])] = Decimal(str(part["pct"]))
            except (InvalidOperation, ValueError):
                continue
        if out:
            return out
    return {}


def _order_multi_select(values: list, options: list[dict], pcts: dict[str, Decimal]) -> list:
    """多选属性默认按成分含量从高到低排序；存在无法对应含量的选项时保持原顺序。"""
    if len(values) <= 1 or not pcts:
        return values
    scored: list[tuple[Decimal, int, Any]] = []
    for idx, v in enumerate(values):
        v_text = str(v)
        hit = facts_mod.option_lookup(options, v_text)
        names = {v_text}
        if hit:
            names.add(str(hit["name"]))
        pct = None
        for cname, cpct in pcts.items():
            cal = facts_mod._aliases(cname)
            if any(cal & facts_mod._aliases(n) for n in names):
                pct = cpct
                break
        if pct is None:
            return values
        scored.append((-pct, idx, v))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in scored]


def format_new_entry(prop: dict, value: Any, mapping: dict, fields: dict | None = None) -> list[dict]:
    ptype = prop.get("type")
    pid = int(prop.get("property_id") or 0)
    if ptype == "text":
        return [{"value": 0, "name": str(value), "diy_type": 0, "measure_info": None}]
    if ptype == "multi_value_measure":
        parts = facts_mod.parse_composition(value)
        tpl = (mapping.get("measure_templates") or {}).get(str(pid))
        if not tpl:
            raise facts_mod.FactError(f"属性 {pid} 未配置计量模板")
        schema_tpls = prop.get("measure_templates") or []
        schema_tid = schema_tpls[0].get("template_id") if schema_tpls and isinstance(schema_tpls[0], dict) else None
        if schema_tid is not None and int(schema_tid) != int(tpl["template_id"]):
            raise facts_mod.FactError(f"计量模板变化: schema={schema_tid} 配置={tpl['template_id']}")
        out = []
        for part in parts:
            name = part["name"]
            pct = part["pct"]
            mi = {
                "template_id": int(tpl["template_id"]),
                "values": [
                    _mod(int(tpl["name_module"]), name),
                    _mod(int(tpl["percent_module"]), pct, int(tpl["percent_unit_id"]), str(tpl["percent_unit_name"])),
                ],
            }
            out.append({"value": 0, "name": f"{name}{pct}%", "diy_type": 1, "measure_info": mi})
        return out
    if ptype in ("multi_select", "select"):
        values = _as_list(value)
        if ptype == "select":
            values = values[:1]
        max_n = int(prop.get("multi_select_max") or 0)
        if ptype == "multi_select" and max_n and len(values) > max_n:
            raise facts_mod.FactError(f"选项数量超过上限 {max_n}")
        allow_diy = bool(prop.get("diy_type"))
        options = prop.get("options") or []
        if ptype == "multi_select":
            values = _order_multi_select(values, options, _composition_pcts(fields, str(prop.get("property_name") or "")))
        out = []
        for v in values:
            v_text = str(v)
            hit = facts_mod.option_lookup(options, v_text)
            if hit:
                out.append({"value": int(hit["value_id"]), "name": hit["name"], "diy_type": 0, "measure_info": None})
            elif allow_diy:
                out.append({"value": 0, "name": v_text, "diy_type": 1, "measure_info": None})
            else:
                raise facts_mod.FactError(f"选项未命中: {v_text}")
        return out
    raise facts_mod.FactError(f"不支持的属性类型: {ptype}")


def title_prefix_ok(title: str, brand_name: str, rule: dict) -> bool:
    r = (rule or {}).get("recommend_name_rule") or {}
    if not r.get("satisfy_prefix"):
        return True
    pids = [int(x) for x in r.get("property_ids") or []]
    if 1687 not in pids:
        return True
    brand_name = (brand_name or "").strip()
    if not brand_name:
        return False
    return str(title or "").strip().casefold().startswith(brand_name.casefold())


def _is_https(u: Any) -> bool:
    return isinstance(u, str) and u.startswith("https://")


def _build_images(material_urls: dict | None, gaps: list[dict]) -> tuple[dict | None, dict | None]:
    if not material_urls:
        return None, None
    images: dict = {}
    limits = {"main": 5, "detail": 50}
    gap_keys = {"main": "主图", "main_3_4": "3:4主图", "white_bg": "白底图", "detail": "详情图"}
    for bucket in ("main", "main_3_4", "detail"):
        urls = material_urls.get(bucket)
        if not urls:
            continue
        if not isinstance(urls, list):
            gaps.append({"key": gap_keys[bucket], "reason": f"{bucket} 必须是列表"})
            continue
        if bucket in limits and len(urls) > limits[bucket]:
            gaps.append({"key": gap_keys[bucket], "reason": f"{bucket} 超过上限 {limits[bucket]}"})
            continue
        if not all(_is_https(u) for u in urls):
            gaps.append({"key": gap_keys[bucket], "reason": "URL 必须以 https:// 开头"})
            continue
        images[bucket] = list(urls)
    wb = material_urls.get("white_bg")
    if wb:
        if _is_https(wb):
            images["white_bg"] = wb
        else:
            gaps.append({"key": "白底图", "reason": "URL 必须以 https:// 开头"})
    property_pics: dict[str, list[str]] | None = None
    pp = material_urls.get("property_pics")
    if isinstance(pp, dict) and pp:
        cleaned: dict[str, list[str]] = {}
        for pid, urls in pp.items():
            if not isinstance(urls, list) or not urls:
                continue
            if not all(_is_https(u) for u in urls):
                gaps.append({"key": f"属性图:{pid}", "reason": "URL 必须以 https:// 开头"})
                continue
            cleaned[str(pid)] = list(urls)
        if cleaned:
            property_pics = cleaned
    return (images or None), property_pics


def build_target(facts: dict, snapshot: dict, schema_props: list[dict], rule: dict, mapping: dict, config: dict, *,
                 brand_lookup: Callable[[str], dict | None] | None = None,
                 material_urls: dict | None = None) -> dict:
    gaps: list[dict] = list(facts.get("gaps") or [])
    fields: dict = dict(facts.get("fields") or {})
    product: dict = facts.get("product") or {}
    snapshot = snapshot or {}
    by_name = {p.get("property_name"): p for p in schema_props or []}
    cleared_names = set(mapping.get("cleared_keys") or [])
    cleared_pids = {int(p["property_id"]) for p in schema_props or [] if p.get("property_name") in cleared_names}

    format_new_ops: dict[int, list[dict]] = {}
    for prop in schema_props or []:
        pid = int(prop["property_id"])
        pname = prop.get("property_name")
        if pid == 1687 or pid in cleared_pids:
            continue
        if prop.get("type") == "measure":
            continue
        if pname not in fields:
            continue
        try:
            format_new_ops[pid] = format_new_entry(prop, fields[pname], mapping, fields)
        except facts_mod.FactError as exc:
            gaps.append({"key": str(pname), "reason": str(exc)})

    # 标题组
    title_group = None
    snap_tg = snapshot.get("title_group") or {}
    title = product.get("标题") or snap_tg.get("name") or ""
    brand_fact = fields.get("品牌")
    brand_id: int | None = None
    brand_name = ""
    brand_ok = True
    if brand_fact:
        hit = brand_lookup(brand_fact) if brand_lookup else None
        if hit:
            brand_id = int(hit["brand_id"])
            brand_name = str(hit.get("matched_name") or brand_fact)
        else:
            gaps.append({"key": "品牌", "reason": f"品牌未命中: {brand_fact}"})
            brand_ok = False
    else:
        cur_bid = snap_tg.get("standard_brand_id") or 0
        if cur_bid:
            brand_id = int(cur_bid)
        else:
            gaps.append({"key": "品牌", "reason": "无品牌事实且草稿无品牌"})
            brand_ok = False
    if brand_ok and title:
        if not title_prefix_ok(title, brand_name, rule):
            gaps.append({"key": "标题前缀", "reason": f"标题未以品牌名开头: {brand_name}"})
        else:
            title_group = {
                "name": str(title),
                "name_prefix": snap_tg.get("name_prefix") or "",
                "name_suffix": snap_tg.get("name_suffix") or "",
                "use_brand_name": bool(snap_tg.get("use_brand_name") or False),
                "standard_brand_id": int(brand_id or 0),
            }
    elif not title:
        gaps.append({"key": "标题", "reason": "标题为空"})

    images, property_pics = _build_images(material_urls, gaps)

    # 运费模板
    freight_id = None
    if product.get("运费模板ID") not in (None, ""):
        try:
            freight_id = int(str(product["运费模板ID"]).strip())
        except ValueError:
            gaps.append({"key": "运费模板", "reason": f"运费模板ID 非整数: {product['运费模板ID']}"})
    else:
        postage_key = (mapping.get("base_fact_keys") or {}).get("postage", "包邮")
        if postage_key in fields:
            if str(fields[postage_key]).strip() == "包邮":
                freight_id = 0
            else:
                gaps.append({"key": "运费模板", "reason": f"包邮字段非包邮: {fields[postage_key]}"})
        else:
            cur_fid = snapshot.get("freight_id")
            if cur_fid is not None:
                freight_id = int(cur_fid)
            else:
                gaps.append({"key": "运费模板", "reason": "缺少运费模板ID/包邮事实"})

    # 发货时效
    bfk = mapping.get("base_fact_keys") or {}
    delivery_key = bfk.get("delivery", "首次上新现货发货时间")
    delivery_delay_day = None
    allowed = (((rule or {}).get("fulfillment_rule") or {}).get("normal_rule") or {}).get("delay_options") or []
    if delivery_key not in fields:
        gaps.append({"key": "发货时效", "reason": f"缺少 {delivery_key}"})
    else:
        try:
            delivery_delay_day = facts_mod.parse_delay(fields[delivery_key], list(allowed))
        except facts_mod.FactError as exc:
            gaps.append({"key": "发货时效", "reason": str(exc)})

    # 尺码表模板
    size_tpl_key = bfk.get("size_template", "尺码表模板ID")
    size_info_template_id = None
    if size_tpl_key in fields:
        raw_tpl = fields[size_tpl_key]
        try:
            if isinstance(raw_tpl, bool):
                raise ValueError
            if isinstance(raw_tpl, int):
                if raw_tpl < 0:
                    raise ValueError
                size_info_template_id = raw_tpl
            else:
                s = str(raw_tpl).strip()
                if s.isdigit():
                    size_info_template_id = int(s)
                else:
                    raise ValueError
        except ValueError:
            gaps.append({"key": "尺码表模板", "reason": f"尺码表模板ID 非整数: {raw_tpl}"})

    # SKU
    price_key = bfk.get("price", "草稿价")
    stock_key = bfk.get("stock", "初始库存")
    skus = []
    for row in sorted(facts.get("skus") or [], key=lambda r: r.get("code") or ""):
        color, size = row.get("color") or "", row.get("size") or ""
        price = stock = None
        if price_key in fields:
            try:
                price = facts_mod.parse_price(fields[price_key])
            except facts_mod.FactError as exc:
                gaps.append({"key": price_key, "reason": str(exc)})
        if stock_key in fields:
            try:
                stock = facts_mod.parse_stock(fields[stock_key])
            except facts_mod.FactError as exc:
                gaps.append({"key": stock_key, "reason": str(exc)})
        skus.append({
            "code": row.get("code") or "", "color": color, "size": size,
            "attrs": {"颜色分类": color, "尺码大小": size},
            "price": price, "stock": stock,
        })

    # 尺码行
    height = None
    height_key = bfk.get("height", "身高")
    if height_key in fields:
        try:
            height = facts_mod.parse_height(fields[height_key])
        except facts_mod.FactError as exc:
            gaps.append({"key": height_key, "reason": str(exc)})
    weight_map = None
    weight_key = bfk.get("weight", "体重区间")
    if weight_key in fields:
        try:
            weight_map = facts_mod.parse_weight(fields[weight_key])
        except facts_mod.FactError as exc:
            gaps.append({"key": weight_key, "reason": str(exc)})
    seen_sizes: list[str] = []
    for row in facts.get("skus") or []:
        s = row.get("size") or ""
        if s and s not in seen_sizes:
            seen_sizes.append(s)
    size_rows = [{"尺码": s, "身高": height, "体重": (weight_map or {}).get(s) if weight_map else None} for s in seen_sizes]

    return {
        "title_group": title_group,
        "format_new_ops": format_new_ops,
        "cleared_pids": cleared_pids,
        "cleared_names": sorted(cleared_names),
        "cleared_name_by_pid": {str(pid): name for name, pid in (
            ((p.get("property_name"), int(p["property_id"])) for p in schema_props or [] if p.get("property_name") in cleared_names)
        )},
        "property_name_by_pid": {
            str(int(p["property_id"])): str(p.get("property_name") or "")
            for p in schema_props or [] if p.get("property_id") is not None
        },
        "images": images,
        "property_pics": property_pics,
        "freight_id": freight_id,
        "delivery_delay_day": delivery_delay_day,
        "size_info_template_id": size_info_template_id,
        "size_rows": size_rows,
        "skus": skus,
        "gaps": gaps,
    }
