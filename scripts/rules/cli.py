"""段 0 命令行入口：拉取/缓存规则快照并落库 Base 字典表。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime
from pathlib import Path

from scripts.common import cli_io
from scripts.common.base_repo import BaseRepo
from scripts.common.cli_io import UsageError
from scripts.common.config import load_config, shop_group
from scripts.common.doudian_cli import AuthError, DoudianCli, error_text
from scripts.common.timing import Timer, log_line
from scripts.rules import cache as rules_cache, fetch, store_rules

_AUTH_HINT = "doudian-open-cli init --kind authorized --no-wait"
_STATE_FILE = "rules-store-state.json"


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="rules")
    p.add_argument("--category", type=int, required=True)
    p.add_argument("--path", required=True)
    p.add_argument("--shop", default=None)
    p.add_argument("--group", default=None)
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--force", action="store_true", help="忽略本地「指纹未变跳过写库」状态，强制重写字典表")
    p.add_argument("--timing", action="store_true", help="输出调用计数与阶段耗时日志（stderr + 结果 timing）")
    try:
        return p.parse_args(argv)
    except SystemExit as exc:
        raise UsageError("参数解析失败") from exc


def _load_state(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = obj.get("entries") if isinstance(obj, dict) else None
    return entries if isinstance(entries, dict) else {}


def _save_state(path: Path, entries: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "entries": entries}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass  # 状态文件写失败不影响已完成落库；下次会重写（幂等）


def main(argv: list[str] | None = None, *, cli=None, repo=None, config: dict | None = None,
         today: str | None = None) -> dict:
    ns = _parse(argv)
    timer = Timer(enabled=bool(ns.timing))
    config = config if config is not None else load_config()
    cli = cli if cli is not None else DoudianCli(timer=timer)
    with timer.stage("auth"):
        auth = cli.auth_status()
    if not auth.get("authorized"):
        return {"ok": False, "error_code": "auth_error", "hint": _AUTH_HINT, "message": "连接器未授权"}
    if repo is None and not ns.no_write:
        from scripts.common.base_bootstrap import ensure_base
        config = ensure_base(config)
        repo = BaseRepo(config["base_token"], config["tables"], timer=timer)

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    today = today or date.today().isoformat()
    shop_cfg = config.get("default_shop") or {}
    shop = ns.shop or str(shop_cfg.get("name") or "")
    group = ns.group or shop_group(config, shop)
    home = Path(config.get("home_dir", "~/.doudian-listing-connector")).expanduser()
    root = home / "rules-cache"
    try:
        with timer.stage("snapshot.resolve", category=ns.category):
            resolved = rules_cache.resolve_snapshot(cli, cid=ns.category, path=ns.path, shop=shop, group=group,
                                                    root=root, today=today, now=now)
    except AuthError as exc:
        return {"ok": False, "error_code": "auth_error", "hint": _AUTH_HINT, "message": error_text(exc)}
    except fetch.RulesError as exc:
        return {"ok": False, "error_code": exc.kind, "message": str(exc)}

    snap = resolved["snapshot"]
    fp = str(snap.get("fingerprint") or "")
    rows: dict = {}
    store_info: dict = {}
    if not ns.no_write:
        version = f"{today}:{fp[:12]}"
        state_path = home / _STATE_FILE
        entries = _load_state(state_path)
        token = str(getattr(repo, "token", None) or config.get("base_token") or "")
        tables = getattr(repo, "t", None) or config.get("tables") or {}
        base_sig = hashlib.sha256(json.dumps({"token": token, "tables": tables}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
        key = f"{base_sig}:{group}:{ns.category}"
        prev = entries.get(key) if isinstance(entries.get(key), dict) else None
        if not ns.force and prev and prev.get("fingerprint") == fp and isinstance(prev.get("rows"), dict):
            rows = prev["rows"]
            store_info = {"skipped": True, "reason": "fingerprint_unchanged", "written_at": prev.get("written_at")}
            log_line("[段0]", f"快照指纹未变（{fp[:19]}…），跳过写库（上次落库 {prev.get('written_at')}）")
        else:
            def progress(msg: str) -> None:
                log_line("[段0]", msg)
            with timer.stage("store.write_snapshot", category=ns.category):
                rows = store_rules.write_snapshot(repo, snap, version=version, progress=progress, timer=timer)
            entries[key] = {"fingerprint": fp, "version": version, "rows": rows, "written_at": now}
            _save_state(state_path, entries)
            store_info = {"skipped": False, "written_at": now, "version": version}
    out: dict = {
        "ok": True,
        "fingerprint": fp,
        "source": resolved.get("source"),
        "changed": resolved.get("changed"),
        "warnings": resolved.get("warnings") or [],
        "rows": rows,
    }
    if store_info:
        out["store"] = store_info
    if timer.enabled:
        out["timing"] = timer.summary()
    return out


if __name__ == "__main__":
    sys.exit(cli_io.run_cli(lambda argv=None: main(sys.argv[1:]), sys.argv[1:]))