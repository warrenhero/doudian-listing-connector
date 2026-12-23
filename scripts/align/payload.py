"""请求体构造（commit:false 强约束）与回读断言。"""
from __future__ import annotations

import hashlib
import json


class PayloadError(ValueError):
    pass


def stock_payload(sku_id: int, current: int, target: int, config: dict) -> dict:
    mode = config.get("stock_mode", "absolute")
    key = (config.get("sku_fields") or {}).get("stock", "stock_num")
    if mode == "absolute":
        return {"sku_id": int(sku_id), key: int(target)}
    if mode == "delta":
        body = {
            "sku_id": int(sku_id), key: int(target) - int(current),
            "incremental": True,
            "idempotent_id": hashlib.sha256(f"{sku_id}:{current}->{target}".encode("utf-8")).hexdigest()[:16],
        }
        return body
    raise PayloadError(f"未知 stock_mode: {mode}")


_PRODUCT_ID = "__product_id__"


def build_call(op: dict, *, product_id: str, config: dict) -> dict:
    kind = op.get("kind")
    endpoints = config.get("endpoints") or {}
    sku_fields = config.get("sku_fields") or {}
    if kind in ("sku_price", "sku_stock", "sku_code"):
        if kind == "sku_price":
            data = {"sku_id": int(op["sku_id"]), sku_fields.get("price", "price"): int(op["to"])}
        elif kind == "sku_code":
            data = {"sku_id": int(op["sku_id"]), sku_fields.get("code", "code"): str(op["to"])}
        else:
            data = stock_payload(int(op["sku_id"]), int(op.get("current") or 0), int(op["to"]), config)
        return {"method": "POST", "path": endpoints[kind], "data": data}

    data: dict = {"product_id": str(product_id), "commit": False}
    if kind == "title_group":
        to = op["to"]
        for k in ("name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id"):
            data[k] = to.get(k)
    elif kind == "images":
        to = op["to"]
        if "main" in to:
            data["pic"] = "|".join(str(u) for u in to["main"])
        if "main_3_4" in to:
            data["main_image_three_to_four"] = "|".join(str(u) for u in to["main_3_4"])
        if "white_bg" in to:
            data["white_back_ground_pic_url"] = str(to["white_bg"])
        if "detail" in to:
            data["description"] = "|".join(str(u) for u in to["detail"])
    elif kind == "freight":
        data["freight_id"] = int(op["to"])
    elif kind == "delivery":
        data["delivery_delay_day"] = int(op["to"])
    elif kind == "size_info":
        data["size_info_template_id"] = int(op["to"])
    elif kind == "format_new":
        data["product_format_new"] = json.dumps(op["data"], ensure_ascii=False, separators=(",", ":"))
    elif kind == "property_pics":
        to = op["to"]
        data["category_property_pics"] = {
            str(pid): {"urls": list(v["urls"] if isinstance(v, dict) else v)} for pid, v in to.items()
        }
    else:
        raise PayloadError(f"未知 op kind: {kind}")
    if data.get("commit") is not False:
        raise PayloadError("commit 必须为 false")
    return {"method": "POST", "path": endpoints["product_edit"], "data": data}


def _norm_tg(tg: dict | None) -> dict:
    tg = tg or {}
    return {
        "name": str(tg.get("name") or ""),
        "name_prefix": str(tg.get("name_prefix") or ""),
        "name_suffix": str(tg.get("name_suffix") or ""),
        "use_brand_name": bool(tg.get("use_brand_name") or False),
        "standard_brand_id": int(tg.get("standard_brand_id") or 0),
    }


def _four(entries: list[dict]) -> list[dict]:
    return [{k: e.get(k) for k in ("value", "name", "diy_type", "measure_info")} for e in entries or []]


def verify_op(op: dict, current: dict, *, stock_mode: str = "absolute") -> list[str]:
    kind = op.get("kind")
    out: list[str] = []
    if kind == "title_group":
        want, got = _norm_tg(op["to"]), _norm_tg(current.get("title_group"))
        for k in want:
            if want[k] != got[k]:
                out.append(f"title_group.{k} 未生效: 期望 {want[k]!r}，实际 {got[k]!r}")
    elif kind == "images":
        img = current.get("images") or {}
        for bucket, want in (op.get("to") or {}).items():
            got = img.get(bucket)
            if got != want:
                out.append(f"images.{bucket} 未生效: 期望 {want!r}，实际 {got!r}")
    elif kind == "freight":
        got = current.get("freight_id")
        if int(got or 0) != int(op["to"]):
            out.append(f"freight_id 未生效: 期望 {op['to']}，实际 {got}")
    elif kind == "delivery":
        got = current.get("delivery_delay_day")
        if int(got or 0) != int(op["to"]):
            out.append(f"delivery_delay_day 未生效: 期望 {op['to']}，实际 {got}")
    elif kind == "size_info":
        got = current.get("size_info_template_id")
        if int(got or 0) != int(op["to"]):
            out.append(f"size_info_template_id 未生效: 期望 {op['to']}，实际 {got}")
    elif kind == "format_new":
        cur_by_pid: dict[int, list[dict]] = {}
        for e in current.get("format_new") or []:
            cur_by_pid.setdefault(int(e["property_id"]), []).append(e)
        data = op.get("data") or {}
        for pid in op.get("changed") or []:
            want = _four(data.get(str(pid), []))
            got = _four(cur_by_pid.get(int(pid), []))
            if want != got:
                w = ",".join(str(e.get("name")) for e in want) or "空"
                g = ",".join(str(e.get("name")) for e in got) or "空"
                out.append(f"format_new {pid} 未生效: 期望 {w}，实际 {g}")
    elif kind == "property_pics":
        cur_pp = current.get("property_pics") or {}
        for pid, v in (op.get("to") or {}).items():
            want = list(v["urls"] if isinstance(v, dict) else v)
            got = list(cur_pp.get(str(pid)) or [])
            if got != want:
                out.append(f"property_pics {pid} 未生效: 期望 {want!r}，实际 {got!r}")
    elif kind in ("sku_price", "sku_stock", "sku_code"):
        sid = int(op["sku_id"])
        sku = next((s for s in current.get("skus") or [] if int(s["sku_id"]) == sid), None)
        if sku is None:
            out.append(f"{kind} SKU {sid} 回读不存在")
        else:
            field = {"sku_price": "price", "sku_stock": "stock", "sku_code": "code"}[kind]
            want = op["to"]
            got = sku.get(field)
            same = str(got) == str(want) if kind == "sku_code" else int(got or 0) == int(want)
            if not same:
                out.append(f"{kind} SKU {sid} {field} 未生效: 期望 {want!r}，实际 {got!r}")
    else:
        out.append(f"未知 op kind: {kind}")
    return out
