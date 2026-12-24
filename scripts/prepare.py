"""上架前预处理一条命令：段 0 只读快照 → 段 1 预校验（仅语义变化才 bump 版本）→ 段 2 工单 → 段 3 dry-run。

复用同一个 cli / Base 连接与一次预读的表缓存，避免 4 条命令各自启动进程、重复鉴权与重复整表读取。
不建草稿、不改抖店、不提交审核；段 3 只做 dry-run。
"""
from __future__ import annotations

import argparse
import copy
import sys
import time
from datetime import date, datetime

from scripts.align import cli as align_cli
from scripts.common import cli_io
from scripts.common.base_repo import BaseRepo
from scripts.common.cli_io import UsageError
from scripts.common.config import load_config, load_mapping
from scripts.common.doudian_cli import DoudianCli
from scripts.common.timing import Timer, log_line
from scripts.draft import ticket as ticket_mod
from scripts.prep import cli as prep_cli
from scripts.rules import cli as rules_cli

_AUTH_HINT = "doudian-open-cli init --kind authorized --no-wait"


class CachedRepo:
    """一次进程内复用 Base 读结果：list_records 每表最多读一次；写后本地打补丁，不整表重读。"""

    def __init__(self, inner):
        self._inner = inner
        self._cache: dict[str, list[dict]] = {}
        self.list_calls: dict[str, int] = {}

    def list_records(self, table_key: str, filter: dict | None = None):
        if filter:
            return self._inner.list_records(table_key, filter)
        if table_key not in self._cache:
            self.list_calls[table_key] = self.list_calls.get(table_key, 0) + 1
            self._cache[table_key] = self._inner.list_records(table_key)
        return self._cache[table_key]

    def get_record(self, table_key: str, rid: str) -> dict:
        rows = self._cache.get(table_key)
        if rows is not None:
            for row in rows:
                if row.get("record_id") == rid:
                    return row
        return self._inner.get_record(table_key, rid)

    def update_record(self, table_key: str, rid: str, fields: dict) -> None:
        self._inner.update_record(table_key, rid, fields)
        rows = self._cache.get(table_key)
        if rows is not None:
            for row in rows:
                if row.get("record_id") == rid:
                    row.update(copy.deepcopy(fields))
                    break

    def create_record(self, table_key: str, fields: dict) -> str:
        new_id = self._inner.create_record(table_key, fields)
        rows = self._cache.get(table_key)
        if rows is not None:
            rows.append({"record_id": new_id, **copy.deepcopy(fields)})
        return new_id

    def upsert_by(self, table_key: str, match: dict, fields: dict) -> str:
        rid = self._inner.upsert_by(table_key, match, fields)
        self._cache.pop(table_key, None)
        return rid

    def batch_create(self, table_key: str, records: list[dict], on_event=None):
        out = self._inner.batch_create(table_key, records, on_event=on_event)
        self._cache.pop(table_key, None)
        return out

    def batch_update(self, table_key: str, updates: dict[str, dict], on_event=None):
        out = self._inner.batch_update(table_key, updates, on_event=on_event)
        self._cache.pop(table_key, None)
        return out

    def upsert_many(self, table_key: str, match_keys: list[str], items: list[dict], on_event=None):
        out = self._inner.upsert_many(table_key, match_keys, items, on_event=on_event)
        self._cache.pop(table_key, None)
        return out

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _AuthCacheCli:
    """复用已经查过的 auth_status，避免每个子步骤重复起一次 doudian-open-cli auth status。"""

    def __init__(self, inner, auth: dict):
        self._inner = inner
        self._auth = auth

    def auth_status(self) -> dict:
        return self._auth

    def api(self, *args, **kwargs):
        return self._inner.api(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="prepare")
    p.add_argument("--product", required=True, help="商品资料 rid 或款式键")
    p.add_argument("--images-dir", default=None, help="本地素材目录（传给工单生成 job 用）")
    p.add_argument("--material-urls", default=None, help="素材 URL JSON（@文件 或 内联 JSON）")
    p.add_argument("--job-out", default=None, help="同时输出浏览器执行 job JSON 到该路径")
    p.add_argument("--ensure-fields", action="store_true", help="段 1 顺带补 4 个新字段（仅首次需要）")
    p.add_argument("--timing", action="store_true", help="输出各阶段耗时")
    try:
        return p.parse_args(argv)
    except SystemExit as exc:
        raise UsageError("参数解析失败") from exc


def _category_of(repo, row: dict, rid: str) -> tuple[int, str]:
    cat_val = ""
    for r in repo.list_records("field_rows"):
        if str(r.get("字段键") or "") != "类目":
            continue
        if rid in [str(x) for x in align_cli._ids_in_link(r.get("款"))]:
            cat_val = str(r.get("值") or "").strip()
            break
    path_text = str(row.get("类目") or "").strip()
    if cat_val.isdigit():
        return int(cat_val), (path_text or cat_val)
    if path_text.isdigit():
        return int(path_text), path_text
    return 0, path_text


