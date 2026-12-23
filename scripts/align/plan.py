"""差异计算与有序写入计划。"""
from __future__ import annotations

import hashlib
import json

from scripts.align import snapshot as snapshot_mod

OP_ORDER = [
    "sku_price", "sku_stock", "sku_code", "title_group", "images",
    "freight", "delivery", "size_info", "format_new", "property_pics",
]
_FOUR = ("value", "name", "diy_type", "measure_info")
_TG_KEYS = ("name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id")
_IMG_BUCKETS = ("main", "main_3_4", "white_bg", "detail")


def _four_entries(entries: list[dict]) -> list[dict]:
    return [{k: e.get(k) for k in _FOUR} for e in entries or []]


def _norm_tg(tg: dict | None) -> dict:
    tg = tg or {}
    return {
        "name": str(tg.get("name") or ""),
        "name_prefix": str(tg.get("name_prefix") or ""),
        "name_suffix": str(tg.get("name_suffix") or ""),
        "use_brand_name": bool(tg.get("use_brand_name") or False),
        "standard_brand_id": int(tg.get("standard_brand_id") or 0),
    }


def _attrs_key(attrs: dict | None) -> tuple:
    return tuple(sorted((str(k), str(v)) for k, v in (attrs or {}).items()))


def build_plan(target: dict, snapshot: dict, mapping: dict) -> dict:
    ops: list[dict] = []
    unchanged: list[str] = []
    blocked: list[dict] = list(target.get("gaps") or [])
    seen_blocked = {json.dumps(b, sort_keys=True, ensure_ascii=False) for b in blocked}

    def block(key: str, reason: str) -> None:
        item = {"key": key, "reason": reason}
        sig = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if sig not in seen_blocked:
            seen_blocked.add(sig)
            blocked.append(item)

    # SKU：按规格组合匹配草稿 SKU，不新建
    snap_by_attrs = {_attrs_key(s.get("attrs")): s for s in snapshot.get("skus") or []}
    target_sku_keys = {_attrs_key(sk.get("attrs")) for sk in target.get("skus") or []}
    for sk in target.get("skus") or []:
        code = sk.get("code") or ""
        match = snap_by_attrs.get(_attrs_key(sk.get("attrs")))
        if match is None:
            block(f"sku:{code}", f"草稿中无此规格组合的 SKU，不新建规格；需段2在浏览器把规格改为 {sk.get('attrs')} 并重新保存草稿: {sk.get('attrs')}")
            continue
        sid = int(match["sku_id"])
        if sk.get("price") is not None:
            if int(sk["price"]) == int(match.get("price") or 0):
                unchanged.append(f"sku:{sid}:price")
            else:
                ops.append({"kind": "sku_price", "sku_id": sid, "sku_code": code, "to": int(sk["price"])})
        if sk.get("stock") is not None:
            if int(sk["stock"]) == int(match.get("stock") or 0):
                unchanged.append(f"sku:{sid}:stock")
            else:
                ops.append({"kind": "sku_stock", "sku_id": sid, "sku_code": code, "to": int(sk["stock"])})
        if sk.get("code") and str(sk["code"]) != str(match.get("code") or ""):
            ops.append({"kind": "sku_code", "sku_id": sid, "sku_code": code, "to": str(sk["code"])})
        elif sk.get("code"):
            unchanged.append(f"sku:{sid}:code")
    # 草稿多出的规格组合连接器不删，必须由段2浏览器修正；否则会静默残留
    if target_sku_keys:
        for snap_sku in snapshot.get("skus") or []:
            if _attrs_key(snap_sku.get("attrs")) not in target_sku_keys:
                block("specs:extra", f"草稿含工单外规格组合 {snap_sku.get('attrs')}；连接器不支持增删规格/SKU，需段2在浏览器删除该规格值并重新保存草稿")

    # 标题组
    tg = target.get("title_group")
    if tg is not None:
        cur_tg = _norm_tg(snapshot.get("title_group"))
        if _norm_tg(tg) == cur_tg:
            unchanged.append("title_group")
        else:
            ops.append({"kind": "title_group", "to": {k: tg.get(k) for k in _TG_KEYS}})

    # 图片
    images = target.get("images")
    if images:
        cur_img = snapshot.get("images") or {}
        to_img: dict = {}
        for bucket in _IMG_BUCKETS:
            if bucket not in images:
                continue
            if images[bucket] == cur_img.get(bucket):
                unchanged.append(f"images:{bucket}")
            else:
                to_img[bucket] = images[bucket]
        if to_img:
            ops.append({"kind": "images", "to": to_img})

    # 运费 / 时效 / 尺码模板
    if target.get("freight_id") is not None:
        if int(target["freight_id"]) != int(snapshot.get("freight_id") or 0):
            ops.append({"kind": "freight", "to": int(target["freight_id"])})
        else:
            unchanged.append("freight")
    if target.get("delivery_delay_day") is not None:
        if int(target["delivery_delay_day"]) != int(snapshot.get("delivery_delay_day") or 0):
            ops.append({"kind": "delivery", "to": int(target["delivery_delay_day"])})
        else:
            unchanged.append("delivery")
    if target.get("size_info_template_id") is not None:
        if int(target["size_info_template_id"]) != int(snapshot.get("size_info_template_id") or 0):
            ops.append({"kind": "size_info", "to": int(target["size_info_template_id"])})
        else:
            unchanged.append("size_info")

    # 属性：仅差异覆盖，清场属性受保护
    cleared = {int(p) for p in target.get("cleared_pids") or set()}
    cur_fmt = snapshot.get("format_new") or []
    cur_by_pid: dict[int, list[dict]] = {}
    for e in cur_fmt:
        cur_by_pid.setdefault(int(e["property_id"]), []).append(e)
    # 清场字段连接器不写也不删；若 AI 预填仍非空则阻塞，避免把残留值误报为“无差异”
    cleared_name_by_pid = target.get("cleared_name_by_pid") or {}
    for pid in sorted(cleared):
        if cur_by_pid.get(pid):
            name = cleared_name_by_pid.get(str(pid), "")
            label = f"{name}({pid})" if name else str(pid)
            block(f"clear:{pid}", f"清场字段仍非空 {label}；需段2在浏览器清空并重新保存草稿后再对齐")
    changed: list[int] = []
    overrides: dict[int, list[dict]] = {}
    for pid, entries in (target.get("format_new_ops") or {}).items():
        pid = int(pid)
        if pid in cleared:
            continue
        cur_four = _four_entries(cur_by_pid.get(pid, []))
        if _four_entries(entries) != cur_four:
            changed.append(pid)
            overrides[pid] = entries
    changed.sort()
    if changed:
        data = snapshot_mod.merge_format_new(cur_fmt, overrides, protected=cleared)
        ops.append({"kind": "format_new", "changed": changed, "data": data})
    else:
        all_pids = sorted({int(p) for p in (target.get("format_new_ops") or {}) if int(p) not in cleared} | set(cur_by_pid))
        unchanged.append("format_new:" + ",".join(str(p) for p in all_pids))

    # 属性图
    pp = target.get("property_pics")
    if pp:
        cur_pp = snapshot.get("property_pics") or {}
        to_pp: dict = {}
        for pid, urls in pp.items():
            if list(cur_pp.get(str(pid)) or []) == list(urls):
                unchanged.append(f"property_pics:{pid}")
            else:
                to_pp[str(pid)] = {"urls": list(urls)}
        if to_pp:
            ops.append({"kind": "property_pics", "to": to_pp})

    order = {k: i for i, k in enumerate(OP_ORDER)}
    ops.sort(key=lambda op: order.get(op["kind"], len(OP_ORDER)))
    return {"ops": ops, "unchanged": unchanged, "blocked": blocked}


def plan_hash(plan: dict) -> str:
    text = json.dumps(plan.get("ops") or [], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
