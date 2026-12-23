import pytest
from scripts.rules import cache, fetch
from tests.fakes import FakeCli

def test_same_day_cache_skips_network(tmp_path):
    calls = []
    cli = FakeCli(lambda *a: calls.append(a) or None)
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "1000003351.json").write_text('{"saved_at":"2026-12-22T09:00:00+08:00","date":"2026-12-22","snapshot":{"fingerprint":"sha256:x","category_leaf_id":1000003351}}', encoding="utf-8")
    out = cache.resolve_snapshot(cli, cid=1000003351, path="p", shop="店", group="g", root=tmp_path, today="2026-12-22", now="2026-12-22T12:00:00+08:00")
    assert out["source"] == "cache" and calls == [] and out["snapshot"]["fingerprint"] == "sha256:x"

def test_changed_fingerprint_flags_changed(tmp_path, monkeypatch):
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "1000003351.json").write_text('{"saved_at":"2026-12-21T09:00:00+08:00","date":"2026-12-21","snapshot":{"fingerprint":"sha256:old"}}', encoding="utf-8")
    monkeypatch.setattr(fetch, "build_snapshot", lambda *a, **k: {"fingerprint": "sha256:new", "category_leaf_id": 1000003351})
    out = cache.resolve_snapshot(FakeCli(lambda *a: None), cid=1000003351, path="p", shop="店", group="g", root=tmp_path, today="2026-12-22", now="2026-12-22T10:00:00+08:00")
    assert out["source"] == "live" and out["changed"] is True and out["warnings"]

def test_network_falls_back_and_over_three_days_raises(tmp_path, monkeypatch):
    (tmp_path / "g").mkdir()
    def boom(*a, **k): raise fetch.RulesError("network", "connect timeout")
    monkeypatch.setattr(fetch, "build_snapshot", boom)
    (tmp_path / "g" / "1.json").write_text('{"saved_at":"2026-12-20T09:00:00+08:00","date":"2026-12-20","snapshot":{"fingerprint":"sha256:old"}}', encoding="utf-8")
    out = cache.resolve_snapshot(FakeCli(lambda *a: None), cid=1, path="p", shop="店", group="g", root=tmp_path, today="2026-12-22", now="2026-12-22T10:00:00+08:00")
    assert out["source"] == "stale_fallback" and "过期" in out["warnings"][0]
    (tmp_path / "g" / "1.json").write_text('{"saved_at":"2026-12-18T09:00:00+08:00","date":"2026-12-18","snapshot":{"fingerprint":"sha256:old"}}', encoding="utf-8")
    with pytest.raises(fetch.RulesError):
        cache.resolve_snapshot(FakeCli(lambda *a: None), cid=1, path="p", shop="店", group="g", root=tmp_path, today="2026-12-22", now="2026-12-22T10:00:00+08:00")

def test_auth_error_never_falls_back(tmp_path, monkeypatch):
    from scripts.common.doudian_cli import AuthError
    def boom(*a, **k): raise AuthError("过期", exit_code=3)
    monkeypatch.setattr(fetch, "build_snapshot", boom)
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "1.json").write_text('{"saved_at":"2026-12-22T09:00:00+08:00","date":"2026-12-21","snapshot":{"fingerprint":"x"}}', encoding="utf-8")
    with pytest.raises(AuthError):
        cache.resolve_snapshot(FakeCli(lambda *a: None), cid=1, path="p", shop="店", group="g", root=tmp_path, today="2026-12-22", now="2026-12-22T10:00:00+08:00")
