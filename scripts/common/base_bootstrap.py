"""首次运行自动创建连接器版飞书 Base。

Base 的全部结构（11 张表、字段、关联、公式、视图、仪表盘、自动化）声明在
``resources/config/base_schema.json``；本模块只负责按 schema 幂等落库：

- 部署专属 ID（base_token / table_id / view_id / dashboard_id / workflow_id）
  保存在 ``<home_dir>/base_state.json``，不写回 connector.json；
- 每完成一步立即落盘，中途失败时下次运行从断点续建，不会重复建 Base/表/视图；
- ``load_config`` 读取该状态文件合并出 ``base_token`` 与 ``tables``；
- 所有 CLI 入口在真正访问 Base 前调用 ``ensure_base``，状态缺失时自动初始化。
"""
from __future__ import annotations

import argparse
import json
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from scripts.common.base_repo import LarkRunner
from scripts.common.config import CONFIG_DIR, base_ready, load_config, state_path as config_state_path
from scripts.common.timing import log_line

SCHEMA_FILE = CONFIG_DIR / "base_schema.json"
_PAYLOAD_DIR = Path(tempfile.gettempdir()) / "doudian-listing-connector" / ".lark_payload"


class BaseBootstrapError(RuntimeError):
    pass


def load_schema(path: str | Path | None = None) -> dict:
    p = Path(path) if path else SCHEMA_FILE
    return json.loads(p.read_text(encoding="utf-8"))


def state_path(config: dict) -> Path:
    return config_state_path(config)


