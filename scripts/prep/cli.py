"""段 1 命令行入口：补字段 → 逐商品评估就绪度并回写 Base（仅变化才 bump 版本）。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import date, datetime
from pathlib import Path

from scripts.align import cli as align_cli
from scripts.common import cli_io
from scripts.common.base_repo import BaseRepo
from scripts.common.cli_io import UsageError
from scripts.common.config import load_config, load_mapping, shop_group
from scripts.common.doudian_cli import AuthError, DoudianCli, error_text
from scripts.common.timing import Timer
from scripts.prep import catalog_fields, readiness
from scripts.rules import cache as rules_cache, fetch

_AUTH_HINT = "doudian-open-cli init --kind authorized --no-wait"


def _same_text_or_value(got, want) -> bool:
    if got in (None, "") and want in (None, ""):
        return True
    return got == want


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="prep")
    p.add_argument("--ensure-fields", action="store_true")
    p.add_argument("--force-ensure-fields", action="store_true", help="忽略本地 ensure-fields 标记，强制再查 schema")
    p.add_argument("--set-freight", type=int, default=None)
    p.add_argument("--product", action="append", default=[])
    p.add_argument("--timing", action="store_true", help="输出调用计数与阶段耗时日志")
    try:
        return p.parse_args(argv)
    except SystemExit as exc:
        raise UsageError("参数解析失败") from exc


def _ensure_fields_cached(repo, mapping: dict, config: dict, home: Path) -> tuple[dict[str, str], list[str], bool]:
    token = str(getattr(repo, "token", None) or config.get("base_token") or "")
    tables = getattr(repo, "t", None) or config.get("tables") or {}
    table_id = str((tables or {}).get("products") or "")
    specs = mapping.get("new_product_fields") or []
    sig_src = json.dumps({"token": token, "table": table_id, "specs": specs}, sort_keys=True, ensure_ascii=False)
    sig = hashlib.sha256(sig_src.encode("utf-8")).hexdigest()[:16]
    marker = home / "ensure-fields" / f"{sig}.json"
    if marker.exists():
        try:
            cached = json.loads(marker.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and isinstance(cached.get("result"), dict):
                return cached["result"], list(cached.get("warnings") or []), True
        except (OSError, ValueError):
            pass
    result, warnings = catalog_fields.ensure_product_fields(repo, mapping)
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                                      "table": table_id, "result": result, "warnings": warnings},
                                     ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return result, warnings, False


def main(argv: list[str] | None = None, *, cli=None, repo=None, config: dict | None = None,
         mapping: dict | None = None, today: str | None = None) -> dict:
    ns = _parse(argv)
    timer = Timer(enabled=bool(ns.timing))
    config = config if config is not None else load_config()
    mapping = mapping if mapping is not None else load_mapping()
    cli = cli if cli is not None else DoudianCli(timer=timer)
    with timer.stage("auth"):
        auth = cli.auth_status()
    if not auth.get("authorized"):
        return {"ok": False, "error_code": "auth_error", "hint": _AUTH_HINT, "message": "连接器未授权"}
    if repo is None:
        from scripts.common.base_bootstrap import ensure_base
        config = ensure_base(config)
        repo = BaseRepo(config["base_token"], config["tables"], timer=timer)

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    today = today or date.today().isoformat()
    home = Path(config.get("home_dir", "~/.doudian-listing-connector")).expanduser()
    shop_cfg = config.get("default_shop") or {}
    default_shop = str(shop_cfg.get("name") or "")
    hanzi_weight = int(((config.get("title") or {}).get("hanzi_weight")) or 2)

    fields_result: dict = {}
    fields_warnings: list[str] = []
    fields_cached = False
    if ns.ensure_fields:
        with timer.stage("ensure_fields"):
            if ns.force_ensure_fields:
                fields_result, fields_warnings = catalog_fields.ensure_product_fields(repo, mapping)
            else:
                fields_result, fields_warnings, fields_cached = _ensure_fields_cached(repo, mapping, config, home)

    with timer.stage("list_products"):
        all_products = repo.list_records("products")
    if ns.product:
        selected = []
        for token in ns.product:
            hits = [r for r in all_products if token in (str(r.get("record_id") or ""), str(r.get("款式键") or ""))]
            if not hits:
                raise UsageError(f"商品资料未找到: {token}")
            selected.extend(hits)
    else:
        selected = list(all_products)

    results: list[dict] = []
    t_products = time.perf_counter()
    # 一次读全表后在内存按款分组，避免每款重复调用 list_records
    all_fields = repo.list_records("field_rows")
    fields_by_rid: dict[str, dict[str, dict]] = {}
    for r in all_fields:
        for linked_rid in align_cli._ids_in_link(r.get("款")):
            key = str(r.get("字段键") or "")
            if key:
                fields_by_rid.setdefault(str(linked_rid), {})[key] = r
    cid_memo: dict[str, int] = {}
    snapshot_memo: dict[tuple, dict] = {}
    for row in selected:
        rid = str(row.get("record_id"))
        item: dict = {"rid": rid, "款式键": row.get("款式键"), "ok": False, "changed": False, "warnings": []}
        try:
            field_rows = fields_by_rid.get(rid, {})

            cat_val = str((field_rows.get("类目") or {}).get("值") or "").strip()
            path_text = str(row.get("类目") or "").strip()
            if cat_val.isdigit():
                cid = int(cat_val)
                cat_path = path_text or str(cid)
            elif path_text.isdigit():
                cid = int(path_text)
                cat_path = path_text
            else:
                cat_path = path_text
                if cat_path in cid_memo:
                    cid = cid_memo[cat_path]
                else:
                    leaf = fetch.find_leaf_category(cli, cat_path)
                    cid = int(leaf["id"])
                    cid_memo[cat_path] = cid

            target_shop = str(row.get("目标店铺") or "").strip() or default_shop
            group = shop_group(config, target_shop)
            memo_key = (cid, target_shop, group, cat_path)
            if memo_key in snapshot_memo:
                resolved = snapshot_memo[memo_key]
            else:
                resolved = rules_cache.resolve_snapshot(
                    cli, cid=cid, path=cat_path, shop=target_shop, group=group,
                    root=home / "rules-cache", today=today, now=now,
                )
                snapshot_memo[memo_key] = resolved
            snap = resolved["snapshot"]
            warnings = list(resolved.get("warnings") or [])
            result = readiness.evaluate(field_rows, snap, mapping, title=str(row.get("标题") or ""),
                                        hanzi_weight=hanzi_weight)

            fp = str(snap.get("fingerprint") or "")
            blocked = bool(result["required_missing"] or result["errors"])
            new_vals = {
                "目标店铺": target_shop,
                "规则快照指纹": fp,
                "阻塞原因": result["summary"] if blocked else "",
                "缺项数": len(result["required_missing"]),
            }
            if ns.set_freight is not None:
                new_vals["运费模板ID"] = int(ns.set_freight)
            # Base 空文本读回为 None：按语义比较（None 与 "" 视为相同），避免每次重跑都误判变化并 bump 版本
            updates = {k: v for k, v in new_vals.items() if not _same_text_or_value(row.get(k), v)}
            new_version = int(row.get("资料版本号") or 0)
            if updates:
                new_version = catalog_fields.bump_version(repo, rid, fingerprint=fp, updates=new_vals)
            item.update({
                "version": new_version, "summary": result["summary"], "ok": result["ok"],
                "changed": bool(updates), "warnings": warnings,
            })
            results.append(item)
        except fetch.RulesError as exc:
            if exc.kind == "no_qualification":
                new_reason = "本店无该类目资质"
                cur_reason = str(row.get("阻塞原因") or "")
                cur_version = int(row.get("资料版本号") or 0)
                if cur_reason != new_reason:
                    new_version = catalog_fields.bump_version(repo, rid, updates={"阻塞原因": new_reason})
                    item.update({"summary": new_reason, "changed": True, "version": new_version})
                else:
                    item.update({"summary": new_reason, "changed": False, "version": cur_version})
                item.update({"warnings": [str(exc)]})
            else:
                item.update({"warnings": [str(exc)]})
            results.append(item)
        except AuthError as exc:
            results.append({**item, "code": "auth_error", "warnings": [error_text(exc)]})
            timer.record("products", time.perf_counter() - t_products, count=len(results))
            out = {"ok": False, "error_code": "auth_error", "hint": _AUTH_HINT, "message": error_text(exc),
                   "fields": fields_result, "products": results}
            if timer.enabled:
                out["timing"] = timer.summary()
            return out

    timer.record("products", time.perf_counter() - t_products, count=len(results))
    out: dict = {"ok": True, "fields": fields_result, "warnings": fields_warnings, "products": results}
    if fields_cached:
        out["ensure_fields_cached"] = True
    if timer.enabled:
        out["timing"] = timer.summary()
    return out


if __name__ == "__main__":
    sys.exit(cli_io.run_cli(lambda argv=None: main(sys.argv[1:]), sys.argv[1:]))
