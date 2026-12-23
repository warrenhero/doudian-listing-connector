import io
import json

import pytest

from scripts.common.base_repo import BaseRepo, BaseRepoError


def _body(argv):
    arg = argv[argv.index("--json") + 1]
    if arg.startswith("@"):
        with open(arg[1:], encoding="utf-8") as f:
            return json.load(f)
    return json.loads(arg)


def test_list_unwraps_single_select_and_paginates():
    calls = []

    def ex(argv):
        calls.append(argv)
        offset = int(argv[argv.index("--offset") + 1])
        if offset == 0:
            return 0, json.dumps({"ok": True, "data": {"fields": ["状态", "值"], "field_id_list": ["f1", "f2"],
                                "record_id_list": ["rec1"], "data": [["已填", "x"]], "has_more": True}}), ""
        return 0, json.dumps({"ok": True, "data": {"fields": ["状态", "值"], "field_id_list": ["f1", "f2"],
                            "record_id_list": ["rec2"], "data": [["待确认", "y"]], "has_more": False}}), ""

    repo = BaseRepo("b", {"field_rows": "tbl1"}, exec=ex)
    rows = repo.list_records("field_rows")
    assert [r["record_id"] for r in rows] == ["rec1", "rec2"]
    assert rows[0]["状态"] == "已填" and len(calls) == 2


def test_upsert_creates_then_updates_and_duplicate_raises():
    store = {"tbl1": []}

    def ex(argv):
        cmd = argv[2]
        if cmd == "+record-list":
            rows = store["tbl1"]
            return 0, json.dumps({"ok": True, "data": {"fields": ["Keys", "V"],
                                "record_id_list": [r["record_id"] for r in rows],
                                "data": [[r["Keys"], r["V"]] for r in rows], "has_more": False}}), ""
        if cmd == "+record-batch-create":
            body = _body(argv)
            ids = []
            for i, rec in enumerate(body["create_records"]):
                rid = f"rec{len(store['tbl1']) + i + 1}"
                store["tbl1"].append({"record_id": rid, **rec})
                ids.append(rid)
            return 0, json.dumps({"ok": True, "data": {"record_id_list": ids}}), ""
        if cmd == "+record-batch-update":
            body = _body(argv)
            for rid, patch in body["update_records"].items():
                row = next(r for r in store["tbl1"] if r["record_id"] == rid)
                row.update(patch)
            return 0, json.dumps({"ok": True, "data": {}}), ""
        raise AssertionError(cmd)

    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex)
    rid = repo.upsert_by("t", {"Keys": "k1"}, {"Keys": "k1", "V": "a"})
    assert repo.upsert_by("t", {"Keys": "k1"}, {"V": "b"}) == rid and store["tbl1"][0]["V"] == "b"
    store["tbl1"].append({"record_id": "rec9", "Keys": "k1", "V": "z"})
    try:
        repo.upsert_by("t", {"Keys": "k1"}, {"V": "c"})
    except BaseRepoError:
        pass
    else:
        raise AssertionError("重复业务键应报错")


def test_create_field_is_noop_when_exists():
    created = []

    def ex(argv):
        if argv[2] == "+field-list":
            return 0, json.dumps({"ok": True, "data": {"fields": [{"id": "f1", "name": "目标店铺", "type": "select"}]}}), ""
        if argv[2] == "+field-create":
            created.append(argv)
            return 0, json.dumps({"ok": True, "data": {}}), ""
        raise AssertionError(argv)

    repo = BaseRepo("b", {"products": "t1"}, exec=ex)
    repo.create_field("products", "目标店铺", "select", ["店A"])
    assert created == []


