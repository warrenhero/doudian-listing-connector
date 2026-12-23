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


def _brief_entries(entries: list[dict]) -> str:
    if not entries:
        return "空"
    parts = []
    for e in entries:
        val = e.get("value")
        if val in (None, "", []):
            val = e.get("name")
        if val in (None, "", []):
            continue
        if isinstance(val, (list, tuple)):
            val = "/".join(str(x) for x in val)
        if isinstance(val, dict):
            val = json.dumps(val, ensure_ascii=False, sort_keys=True)
        parts.append(str(val))
    return "、".join(p for p in parts if p) or "空"


def describe_ops(plan: dict, target: dict | None = None, snapshot: dict | None = None) -> list[dict]:
    """把 ops 展开为人可核对的明细：属性映射属性名，每条带 from → to。"""
    target = target or {}
    snapshot = snapshot or {}
    snap_skus = {int(s.get("sku_id") or 0): s for s in snapshot.get("skus") or []}
    name_by_pid = {str(k): str(v) for k, v in (target.get("property_name_by_pid") or {}).items()}
    for pid, name in (target.get("cleared_name_by_pid") or {}).items():
        name_by_pid.setdefault(str(pid), str(name))
    cur_fmt_by_pid: dict[int, list[dict]] = {}
    for e in snapshot.get("format_new") or []:
        cur_fmt_by_pid.setdefault(int(e.get("property_id") or 0), []).append(e)
    cur_img = snapshot.get("images") or {}
    cur_pp = snapshot.get("property_pics") or {}

    out: list[dict] = []
    for op in plan.get("ops") or []:
        kind = op.get("kind")
        if kind in ("sku_price", "sku_stock", "sku_code"):
            sk = snap_skus.get(int(op.get("sku_id") or 0)) or {}
            field = {"sku_price": "price", "sku_stock": "stock", "sku_code": "code"}[kind]
            out.append({
                "kind": kind, "sku_id": op.get("sku_id"), "sku_code": op.get("sku_code"),
                "attrs": sk.get("attrs") or {},
                "field": field, "from": sk.get(field), "to": op.get("to"),
                "summary": f"{op.get('sku_code') or op.get('sku_id')} {field}: {sk.get(field)} → {op.get('to')}",
            })
        elif kind == "title_group":
            out.append({
                "kind": kind, "from": _norm_tg(snapshot.get("title_group")), "to": _norm_tg(op.get("to")),
                "summary": f"标题组: {_norm_tg(snapshot.get('title_group')).get('name')} → {_norm_tg(op.get('to')).get('name')}",
            })
        elif kind == "images":
            for bucket, to_val in (op.get("to") or {}).items():
                from_val = cur_img.get(bucket)
                n_from = len(from_val) if isinstance(from_val, list) else (1 if from_val else 0)
                n_to = len(to_val) if isinstance(to_val, list) else (1 if to_val else 0)
                out.append({
                    "kind": kind, "bucket": bucket, "from": from_val, "to": to_val,
                    "summary": f"图片[{bucket}]: {n_from} 张 → {n_to} 张",
                })
        elif kind == "freight":
            out.append({"kind": kind, "from": snapshot.get("freight_id"), "to": op.get("to"),
                        "summary": f"运费模板: {snapshot.get('freight_id')} → {op.get('to')}"})
        elif kind == "delivery":
            out.append({"kind": kind, "from": snapshot.get("delivery_delay_day"), "to": op.get("to"),
                        "summary": f"发货时效: {snapshot.get('delivery_delay_day')} → {op.get('to')}"})
        elif kind == "size_info":
            out.append({"kind": kind, "from": snapshot.get("size_info_template_id"), "to": op.get("to"),
                        "summary": f"尺码表模板: {snapshot.get('size_info_template_id')} → {op.get('to')}"})
        elif kind == "format_new":
            tgt_ops = target.get("format_new_ops") or {}
            for pid in op.get("changed") or []:
                pid = int(pid)
                frm = _four_entries(cur_fmt_by_pid.get(pid, []))
                to_entries = tgt_ops.get(pid) or tgt_ops.get(str(pid)) or []
                to_four = _four_entries(to_entries)
                pname = name_by_pid.get(str(pid), str(pid))
                out.append({
                    "kind": kind, "property_id": pid, "property_name": pname,
                    "from": frm, "to": to_four,
                    "summary": f"{pname}({pid}): {_brief_entries(frm)} → {_brief_entries(to_four)}",
                })
        elif kind == "property_pics":
            for pid, val in (op.get("to") or {}).items():
                to_urls = (val or {}).get("urls") if isinstance(val, dict) else val
                from_urls = cur_pp.get(str(pid)) or []
                pname = name_by_pid.get(str(pid), str(pid))
                out.append({
                    "kind": kind, "property_id": pid, "property_name": pname,
                    "from": from_urls, "to": list(to_urls or []),
                    "summary": f"属性图[{pname}({pid})]: {len(from_urls)} 张 → {len(to_urls or [])} 张",
                })
        else:
            out.append(dict(op))
    return out


def plan_hash(plan: dict) -> str:
    text = json.dumps(plan.get("ops") or [], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
