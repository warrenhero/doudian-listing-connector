"""段 2 回写：草稿ID / 草稿状态 / 版本号与素材 URL 证据（幂等）。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from scripts.common import cli_io
from scripts.common.cli_io import UsageError
from scripts.common.base_repo import BaseRepo
from scripts.common.config import load_config, load_mapping

_ALLOWED_KEYS = {"main", "main_3_4", "white_bg", "detail", "more", "water_label", "property_pics"}


class WritebackError(ValueError):
    pass


def _check_https_list(urls, label: str) -> list[str]:
    if not isinstance(urls, list):
        raise WritebackError(f"{label} 必须是 URL 列表")
    out = []
    for u in urls:
        if not isinstance(u, str) or not u.startswith("https://"):
            raise WritebackError(f"{label} URL 必须以 https:// 开头: {u!r}")
        out.append(u)
    return out


def validate_material_urls(material_urls: dict) -> dict:
    if not isinstance(material_urls, dict):
        raise WritebackError("material_urls 必须是对象")
    unknown = set(material_urls) - _ALLOWED_KEYS
    if unknown:
        raise WritebackError(f"material_urls 含未知键: {sorted(unknown)}")
    out: dict = {}
    for bucket in ("main", "main_3_4", "detail"):
        if bucket in material_urls:
            urls = _check_https_list(material_urls[bucket], bucket)
            if bucket == "main" and len(urls) > 5:
                raise WritebackError(f"main 超过上限 5: {len(urls)}")
            if bucket == "main_3_4" and len(urls) > 1:
                raise WritebackError(f"main_3_4 超过上限 1: {len(urls)}")
            if bucket == "detail" and len(urls) > 50:
                raise WritebackError(f"detail 超过上限 50: {len(urls)}")
            out[bucket] = urls
    more = material_urls.get("more")
    water_label = material_urls.get("water_label")
    if more is not None and water_label is not None and more != water_label:
        raise WritebackError("more 与 water_label 同时存在且不一致")
    more_val = more if more is not None else water_label
    if more_val is not None:
        out["more"] = _check_https_list(more_val, "more")
    if "white_bg" in material_urls and material_urls["white_bg"]:
        wb = material_urls["white_bg"]
        if not isinstance(wb, str) or not wb.startswith("https://"):
            raise WritebackError(f"white_bg 必须以 https:// 开头: {wb!r}")
        out["white_bg"] = wb
    if "property_pics" in material_urls:
        pp = material_urls["property_pics"]
        if not isinstance(pp, dict):
            raise WritebackError("property_pics 必须是 {pid: [urls]} 对象")
        cleaned = {}
        for pid, urls in pp.items():
            cleaned[str(pid)] = _check_https_list(urls, f"property_pics.{pid}")
        out["property_pics"] = cleaned
    return out


def _run_key(product_rid: str, draft_id: str) -> str:
    return hashlib.sha256(f"{product_rid}|{draft_id}|段2".encode("utf-8")).hexdigest()[:16]


def writeback(repo, product_rid: str, *, draft_id: str, material_urls: dict, now: str,
              config: dict, mapping: dict) -> dict:
    if not isinstance(draft_id, str) or not draft_id.isdigit() or str(int(draft_id)) != draft_id:
        raise WritebackError(f"草稿ID必须为纯数字: {draft_id!r}")
    urls = validate_material_urls(material_urls or {})
    row = repo.get_record("products", product_rid)
    existing = str(row.get("草稿ID") or "").strip()
    if existing and existing != draft_id:
        raise WritebackError("已有不同草稿ID，拒绝覆盖；确需更换请人工处理")
    idempotent = existing == draft_id
    cur_version = int(row.get("资料版本号") or 0)
    new_version = cur_version if idempotent else cur_version + 1
    run_key = _run_key(product_rid, draft_id)
    existing_urls = None
    for run in repo.list_records("runs"):
        if str(run.get("流水键") or "") != run_key:
            continue
        ev = run.get("技术证据")
        if isinstance(ev, str):
            try:
                ev = json.loads(ev)
            except ValueError:
                ev = None
        if isinstance(ev, dict) and isinstance(ev.get("material_urls"), dict):
            existing_urls = ev["material_urls"]
        break
    if idempotent and not urls and existing_urls:
        urls = existing_urls
    if not idempotent:
        repo.update_record("products", product_rid, {
            "草稿ID": draft_id, "草稿状态": "草稿已保存", "资料版本号": new_version,
        })
    elif row.get("草稿状态") != "草稿已保存":
        repo.update_record("products", product_rid, {"草稿状态": "草稿已保存"})

    shop = str(row.get("目标店铺") or "").strip() or str((config.get("default_shop") or {}).get("name") or "")
    run_fields = {
        "流水键": run_key,
        "状态": "已存草稿",
        "草稿ID": draft_id,
        "草稿URL": f"https://fxg.jinritemai.com/ffa/g/create?product_id={draft_id}&entrance=draft",
        "关联商品": [{"id": product_rid}],
        "店铺": shop,
        "技术证据": json.dumps({"stage": "draft_created", "material_urls": urls}, ensure_ascii=False),
    }
    repo.upsert_by("runs", {"流水键": run_fields["流水键"]}, run_fields)
    return {"ok": True, "product_rid": product_rid, "draft_id": draft_id, "version": new_version, "idempotent": idempotent}


def main(argv: list[str] | None = None, *, repo=None, config: dict | None = None, mapping: dict | None = None) -> dict:
    p = argparse.ArgumentParser(prog="writeback")
    p.add_argument("--product", required=True)
    p.add_argument("--draft-id", required=True)
    p.add_argument("--material-urls", default=None)
    try:
        ns = p.parse_args(argv)
    except SystemExit as exc:
        raise UsageError("参数解析失败") from exc
    config = config or load_config()
    mapping = mapping or load_mapping()
    if repo is None:
        from scripts.common.base_bootstrap import ensure_base
        config = ensure_base(config)
        repo = BaseRepo(config["base_token"], config["tables"])
    products = repo.list_records("products")
    prod = next((r for r in products if ns.product in (str(r.get("record_id") or ""), str(r.get("款式键") or ""))), None)
    if prod is None:
        raise UsageError(f"商品资料未找到: {ns.product}")
    material_urls = {}
    if ns.material_urls:
        raw = Path(ns.material_urls[1:]).read_text(encoding="utf-8") if ns.material_urls.startswith("@") else ns.material_urls
        material_urls = json.loads(raw)
    return writeback(repo, str(prod.get("record_id")), draft_id=ns.draft_id, material_urls=material_urls,
                     now="", config=config, mapping=mapping)


if __name__ == "__main__":
    sys.exit(cli_io.run_cli(lambda argv=None: main(sys.argv[1:]), sys.argv[1:]))