def test_json_payload_always_uses_file_under_payload_dir_and_is_cleaned(tmp_path):
    seen = []

    def ex(argv):
        arg = argv[argv.index("--json") + 1]
        seen.append((arg, argv))
        with open(arg[1:], encoding="utf-8") as f:
            body = json.load(f)
        assert body == {"update_records": {"rec1": {"V": "x"}}}
        return 0, json.dumps({"ok": True, "data": {}}), ""

    payload_dir = tmp_path / "payloads"
    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex, payload_dir=payload_dir)
    repo.update_record("t", "rec1", {"V": "x"})
    assert len(seen) == 1 and seen[0][0].startswith("@") and "/" in seen[0][0]
    assert str(payload_dir).replace("\\", "/") in seen[0][0]
    assert not payload_dir.exists()   # 临时文件与目录已清理


def _batch_fake():
    state = {"rows": [], "seq": 0, "calls": []}

    def ex(argv):
        cmd = argv[2]
        arg = argv[argv.index("--json") + 1] if "--json" in argv else None
        body = json.loads(open(arg[1:], encoding="utf-8").read()) if arg and arg.startswith("@") else (json.loads(arg) if arg else None)
        state["calls"].append(cmd)
        if cmd == "+record-list":
            ids = [r["record_id"] for r in state["rows"]]
            data = [[r["k"], r["v"]] for r in state["rows"]]
            return 0, json.dumps({"ok": True, "data": {"record_id_list": ids, "data": data, "fields": ["k", "v"], "has_more": False}}), ""
        if cmd == "+record-batch-create":
            ids = []
            for rec in body["create_records"]:
                state["seq"] += 1
                rid = f"rec{state['seq']}"
                state["rows"].append({"record_id": rid, **rec})
                ids.append(rid)
            return 0, json.dumps({"ok": True, "data": {"record_id_list": ids}}), ""
        if cmd == "+record-batch-update":
            by_id = {r["record_id"]: r for r in state["rows"]}
            for rid, fields in body["update_records"].items():
                by_id[rid].update(fields)
            return 0, json.dumps({"ok": True, "data": {}}), ""
        raise AssertionError(cmd)

    return state, ex


def test_upsert_many_reads_once_and_chunks_writes(tmp_path):
    state, ex = _batch_fake()
    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex, payload_dir=tmp_path / "pl")
    items = [{"k": f"k{i}", "v": i} for i in range(450)]
    ids = repo.upsert_many("t", ["k"], items)
    assert len(ids) == 450 and len(set(ids)) == 450
    assert state["calls"] == ["+record-list"] + ["+record-batch-create"] * 3   # 450 条分 200/200/50

    state["calls"].clear()
    ids2 = repo.upsert_many("t", ["k"], items)
    assert ids2 == ids and state["calls"] == ["+record-list"]   # 全部未变化，不写

    state["calls"].clear()
    changed = [dict(it) for it in items]
    changed[0]["v"] = 999
    changed[449]["v"] = 888
    repo.upsert_many("t", ["k"], changed)
    assert state["calls"] == ["+record-list", "+record-batch-update"]
    assert state["rows"][0]["v"] == 999 and state["rows"][449]["v"] == 888


def test_upsert_many_rejects_duplicate_business_key(tmp_path):
    state, ex = _batch_fake()
    state["rows"] = [{"record_id": "rec1", "k": "a", "v": 1}, {"record_id": "rec2", "k": "a", "v": 2}]
    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex, payload_dir=tmp_path / "pl")
    with pytest.raises(BaseRepoError):
        repo.upsert_many("t", ["k"], [{"k": "a", "v": 3}])


def test_same_value_treats_base_none_and_empty_text_equal():
    from scripts.common.base_repo import _same_value
    assert _same_value(None, "") is True and _same_value("", None) is True
    assert _same_value(["A"], "A") is True and _same_value([{"id": "r1"}], [{"id": "r1"}]) is True
    assert _same_value(None, "x") is False


_TOKEN_ERR = json.dumps({"ok": False, "error": {"message": "ext err: parse temporary token failed: temporary token expired"}})


def _read_ok(rows):
    return 0, json.dumps({"ok": True, "data": {
        "record_id_list": [r["record_id"] for r in rows],
        "data": [[r["k"], r["v"]] for r in rows],
        "fields": ["k", "v"], "has_more": False}}), ""


