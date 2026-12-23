"""段 0 快照落库：幂等写入 6 张字典表（仅写真实存在的列）。

性能要点：每张表只读一次、批量新增/更新（每批 ≤200 条），避免逐条 upsert 产生上千次 lark-cli 调用，
既慢又会在单条命令内触发 lark-cli 临时 token 过期。
"""
from __future__ import annotations

import hashlib
import json

from scripts.common.config import load_mapping

_CONTROL_TYPE = {
    "enum": "enum", "search": "enum", "multi_enum": "multi_enum",
    "text": "text", "composition": "range", "measure": "range",
}


def _control_type(t: str) -> str:
    return _CONTROL_TYPE.get(t, "unknown")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _allowed(fields: dict, columns: list[str], skipped: list[str]) -> dict:
    out = {}
    for k, v in fields.items():
        if k in columns:
            out[k] = v
        elif k not in skipped:
            skipped.append(k)
    return out


def write_snapshot(repo, snapshot: dict, *, version: str, progress=None, timer=None) -> dict:
    cid = int(snapshot["category_leaf_id"])
    cid_s = str(cid)
    shop_group = str(snapshot.get("shop_group") or "")
    fp = str(snapshot.get("fingerprint") or "")
    now = str(snapshot.get("fetched_at") or "")
    fields = snapshot.get("fields") or []
    skipped: list[str] = []

    def _store(table: str, match_keys: list[str], items: list[dict]) -> list[str]:
        def on_event(ev: dict) -> None:
            if not progress:
                return
            phase = ev.get("phase")
            if phase == "diff":
                progress(f"{table}: 现有 {ev['existing']} 条，本次 {ev['total']} 条（新增 {ev['create']}，更新 {ev['update']}）")
            elif phase == "create":
                progress(f"{table}: 新增第 {ev['batch']}/{ev['batches']} 批 {ev['count']} 条完成（{ev['done']}/{ev['total']}）")
            elif phase == "update":
                progress(f"{table}: 更新第 {ev['batch']}/{ev['batches']} 批 {ev['count']} 条完成（{ev['done']}/{ev['total']}）")
        if progress:
            progress(f"{table}: 开始（本次 {len(items)} 条）")
        if timer is not None:
            with timer.stage(f"store.{table}", items=len(items)):
                return repo.upsert_many(table, match_keys, items, on_event=on_event)
        return repo.upsert_many(table, match_keys, items, on_event=on_event)

    cols_pf = [f["name"] for f in repo.list_fields("platform_fields")]
    cols_po = [f["name"] for f in repo.list_fields("platform_options")]
    cols_fr = [f["name"] for f in repo.list_fields("field_rules")]
    cols_rc = [f["name"] for f in repo.list_fields("rule_candidates")]
    cols_rg = [f["name"] for f in repo.list_fields("rule_gaps")]
    cols_ob = [f["name"] for f in repo.list_fields("observations")]

    # 平台字段字典 + 平台选项字典（先落字段拿到 record_id，再批量落选项）
    pf_items: list[dict] = []
    for f in fields:
        pid = int(f["property_id"])
        pf_fields = _allowed({
            "叶子类目": cid_s,
            "字段键": f"property:{pid}",
            "平台字段名": f.get("name") or "",
            "字段身份": str(pid),
            "控件类型": _control_type(f.get("type")),
            "必填条件JSON": json.dumps({"required": bool(f.get("required")), "multi_max": int(f.get("multi_max") or 0)}, ensure_ascii=False),
            "允许自定义": bool(f.get("allow_custom")),
            "字典版本": version,
            "采集状态": "身份已核",
            "适用店铺": shop_group,
        }, cols_pf, skipped)
        pf_items.append({"叶子类目": cid_s, "字段键": f"property:{pid}", **pf_fields})
    pf_rids = _store("platform_fields", ["叶子类目", "字段键"], pf_items)
    pf_rid_by_pid = {int(f["property_id"]): rid for f, rid in zip(fields, pf_rids)}

    po_items: list[dict] = []
    for f in fields:
        pid = int(f["property_id"])
        rid = pf_rid_by_pid[pid]
        for opt in f.get("options") or []:
            vid = int(opt["value_id"])
            key = f"{cid}:{pid}:{vid}"
            po_fields = _allowed({
                "所属平台字段": [{"id": rid}],
                "显示名称": opt.get("name") or "",
                "平台选项身份": str(vid),
                "选项记录键": key,
                "字典版本": version,
                "核验状态": "标签已读",
                "选项来源": "当前菜单",
            }, cols_po, skipped)
            po_items.append({"选项记录键": key, **po_fields})
    n_po = len(po_items)
    _store("platform_options", ["选项记录键"], po_items)

    # 字段填写规则（固定 6 条）
    title_rule = snapshot.get("title_rule") or {}
    limits = (snapshot.get("spec") or {}).get("limits") or {}
    delay_options = (snapshot.get("delivery") or {}).get("options") or []
    cleared = list(load_mapping().get("cleared_keys") or [])
    rules = [
        (f"title-length:{cid}", {"min_length": int(title_rule.get("min_length") or 0),
                                  "max_length": int(title_rule.get("max_length") or 0), "hanzi_weight": 2},
         "类目", cid_s, "name"),
        (f"delivery-options:{cid}", {"options": list(delay_options)}, "类目", cid_s, "delivery_delay_day"),
        (f"spec-limits:{cid}", dict(limits), "类目", cid_s, "specs"),
        ("cleared-8", {"keys": cleared}, "通用", "", "product_format_new"),
        ("size-template-id-only", {"field": "size_info_template_id"}, "通用", "", "size_info_template_id"),
        ("commit-false-only", {"commit": False}, "通用", "", "*"),
    ]
    fr_items: list[dict] = []
    for rule_id, content, scope, leaf, target_key in rules:
        content_json = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fr_fields = _allowed({
            "规则编号": rule_id,
            "适用店铺": shop_group,
            "生效范围键": leaf or "通用",
            "范围级别": scope,
            "状态": "已生效",
            "业务已确认": True,
            "技术已核验": True,
            "解释器已校验": True,
            "引擎配置JSON": content_json,
            "配置指纹": _sha(content_json)[:16],
            "版本": version,
            "目标字段键": target_key,
        }, cols_fr, skipped)
        fr_items.append({"规则编号": rule_id, **fr_fields})
    n_fr = len(fr_items)
    _store("field_rules", ["规则编号"], fr_items)

    # 规则候选
    candidates = [{
        "候选键": f"brand-full-name-query:{cid}",
        "字段键": "property:1687",
        "店铺": shop_group,
        "叶子类目": cid_s,
        "状态": "candidate",
        "规则内容JSON": json.dumps({"queries": ["full", "no_space", "first2", "first3"]}, ensure_ascii=False),
        "目标值与ID JSON": json.dumps({"full_name": "ANGE QUYANG", "brand_id": 1054236641}, ensure_ascii=False),
        "候选依据": "/brand/list 需完整名，实测 ANGE QUYANG 命中 1054236641，传 ANGE 不命中；变体降级",
    }]
    f785 = next((f for f in fields if int(f["property_id"]) == 785), None)
    if f785 is not None:
        tpls = f785.get("measure_templates") or []
        first_tid = tpls[0].get("template_id") if tpls and isinstance(tpls[0], dict) else None
        if first_tid is not None and int(first_tid) == 873:
            candidates.append({
                "候选键": f"measured-comp-785:{cid}",
                "字段键": "property:785",
                "店铺": shop_group,
                "叶子类目": cid_s,
                "状态": "candidate",
                "规则内容JSON": json.dumps({"property_id": 785, "measure_template_id": 873, "name_module": 1854,
                                           "percent_module": 1855, "unit_id": 15}, ensure_ascii=False),
                "目标值与ID JSON": json.dumps({"property_id": 785, "measure_template_id": 873}, ensure_ascii=False),
                "候选依据": "实测 785 面料材质计量模板 873：名称模块 1854、百分比模块 1855、单位 15",
            })
    rc_items = [{"候选键": c["候选键"], **_allowed({**c, "版本": version}, cols_rc, skipped)} for c in candidates]
    n_rc = len(rc_items)
    _store("rule_candidates", ["候选键"], rc_items)

    # 规则缺口补料
    gaps = []
    brand = next((f for f in fields if int(f["property_id"]) == 1687), None)
    if brand is not None and not (brand.get("options") or []):
        gaps.append({
            "缺口编号": f"{cid}:品牌无候选需搜索",
            "字段键": "property:1687",
            "缺口类型": "无映射",
            "状态": "待补",
            "补充说明": "品牌属性无候选选项，需 /brand/list 完整名搜索",
            "来源证据": f"rules snapshot {fp[:19]}",
        })
    for f in fields:
        if f.get("type") == "composition" and f.get("required"):
            pid = int(f["property_id"])
            gaps.append({
                "缺口编号": f"{cid}:属性图必填:{pid}",
                "字段键": f"property:{pid}",
                "缺口类型": "缺事实",
                "状态": "待补",
                "补充说明": f"属性图必填:{pid}，需业务补充图片 URL",
                "来源证据": f"rules snapshot {fp[:19]}",
            })
    rg_items = [{"缺口编号": g["缺口编号"], **_allowed(g, cols_rg, skipped)} for g in gaps]
    n_rg = len(rg_items)
    _store("rule_gaps", ["缺口编号"], rg_items)

    # 现场字段观察
    ob_items: list[dict] = []
    for f in fields:
        pid = int(f["property_id"])
        options_json = json.dumps(f.get("options") or [], ensure_ascii=False)
        unit = ""
        tpls = f.get("measure_templates") or []
        if tpls and isinstance(tpls[0], dict):
            unit = str(tpls[0].get("unit_name") or tpls[0].get("unit") or "")
        key = f"{cid}:{pid}"
        ob_fields = _allowed({
            "观察键": key,
            "字段键": f"property:{pid}",
            "字段名称": f.get("name") or "",
            "叶子类目": cid_s,
            "控件类型": _control_type(f.get("type")),
            "观察完整性": "已完整读取当前范围",
            "验证层级": "本次发现",
            "页面阶段": "草稿编辑",
            "观察时间": now,
            "证据Hash": _sha(options_json)[:16],
            "单位": unit,
        }, cols_ob, skipped)
        ob_items.append({"观察键": key, **ob_fields})
    n_ob = len(ob_items)
    _store("observations", ["观察键"], ob_items)

    return {
        "platform_fields": len(fields),
        "platform_options": n_po,
        "field_rules": n_fr,
        "rule_candidates": n_rc,
        "rule_gaps": n_rg,
        "observations": n_ob,
        "skipped_columns": skipped,
    }