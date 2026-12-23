"""Base 事实解析：金额/库存/时效/身高体重/成分/选项/品牌。"""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Callable


class FactError(ValueError):
    pass


def _dec(raw: Any) -> Decimal:
    if raw is None or isinstance(raw, bool):
        raise FactError(f"无法解析数值: {raw!r}")
    text = str(raw).strip()
    if text == "":
        raise FactError("数值为空")
    try:
        d = Decimal(text)
    except InvalidOperation as exc:
        raise FactError(f"无法解析数值: {raw!r}") from exc
    if not d.is_finite():
        raise FactError(f"数值必须有限: {raw!r}")
    return d


def parse_price(text: Any) -> int:
    d = _dec(text)
    if d <= 0:
        raise FactError(f"价格必须大于 0: {text!r}")
    if d.as_tuple().exponent < -2:
        raise FactError(f"价格最多两位小数: {text!r}")
    return int(d * 100)


def parse_stock(text: Any) -> int:
    if isinstance(text, bool) or text is None:
        raise FactError(f"库存必须是非负整数: {text!r}")
    if isinstance(text, int):
        if text < 0:
            raise FactError(f"库存不能为负: {text!r}")
        return text
    s = str(text).strip()
    if not re.fullmatch(r"\d+", s):
        raise FactError(f"库存必须是非负整数: {text!r}")
    return int(s)


_DELAY_MAP = {0: 9999, 24: 1, 48: 2}


def parse_delay(text: Any, allowed: list[int]) -> int:
    hours: int | None = None
    if isinstance(text, dict):
        v = text.get("小时")
        if v is not None and not isinstance(v, bool):
            try:
                hours = int(str(v).strip())
            except ValueError:
                hours = None
    elif isinstance(text, bool):
        hours = None
    elif isinstance(text, int):
        hours = text
    elif isinstance(text, str):
        if text.strip().startswith("{"):
            try:
                return parse_delay(json.loads(text), allowed)
            except ValueError:
                raise FactError(f"无法识别的发货时效: {text!r}")
        m = re.fullmatch(r"\s*(\d+)\s*(?:小时)?\s*", text)
        if m:
            hours = int(m.group(1))
    if hours is None or hours not in _DELAY_MAP:
        raise FactError(f"无法识别的发货时效: {text!r}")
    code = _DELAY_MAP[hours]
    if code not in allowed:
        raise FactError(f"发货时效映射 {hours}小时→{code} 不在可选值 {allowed}")
    return code


def _load_obj(text: Any, label: str) -> dict:
    if isinstance(text, dict):
        return text
    if isinstance(text, str):
        try:
            obj = json.loads(text)
        except ValueError as exc:
            raise FactError(f"{label} 不是合法 JSON: {text!r}") from exc
        if isinstance(obj, dict):
            return obj
    raise FactError(f"{label} 格式错误: {text!r}")


def _mm(d: dict, label: str) -> dict:
    lo = d.get("min", d.get("最小"))
    hi = d.get("max", d.get("最大"))
    if isinstance(lo, bool) or isinstance(hi, bool) or lo is None or hi is None:
        raise FactError(f"{label} 缺少最小/最大: {d!r}")
    try:
        lo_i, hi_i = int(str(lo).strip()), int(str(hi).strip())
    except ValueError as exc:
        raise FactError(f"{label} 非整数: {d!r}") from exc
    if lo_i > hi_i:
        raise FactError(f"{label} 最小值大于最大值: {d!r}")
    return {"min": lo_i, "max": hi_i}


def parse_height(text: Any) -> dict:
    return _mm(_load_obj(text, "身高"), "身高")


def parse_weight(text: Any) -> dict[str, dict]:
    raw = _load_obj(text, "体重区间")
    out: dict[str, dict] = {}
    for size, rng in raw.items():
        out[str(size)] = _mm(_load_obj(rng, f"体重区间[{size}]"), f"体重区间[{size}]")
    if not out:
        raise FactError("体重区间为空")
    return out


_RE_PCT_FIRST = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*([^\s\d%]+)")
_RE_NAME_FIRST = re.compile(r"([^\s\d%]+?)\s*(\d+(?:\.\d+)?)\s*%")


