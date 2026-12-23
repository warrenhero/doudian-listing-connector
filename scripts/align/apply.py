"""段 3 有序写入、回读断言、护栏与 Base 回写。"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from scripts.align import payload, snapshot as snapshot_mod
from scripts.common.doudian_cli import AuthError, DoudianError, error_text


class BatchAbort(RuntimeError):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class ProductFailure(RuntimeError):
    def __init__(self, status: str, reason: str = ""):
        super().__init__(f"{status}: {reason}" if reason else status)
        self.status = status
        self.reason = reason


def counts(snapshot: dict) -> dict:
    images = snapshot.get("images") or {}
    pp = snapshot.get("property_pics") or {}
    return {
        "main": len(images.get("main") or []),
        "main_3_4": len(images.get("main_3_4") or []),
        "detail": len(images.get("detail") or []),
        "skus": len(snapshot.get("skus") or []),
        "format_new": len({int(e["property_id"]) for e in snapshot.get("format_new") or []}),
        "property_pics": len(pp),
        "property_pics_urls": sum(len(v or []) for v in pp.values()),
    }


def write_run(repo, *, product_rid: str, product_id: str, draft_id: str, run_status: str,
              plan_hash_value: str, diffs: list, unchanged: list, elapsed: float, evidence: dict, now: str) -> str:
    key = hashlib.sha256(f"{product_rid}|{product_id}|{plan_hash_value}".encode("utf-8")).hexdigest()[:16]
    fields = {
        "流水键": key,
        "关联商品": [{"id": product_rid}],
        "草稿ID": draft_id,
        "店铺": ((evidence or {}).get("shop") or ""),
        "状态": run_status,
        "核对结果JSON": json.dumps({"diffs": diffs, "unchanged": unchanged}, ensure_ascii=False),
        "技术证据": json.dumps(evidence, ensure_ascii=False),
        "计划Hash": plan_hash_value,
        "阶段耗时JSON": json.dumps({"total_seconds": round(elapsed, 3)}, ensure_ascii=False),
    }
    return repo.upsert_by("runs", {"流水键": key}, fields)


def _apply_plan(cli, repo, *, product_rid, product_id, plan, snapshot, mapping, config, version_at_start, now,
                shop: str | None = None):
    endpoints = config.get("endpoints") or {}
    detail_path = endpoints["product_detail"]
    stock_mode = config.get("stock_mode", "absolute")
    shop = str(shop or (config.get("default_shop") or {}).get("name", ""))
    plan_hash_value = __import__("scripts.align.plan", fromlist=["plan_hash"]).plan_hash(plan)
    t0 = time.monotonic()

    def elapsed() -> float:
        return time.monotonic() - t0

    def record(run_status: str, diffs: list, *, evidence: dict | None = None) -> None:
        fields = {
            "流水键": _run_key(product_rid, product_id, plan_hash_value),
            "关联商品": [{"id": product_rid}],
            "草稿ID": product_id,
            "店铺": shop,
            "状态": run_status,
            "核对结果JSON": json.dumps({"diffs": diffs, "unchanged": plan.get("unchanged") or []}, ensure_ascii=False),
            "技术证据": json.dumps(evidence or {}, ensure_ascii=False),
            "计划Hash": plan_hash_value,
            "阶段耗时JSON": json.dumps({"total_seconds": round(elapsed(), 3)}, ensure_ascii=False),
        }
        return repo.upsert_by("runs", {"流水键": fields["流水键"]}, fields)

    ops = plan.get("ops") or []
    if not ops:
        record("已存草稿", [], evidence={"backup": None, "verified": True, "ops": 0})
        return {"status": "无差异", "ops_applied": 0, "diffs": [], "backup": ""}

    backup_dir = Path(config.get("home_dir", "~/.doudian-listing-connector")).expanduser() / "backup"
    backup = snapshot_mod.save_backup(snapshot, backup_dir, product_id, now)
    base_counts = counts(snapshot)
    cur_snap = snapshot
    ops_applied = 0

    def read_detail() -> dict:
        detail = cli.api("POST", detail_path, {"product_id": product_id, "show_draft": "true"})
        return snapshot_mod.snapshot_detail(detail)

    def check_reduction(cur: dict) -> list[str]:
        cc = counts(cur)
        reduced = []
        for k, base_v in base_counts.items():
            if k in ("property_pics", "property_pics_urls") and base_v == 0:
                continue
            if cc.get(k, 0) < base_v:
                reduced.append(f"{k}: {base_v}->{cc.get(k, 0)}")
        return reduced

    for op in ops:
        ctx = dict(op)
        if op["kind"] == "sku_stock":
            sid = int(op["sku_id"])
            sku = next((s for s in cur_snap.get("skus") or [] if int(s["sku_id"]) == sid), None)
            ctx["current"] = int(sku.get("stock") or 0) if sku else 0
        call = payload.build_call(ctx, product_id=product_id, config=config)
        ambiguous = False
        try:
            cli.api(call["method"], call["path"], call["data"])
        except AuthError as exc:
            record("保存未知", ["auth_error"], evidence={"error": error_text(exc), "stage": "write"})
            raise BatchAbort("auth_error", "授权失效，整批停止")
        except DoudianError as exc:
            if exc.exit_code in (124, 127):
                ambiguous = True
            else:
                text = error_text(exc)
                record("阻塞", [text], evidence={"error": text, "kind": op["kind"]})
                repo.update_record("products", product_rid, {"草稿状态": "阻塞", "阻塞原因": text[:500]})
                raise ProductFailure("阻塞", text)

        try:
            cur = read_detail()
        except AuthError as exc:
            record("保存未知", ["auth_error"], evidence={"error": error_text(exc), "stage": "readback"})
            raise BatchAbort("auth_error", "授权失效，整批停止")
        except DoudianError as exc:
            text = error_text(exc)
            record("保存未知", [text], evidence={"error": text, "stage": "readback", "kind": op["kind"]})
            raise ProductFailure("保存未知", text)

        reduced = check_reduction(cur)
        if reduced:
            text = "；".join(reduced)
            record("保存未知", reduced, evidence={"reason": "count_reduced", "reduced": reduced})
            raise BatchAbort("count_reduced", text)

        mismatches = payload.verify_op(ctx, cur, stock_mode=stock_mode)
        if ambiguous:
            if mismatches:
                text = "；".join(mismatches)
                record("保存未知", mismatches, evidence={"error": text, "kind": op["kind"]})
                raise ProductFailure("保存未知", text)
        elif mismatches:
            text = "；".join(mismatches)
            record("已存有差异", mismatches, evidence={"kind": op["kind"]})
            repo.update_record("products", product_rid, {"字段差异摘要": ("已存有差异 " + text)[:500]})
            raise ProductFailure("已存有差异", text)

        cur_snap = cur
        ops_applied += 1

    row = repo.get_record("products", product_rid)
    if int(row.get("资料版本号") or 0) != int(version_at_start):
        raise BatchAbort("version_conflict", "写入期间商品资料版本号已变化")

    unchanged = plan.get("unchanged") or []
    record("已存草稿", [], evidence={"backup": str(backup), "verified": True, "ops": ops_applied})
    repo.update_record("products", product_rid, {
        "字段差异摘要": f"已对齐 {ops_applied} 项；无差异 {len(unchanged)} 项",
    })
    return {"status": "已对齐", "ops_applied": ops_applied, "diffs": [], "backup": str(backup)}


def _run_key(product_rid: str, product_id: str, plan_hash_value: str) -> str:
    return hashlib.sha256(f"{product_rid}|{product_id}|{plan_hash_value}".encode("utf-8")).hexdigest()[:16]


def apply_plan(cli, repo, *, product_rid: str, product_id: str, plan: dict, snapshot: dict,
               mapping: dict, config: dict, version_at_start: int, now: str, shop: str | None = None) -> dict:
    return _apply_plan(cli, repo, product_rid=product_rid, product_id=product_id, plan=plan, snapshot=snapshot,
                       mapping=mapping, config=config, version_at_start=version_at_start, now=now, shop=shop)