def load_state(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return obj if isinstance(obj, dict) else {}


def save_state(path: str | Path, state: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _fields_payload(fields: list[dict]) -> list[dict]:
    out = []
    for f in fields:
        item: dict[str, Any] = {"name": f["name"], "type": f["type"]}
        for k in ("options", "style", "expression"):
            if k in f:
                item[k] = f[k]
        out.append(item)
    return out


def _base_fields(table: dict) -> list[dict]:
    """建表时只放普通字段；关联与公式等所有表建好后再补。"""
    return _fields_payload([f for f in table["fields"] if f["type"] not in ("link", "formula")])


def _write_payload(payload: Any) -> Path:
    _PAYLOAD_DIR.mkdir(parents=True, exist_ok=True)
    p = _PAYLOAD_DIR / f"boot-{uuid.uuid4().hex}.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _call(runner, args: list[str], payload: Any = None, flag: str = "--json") -> dict:
    tmp = None
    full = list(args)
    if payload is not None:
        tmp = _write_payload(payload)
        full += [flag, "@" + str(tmp).replace("\\", "/")]
    try:
        res = runner.run(full)
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
    if isinstance(res, dict) and res.get("ok") is False:
        raise BaseBootstrapError(f"{args[0]} 失败: {res.get('error') or res.get('message') or res}")
    data = res.get("data") if isinstance(res, dict) else None
    if not isinstance(data, dict):
        raise BaseBootstrapError(f"{args[0]} 返回异常: {res!r}")
    return data


def _say(progress: Callable[[str], None] | None, msg: str) -> None:
    if progress:
        progress(msg)
    else:
        log_line("[Base]", msg)


def ensure_base(config: dict | None = None, *, runner=None, schema: dict | None = None,
                state_file: str | Path | None = None, progress: Callable[[str], None] | None = None) -> dict:
    """确保 Base 已按 schema 建好；已就绪直接返回原配置。"""
    config = config if config is not None else load_config()
    if base_ready(config):
        return config
    schema = schema or load_schema()
    runner = runner or LarkRunner()
    sp = Path(state_file) if state_file else state_path(config)
    state = load_state(sp)
    state.setdefault("version", 1)
    state.setdefault("tables", {})
    state.setdefault("views", {})
    state.setdefault("blocks", {})
    schema_tables: list[dict] = schema["tables"]
    first = schema_tables[0]

    # 1) 建 Base（含第一张表）
    if not state.get("base_token"):
        _say(progress, f"创建 Base「{schema['base_name']}」")
        data = _call(runner, [
            "+base-create", "--name", schema["base_name"],
            "--time-zone", schema.get("time_zone", "Asia/Shanghai"),
            "--table-name", first["name"],
            "--fields", json.dumps(_base_fields(first), ensure_ascii=False),
        ])
        base = data.get("base") or {}
        table = data.get("table") or {}
        token = base.get("base_token") or base.get("token")
        if not token or not table.get("id"):
            raise BaseBootstrapError(f"+base-create 返回缺少 base_token 或 table.id: {data!r}")
        state["base_token"] = token
        state["base_url"] = base.get("url") or f"https://feishu.cn/base/{token}"
        state["tables"][first["key"]] = table["id"]
        save_state(sp, state)
    token = state["base_token"]
    base_url = state.get("base_url", "")

    # 2) 其余表
    for t in schema_tables:
        if state["tables"].get(t["key"]):
            continue
        _say(progress, f"创建表「{t['name']}」")
        data = _call(runner, [
            "+table-create", "--base-token", token, "--name", t["name"],
            "--fields", json.dumps(_base_fields(t), ensure_ascii=False),
        ])
        tid = (data.get("table") or {}).get("id")
        if not tid:
            raise BaseBootstrapError(f"+table-create 返回缺少 table.id: {data!r}")
        state["tables"][t["key"]] = tid
        save_state(sp, state)

    # 3) 关联列与公式列
    for t in schema_tables:
        tid = state["tables"][t["key"]]
        listed = _call(runner, ["+field-list", "--base-token", token, "--table-id", tid])
        existing = {f.get("name") for f in (listed.get("fields") or [])}
        for f in t["fields"]:
            if f["type"] == "link" and f["name"] not in existing:
                link_tid = state["tables"].get(f["link_key"])
                if not link_tid:
                    raise BaseBootstrapError(f"关联目标表未创建: {f['link_key']}")
                _say(progress, f"补关联列 {t['name']}.{f['name']}")
                _call(runner, ["+field-create", "--base-token", token, "--table-id", tid], [{
                    "name": f["name"], "type": "link", "link_table": link_tid,
                    "bidirectional": True, "bidirectional_link_field_name": f["reverse_name"],
                }])
            elif f["type"] == "formula" and f["name"] not in existing:
                _say(progress, f"补公式列 {t['name']}.{f['name']}")
                _call(runner, ["+field-create", "--base-token", token, "--table-id", tid,
                               "--i-have-read-guide"], [{
                    "name": f["name"], "type": "formula", "expression": f["expression"],
                }])

    # 4) 视图（默认视图改名 + 新建视图 + 配置筛选/排序/分组/可见列）
    for t in schema_tables:
        tid = state["tables"][t["key"]]
        tv = state["views"].setdefault(t["key"], {})
        listed = _call(runner, ["+view-list", "--base-token", token, "--table-id", tid])
        views = listed.get("views") or []
        by_name = {v.get("name"): v for v in views}
        default_name = t.get("default_view")
        if default_name and default_name not in by_name and views:
            first_v = views[0]
            _say(progress, f"默认视图 {t['name']}: {first_v.get('name')} → {default_name}")
            _call(runner, ["+view-rename", "--base-token", token, "--table-id", tid,
                           "--view-id", first_v["id"], "--name", default_name])
            tv[default_name] = first_v["id"]
            by_name[default_name] = {**first_v, "name": default_name}
            save_state(sp, state)
        for vspec in t.get("views") or []:
            name = vspec["name"]
            vid = tv.get(name) or (by_name.get(name) or {}).get("id")
            if not vid:
                _say(progress, f"创建视图 {t['name']}.{name}")
                data = _call(runner, ["+view-create", "--base-token", token, "--table-id", tid],
                             {"name": name, "type": vspec.get("type", "grid")})
                vid = ((data.get("views") or [{}])[0]).get("id") or (data.get("view") or {}).get("id")
                if not vid:
                    raise BaseBootstrapError(f"+view-create 返回缺少视图 id: {data!r}")
            tv[name] = vid
            save_state(sp, state)
            base_args = ["--base-token", token, "--table-id", tid, "--view-id", vid]
            if vspec.get("filter") is not None:
                _call(runner, ["+view-set-filter", *base_args], vspec["filter"])
            if vspec.get("sort"):
                _call(runner, ["+view-set-sort", *base_args], {"sort_config": vspec["sort"]})
            if vspec.get("group"):
                _call(runner, ["+view-set-group", *base_args], {"group_config": [vspec["group"]]})
            if vspec.get("visible_fields"):
                _call(runner, ["+view-set-visible-fields", *base_args], {"visible_fields": vspec["visible_fields"]})

    # 5) 仪表盘
    dash_schema = schema.get("dashboard")
    if dash_schema:
        dash_id = state.get("dashboard")
        if not dash_id:
            _say(progress, f"创建仪表盘「{dash_schema['name']}」")
            data = _call(runner, ["+dashboard-create", "--base-token", token, "--name", dash_schema["name"]])
            dash_id = ((data.get("dashboard") or {}).get("dashboard_id")) or data.get("dashboard_id")
            if not dash_id:
                raise BaseBootstrapError(f"+dashboard-create 返回缺少 dashboard_id: {data!r}")
            state["dashboard"] = dash_id
            save_state(sp, state)
        blocks = state["blocks"]
        for b in dash_schema.get("blocks") or []:
            if blocks.get(b["key"]):
                continue
            _say(progress, f"创建图表块 {b['name']}")
            tmp = _write_payload(b["data_config"])
            try:
                data = _call(runner, [
                    "+dashboard-block-create", "--base-token", token, "--dashboard-id", dash_id,
                    "--name", b["name"], "--type", b["type"],
                    "--data-config", "@" + str(tmp).replace("\\", "/"),
                    "--position", json.dumps(b["position"], ensure_ascii=False),
                ])
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
            bid = ((data.get("block") or {}).get("block_id")) or data.get("block_id")
            if not bid:
                raise BaseBootstrapError(f"+dashboard-block-create 返回缺少 block_id: {data!r}")
            blocks[b["key"]] = bid
            save_state(sp, state)
        layout = [{"block_id": blocks[b["key"]], **b["position"]}
                  for b in dash_schema.get("blocks") or [] if blocks.get(b["key"])]
        if layout:
            _call(runner, ["+dashboard-layout", "--base-token", token, "--dashboard-id", dash_id,
                           "--layout", json.dumps(layout, ensure_ascii=False)])

    # 6) 自动化：勾选归档自动填归档日期
    wf_schema = schema.get("workflow")
    if wf_schema:
        wf_id = state.get("workflow")
        if not wf_id:
            try:
                lst = _call(runner, ["+workflow-list", "--base-token", token])
                items = lst.get("items") or []
                hit = next((x for x in items if x.get("title") == wf_schema["title"]), None)
                if hit:
                    wf_id = hit.get("workflow_id") or hit.get("id")
            except BaseBootstrapError:
                hit = None
            if not wf_id:
                _say(progress, f"创建自动化「{wf_schema['title']}」")
                data = _call(runner, ["+workflow-create", "--base-token", token], {
                    "client_token": f"wkf-{uuid.uuid4().hex[:16]}",
                    "title": wf_schema["title"],
                    "steps": wf_schema["steps"],
                })
                wf_id = data.get("workflow_id")
                if not wf_id:
                    raise BaseBootstrapError(f"+workflow-create 返回缺少 workflow_id: {data!r}")
            state["workflow"] = wf_id
            state["workflow_title"] = wf_schema["title"]
            save_state(sp, state)
        if state.get("workflow_status") != "enabled":
            _call(runner, ["+workflow-get", "--base-token", token, "--workflow-id", wf_id])
            _call(runner, ["+workflow-enable", "--base-token", token, "--workflow-id", wf_id])
            state["workflow_status"] = "enabled"
            save_state(sp, state)

    state["tables_ready"] = len(state["tables"])
    save_state(sp, state)
    _say(progress, f"Base 初始化完成：{base_url}")

    merged = dict(config)
    merged["base_token"] = token
    merged["base_url"] = base_url
    merged["tables"] = dict(state["tables"])
    return merged


def main(argv: list[str] | None = None) -> dict:
    p = argparse.ArgumentParser(prog="base_bootstrap")
    p.add_argument("--check", action="store_true", help="只检查当前是否已完成初始化")
    try:
        ns = p.parse_args(argv)
    except SystemExit as exc:
        raise SystemExit(2) from exc
    cfg = load_config()
    if ns.check:
        return {"ok": True, "ready": base_ready(cfg), "base_token": cfg.get("base_token", ""),
                "base_url": cfg.get("base_url", ""), "tables": cfg.get("tables", {}),
                "state_path": cfg.get("base_state_path", "")}
    cfg = ensure_base(cfg)
    return {"ok": True, "base_token": cfg.get("base_token", ""), "base_url": cfg.get("base_url", ""),
            "tables": len(cfg.get("tables", {})), "state_path": cfg.get("base_state_path", "")}


if __name__ == "__main__":
    import sys
    from scripts.common.cli_io import run_cli

    raise SystemExit(run_cli(main, sys.argv[1:]))