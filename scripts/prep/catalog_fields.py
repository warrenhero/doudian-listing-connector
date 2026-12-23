"""段 1 增量：补齐商品资料 4 个新字段（只增不改）并维护资料版本号。"""
from __future__ import annotations

# lark-cli base +field-create 的实际 type 取值
_LARK_TYPE = {"select": "select", "text": "text", "number": "number"}


def ensure_product_fields(repo, mapping: dict) -> tuple[dict[str, str], list[str]]:
    specs = mapping.get("new_product_fields") or []
    result: dict[str, str] = {}
    warnings: list[str] = []
    existing = {str(f.get("name")): f for f in repo.list_fields("products")}
    for spec in specs:
        name = str(spec["name"])
        want_type = _LARK_TYPE.get(spec.get("type"), spec.get("type"))
        if name not in existing:
            repo.create_field("products", name, want_type, options=spec.get("options"))
            result[name] = "created"
            existing[name] = {"name": name, "type": want_type}
        else:
            result[name] = "exists"
            got_type = existing[name].get("type")
            if got_type and got_type != want_type:
                warnings.append(f"字段类型与预期不符: {name} 现存 {got_type}，预期 {want_type}")
    return result, warnings


def bump_version(repo, product_rid: str, *, fingerprint: str | None = None, updates: dict | None = None) -> int:
    row = repo.get_record("products", product_rid)
    cur = int(row.get("资料版本号") or 0)
    new_version = cur + 1
    fields: dict = {"资料版本号": new_version}
    if fingerprint:
        fields["规则快照指纹"] = fingerprint
    if updates:
        fields.update(updates)
    repo.update_record("products", product_rid, fields)
    return new_version
