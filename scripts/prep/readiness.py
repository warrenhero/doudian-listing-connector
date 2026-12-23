"""段 1 就绪度评估与写入格式预校验（不触网）。"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from scripts.align import facts


def _nonempty(v) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip() != ""
    return True


def _filled(rows: dict, name: str) -> bool:
    row = rows.get(name)
    return isinstance(row, dict) and row.get("状态") == "已填" and _nonempty(row.get("值"))


def _weighted_len(text: str, hanzi_weight: int = 2) -> int:
    return sum(hanzi_weight if ord(ch) > 127 else 1 for ch in str(text))


def _as_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("["):
            try:
                parsed = json.loads(s)
            except ValueError:
                return [value]
            if isinstance(parsed, list):
                return parsed
    return [value]


def precheck(field_rows: dict[str, dict], snapshot: dict, mapping: dict, *, title: str = "",
             hanzi_weight: int = 2) -> list[dict]:
    cleared = set(mapping.get("cleared_keys") or [])
    errors: list[dict] = []
    for f in snapshot.get("fields") or []:
        name = str(f.get("name") or "")
        if name in cleared or not _filled(field_rows, name):
            continue
        value = field_rows[name].get("值")
        ptype = f.get("type")
        if ptype == "composition":
            try:
                parts = facts.parse_composition(str(value))
            except facts.FactError as exc:
                errors.append({"key": name, "reason": f"含量合计≠100%: {exc}"})
                continue
            total = Decimal(0)
            bad = None
            for p in parts:
                if not str(p.get("name") or "").strip():
                    bad = "成分名为空"
                    break
                try:
                    pct = Decimal(str(p.get("pct")))
                except InvalidOperation:
                    bad = f"成分数值非法: {p.get('pct')}"
                    break
                if pct <= 0 or pct > 100:
                    bad = f"成分占比越界: {p.get('name')}={p.get('pct')}%"
                    break
                total += pct
            if bad:
                errors.append({"key": name, "reason": bad})
            elif total != Decimal(100):
                errors.append({"key": name, "reason": f"含量合计≠100%（当前 {total}）"})
        elif ptype == "multi_enum":
            values = _as_list(value)
            max_n = int(f.get("multi_max") or 0)
            if max_n and len(values) > max_n:
                errors.append({"key": name, "reason": f"超多选上限（{len(values)} > {max_n}）"})
    if title:
        tr = snapshot.get("title_rule") or {}
        min_len = int(tr.get("min_length") or 0)
        max_len = int(tr.get("max_length") or 0)
        if min_len or max_len:
            wl = _weighted_len(title, hanzi_weight)
            if wl < min_len or wl > max_len:
                errors.append({"key": "title", "reason": f"标题长度 {wl} 不在 {min_len}–{max_len}"})
    return errors


def evaluate(field_rows: dict[str, dict], snapshot: dict, mapping: dict, *, title: str = "",
             hanzi_weight: int = 2) -> dict:
    cleared = set(mapping.get("cleared_keys") or [])
    fields = snapshot.get("fields") or []
    required = [f for f in fields if f.get("required") and f.get("name") not in cleared]
    optional = [f for f in fields if not f.get("required") and f.get("name") not in cleared]
    errors = precheck(field_rows, snapshot, mapping, title=title, hanzi_weight=hanzi_weight)
    err_by_key: dict[str, str] = {}
    for e in errors:
        err_by_key.setdefault(str(e["key"]), str(e["reason"]))

    required_missing: list[dict] = []
    required_ready = 0
    for f in required:
        name = str(f.get("name") or "")
        if not _filled(field_rows, name):
            required_missing.append({"key": name, "reason": "未填"})
        elif name in err_by_key:
            required_missing.append({"key": name, "reason": err_by_key[name]})
        else:
            required_ready += 1
    optional_filled = sum(1 for f in optional if _filled(field_rows, str(f.get("name") or "")))

    n_missing = len(required_missing)
    summary = (
        f"必填字段 {len(required)} 个 ｜ 已就绪 {required_ready} ｜ 缺 {n_missing}"
    )
    if n_missing:
        summary += "（" + "、".join(str(m["key"]) for m in required_missing) + "）"
    summary += f"；可选字段 {len(optional)} 个 ｜ 已填 {optional_filled}"
    return {
        "required_total": len(required),
        "required_ready": required_ready,
        "required_missing": required_missing,
        "optional_total": len(optional),
        "optional_filled": optional_filled,
        "errors": errors,
        "ok": (not required_missing) and (not errors),
        "summary": summary,
    }


def write_result(repo, product_rid: str, result: dict) -> None:
    blocked = bool(result.get("required_missing") or result.get("errors"))
    repo.update_record("products", product_rid, {
        "缺项数": len(result.get("required_missing") or []),
        "阻塞原因": result.get("summary") if blocked else "",
    })