def parse_composition(text: str) -> list[dict]:
    if not isinstance(text, str) or not text.strip():
        raise FactError("成分含量为空")
    a = list(_RE_PCT_FIRST.finditer(text))
    b = list(_RE_NAME_FIRST.finditer(text))
    picks: list[tuple[str, Decimal]] = []
    if a and b:
        use_a = a[0].start() <= b[0].start()
    else:
        use_a = bool(a)
    if use_a:
        picks = [(m.group(2).strip(), Decimal(m.group(1))) for m in a]
    else:
        picks = [(m.group(1).strip(), Decimal(m.group(2))) for m in b]
    if not picks:
        raise FactError(f"无法解析成分含量: {text!r}")
    total = sum((p for _, p in picks), Decimal(0))
    if total != Decimal(100):
        raise FactError(f"成分含量合计 {total} ≠ 100: {text!r}")
    out = []
    for name, pct in picks:
        if not name:
            raise FactError(f"成分名称为空: {text!r}")
        norm = pct.normalize()
        s = format(norm, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        out.append({"name": name, "pct": s})
    return out


_BRACKET_RE = re.compile(r"[（(]\s*([^（()）]+?)\s*[)）]")


def _aliases(name: str) -> set[str]:
    s = name.strip().casefold()
    out = {s} if s else set()
    m = _BRACKET_RE.search(name)
    if m:
        inner = m.group(1).strip().casefold()
        main = _BRACKET_RE.sub("", name).strip().casefold()
        if inner:
            out.add(inner)
        if main:
            out.add(main)
    return out


def option_lookup(options: list[dict], value: str) -> dict | None:
    wanted = _aliases(str(value))
    if not wanted:
        return None
    hits: dict[int, dict] = {}
    for opt in options or []:
        cands = _aliases(str(opt.get("name") or ""))
        if cands & wanted:
            vid = int(opt.get("value_id"))
            hits[vid] = {"value_id": vid, "name": str(opt.get("name") or "")}
    if len(hits) != 1:
        return None
    return next(iter(hits.values()))


_NO_BRAND = {"brand_id": 596120136, "matched_name": "无品牌", "query": "无品牌"}


def _brand_names(item: dict) -> list[str]:
    names = []
    for k in ("name_cn", "name_en", "brand_name_c_n", "brand_name_e_n", "name"):
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            names.append(v.strip())
    return names


def lookup_brand_id(lookup: Callable[[str], list[dict]], name: str) -> dict | None:
    name = (name or "").strip()
    if not name:
        return None
    if name == "无品牌":
        return dict(_NO_BRAND)
    tokens = name.split()
    raw_variants = [name, "".join(tokens), " ".join(tokens[:2]), " ".join(tokens[:3])]
    variants: list[str] = []
    for v in raw_variants:
        if v and len(v) >= 2 and v not in variants:
            variants.append(v)
    for q in variants:
        items = lookup(q) or []
        ids: set[int] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            bid = item.get("brand_id")
            if bid is None:
                continue
            names = {n.casefold() for n in _brand_names(item)}
            if q.casefold() in names:
                ids.add(int(bid))
        if len(ids) == 1:
            return {"brand_id": next(iter(ids)), "matched_name": q, "query": q}
    return None


_PRODUCT_KEYS = ("草稿ID", "运费模板ID", "标题", "类目", "资料版本号")


def build_facts(field_rows: dict[str, dict], sku_rows: list[dict], product: dict, mapping: dict) -> dict:
    fields: dict[str, Any] = {}
    for key, row in (field_rows or {}).items():
        if not isinstance(row, dict):
            continue
        if row.get("状态") != "已填":
            continue
        val = row.get("值")
        if val is None or (isinstance(val, str) and val.strip() == ""):
            continue
        fields[key] = val
    cols = mapping.get("sku_columns") or {}
    c_color, c_size, c_code = cols.get("color", "颜色"), cols.get("size", "尺码"), cols.get("code", "商品编码")
    skus: list[dict] = []
    for row in sku_rows or []:
        code = str(row.get(c_code) or "").strip()
        color = str(row.get(c_color) or "").strip()
        size = str(row.get(c_size) or "").strip()
        if not (code or color or size):
            continue
        skus.append({"code": code, "color": color, "size": size})
    prod = {k: (product or {}).get(k) for k in _PRODUCT_KEYS}
    gaps: list[dict] = []
    for k in ("草稿ID", "标题", "类目"):
        if prod.get(k) in (None, ""):
            gaps.append({"key": k, "reason": f"商品资料缺少 {k}"})
    if not skus:
        gaps.append({"key": "SKU", "reason": "SKU 图片明细为空"})
    return {"fields": fields, "skus": skus, "product": prod, "gaps": gaps}
