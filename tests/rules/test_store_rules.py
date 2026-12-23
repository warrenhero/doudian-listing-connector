from scripts.rules import fetch, store_rules
from tests.fakes import CONFIG, FakeRepo, TABLE_COLUMNS, _rule_cli

def test_write_snapshot_idempotent_and_columns_valid():
    snap = fetch.build_snapshot(_rule_cli(), cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")
    repo = FakeRepo(columns=TABLE_COLUMNS)
    first = store_rules.write_snapshot(repo, snap, version="2026-12-22:abc")
    second = store_rules.write_snapshot(repo, snap, version="2026-12-22:abc")
    assert first["platform_fields"] == len(snap["fields"]) == second["platform_fields"]
    assert len(repo.tables["平台字段字典"]) == len(snap["fields"])
    assert len(repo.tables["平台选项字典"]) == sum(len(f["options"]) for f in snap["fields"])
    assert len(repo.tables["规则缺口补料"]) >= 1 and len(repo.tables["规则候选"]) >= 1
    assert len(repo.tables["字段填写规则"]) >= 6 and len(repo.tables["现场字段观察"]) == len(snap["fields"])
    assert first["skipped_columns"] == []
    row = repo.tables["平台字段字典"][0]
    assert row["字段键"].startswith("property:") and row["叶子类目"] == "1000003351"
    rf = {r["规则编号"]: r for r in repo.tables["字段填写规则"]}
    assert rf["cleared-8"]["状态"] == "已生效" and "commit-false-only" in rf
