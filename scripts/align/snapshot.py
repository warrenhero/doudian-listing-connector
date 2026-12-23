"""商品详情快照：归一化、product_format_new 合并、指纹与留底。"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any


class SnapshotError(ValueError):
    pass


_IMG_RE = re.compile(r'<img[^>]+src="([^"]+)"')


def _pick(d: dict, *keys: str) -> Any:
    for k in keys:
        if k in d:
            return d[k]
    return None


def _norm_entry(entry: dict, fallback_pid: int | None = None) -> dict:
    pid = _pick(entry, "property_id", "PropertyId")
    if pid is None:
        pid = fallback_pid
    if pid is None:
        raise SnapshotError(f"属性条目缺少 property_id: {entry}")
    mi = entry.get("measure_info")
    if isinstance(mi, str):
        mi = json.loads(mi)
    return {
        "property_id": int(pid),
        "name": str(_pick(entry, "name", "Name") if _pick(entry, "name", "Name") is not None else ""),
        "value": int(_pick(entry, "value", "Value") or 0),
        "diy_type": int(entry.get("diy_type") or 0),
        "measure_info": mi,
    }


def normalize_format_new(raw: Any) -> list[dict]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        raw = json.loads(raw)
    if raw is None:
        return []
    out: list[dict] = []
    if isinstance(raw, dict):
        for pid, entries in raw.items():
            for e in entries or []:
                out.append(_norm_entry(e, int(pid)))
    elif isinstance(raw, list):
        for e in raw:
            out.append(_norm_entry(e))
    else:
        raise SnapshotError(f"无法识别的 product_format_new: {type(raw).__name__}")
    out.sort(key=lambda e: e["property_id"])
    return out


def _four(e: dict) -> dict:
    return {"value": e["value"], "name": e["name"], "diy_type": e["diy_type"], "measure_info": e.get("measure_info")}


def _by_pid(entries: list[dict]) -> dict[int, list[dict]]:
    m: dict[int, list[dict]] = {}
    for e in entries:
        m.setdefault(int(e["property_id"]), []).append(_four(e))
    return m


def merge_format_new(current: list[dict], overrides: dict[int, list[dict]], protected: set[int]) -> dict[str, list[dict]]:
    ncur = [_norm_entry(e) for e in current]
    before = _by_pid(ncur)
    merged: dict[int, list[dict]] = {pid: list(v) for pid, v in before.items()}
    for pid, entries in overrides.items():
        merged[int(pid)] = [_four(_norm_entry(e, int(pid))) for e in entries]
    for pid in protected:
        pid = int(pid)
        a = json.dumps(before.get(pid, []), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        b = json.dumps(merged.get(pid, []), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if a != b:
            raise SnapshotError(f"受保护属性 {pid} 被改动")
    return {str(pid): entries for pid, entries in merged.items()}


def _parse_url_list(val: Any) -> list[str]:
    if not val:
        return []
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except ValueError:
            return []
    if isinstance(val, list):
        return [str(u) for u in val if u]
    return []


def _property_pics(detail: dict) -> dict[str, list[str]]:
    raw = detail.get("property_pics") or detail.get("category_property_pics") or {}
    out: dict[str, list[str]] = {}
    if not isinstance(raw, dict):
        return out
    for pid, val in raw.items():
        if isinstance(val, dict):
            urls = val.get("urls") or []
        elif isinstance(val, list):
            urls = val
        else:
            urls = []
        out[str(pid)] = [str(u) for u in urls if u]
    return out


def snapshot_detail(detail: dict) -> dict:
    if not isinstance(detail, dict):
        raise SnapshotError("商品详情必须为 dict")
    desc = detail.get("description") or ""
    main_34 = detail.get("main_pic_3_4")
    if not isinstance(main_34, list):
        main_34 = _parse_url_list(detail.get("main_image_three_to_four"))
    specs: list[dict] = []
    for sp in detail.get("specs") or []:
        specs.append({
            "property_id": int(sp.get("property_id") or 0),
            "name": str(sp.get("name") or ""),
            "values": [{"name": str(v.get("name") or ""), "value_id": v.get("value_id"), "detail_id": v.get("detail_id")}
                       for v in sp.get("values") or []],
        })
    skus: list[dict] = []
    for sk in detail.get("spec_prices") or []:
        attrs: dict[str, str] = {}
        remarks: dict[str, str] = {}
        for p in sk.get("sell_properties") or []:
            pname = str(p.get("property_name") or "")
            attrs[pname] = str(p.get("value_name") or "")
            if p.get("remark"):
                remarks[pname] = str(p["remark"])
        skus.append({
            "sku_id": int(sk.get("sku_id") or 0),
            "price": int(sk.get("price") or 0),
            "stock": int(sk.get("stock_num") or 0),
            "code": str(sk.get("code") or ""),
            "attrs": attrs,
            "detail_ids": [int(x) for x in sk.get("spec_detail_ids") or []],
            "remarks": remarks,
        })
    return {
        "product_id": str(detail.get("product_id") or ""),
        "title_group": {
            "name": str(detail.get("name") or ""),
            "name_prefix": detail.get("name_prefix"),
            "name_suffix": detail.get("name_suffix"),
            "use_brand_name": detail.get("use_brand_name"),
            "standard_brand_id": int(detail.get("standard_brand_id") or 0),
        },
        "size_info_template_id": int(detail.get("size_info_template_id") or 0),
        "freight_id": int(detail.get("freight_id") or 0),
        "delivery_delay_day": int(detail.get("delivery_delay_day") or 0),
        "images": {
            "main": [str(u) for u in detail.get("pic") or [] if u],
            "main_3_4": [str(u) for u in main_34 if u],
            "white_bg": str(detail.get("white_back_ground_pic_url") or ""),
            "detail": _IMG_RE.findall(desc),
        },
        "specs": specs,
        "skus": skus,
        "format_new": normalize_format_new(detail.get("product_format_new")),
        "property_pics": _property_pics(detail),
        "status": {
            "status": detail.get("status"),
            "check_status": detail.get("check_status"),
            "draft_status": detail.get("draft_status"),
        },
        "update_time": detail.get("update_time"),
    }


def fingerprint(snapshot: dict) -> str:
    body = {k: v for k, v in snapshot.items() if k != "update_time"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def save_backup(snapshot: dict, root: Path, product_id: str, now: str) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    ts = re.sub(r"[^0-9A-Za-z]", "", now)
    base = f"{product_id}-{ts}"
    path = root / f"{base}.json"
    seq = 1
    while path.exists():
        path = root / f"{base}-{seq}.json"
        seq += 1
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
