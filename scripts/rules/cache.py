"""段 0 规则快照缓存：同日复用、变化检测、网络失败 ≤3 天回退。"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from scripts.common.config import load_config
from scripts.rules import fetch


def _read(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return obj if isinstance(obj, dict) else None


def resolve_snapshot(cli, *, cid: int, path: str, shop: str, group: str, root: Path, today: str, now: str) -> dict:
    cache_path = Path(root) / group / f"{cid}.json"
    old = _read(cache_path)
    if old and old.get("date") == today and isinstance(old.get("snapshot"), dict):
        return {"snapshot": old["snapshot"], "source": "cache", "changed": False, "warnings": []}
    try:
        snapshot = fetch.build_snapshot(cli, cid=cid, path=path, shop=shop, shop_group=group, now=now)
    except fetch.RulesError as exc:
        if exc.kind != "network":
            raise
        max_days = int(load_config().get("stale_snapshot_max_days", 3))
        if old and isinstance(old.get("snapshot"), dict) and old.get("date"):
            try:
                age = (date.fromisoformat(today) - date.fromisoformat(old["date"])).days
            except ValueError:
                age = None
            if age is not None and age <= max_days:
                warning = f"规则快照过期（回退 {old['date']}），规则可能过期"
                return {"snapshot": old["snapshot"], "source": "stale_fallback", "changed": False, "warnings": [warning]}
        raise fetch.RulesError("network", f"规则接口不可用且无≤{max_days}天快照，停批")
    old_fp = (old.get("snapshot") or {}).get("fingerprint") if old else None
    new_fp = snapshot.get("fingerprint")
    changed = old_fp != new_fp
    warnings: list[str] = []
    if old_fp is not None and old_fp != new_fp:
        warnings.append(f"规则快照指纹变化: {old_fp} → {new_fp}")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({"saved_at": now, "date": today, "snapshot": snapshot}, ensure_ascii=False), encoding="utf-8")
    return {"snapshot": snapshot, "source": "live", "changed": changed, "warnings": warnings}