def main(argv: list[str] | None = None, *, cli=None, repo=None, config: dict | None = None,
         mapping: dict | None = None, today: str | None = None) -> dict:
    ns = _parse(argv)
    t_all = time.perf_counter()
    timer = Timer(enabled=bool(ns.timing))
    config = config if config is not None else load_config()
    mapping = mapping if mapping is not None else load_mapping()
    raw_cli = cli if cli is not None else DoudianCli(timer=timer)
    with timer.stage("auth"):
        auth = raw_cli.auth_status()
    if not auth.get("authorized"):
        return {"ok": False, "error_code": "auth_error", "hint": _AUTH_HINT}
    shared_cli = _AuthCacheCli(raw_cli, auth)
    if repo is None:
        from scripts.common.base_bootstrap import ensure_base
        config = ensure_base(config)
        repo = BaseRepo(config["base_token"], config["tables"], timer=timer)
    shared_repo = CachedRepo(repo)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    today = today or date.today().isoformat()
    stage_times: dict[str, float] = {}

    def _tick(name: str, t0: float) -> None:
        stage_times[name] = round(time.perf_counter() - t0, 3)
        log_line("[prepare]", f"{name} {stage_times[name]}s")

    t0 = time.perf_counter()
    hits = [r for r in shared_repo.list_records("products")
            if ns.product in (str(r.get("record_id") or ""), str(r.get("款式键") or ""))]
    if not hits:
        raise UsageError(f"商品资料未找到: {ns.product}")
    if len(hits) > 1:
        return {"ok": False, "error_code": "duplicate_product", "message": f"匹配到多条商品资料: {ns.product}",
                "rids": [str(r.get("record_id")) for r in hits]}
    row = hits[0]
    rid = str(row.get("record_id"))
    stage_times["select"] = round(time.perf_counter() - t0, 3)

    # 段 0：规则快照（只读，--no-write；与段 1 共用同一份 rules-cache 与快照解析结果）
    cid, cat_path = _category_of(shared_repo, row, rid)
    shop = str(row.get("目标店铺") or (config.get("default_shop") or {}).get("name") or "").strip()
    t0 = time.perf_counter()
    rules_out: dict = {}
    if cid:
        rules_out = rules_cli.main(["--category", str(cid), "--path", cat_path, "--shop", shop, "--no-write"],
                                   cli=shared_cli, repo=shared_repo, config=config, today=today)
        if not rules_out.get("ok") and rules_out.get("error_code") == "auth_error":
            return rules_out
    else:
        rules_out = {"ok": False, "error_code": "missing_category", "message": f"未能从商品资料/字段解析类目: {cat_path!r}"}
    _tick("rules", t0)

    # 段 1：预校验（幂等回写；仅语义变化才 bump 版本）
    t0 = time.perf_counter()
    prep_argv = ["--product", rid] + (["--ensure-fields"] if ns.ensure_fields else [])
    prep_out = prep_cli.main(prep_argv, cli=shared_cli, repo=shared_repo, config=config, mapping=mapping, today=today)
    if not prep_out.get("ok") and prep_out.get("error_code") == "auth_error":
        return prep_out
    _tick("prep", t0)
    prep_item = (prep_out.get("products") or [{}])[0]

    # 段 2：工单（只读，不建草稿）
    t0 = time.perf_counter()
    tkt_argv = ["--product", rid]
    if ns.material_urls:
        tkt_argv += ["--material-urls", ns.material_urls]
    if ns.images_dir:
        tkt_argv += ["--images-dir", ns.images_dir]
    if ns.job_out:
        tkt_argv += ["--job-out", ns.job_out]
    try:
        ticket_out = ticket_mod.main(tkt_argv, repo=shared_repo, config=config, mapping=mapping)
    except ticket_mod.TicketError as exc:
        ticket_out = {"ok": False, "error": str(exc)[:500]}
    _tick("ticket", t0)

    # 段 3：dry-run（只读，零写调用）
    t0 = time.perf_counter()
    align_out = align_cli.main(["--product", rid, "--dry-run"], cli=shared_cli, repo=shared_repo,
                               config=config, mapping=mapping, today=today)
    _tick("align", t0)
    align_item = (align_out.get("products") or [{}])[0]

    blockers: list[dict] = []
    if not rules_out.get("ok"):
        blockers.append({"stage": "rules", "code": rules_out.get("error_code"), "reason": rules_out.get("message")})
    if not prep_item.get("ok"):
        blockers.append({"stage": "prep", "code": "not_ready", "reason": prep_item.get("summary")})
    if align_item.get("action") in ("hold", "skip", "aborted"):
        blockers.append({"stage": "align", "code": align_item.get("code") or align_item.get("action"),
                         "reason": align_item.get("reason")})
    if ticket_out.get("ok") is False:
        blockers.append({"stage": "ticket", "code": "ticket_error", "reason": ticket_out.get("error")})
    stage_times["total"] = round(time.perf_counter() - t_all, 3)

    out: dict = {
        "ok": True,
        "ready": not blockers,
        "blockers": blockers,
        "product": {
            "rid": rid, "款式键": row.get("款式键"), "草稿ID": row.get("草稿ID"),
            "草稿状态": row.get("草稿状态"),
            "资料版本号": prep_item.get("version", row.get("资料版本号")),
            "prep_changed": bool(prep_item.get("changed")),
        },
        "rules": {k: rules_out.get(k) for k in ("ok", "fingerprint", "source", "changed", "error_code", "message") if rules_out.get(k) is not None},
        "prep": prep_item,
        "ticket": ticket_out,
        "align": align_item,
        "stage_seconds": stage_times,
        "base_reads": dict(shared_repo.list_calls),
    }
    if timer.enabled:
        out["timing"] = timer.summary()
    return out


if __name__ == "__main__":
    sys.exit(cli_io.run_cli(lambda argv=None: main(sys.argv[1:]), sys.argv[1:]))