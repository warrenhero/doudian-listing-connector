"""段 2 建草稿工单：槽位规划 + 最小浏览器建草稿 + 固定操作步骤 + 可落盘 job。"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from scripts.align import facts
from scripts.common import cli_io
from scripts.common.cli_io import UsageError
from scripts.common.config import load_config, load_mapping
from scripts.common.base_repo import BaseRepo

_IMG_EXTS = (".jpg", ".jpeg", ".png")
_NON_ATTR_KEYS = {
    "品牌", "草稿价", "初始库存", "身高", "体重区间", "首次上新现货发货时间", "包邮", "类目",
}


class TicketError(ValueError):
    pass


def _check_url(url, label: str) -> None:
    if not isinstance(url, str) or not url.startswith("https://"):
        raise TicketError(f"{label} URL 必须以 https:// 开头: {url!r}")
    path = url.split("?", 1)[0].split("#", 1)[0].lower()
    last = path.rsplit("/", 1)[-1]
    dot = last.rfind(".")
    if dot != -1 and not last[dot:].endswith(_IMG_EXTS):
        raise TicketError(f"{label} 仅支持 .jpg/.jpeg/.png: {url!r}")


def _plan_slots(material_urls: dict | None) -> dict:
    if not material_urls:
        return {"main": [], "main_3_4": [], "detail": [], "more": []}
    raw_main = material_urls.get("main") or []
    if len(raw_main) > 5:
        raise TicketError(f"主图槽位超过上限 5: {len(raw_main)}")
    main = list(raw_main)
    for u in main:
        _check_url(u, "main")
    white_bg = material_urls.get("white_bg")
    if len(main) < 5 and white_bg:
        _check_url(white_bg, "white_bg")
        main.append(white_bg)
    main_3_4 = list(material_urls.get("main_3_4") or [])
    if len(main_3_4) > 1:
        raise TicketError(f"3:4 主图槽位超过上限 1: {len(main_3_4)}")
    for u in main_3_4:
        _check_url(u, "main_3_4")
    detail = list(material_urls.get("detail") or [])
    if len(detail) > 50:
        raise TicketError(f"详情图槽位超过上限 50: {len(detail)}")
    for u in detail:
        _check_url(u, "detail")
    more = list(material_urls.get("more") or material_urls.get("water_label") or [])
    for u in more:
        _check_url(u, "more")
    return {"main": main, "main_3_4": main_3_4, "detail": detail, "more": more}


def _value(field_rows: dict, key: str):
    row = field_rows.get(key)
    if not isinstance(row, dict) or row.get("状态") != "已填":
        return None
    val = row.get("值")
    if val is None or (isinstance(val, str) and not val.strip()):
        return None
    return val


def _steps(category_path: str) -> list[str]:
    return [
        "打开抖店建品页 /ffa/g/create（浏览器只用 Ego Browser；先保存断点：款号、素材目录、已传图片、步骤）",
        "按工单 images/slots 顺序上传：主图 main（最多 5）、3:4 主图 main_3_4（最多 1）、详情图 detail（最多 50）与补充素材 more（水洗标等）",
        "填写工单标题 → 点「确认信息，继续生成」→ 等 AI 预填完成 → 核对/手动选择类目为工单 category_path",
        "最小建草稿：修改颜色分类=蓝色、尺码大小=XS,S,M,L（顺序一致）；清空 clear 8 字段；清空 AI 尺码表估算值并填工单 size_rows 的身高/体重区间；仓促勾选发货时效 48 小时（若页面可改）",
        "只点「保存草稿」不提交审核；记下纯数字草稿ID，并保存断点（已保存草稿ID、素材URL、下一步）",
        "执行 writeback 回写 Base；跑 align --dry-run 查看连接器待补字段（品牌/属性/发货/运费/SKU 价/库存/编码），展示 diff 并确认后再实写",
        "段 3 对齐后复跑 align --dry-run 确认 ops=[] 且 blocked=[]；单店日限 ≤50 款、串行错峰、失败重试 ≤3 次",
    ]


def build_ticket(repo, product_rid: str, *, field_rows: dict[str, dict], sku_rows: list[dict],
                 schema_props: list[dict], snapshot: dict, mapping: dict, config: dict,
                 material_urls: dict | None = None, product: dict | None = None) -> dict:
    snapshot = snapshot or {}
    mapping = mapping or {}
    slots = _plan_slots(material_urls)
    cleared = list(mapping.get("cleared_keys") or [])
    cleared_set = set(cleared)
    sku_cols = mapping.get("sku_columns") or {}
    c_color = sku_cols.get("color", "颜色")
    c_size = sku_cols.get("size", "尺码")
    c_code = sku_cols.get("code", "商品编码")

    skus = []
    colors: list[str] = []
    sizes: list[str] = []
    price_raw = _value(field_rows, "草稿价")
    stock_raw = _value(field_rows, "初始库存")
    for row in sku_rows or []:
        color = str(row.get(c_color) or "").strip()
        size = str(row.get(c_size) or "").strip()
        code = str(row.get(c_code) or "").strip()
        skus.append({"code": code, "color": color, "size": size,
                     "price": "" if price_raw is None else str(price_raw),
                     "stock": "" if stock_raw is None else str(stock_raw)})
        if color and color not in colors:
            colors.append(color)
        if size and size not in sizes:
            sizes.append(size)

    title = str(_value(field_rows, "标题") or "")
    if not title and product:
        title = str(product.get("标题") or "")
    brand = str(_value(field_rows, "品牌") or "")

    delivery = None
    raw_delay = _value(field_rows, "首次上新现货发货时间")
    if raw_delay is not None:
        allowed = list(config.get("delay_options") or [9999, 1, 2])
        try:
            delivery = facts.parse_delay(raw_delay, allowed)
        except facts.FactError:
            delivery = None
    freight = None
    prod_freight = (product or {}).get("运费模板ID")
    if prod_freight not in (None, ""):
        try:
            freight = int(str(prod_freight).strip())
        except ValueError:
            freight = None
    if freight is None:
        freight = 0 if str(_value(field_rows, "包邮") or "").strip() == "包邮" else None

    attributes = {
        k: (row.get("值") if isinstance(row, dict) else row)
        for k, row in field_rows.items()
        if isinstance(row, dict) and row.get("状态") == "已填"
        and k not in cleared_set and k not in _NON_ATTR_KEYS
    }
    attribute_meta: dict[str, dict] = {}
    if schema_props:
        by_name = {str(p.get("property_name") or ""): p for p in schema_props}
        for name, raw in attributes.items():
            prop = by_name.get(name)
            if not prop:
                continue
            ptype = str(prop.get("type") or "")
            raw_vals = raw if isinstance(raw, list) else [raw]
            if ptype in ("select", "multi_select"):
                norm = _job_attr_value(raw, ptype)
                raw_vals = norm if isinstance(norm, list) else [norm]
            vals = raw_vals
            opts = prop.get("options") or []
            if ptype in ("select", "multi_select"):
                custom = [str(v) for v in vals if not facts.option_lookup(opts, str(v))]
            else:
                custom = []
            attribute_meta[name] = {
                "type": ptype,
                "required": bool(prop.get("required")),
                "allow_custom": bool(prop.get("diy_type")),
                "option_count": len(opts),
                "custom_values": custom,
            }

    height = None
    raw_h = _value(field_rows, "身高")
    if raw_h is not None:
        try:
            height = facts.parse_height(raw_h)
        except facts.FactError:
            height = None
    weight_map = None
    raw_w = _value(field_rows, "体重区间")
    if raw_w is not None:
        try:
            weight_map = facts.parse_weight(raw_w)
        except facts.FactError:
            weight_map = None
    size_rows = [{"尺码": s, "身高": height, "体重": (weight_map.get(s) if weight_map else None)} for s in sizes]

    draft_id = ""
    category_path = str(snapshot.get("category_path") or "")
    if repo is not None:
        try:
            prod = repo.get_record("products", product_rid)
            draft_id = str(prod.get("草稿ID") or "")
            if not category_path:
                category_path = str(prod.get("类目") or "")
        except Exception:
            draft_id = ""
    category_leaf_id = int(snapshot.get("category_leaf_id") or 0)
    return {
        "style_key": str((product or {}).get("款式键") or ""),
        "product_rid": product_rid,
        "draft_id": draft_id,
        "category_path": category_path,
        "category_leaf_id": category_leaf_id,
        "slots": slots,
        "expect": {
            "title": title,
            "brand": brand,
            "delivery_delay_day": delivery,
            "freight_id": freight,
            "specs": {"颜色分类": colors, "尺码大小": sizes},
            "attributes": attributes,
            "size_rows": size_rows,
        },
        "clear": cleared,
        "skus": skus,
        "attribute_meta": attribute_meta,
        "strategy": "browser_minimal_then_connector_align",
        "steps": _steps(category_path),
    }


_IMAGE_EXTS = (".jpg", ".jpeg", ".png")


def _natural_key(path: Path) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def _scan_local_images(images_dir: str) -> tuple[dict, list[str]]:
    root = Path(images_dir).expanduser().resolve()
    if not root.is_dir():
        raise TicketError(f"本地素材目录不存在: {root}")
    buckets: dict[str, list[str]] = {"main": [], "main_3_4": [], "detail": [], "white_bg": [], "more": []}
    unmatched: list[str] = []
    for fp in sorted((p for p in root.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_EXTS), key=_natural_key):
        stem = fp.stem.lower()
        if stem.startswith(("main_3_4", "main-3-4", "main34")):
            buckets["main_3_4"].append(str(fp))
        elif stem.startswith("main"):
            buckets["main"].append(str(fp))
        elif stem.startswith("detail"):
            buckets["detail"].append(str(fp))
        elif stem.startswith("white"):
            buckets["white_bg"].append(str(fp))
        elif stem.startswith(("more", "water")):
            buckets["more"].append(str(fp))
        else:
            unmatched.append(str(fp))
    if len(buckets["main"]) > 5:
        raise TicketError(f"主图槽位超过上限 5: {len(buckets['main'])}")
    if len(buckets["main_3_4"]) > 1:
        raise TicketError(f"3:4 主图槽位超过上限 1: {len(buckets['main_3_4'])}")
    if len(buckets["detail"]) > 50:
        raise TicketError(f"详情图槽位超过上限 50: {len(buckets['detail'])}")
    if len(buckets["white_bg"]) > 1:
        raise TicketError(f"白底图只能有 1 张: {len(buckets['white_bg'])}")
    out = {
        "main": buckets["main"],
        "main_3_4": buckets["main_3_4"],
        "detail": buckets["detail"],
        "white_bg": buckets["white_bg"][0] if buckets["white_bg"] else "",
        "more": buckets["more"],
    }
    return out, unmatched


def _job_attr_value(value, ptype: str):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return parsed
            except ValueError:
                pass
        if ptype == "multi_select":
            return [s] if s else []
    return value


def build_job(ticket: dict, *, images_dir: str | None = None) -> dict:
    """把工单转成浏览器可执行的唯一 job 文件（清场/期望/图片/尺寸行均来自同一工单）。"""
    exp = ticket.get("expect") or {}
    meta = ticket.get("attribute_meta") or {}
    attrs = {k: _job_attr_value(v, (meta.get(k) or {}).get("type", ""))
             for k, v in (exp.get("attributes") or {}).items()}
    images = {"main": [], "main_3_4": [], "detail": [], "white_bg": "", "more": []}
    gaps: list[dict] = []
    if images_dir:
        images, unmatched = _scan_local_images(images_dir)
        for path in unmatched:
            gaps.append({"key": "素材", "reason": f"未识别命名的图片: {path}"})
    delivery = exp.get("delivery_delay_day")
    shipping = {1: "24小时", 2: "48小时", 9999: "现货"}.get(delivery, "")
    body = {
        "style_key": ticket.get("style_key") or "",
        "product_rid": ticket.get("product_rid") or "",
        "draft_id": ticket.get("draft_id") or "",
        "category_path": ticket.get("category_path") or "",
        "category_leaf_id": ticket.get("category_leaf_id") or 0,
        "title": exp.get("title") or "",
        "brand": exp.get("brand") or "",
        "shipping": shipping,
        "delivery_delay_day": delivery,
        "freight_id": exp.get("freight_id"),
        "color": (exp.get("specs", {}).get("颜色分类") or [""])[0] if len(exp.get("specs", {}).get("颜色分类") or []) <= 1 else exp.get("specs", {}).get("颜色分类") or [],
        "colors": list(exp.get("specs", {}).get("颜色分类") or []),
        "sizes": list(exp.get("specs", {}).get("尺码大小") or []),
        "specs": exp.get("specs") or {},
        "attributes": attrs,
        "attribute_meta": meta,
        "clear": list(ticket.get("clear") or []),
        "skus": list(ticket.get("skus") or []),
        "size_rows": list(exp.get("size_rows") or []),
        "images": images,
        "slots": ticket.get("slots") or {},
        "gaps": gaps,
        "strategy": ticket.get("strategy") or "browser_minimal_then_connector_align",
        "steps": list(ticket.get("steps") or []),
        "generated_by": "scripts.draft.ticket",
        "ticket_hash": hashlib.sha256(json.dumps(ticket, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16],
    }
    return body


def main(argv: list[str] | None = None, *, repo=None, config: dict | None = None, mapping: dict | None = None) -> dict:
    p = argparse.ArgumentParser(prog="ticket")
    p.add_argument("--product", action="append", required=True, help="商品资料 rid 或款式键；可重复传多个进入批量模式")
    p.add_argument("--material-urls", default=None)
    p.add_argument("--images-dir", default=None, help="本地素材目录（main*.jpg / detail*.jpg / main_3_4*.jpg / white*.jpg），单款模式")
    p.add_argument("--job-out", default=None, help="输出浏览器唯一执行 job JSON 到该路径，单款模式")
    p.add_argument("--job-out-dir", default=None, help="批量模式输出目录：每款写 <款式键>.json")
    p.add_argument("--images-root", default=None, help="批量模式素材根目录：按 <root>/<款式键>/03_成图 或 <root>/<款式键> 自动查找图片")
    try:
        ns = p.parse_args(argv)
    except SystemExit as exc:
        raise UsageError("参数解析失败") from exc
    config = config or load_config()
    mapping = mapping or load_mapping()
    if repo is None:
        from scripts.common.base_bootstrap import ensure_base
        config = ensure_base(config)
        repo = BaseRepo(config["base_token"], config["tables"])

    products = repo.list_records("products")
    picked: list[dict] = []
    seen_rids: set[str] = set()
    for token in ns.product or []:
        hits = [r for r in products if token in (str(r.get("record_id") or ""), str(r.get("款式键") or ""))]
        if not hits:
            raise UsageError(f"商品资料未找到: {token}")
        for hit in hits:
            rid_hit = str(hit.get("record_id"))
            if rid_hit not in seen_rids:
                seen_rids.add(rid_hit)
                picked.append(hit)
    batch_mode = len(picked) > 1 or len(ns.product or []) > 1
    if batch_mode and ns.material_urls:
        raise UsageError("批量模式不支持 --material-urls，请按单款模式传")

    def _ids(val):
        return [str(x.get("id")) for x in val if isinstance(x, dict) and "id" in x] if isinstance(val, list) else []

    # 全表只读一次，内存按款分组
    fields_by_rid: dict[str, dict[str, dict]] = {}
    for r in repo.list_records("field_rows"):
        key = str(r.get("字段键") or "")
        if not key:
            continue
        for rid_k in _ids(r.get("款")):
            fields_by_rid.setdefault(rid_k, {})[key] = r
    skus_by_rid: dict[str, list[dict]] = {}
    for r in repo.list_records("skus"):
        for rid_k in _ids(r.get("关联商品")):
            skus_by_rid.setdefault(rid_k, []).append(r)
    snap_index = _snapshot_index(config)

    material_urls = None
    if ns.material_urls:
        raw = Path(ns.material_urls[1:]).read_text(encoding="utf-8") if ns.material_urls.startswith("@") else ns.material_urls
        material_urls = json.loads(raw)

    def build_for(prod: dict) -> dict:
        rid = str(prod.get("record_id"))
        category_path = str(prod.get("类目") or "")
        cached = snap_index.get(category_path)
        if cached is None:
            cached = _cached_snapshot(config, category_path)
        snapshot = {"category_leaf_id": int((cached or {}).get("category_leaf_id") or 0),
                    "category_path": str((cached or {}).get("category_path") or category_path)}
        schema_props: list[dict] = []
        if cached:
            try:
                from scripts.rules import fetch
                schema_props = fetch.snapshot_to_schema_props(cached)
            except Exception:
                schema_props = []
        return build_ticket(repo, rid, field_rows=fields_by_rid.get(rid, {}),
                            sku_rows=skus_by_rid.get(rid, []), schema_props=schema_props,
                            snapshot=snapshot, mapping=mapping, config=config,
                            material_urls=material_urls, product=prod)

    if not batch_mode:
        prod = picked[0]
        ticket = build_for(prod)
        if ns.job_out:
            job = build_job(ticket, images_dir=ns.images_dir)
            out_path = Path(ns.job_out).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(job, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            ticket["job_out"] = str(out_path)
            ticket["job_ticket_hash"] = job["ticket_hash"]
        return ticket

    tickets: list[dict] = []
    for prod in picked:
        ticket = build_for(prod)
        if ns.job_out_dir:
            style = str(prod.get("款式键") or prod.get("record_id") or "style")
            safe = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", style) or "style"
            images_dir = None
            if ns.images_root:
                root = Path(ns.images_root).expanduser() / style
                for cand in (root / "03_成图", root / "成图", root):
                    if cand.is_dir():
                        images_dir = str(cand)
                        break
            job = build_job(ticket, images_dir=images_dir)
            out_dir = Path(ns.job_out_dir).expanduser()
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"{safe}.json"
            out_path.write_text(json.dumps(job, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            ticket["job_out"] = str(out_path)
            ticket["job_ticket_hash"] = job["ticket_hash"]
        tickets.append(ticket)
    return {"ok": True, "count": len(tickets), "tickets": tickets}


def _snapshot_index(config: dict) -> dict[str, dict]:
    """一次扫描规则缓存，返回 类目路径→快照；批量生成工单时复用。"""
    home = Path(config.get("home_dir", "~/.doudian-listing-connector")).expanduser()
    root = home / "rules-cache"
    index: dict[str, dict] = {}
    if not root.is_dir():
        return index
    for fp in root.rglob("*.json"):
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        snap = obj.get("snapshot") if isinstance(obj, dict) else None
        if isinstance(snap, dict) and snap.get("category_path") and snap.get("category_leaf_id"):
            index.setdefault(str(snap["category_path"]), snap)
    return index


def _cached_snapshot(config: dict, category_path: str) -> dict | None:
    if not category_path:
        return None
    return _snapshot_index(config).get(category_path)


if __name__ == "__main__":
    sys.exit(cli_io.run_cli(lambda argv=None: main(sys.argv[1:]), sys.argv[1:]))
