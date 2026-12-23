"""飞书 Base 读写层：全部经 lark-cli base（--as user --format json），失败抛 BaseRepoError。"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable

from scripts.common.timing import log_line

PAGE = 200
BATCH_SIZE = 200  # lark-cli base 批量新增/更新单次上限 200 条
# lark-cli 的 @文件 有内建白名单（cwd、系统 Temp、~/files 等）；不能放 ~/.doudian-listing-connector
DEFAULT_PAYLOAD_DIR = Path(tempfile.gettempdir()) / "doudian-listing-connector" / ".lark_payload"
READ_COMMANDS = {"+record-list", "+field-list"}
TOKEN_READ_RETRIES = 1  # 读命令遇临时 token 过期：自动重试 1 次；写命令不重试，先读回核对
_TOKEN_EXPIRED_MARKERS = ("temporary token expired", "token expired", "token has expired", "invalid token")


class BaseRepoError(RuntimeError):
    pass


class TokenExpiredError(BaseRepoError):
    """lark-cli 临时 token 过期（读命令在重试后仍失败；写命令不重试，由业务读回确认）。"""


def _is_token_expired(text: str) -> bool:
    low = (text or "").lower()
    return any(m in low for m in _TOKEN_EXPIRED_MARKERS)


def _unwrap(v: Any) -> Any:
    """单选读回为 ["x"]，取唯一字符串值。"""
    return v[0] if isinstance(v, list) and len(v) == 1 and isinstance(v[0], str) else v


def _subprocess_exec(argv: list[str]) -> tuple[int, str, str]:
    exe = shutil.which(argv[0])
    if exe:
        argv = [exe, *argv[1:]]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return 124, "", "lark-cli timeout"
    return p.returncode, p.stdout or "", p.stderr or ""


def _error_message(text: str) -> str:
    raw = (text or "").strip()
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        return raw[:500]
    if isinstance(obj, dict):
        err = obj.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:500]
        if obj.get("message"):
            return str(obj["message"])[:500]
    return raw[:500]


class LarkRunner:
    def __init__(self, exec: Callable[[list[str]], tuple[int, str, str]] | None = None):
        self._exec = exec or _subprocess_exec

    def run(self, args: list[str]) -> dict:
        code, out, err = self._exec(["lark-cli", *args, "--as", "user", "--format", "json"])
        if code != 0:
            msg = _error_message(err or out)
            if _is_token_expired(msg) or _is_token_expired(err):
                raise TokenExpiredError(f"lark-cli 退出码 {code}: {msg}")
            raise BaseRepoError(f"lark-cli 退出码 {code}: {msg}")
        try:
            result = json.loads(out)
        except json.JSONDecodeError as exc:
            raise BaseRepoError(f"lark-cli 输出不是 JSON: {out[:200]}") from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            msg = _error_message(out)
            if _is_token_expired(msg):
                raise TokenExpiredError(f"lark-cli 返回失败: {msg}")
            raise BaseRepoError(f"lark-cli 返回失败: {out[:500]}")
        return result


def _row_dict(names: list, row: list, rid: str, field_ids: list | None = None) -> dict:
    safe = names
    if len(set(names)) != len(names):
        if not field_ids or len(field_ids) != len(names):
            raise BaseRepoError("Base 字段名重复且缺少完整 field_id_list，无法安全映射")
        safe = [n if names.count(n) == 1 else field_ids[i] for i, n in enumerate(names)]
    out = {k: _unwrap(v) for k, v in zip(safe, row)}
    out["record_id"] = rid
    return out


def _same(got: Any, want: Any) -> bool:
    return _unwrap(got) == want


def _value_key(v: Any) -> str:
    v = _unwrap(v)
    if isinstance(v, list):
        return ",".join(sorted(str(x.get("id")) if isinstance(x, dict) and "id" in x else str(x) for x in v))
    if isinstance(v, dict) and "id" in v:
        return str(v["id"])
    return "" if v is None else str(v)


def _same_value(got: Any, want: Any) -> bool:
    """比较已存值与待写值：单选/多选列表、关联记录按 id 比较；Base 空文本读回为 None 与 "" 视为相同。"""
    a, b = _unwrap(got), _unwrap(want)
    if a in (None, "") and b in (None, ""):
        return True
    if isinstance(a, (list, dict)) or isinstance(b, (list, dict)):
        return _value_key(a) == _value_key(b)
    return a == b


class BaseRepo:
    def __init__(self, token: str, tables: dict[str, str], exec: Callable[[list[str]], tuple[int, str, str]] | None = None,
                 payload_dir: Path | str | None = None, timer: Any = None):
        self.token = token
        self.t = dict(tables)
        self.r = LarkRunner(exec)
        self.payload_dir = Path(payload_dir) if payload_dir else DEFAULT_PAYLOAD_DIR
        self.timer = timer

    def _cmd(self, cmd: str, table_key: str, *extra: str) -> dict:
        if table_key not in self.t:
            raise BaseRepoError(f"未知表 key: {table_key}")
        is_read = cmd in READ_COMMANDS
        attempts = 1 + (TOKEN_READ_RETRIES if is_read else 0)
        last: TokenExpiredError | None = None
        for i in range(attempts):
            if self.timer is not None:
                self.timer.count("lark_cli")
                self.timer.count(f"lark_cli:{cmd}")
            try:
                return self.r.run(["base", cmd, "--base-token", self.token, "--table-id", self.t[table_key], *extra])["data"]
            except TokenExpiredError as exc:
                last = exc
                if self.timer is not None:
                    self.timer.count("lark_token_expired")
                if i + 1 < attempts:
                    if self.timer is not None:
                        self.timer.count("lark_cli_retry")
                    log_line("[Base]", f"{cmd} 临时 token 过期，读命令自动重试 {i + 1}/{attempts - 1}")
                    continue
                raise
        assert last is not None
        raise last

    def _json_cmd(self, cmd: str, table_key: str, body: dict, readback: Callable[[], dict | None] | None = None) -> dict:
        # 统一走 @file，避免命令行长度/转义问题；载荷目录放在系统 Temp（位于 lark-cli 文件白名单内）
        text = json.dumps(body, ensure_ascii=False)
        self.payload_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.payload_dir / f"{uuid.uuid4().hex}.json"
        tmp.write_text(text, encoding="utf-8")
        arg = "@" + str(tmp).replace("\\", "/")
        err: Exception | None = None
        res: dict | None = None
        try:
            res = self._cmd(cmd, table_key, "--json", arg)
        except TokenExpiredError as exc:
            err = exc
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
            try:
                self.payload_dir.rmdir()
            except OSError:
                pass
        if err is None:
            return res if isinstance(res, dict) else {}
        # 写命令遇临时 token 过期：不自动重试，先回读确认是否已生效（读回走读命令重试策略）
        if self.timer is not None:
            self.timer.count("lark_write_token_expired")
        if readback is not None:
            try:
                verified = readback()
            except BaseRepoError:
                verified = None
            if verified is not None:
                if self.timer is not None:
                    self.timer.count("lark_write_readback_ok")
                log_line("[Base]", f"{cmd} 临时 token 过期，读回确认写入已生效")
                return verified if isinstance(verified, dict) else {}
        if self.timer is not None:
            self.timer.count("lark_write_readback_miss")
        raise err

    def list_records(self, table_key: str, filter: dict | None = None) -> list[dict]:
        out, offset = [], 0
        while True:
            extra = ["--limit", str(PAGE), "--offset", str(offset)]
            if filter:
                extra += ["--filter-json", json.dumps(filter, ensure_ascii=False)]
            d = self._cmd("+record-list", table_key, *extra)
            ids, rows, names = d.get("record_id_list") or [], d.get("data") or [], d.get("fields") or []
            if len(ids) != len(rows):
                raise BaseRepoError("Base 矩阵与 record_id 数量不一致")
            field_ids = d.get("field_id_list")
            out += [_row_dict(names, row, rid, field_ids) for row, rid in zip(rows, ids)]
            if not d.get("has_more"):
                return out
            if not rows:
                raise BaseRepoError("分页无推进")
            offset += len(rows)

    def get_record(self, table_key: str, rid: str) -> dict:
        for row in self.list_records(table_key):
            if row.get("record_id") == rid:
                return row
        raise BaseRepoError(f"记录不存在: {table_key}/{rid}")

    def create_record(self, table_key: str, fields: dict) -> str:
        def readback() -> dict | None:
            for row in self.list_records(table_key):
                if all(_same_value(row.get(k), v) for k, v in fields.items()):
                    return {"record_id_list": [row["record_id"]]}
            return None
        d = self._json_cmd("+record-batch-create", table_key, {"create_records": [fields]}, readback=readback)
        ids = d.get("record_id_list") or []
        if len(ids) != 1:
            raise BaseRepoError("批量新增返回的 record_id 数量不符")
        return ids[0]

    def update_record(self, table_key: str, rid: str, fields: dict) -> None:
        def readback() -> dict | None:
            row = self.get_record(table_key, rid)
            return {} if all(_same_value(row.get(k), v) for k, v in fields.items()) else None
        self._json_cmd("+record-batch-update", table_key, {"update_records": {rid: fields}}, readback=readback)

    def upsert_by(self, table_key: str, match: dict, fields: dict) -> str:
        hits = [r for r in self.list_records(table_key) if all(_same(r.get(k), v) for k, v in match.items())]
        if len(hits) > 1:
            raise BaseRepoError(f"{table_key} 业务键重复: {match}")
        if not hits:
            return self.create_record(table_key, {**match, **fields})
        rid = hits[0]["record_id"]
        self.update_record(table_key, rid, {**match, **fields})
        return rid

    def batch_create(self, table_key: str, records: list[dict], on_event=None) -> list[str]:
        ids: list[str] = []
        batches = (len(records) + BATCH_SIZE - 1) // BATCH_SIZE
        for i in range(0, len(records), BATCH_SIZE):
            chunk = records[i:i + BATCH_SIZE]

            def readback(chunk=chunk) -> dict | None:
                rows = self.list_records(table_key)
                used: set[str] = set()
                got_ids: list[str] = []
                for rec in chunk:
                    hit = next((r for r in rows if r["record_id"] not in used
                                and all(_same_value(r.get(k), v) for k, v in rec.items())), None)
                    if hit is None:
                        return None
                    used.add(hit["record_id"])
                    got_ids.append(hit["record_id"])
                return {"record_id_list": got_ids}

            d = self._json_cmd("+record-batch-create", table_key, {"create_records": chunk}, readback=readback)
            got = d.get("record_id_list") or []
            if len(got) != len(chunk):
                raise BaseRepoError(f"批量新增返回的 record_id 数量不符: {len(got)}/{len(chunk)}")
            ids += got
            if on_event:
                on_event({"phase": "create", "table": table_key, "batch": i // BATCH_SIZE + 1,
                          "batches": batches, "count": len(chunk), "done": len(ids), "total": len(records)})
        return ids

    def batch_update(self, table_key: str, updates: dict[str, dict], on_event=None) -> None:
        items = list(updates.items())
        batches = (len(items) + BATCH_SIZE - 1) // BATCH_SIZE
        done = 0
        for i in range(0, len(items), BATCH_SIZE):
            chunk = items[i:i + BATCH_SIZE]

            def readback(chunk=chunk) -> dict | None:
                rows = {r["record_id"]: r for r in self.list_records(table_key)}
                for rid, patch in chunk:
                    row = rows.get(rid)
                    if row is None or any(not _same_value(row.get(k), v) for k, v in patch.items()):
                        return None
                return {}

            self._json_cmd("+record-batch-update", table_key, {"update_records": dict(chunk)}, readback=readback)
            done += len(chunk)
            if on_event:
                on_event({"phase": "update", "table": table_key, "batch": i // BATCH_SIZE + 1,
                          "batches": batches, "count": len(chunk), "done": done, "total": len(items)})

    def upsert_many(self, table_key: str, match_keys: list[str], items: list[dict], on_event=None) -> list[str]:
        """批量幂等 upsert：1 次读表 + 分片批量新增/更新（每片 ≤200），返回与 items 对齐的 record_id。"""
        if not items:
            return []
        existing = self.list_records(table_key)
        index: dict[tuple, list[dict]] = {}
        for r in existing:
            index.setdefault(tuple(_value_key(r.get(k)) for k in match_keys), []).append(r)
        rids: list[str | None] = [None] * len(items)
        to_create: list[dict] = []
        create_pos: list[int] = []
        updates: dict[str, dict] = {}
        for i, item in enumerate(items):
            key = tuple(_value_key(item.get(k)) for k in match_keys)
            hits = index.get(key) or []
            if len(hits) > 1:
                raise BaseRepoError(f"{table_key} 业务键重复: {dict(zip(match_keys, key))}")
            if not hits:
                to_create.append(dict(item))
                create_pos.append(i)
                continue
            row = hits[0]
            rid = row["record_id"]
            rids[i] = rid
            diff = {k: v for k, v in item.items() if not _same_value(row.get(k), v)}
            if diff:
                updates[rid] = diff
        if on_event:
            on_event({"phase": "diff", "table": table_key, "existing": len(existing), "total": len(items),
                      "create": len(to_create), "update": len(updates)})
        if to_create:
            for i, rid in zip(create_pos, self.batch_create(table_key, to_create, on_event=on_event)):
                rids[i] = rid
        if updates:
            self.batch_update(table_key, updates, on_event=on_event)
        return rids  # type: ignore[return-value]

    def list_fields(self, table_key: str) -> list[dict]:
        d = self._cmd("+field-list", table_key)
        raw = d.get("fields") if isinstance(d, dict) else None
        if not isinstance(raw, list):
            raw = (d or {}).get("items") if isinstance(d, dict) else None
        out = []
        for f in raw or []:
            if not isinstance(f, dict):
                continue
            out.append({
                "id": f.get("id") or f.get("field_id"),
                "name": f.get("name") or f.get("field_name"),
                "type": f.get("type"),
            })
        return out

    def create_field(self, table_key: str, name: str, field_type: str, options: list[str] | None = None) -> None:
        if any(f.get("name") == name for f in self.list_fields(table_key)):
            return
        if field_type == "select":
            body = {"name": name, "type": "select", "multiple": False,
                    "options": [{"name": o} for o in (options or [])]}
        else:
            body = {"name": name, "type": field_type}

        def readback() -> dict | None:
            return {} if any(f.get("name") == name for f in self.list_fields(table_key)) else None
        self._json_cmd("+field-create", table_key, body, readback=readback)
