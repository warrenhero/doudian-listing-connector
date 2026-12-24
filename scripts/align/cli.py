"""段 3 编排入口：选款 → 准入 → 规则快照 → 事实/目标/计划 → dry-run 或实写。"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

from scripts.align import apply, facts, guard, plan as plan_mod, snapshot, target
from scripts.common import cli_io
from scripts.common.base_repo import BaseRepo, TokenExpiredError
from scripts.common.cli_io import UsageError
from scripts.common.config import load_config, load_mapping, shop_group
from scripts.common.doudian_cli import AuthError, DoudianCli, DoudianError, error_text
from scripts.common.timing import Timer, log_line
from scripts.rules import cache as rules_cache, fetch

_AUTH_HINT = "doudian-open-cli init --kind authorized --no-wait"
_BASE_TOKEN_HINT = "Base 临时 token 过期：读命令已自动重试 1 次；写命令不自动重试，已先读回确认，稍后重跑即可（幂等）"
_DEFAULT_CHUNK_SIZE = 5


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="align", add_help=True)
    p.add_argument("--product", action="append", default=[])
    p.add_argument("--batch", action="append", default=[])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--timing", action="store_true", help="输出调用计数与阶段耗时日志")
    p.add_argument("--no-dispatch", action="store_true", help=argparse.SUPPRESS)
    try:
        ns = p.parse_args(argv)
    except SystemExit as exc:
        raise UsageError("参数解析失败") from exc
    if not ns.product and not ns.batch:
        raise UsageError("必须指定 --product 或 --batch")
    return ns


def _run_child_command(argv: list[str], cwd: Path, timeout: int) -> tuple[int, str, str]:
    """跨命令拆分：每个 5 款批次作为独立命令（独立进程/新临时 token 窗口）执行。"""
    p = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return p.returncode, p.stdout or "", p.stderr or ""


def _dispatch_chunks(selected: list[tuple[dict, str | None]], ns: argparse.Namespace, config: dict,
                     timer: Timer) -> dict:
    """按 align_batch_size 自动拆成多个子命令逐个执行，汇总 products/batches/timing；子命令失败则中止后续。"""
    chunk_size = max(1, int(config.get("align_batch_size") or _DEFAULT_CHUNK_SIZE))
    chunks = [selected[i:i + chunk_size] for i in range(0, len(selected), chunk_size)]
    root = Path(__file__).resolve().parents[2]
    timeout = int(config.get("align_chunk_timeout_sec") or 290)
    all_products: list[dict] = []
    batches: list[dict] = []
    child_timings: list[dict] = []
    auth: dict = {}
    aborted = False
    abort_code = ""
    abort_reason = ""

    for ci, chunk in enumerate(chunks, 1):
        child_rids = [str(r.get("record_id")) for r, pre in chunk if not pre]
        log_line("[段3]", f"子命令 {ci}/{len(chunks)} 开始：{len(chunk)} 款（独立进程）")
        t0 = time.perf_counter()
        out: dict | None = None
        err_text = ""
        if child_rids:
            argv = [sys.executable, "-m", "scripts.align.cli"]
            for rid in child_rids:
                argv += ["--product", rid]
            if ns.dry_run:
                argv.append("--dry-run")
            if ns.timing:
                argv.append("--timing")
            argv.append("--no-dispatch")
            try:
                code, stdout, stderr = _run_child_command(argv, root, timeout)
            except subprocess.TimeoutExpired:
                code, stdout, stderr = 124, "", f"子命令超时（>{timeout}s）"
            except OSError as exc:
                code, stdout, stderr = 127, "", f"子命令启动失败: {exc}"
            if stderr:
                sys.stderr.write(stderr if stderr.endswith("\n") else stderr + "\n")
                sys.stderr.flush()
            lines = [ln for ln in (stdout or "").splitlines() if ln.strip()]
            try:
                out = json.loads(lines[-1]) if lines else None
            except ValueError:
                out = None
                err_text = f"子命令输出不是 JSON（退出码 {code}）"
            if not isinstance(out, dict):
                out = None
                err_text = err_text or f"子命令失败（退出码 {code}）: {(stderr or '').strip()[:200]}"
        elapsed = round(time.perf_counter() - t0, 3)
        timer.record(f"dispatch.chunk{ci}", elapsed, count=len(chunk))

        if child_rids and out is None:
            aborted, abort_code, abort_reason = True, "chunk_failed", err_text
            for r, _pre in chunk:
                rid = str(r.get("record_id"))
                all_products.append({"rid": rid, "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID"),
                                     "action": "aborted", "code": "chunk_failed", "reason": err_text[:300]})
            batches.append({"index": len(batches) + 1, "count": len(chunk), "products": len(chunk),
                            "elapsed_sec": elapsed, "status": "aborted", "chunk": ci, "command_process": True})
            for r, _pre in selected[ci * chunk_size:]:
                all_products.append({"rid": str(r.get("record_id")), "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID"),
                                     "action": "aborted", "code": "chunk_failed", "reason": err_text[:300]})
            break

        child_products = (out or {}).get("products") or []
        by_rid = {str(p.get("rid")): p for p in child_products if isinstance(p, dict)}
        ordered: list[dict] = []
        for r, pre in chunk:
            rid = str(r.get("record_id"))
            if pre:
                ordered.append({"rid": rid, "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID"),
                                "action": "hold", "code": pre, "reason": "按款式键/草稿ID匹配到多条商品资料"})
            else:
                ordered.append(by_rid.get(rid) or {
                    "rid": rid, "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID"),
                    "action": "hold", "code": "missing_result", "reason": "子命令未返回该款结果"})
        all_products.extend(ordered)

        child_batches = (out or {}).get("batches") or []
        b0 = child_batches[0] if child_batches else {}
        child_ok = bool(out.get("ok", True)) if out else True
        batches.append({
            "index": len(batches) + 1, "count": len(chunk), "products": len(ordered),
            "elapsed_sec": b0.get("elapsed_sec", elapsed),
            "status": b0.get("status") or ("aborted" if not child_ok else "done"),
            "chunk": ci, "command_process": True,
        })
        if out:
            if isinstance(out.get("auth"), dict):
                auth = out["auth"]
            t = out.get("timing")
            if isinstance(t, dict):
                child_timings.append({"chunk": ci, "total_sec": t.get("total_sec"),
                                      "calls": t.get("calls") or {}, "stages": t.get("stages") or []})
                timer.merge_counts(t.get("calls") or {})
            if not child_ok:
                aborted = True
                abort_code = str(out.get("error_code") or "chunk_failed")
                errs = [p for p in ordered if p.get("action") == "aborted"]
                abort_reason = (errs[-1].get("reason") if errs else "") or abort_code
                for r, _pre in selected[ci * chunk_size:]:
                    all_products.append({"rid": str(r.get("record_id")), "款式键": r.get("款式键"),
                                         "草稿ID": r.get("草稿ID"), "action": "aborted", "code": abort_code,
                                         "reason": abort_reason[:300]})
                break
        log_line("[段3]", f"子命令 {ci}/{len(chunks)} 完成：{len(ordered)} 款，耗时 {elapsed}s")

    out = {"ok": not aborted, "products": all_products, "auth": auth}
    if batches:
        out["batches"] = batches
    if aborted:
        out["error_code"] = abort_code
        if abort_code == "auth_error":
            out["hint"] = _AUTH_HINT
        elif abort_code == "base_token_expired":
            out["hint"] = _BASE_TOKEN_HINT
    if timer.enabled:
        timing = timer.summary()
        if child_timings:
            timing["children"] = child_timings
        out["timing"] = timing
    return out


def _ids_in_link(val) -> list[str]:
    if val is None:
        return []
    if isinstance(val, dict):
        return [str(val["id"])] if "id" in val else []
    if isinstance(val, list):
        out = []
        for x in val:
            if isinstance(x, dict) and "id" in x:
                out.append(str(x["id"]))
            elif isinstance(x, str):
                out.append(x)
        return out
    if isinstance(val, str):
        return [val]
    return []


def _linked(row: dict, key: str, rid: str) -> bool:
    return str(rid) in _ids_in_link(row.get(key))


def _select_products(ns: argparse.Namespace, repo) -> list[tuple[dict, str | None]]:
    rows = repo.list_records("products")
    selected: list[tuple[dict, str | None]] = []
    seen: set[str] = set()
    for token in ns.product:
        matches = [r for r in rows if token in (str(r.get("record_id") or ""), str(r.get("款式键") or ""), str(r.get("草稿ID") or ""))]
        if not matches:
            raise UsageError(f"商品资料未找到: {token}")
        if len(matches) > 1:
            for r in matches:
                selected.append((r, "duplicate_product"))
                seen.add(str(r.get("record_id")))
            continue
        r = matches[0]
        if str(r.get("record_id")) not in seen:
            seen.add(str(r.get("record_id")))
            selected.append((r, None))
    for batch_rid in ns.batch:
        matches = [r for r in rows if _linked(r, "批次", batch_rid)]
        if not matches:
            raise UsageError(f"批次下没有商品资料: {batch_rid}")
        for r in matches:
            if str(r.get("record_id")) not in seen:
                seen.add(str(r.get("record_id")))
                selected.append((r, None))
    return selected


def _load_material_urls(repo, draft_id: str) -> dict | None:
    matches = [
        row for row in repo.list_records("runs")
        if row.get("状态") == "已存草稿" and str(row.get("草稿ID") or "") == str(draft_id)
    ]
    for row in reversed(matches):
        ev = row.get("技术证据")
        if isinstance(ev, str):
            try:
                ev = json.loads(ev)
            except ValueError:
                continue
        if isinstance(ev, dict) and isinstance(ev.get("material_urls"), dict):
            return ev["material_urls"]
    return None


def _sku_ids_of(snap_detail: dict) -> list[int]:
    return sorted(int(s["sku_id"]) for s in (snap_detail.get("skus") or []) if s.get("sku_id") is not None)


def _dual_layer_check(cli, endpoints: dict, draft_id: str, draft_snap: dict, warnings: list[str]) -> dict | None:
    """双数据层预检：草稿页版本（show_draft=true）与平台副本（不带 show_draft）的 SKU id 是否一致。
    不一致时，草稿页 sku_id 调 /sku/editPrice 等会报 RPC_FAIL_BATCH_GET_SKU_RELATE_PRODUCT_03。"""
    try:
        plat_detail = cli.api("POST", endpoints["product_detail"], {"product_id": int(draft_id)})
    except AuthError:
        raise
    except DoudianError as exc:
        warnings.append(f"跳过双数据层预检：读取平台副本 detail 失败（{error_text(exc)[:120]}）")
        return None
    if not isinstance(plat_detail, dict):
        return None
    draft_ids = _sku_ids_of(draft_snap)
    plat_ids = _sku_ids_of(snapshot.snapshot_detail(plat_detail))
    if not draft_ids and not plat_ids:
        return None
    if draft_ids == plat_ids:
        return None
    return {
        "code": "draft_version_mismatch",
        "draft_sku_ids": draft_ids,
        "platform_sku_ids": plat_ids,
        "reason": (f"草稿页版本与平台副本 SKU id 不一致（草稿页 {draft_ids[:6]}… vs 平台 {plat_ids[:6]}…），"
                   "在草稿页 sku_id 上调 /sku/editPrice|syncStock|editCode 会报 RPC_FAIL_BATCH_GET_SKU_RELATE_PRODUCT_03"),
    }


def main(argv: list[str] | None = None, *, cli=None, repo=None, config: dict | None = None,
         mapping: dict | None = None, today: str | None = None) -> dict:
    ns = _parse(argv)
    injected = (cli is not None) or (repo is not None)
    timer = Timer(enabled=bool(ns.timing))
    config = config if config is not None else load_config()
    mapping = mapping if mapping is not None else load_mapping()
    cli = cli if cli is not None else DoudianCli(timer=timer)
    with timer.stage("auth"):
        auth = cli.auth_status()
    if not auth.get("authorized"):
        return {"ok": False, "error_code": "auth_error", "hint": _AUTH_HINT, "products": []}
    if repo is None:
        from scripts.common.base_bootstrap import ensure_base
        config = ensure_base(config)
        repo = BaseRepo(config["base_token"], config["tables"], timer=timer)

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    today = today or date.today().isoformat()
    endpoints = config.get("endpoints") or {}
    home = Path(config.get("home_dir", "~/.doudian-listing-connector")).expanduser()
    shop_cfg = config.get("default_shop") or {}
    chunk_size = max(1, int(config.get("align_batch_size") or _DEFAULT_CHUNK_SIZE))
    with timer.stage("select_products"):
        selected = _select_products(ns, repo)

    # 跨命令自动拆分：真实 CLI 且商品数 > align_batch_size 时，每批作为独立子命令执行（独立进程/新 token 窗口）
    if not injected and not ns.no_dispatch and len(selected) > chunk_size:
        return _dispatch_chunks(selected, ns, config=config, timer=timer)

    results: list[dict] = []

    aborted = False
    abort_code = ""

    n_chunks = (len(selected) + chunk_size - 1) // chunk_size
    batches: list[dict] = []

    def _begin_chunk(no: int) -> float:
        count = min(chunk_size, len(selected) - (no - 1) * chunk_size)
        batches.append({"index": no, "count": count, "products": 0, "elapsed_sec": None, "status": "running"})
        log_line("[段3]", f"批次 {no}/{n_chunks} 开始：{count} 款")
        return time.perf_counter()

    def _finish_chunk(no: int, t0: float, res_start: int, status: str = "done") -> None:
        if no < 1 or no > len(batches):
            return
        b = batches[no - 1]
        b["elapsed_sec"] = round(time.perf_counter() - t0, 3)
        b["products"] = len(results) - res_start
        b["status"] = status
        log_line("[段3]", f"批次 {no}/{n_chunks} 完成：{b['products']} 款，耗时 {b['elapsed_sec']}s")

    chunk_t0 = _begin_chunk(1) if selected else 0.0
    chunk_res_start = 0
    loop_t0 = time.perf_counter()
    # 一次读全表后按款分组，避免多款循环里重复 list_records
    try:
        all_fields = repo.list_records("field_rows") if selected else []
        all_skus = repo.list_records("skus") if selected else []
    except TokenExpiredError as exc:
        reason = str(exc)[:300]
        results = []
        for i, (r, _) in enumerate(selected):
            base_item = {"rid": str(r.get("record_id")), "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID")}
            if i == 0:
                base_item.update({"action": "hold", "code": "base_token_expired", "reason": reason})
            else:
                base_item.update({"action": "aborted", "code": "base_token_expired", "reason": "前序商品 Base 临时 token 过期"})
            results.append(base_item)
        if selected:
            _finish_chunk(len(batches), chunk_t0, chunk_res_start, status="aborted")
        timer.record("products", time.perf_counter() - loop_t0, count=len(results), chunks=len(batches))
        out = {"ok": False, "products": results, "auth": {"expires_at": auth.get("expires_at")},
               "error_code": "base_token_expired", "hint": _BASE_TOKEN_HINT}
        if batches:
            out["batches"] = batches
        if timer.enabled:
            out["timing"] = timer.summary()
        return out
    fields_by_rid: dict[str, list[dict]] = {}
    for r in all_fields:
        for linked_rid in _ids_in_link(r.get("款")):
            fields_by_rid.setdefault(str(linked_rid), []).append(r)
    skus_by_rid: dict[str, list[dict]] = {}
    for r in all_skus:
        for linked_rid in _ids_in_link(r.get("关联商品")):
            skus_by_rid.setdefault(str(linked_rid), []).append(r)
    leaf_memo: dict[str, int] = {}
    snapshot_memo: dict[tuple, dict] = {}

    for idx, (row, pre_code) in enumerate(selected):
        no = idx // chunk_size + 1
        if idx > 0 and idx % chunk_size == 0:
            _finish_chunk(no - 1, chunk_t0, chunk_res_start)
            chunk_res_start = len(results)
            chunk_t0 = _begin_chunk(no)
        rid = str(row.get("record_id"))
        item: dict = {"rid": rid, "款式键": row.get("款式键"), "草稿ID": row.get("草稿ID")}
        write_started = False
        op_kinds: list[str] = []
        plan_blocked: list = []
        if pre_code:
            item.update({"action": "hold", "code": pre_code, "reason": "按款式键/草稿ID匹配到多条商品资料"})
            results.append(item)
            continue
        try:
            draft_id = str(row.get("草稿ID") or "").strip()
            if not draft_id:
                item.update({"action": "hold", "code": "missing_draft_id", "reason": "商品资料缺少草稿ID"})
                results.append(item)
                continue
            if not draft_id.isdigit():
                item.update({"action": "hold", "code": "invalid_draft_id", "reason": f"草稿ID必须为纯数字: {draft_id}"})
                results.append(item)
                continue
            if row.get("草稿状态") != "草稿已保存":
                item.update({"action": "hold", "code": "draft_not_ready", "reason": f"草稿状态不是草稿已保存: {row.get('草稿状态')}"})
                results.append(item)
                continue
            raw_version = row.get("资料版本号")
            if isinstance(raw_version, bool) or raw_version is None:
                version = None
            else:
                try:
                    version = int(str(raw_version).strip())
                except ValueError:
                    version = None
            if version is None:
                item.update({"action": "hold", "code": "missing_version", "reason": "商品资料缺少整数资料版本号"})
                results.append(item)
                continue

            # 字段事实（按款链接过滤）；全表已在循环外预读
            product_fields = fields_by_rid.get(rid, [])
            field_rows = {str(r.get("字段键")): r for r in product_fields if r.get("字段键")}
            sku_rows = skus_by_rid.get(rid, [])

            # 类目解析
            cat_row = field_rows.get("类目")
            cat_val = str((cat_row or {}).get("值") or "").strip()
            path_text = str(row.get("类目") or "").strip()
            if cat_val.isdigit():
                cid = int(cat_val)
                cat_path = path_text or str(cid)
            elif path_text.isdigit():
                cid = int(path_text)
                cat_path = path_text
            else:
                cat_path = path_text
                if cat_path in leaf_memo:
                    cid = leaf_memo[cat_path]
                else:
                    leaf = fetch.find_leaf_category(cli, cat_path)
                    cid = int(leaf["id"])
                    leaf_memo[cat_path] = cid

            target_shop = str(row.get("目标店铺") or shop_cfg.get("name") or "").strip()
            group = shop_group(config, target_shop)
            memo_key = (cid, target_shop, group, cat_path)
            if memo_key in snapshot_memo:
                resolved = snapshot_memo[memo_key]
            else:
                resolved = rules_cache.resolve_snapshot(
                    cli, cid=cid, path=cat_path, shop=target_shop,
                    group=group, root=home / "rules-cache", today=today, now=now,
                )
                snapshot_memo[memo_key] = resolved
            snap = resolved["snapshot"]
            warnings = list(resolved.get("warnings") or [])
            recorded_fp = str(row.get("规则快照指纹") or "").strip()
            if recorded_fp and recorded_fp != snap.get("fingerprint"):
                item.update({"action": "hold", "code": "fingerprint_mismatch", "reason": "规则快照指纹与当前快照不一致，请重跑段 1"})
                results.append(item)
                continue
            if not recorded_fp:
                warnings.append("未记录快照指纹")

            # 商品详情与准入
            try:
                detail = cli.api("POST", endpoints["product_detail"], {"product_id": int(draft_id), "show_draft": "true"})
            except AuthError:
                raise
            except DoudianError as exc:
                item.update({"action": "hold", "code": "detail_unavailable", "reason": error_text(exc)})
                results.append(item)
                continue
            decision = guard.from_detail(detail if isinstance(detail, dict) else None)
            if decision.action != "write":
                item.update({"action": decision.action, "code": decision.code, "reason": decision.reason, "warnings": warnings})
                if not ns.dry_run:
                    apply.write_run(repo, product_rid=rid, product_id=draft_id, draft_id=draft_id, run_status="阻塞",
                                    plan_hash_value="", diffs=[{"code": decision.code, "reason": decision.reason}],
                                    unchanged=[], elapsed=0.0,
                                    evidence={"stage": "align_guard", "code": decision.code, "shop": target_shop}, now=now)
                results.append(item)
                continue

            snap_detail = snapshot.snapshot_detail(detail)
            product = {
                "草稿ID": draft_id, "运费模板ID": row.get("运费模板ID"), "标题": row.get("标题"),
                "类目": row.get("类目"), "资料版本号": version,
            }
            facts_out = facts.build_facts(field_rows, sku_rows, product, mapping)
            material_urls = _load_material_urls(repo, draft_id)
            schema_props = fetch.snapshot_to_schema_props(snap)
            rule = fetch.snapshot_to_rule(snap)

            def brand_pool(q: str) -> list[dict]:
                try:
                    d = cli.api("POST", endpoints["brand_list"], {"category_id": cid, "query": q})
                except AuthError:
                    raise
                except DoudianError:
                    return []
                if not isinstance(d, dict):
                    return []
                return list(d.get("auth_brand_list") or []) + list(d.get("brand_list") or [])

            target_out = target.build_target(
                facts_out, snap_detail, schema_props, rule, mapping, config,
                brand_lookup=lambda name: facts.lookup_brand_id(brand_pool, name), material_urls=material_urls,
            )
            pl = plan_mod.build_plan(target_out, snap_detail, mapping)
            op_kinds = [op["kind"] for op in pl["ops"]]
            plan_blocked = pl["blocked"]
            plan_hash_value = plan_mod.plan_hash(pl)
            # 双数据层预检：仅当计划含 SKU 写入时才多读一次平台副本（省掉无 SKU 写入时 ~1.5s 的 detail 调用）
            has_sku_ops = any(k in ("sku_price", "sku_stock", "sku_code") for k in op_kinds)
            dual = _dual_layer_check(cli, endpoints, draft_id, snap_detail, warnings) if has_sku_ops else None
            if dual:
                reason = (dual["reason"] + "；请先在草稿页点「保存草稿」使平台副本同步（或在草稿页直接填 SKU 价/编码）后重跑")
                item.update({"action": "hold", "code": dual["code"], "reason": reason, "dry_run": bool(ns.dry_run),
                             "ops": op_kinds, "plan_hash": plan_hash_value,
                             "ops_detail": plan_mod.describe_ops(pl, target_out, snap_detail),
                             "blocked": plan_blocked, "warnings": warnings,
                             "dual_layer": {"draft_sku_ids": dual["draft_sku_ids"], "platform_sku_ids": dual["platform_sku_ids"]}})
                if not ns.dry_run:
                    apply.write_run(repo, product_rid=rid, product_id=draft_id, draft_id=draft_id, run_status="阻塞",
                                    plan_hash_value=plan_hash_value, diffs=[{"code": dual["code"], "reason": reason[:300]}],
                                    unchanged=[], elapsed=0.0,
                                    evidence={"stage": dual["code"], "code": dual["code"], "shop": target_shop,
                                              "draft_sku_ids": dual["draft_sku_ids"], "platform_sku_ids": dual["platform_sku_ids"]},
                                    now=now)
                results.append(item)
                continue
            hard_blocks = [b for b in plan_blocked
                           if str(b.get("key") or "").startswith(("sku:", "specs:", "clear:"))]
            if hard_blocks and not op_kinds:
                reason = "；".join(f"{b.get('key')}: {b.get('reason')}" for b in hard_blocks)[:500]
                item.update({"action": "hold", "code": "plan_blocked", "reason": reason,
                             "dry_run": bool(ns.dry_run), "ops": [], "plan_hash": plan_hash_value,
                             "blocked": plan_blocked, "warnings": warnings})
                if not ns.dry_run:
                    apply.write_run(repo, product_rid=rid, product_id=draft_id, draft_id=draft_id, run_status="阻塞",
                                    plan_hash_value=plan_hash_value, diffs=plan_blocked, unchanged=[], elapsed=0.0,
                                    evidence={"stage": "plan_blocked", "code": "plan_blocked", "shop": target_shop}, now=now)
                results.append(item)
                continue
            action = "write" if op_kinds else "none"
            if ns.dry_run:
                item.update({"action": action, "dry_run": True, "ops": op_kinds, "plan_hash": plan_hash_value,
                             "ops_detail": plan_mod.describe_ops(pl, target_out, snap_detail),
                             "blocked": pl["blocked"], "warnings": warnings})
                results.append(item)
                continue

            write_started = True
            try:
                res = apply.apply_plan(cli, repo, product_rid=rid, product_id=draft_id, plan=pl, snapshot=snap_detail,
                                       mapping=mapping, config=config, version_at_start=version, now=now,
                                       shop=target_shop)
            except apply.ProductFailure as exc:
                item.update({"action": action, "status": exc.status, "reason": exc.reason[:500], "ops": op_kinds,
                             "plan_hash": plan_hash_value, "blocked": pl["blocked"], "warnings": warnings})
                results.append(item)
                continue
            item.update({"action": action, "status": res["status"], "ops_applied": res["ops_applied"], "ops": op_kinds,
                         "plan_hash": plan_hash_value, "blocked": pl["blocked"], "warnings": warnings})
            results.append(item)
        except AuthError as exc:
            aborted, abort_code = True, "auth_error"
            for r, _ in selected[idx:]:
                results.append({"rid": str(r.get("record_id")), "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID"),
                                "action": "aborted", "code": "auth_error", "reason": error_text(exc)})
            break
        except apply.BatchAbort as exc:
            aborted, abort_code = True, exc.code
            for r, _ in selected[idx:]:
                results.append({"rid": str(r.get("record_id")), "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID"),
                                "action": "aborted", "code": exc.code, "reason": str(exc)[:300]})
            break
        except TokenExpiredError as exc:
            aborted, abort_code = True, "base_token_expired"
            reason = str(exc)[:300]
            if write_started:
                item.update({"action": "write", "status": "保存未知", "reason": ("Base 临时 token 过期且读回未生效: " + reason)[:500],
                             "ops": op_kinds, "blocked": plan_blocked, "warnings": []})
            else:
                item.update({"action": "hold", "code": "base_token_expired", "reason": reason})
            results.append(item)
            for r, _ in selected[idx + 1:]:
                results.append({"rid": str(r.get("record_id")), "款式键": r.get("款式键"), "草稿ID": r.get("草稿ID"),
                                "action": "aborted", "code": "base_token_expired", "reason": "前序商品 Base 临时 token 过期"})
            break
        except fetch.RulesError as exc:
            code = "no_qualification" if exc.kind == "no_qualification" else "snapshot_unavailable"
            item.update({"action": "hold", "code": code, "reason": str(exc)[:300]})
            results.append(item)
            continue
        except DoudianError as exc:
            item.update({"action": "hold", "code": "snapshot_unavailable", "reason": error_text(exc)})
            results.append(item)
            continue

    if selected:
        _finish_chunk(len(batches), chunk_t0, chunk_res_start, status="aborted" if aborted else "done")
    timer.record("products", time.perf_counter() - loop_t0, count=len(results), chunks=len(batches))

    out: dict = {"ok": not aborted, "products": results, "auth": {"expires_at": auth.get("expires_at")}}
    if batches:
        out["batches"] = batches
    if aborted:
        out["error_code"] = abort_code
        if abort_code == "auth_error":
            out["hint"] = _AUTH_HINT
        elif abort_code == "base_token_expired":
            out["hint"] = _BASE_TOKEN_HINT
    if timer.enabled:
        out["timing"] = timer.summary()
    return out


if __name__ == "__main__":
    sys.exit(cli_io.run_cli(lambda argv=None: main(sys.argv[1:]), sys.argv[1:]))