def test_read_retries_once_on_token_expired():
    from scripts.common.timing import Timer
    calls = {"n": 0}

    def ex(argv):
        calls["n"] += 1
        if calls["n"] == 1:
            return 5, "", _TOKEN_ERR
        return _read_ok([{"record_id": "rec1", "k": "a", "v": 1}])

    t = Timer(enabled=True, stream=io.StringIO())
    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex, timer=t)
    rows = repo.list_records("t")
    assert rows[0]["record_id"] == "rec1" and calls["n"] == 2
    c = t.summary()["calls"]
    assert c["lark_cli_retry"] == 1 and c["lark_token_expired"] == 1 and c["lark_cli"] == 2


def test_read_token_expired_exhausted_raises():
    from scripts.common.base_repo import TokenExpiredError
    calls = {"n": 0}

    def ex(argv):
        calls["n"] += 1
        return 5, "", _TOKEN_ERR

    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex)
    with pytest.raises(TokenExpiredError):
        repo.list_records("t")
    assert calls["n"] == 2


def test_write_token_expired_does_not_retry_and_readback_confirms_applied():
    from scripts.common.timing import Timer
    state = {"rows": [{"record_id": "rec1", "k": "a", "v": 1}], "cmds": []}

    def ex(argv):
        cmd = argv[2]
        state["cmds"].append(cmd)
        if cmd == "+record-list":
            return _read_ok(state["rows"])
        if cmd == "+record-batch-update":
            body = _body(argv)
            for rid, patch in body["update_records"].items():
                next(r for r in state["rows"] if r["record_id"] == rid).update(patch)
            return 5, "", _TOKEN_ERR      # 服务端已生效但客户端拿不到成功回执
        raise AssertionError(cmd)

    t = Timer(enabled=True, stream=io.StringIO())
    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex, timer=t)
    repo.update_record("t", "rec1", {"v": 2})
    assert state["rows"][0]["v"] == 2
    assert state["cmds"] == ["+record-batch-update", "+record-list"]   # 写只调 1 次，随后回读
    c = t.summary()["calls"]
    assert c["lark_write_token_expired"] == 1 and c["lark_write_readback_ok"] == 1


def test_write_token_expired_readback_miss_raises_without_retry():
    from scripts.common.base_repo import TokenExpiredError
    from scripts.common.timing import Timer
    state = {"rows": [{"record_id": "rec1", "k": "a", "v": 1}], "cmds": []}

    def ex(argv):
        cmd = argv[2]
        state["cmds"].append(cmd)
        if cmd == "+record-list":
            return _read_ok(state["rows"])
        if cmd == "+record-batch-update":
            return 5, "", _TOKEN_ERR      # 未生效
        raise AssertionError(cmd)

    t = Timer(enabled=True, stream=io.StringIO())
    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex, timer=t)
    with pytest.raises(TokenExpiredError):
        repo.update_record("t", "rec1", {"v": 2})
    assert state["rows"][0]["v"] == 1
    assert state["cmds"] == ["+record-batch-update", "+record-list"]
    c = t.summary()["calls"]
    assert c["lark_write_readback_miss"] == 1 and "lark_cli_retry" not in c


def test_batch_create_token_expired_readback_recovers_ids():
    state = {"rows": [], "cmds": []}

    def ex(argv):
        cmd = argv[2]
        state["cmds"].append(cmd)
        if cmd == "+record-batch-create":
            body = _body(argv)
            for i, rec in enumerate(body["create_records"]):
                state["rows"].append({"record_id": f"rec{i + 1}", **rec})
            return 5, "", _TOKEN_ERR
        if cmd == "+record-list":
            return _read_ok(state["rows"])
        raise AssertionError(cmd)

    repo = BaseRepo("b", {"t": "tbl1"}, exec=ex)
    ids = repo.create_record("t", {"k": "a", "v": 1})
    assert ids == "rec1" and state["cmds"] == ["+record-batch-create", "+record-list"]
