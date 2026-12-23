import json

from scripts.common import base_bootstrap, config


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.views = {}
        self._n = 0

    def _id(self, prefix):
        self._n += 1
        return f"{prefix}{self._n}"

    @staticmethod
    def _arg(args, flag, default=""):
        return args[args.index(flag) + 1] if flag in args else default

    def run(self, args):
        self.calls.append(list(args))
        cmd = args[0]
        if cmd == "+base-create":
            return {"ok": True, "data": {"base": {"base_token": "b_new", "url": "https://x/base/b_new"},
                                         "table": {"id": "tbl_products"}}}
        if cmd == "+table-create":
            return {"ok": True, "data": {"table": {"id": self._id("tbl_")}}}
        if cmd == "+field-list":
            return {"ok": True, "data": {"fields": []}}
        if cmd == "+field-create":
            return {"ok": True, "data": {"fields": []}}
        if cmd == "+view-list":
            tid = self._arg(args, "--table-id")
            return {"ok": True, "data": {"views": list(self.views.get(tid, [{"id": f"vew_default_{tid}", "name": "表格"}]))}}
        if cmd == "+view-rename":
            tid = self._arg(args, "--table-id")
            vid = self._arg(args, "--view-id")
            self.views.setdefault(tid, []).append({"id": vid, "name": self._arg(args, "--name")})
            return {"ok": True, "data": {}}
        if cmd == "+view-create":
            tid = self._arg(args, "--table-id")
            vid = self._id("vew_")
            payload = json.loads(open(args[-1][1:], encoding="utf-8").read())
            self.views.setdefault(tid, []).append({"id": vid, "name": payload["name"]})
            return {"ok": True, "data": {"views": [{"id": vid}]}}
        if cmd == "+dashboard-create":
            return {"ok": True, "data": {"dashboard": {"dashboard_id": "blk_new"}}}
        if cmd == "+dashboard-block-create":
            return {"ok": True, "data": {"block": {"block_id": self._id("blk_")}}}
        if cmd in ("+dashboard-layout", "+workflow-get", "+workflow-enable",
                   "+view-set-filter", "+view-set-sort", "+view-set-group", "+view-set-visible-fields"):
            return {"ok": True, "data": {}}
        if cmd == "+workflow-list":
            return {"ok": True, "data": {"items": []}}
        if cmd == "+workflow-create":
            return {"ok": True, "data": {"workflow_id": "wkf_new"}}
        raise AssertionError(f"未预期的命令: {args}")


def _cfg(tmp_path):
    return {"home_dir": str(tmp_path), "base_token": "", "tables": {}, "endpoints": {}}


def test_schema_contract():
    schema = base_bootstrap.load_schema()
    keys = [t["key"] for t in schema["tables"]]
    assert set(keys) == set(config.REQUIRED_TABLES) and len(keys) == 11
    by_key = {t["key"]: t for t in schema["tables"]}
    assert len(by_key["products"]["fields"]) == 15
    assert len(by_key["field_rows"]["fields"]) == 6
    assert {v["name"] for v in by_key["products"]["views"]} == {"待补资料", "上新进度", "按批次汇总"}
    fr = next(f for f in by_key["field_rows"]["fields"] if f["name"] == "款式键")
    assert fr["type"] == "formula" and fr["expression"] == "[款].[款式键]"
    assert len(schema["dashboard"]["blocks"]) == 7
    wf = schema["workflow"]
    assert wf["steps"][0]["type"] == "SetRecordTrigger" and wf["steps"][1]["type"] == "SetRecordAction"


def test_bootstrap_creates_everything_and_resumes(tmp_path):
    runner = FakeRunner()
    cfg = _cfg(tmp_path)
    merged = base_bootstrap.ensure_base(cfg, runner=runner, progress=lambda _: None)
    assert merged["base_token"] == "b_new"
    assert len(merged["tables"]) == 11
    cmds = [c[0] for c in runner.calls]
    assert cmds.count("+base-create") == 1
    assert cmds.count("+table-create") == 10
    assert cmds.count("+workflow-create") == 1
    assert cmds.count("+dashboard-create") == 1
    # 公式列带引导确认参数
    formula_calls = [c for c in runner.calls if c[0] == "+field-create" and "--i-have-read-guide" in c]
    assert len(formula_calls) == 1
    # 状态落盘
    state = json.loads((tmp_path / "base_state.json").read_text(encoding="utf-8"))
    assert state["base_token"] == "b_new" and len(state["tables"]) == 11
    assert state["dashboard"] == "blk_new" and len(state["blocks"]) == 7
    assert state["workflow"] == "wkf_new" and state["workflow_status"] == "enabled"
    assert state["views"]["products"]["商品台账"] and state["views"]["field_rows"]["按款式筛选"]
    # 已就绪再次调用直接复用，不再发任何命令行
    runner2 = FakeRunner()
    again = base_bootstrap.ensure_base(merged, runner=runner2, progress=lambda _: None)
    assert runner2.calls == [] and again["base_token"] == "b_new"


def test_bootstrap_resumes_from_partial_state(tmp_path):
    """状态里已有 base_token 与部分表时，不重复建 Base，只补缺项。"""
    state = {"base_token": "b_old", "base_url": "https://x/base/b_old",
             "tables": {"products": "tbl_products"}, "views": {}, "blocks": {}}
    (tmp_path / "base_state.json").write_text(json.dumps(state), encoding="utf-8")
    runner = FakeRunner()
    merged = base_bootstrap.ensure_base(_cfg(tmp_path), runner=runner, progress=lambda _: None)
    cmds = [c[0] for c in runner.calls]
    assert cmds.count("+base-create") == 0
    assert cmds.count("+table-create") == 10
    assert merged["base_token"] == "b_old" and len(merged["tables"]) == 11