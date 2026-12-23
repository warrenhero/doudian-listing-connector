# 安歌服饰 · 抖店全自动上架（连接器版）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在空目录 `doudian-listing-connector` 从零实现连接器版技能：段 3 数据对齐（`doudian-open-cli` 直写草稿 + 逐字段回读断言 + 回写 Base）为主干，配套段 0 规则快照、段 1 增量维护（4 个新字段 + 就绪度/预校验）、段 2 建草稿工单与草稿ID/素材URL 回写，形成「段 0 → 1 → 2 → 3」单店单款可跑通的闭环。

**Architecture:** 除段 2（浏览器 AI 材料流，由 agent 按 `SKILL.md` 操作）外，全部逻辑在 Python 脚本：`scripts/common/` 封装 `doudian-open-cli`（authorized 商家授权）与 `lark-cli base`；`scripts/align/` 实现段 3「读 detail → 归一化快照 → 准入判定 → 目标态与差异 → 有序写（`commit:false`）→ 逐字段回读断言 + 非减少护栏 → 回写 Base」；`scripts/rules/` 实现段 0；`scripts/prep/` 实现段 1 增量；`scripts/draft/` 提供段 2 工单与回写。全部外部调用经可注入 `exec`，测试用假 CLI / 假 Base 行，不触网。

**Tech Stack:** Python 3.12（标准库为主：json / decimal / hashlib / dataclasses / pathlib / subprocess / argparse）、unittest + pytest、本机 `doudian-open-cli`、`lark-cli base`。

**Spec:** `docs/安歌服饰-抖店全自动上架-连接器方案设计-20261222.md`（v0.6）

## Global Constraints

- **不碰已上架**：`check_status=3` 一律跳过（红线）；`status=1` 已下架本期跳过；`status=2` 回收站先人工恢复；`check_status=2` 审核中暂停；状态字段缺失/详情读失败记未执行，不猜。
- **不删草稿**：段 3 代码、端点配置、命令行中不得出现任何删草稿/删商品动作；连接器永不建品（段 2 浏览器负责）、不改类目/增删规格、不读/建尺码模板内容、不调用发布模板接口、不提审、不做段 4 上架。
- **`commit:false` 恒定**：所有 `product_edit` 请求都必须带 `"commit": false`；任何 payload 构造路径缺它即报错。
- **写成功判据 = 回读字段值**：`update_time` 不随草稿写入刷新，不得作判据；同值提交是 no-op，同值不调用接口、不算变更。
- **价格/库存/时效**：价格由元转分用 `Decimal`（>0、≤2 位小数）；库存非负整数；发货时效只接受更新规则 `fulfillment_rule.normal_rule.delay_options` 中的枚举（实测 `9999/1/2`，`{"小时":48}`→`2`）。
- **标题组同批**：`name / name_prefix / name_suffix / use_brand_name / standard_brand_id` 五键必须同一请求提交；品牌经 `/brand/list` 用完整名查（`ANGE QUYANG` 命中 `1054236641`；传 `ANGE` 不命中），查不到再用去空格/前 2~3 词变体；仍不唯一即缺口，不猜。「无品牌」固定 `596120136`。
- **`product_format_new` 形态**：提交前归一化为 `{pid: [{value,name,diy_type,measure_info}]}` 小写键数组并 JSON 字符串化，剔除 `PropertyId/PropertyName`；每次提交都是「当前全量归一化 + 已确认差异覆盖」的完整 map；未管理属性、8 个清场字段必须与当前值逐字节一致。
- **8 个清场字段固化一律不写**：`流行元素、图案、功能、安全等级、是否加大码、下摆设计、是否含填充物、辅料材质`（Q27）。
- **只写已确认事实**：Base 款字段仅 `状态 == "已填"` 的参与目标值；缺失/待确认字段不清空、不猜测；选项/品牌无法唯一命中记缺口。
- **尺码表**：只写 `size_info_template_id`（传 `0` 清空，传 ID 挂/换；本款 `7720105927739654426`）；身高/体重区间只用于就绪度与段 2 工单，不写模板内容（Q25 每码区间，四码同为 155–175）。
- **段 0 顺序与缓存**：店铺可选类目 → 类目属性 → 更新规则 →（品牌/运费模板）；缓存按 `(叶子类目, 店铺组)` 当天有效；指纹变化按新快照重算并告警；未授权/凭据过期停整批并给出 `doudian-open-cli init --kind authorized --no-wait` 的 `verification_url` 由店长同意；接口不可用时回退最近快照并标注「规则可能过期」，超过 3 天停批（Q17）；本店无类目资质标「不可发」，整批继续其他款。
- **禁止入库密钥**：Base、日志、异常消息、配置、测试夹具中不出现任何 app_secret / access_token / 授权码 / 一次性令牌 / Cookie / 登录态；`error_text` 必须脱敏后才落盘或上屏。
- **串行与隔离**：一店一批串行；单款失败记原因继续，认证类错误（CLI 退出码 3）立即停整批；段 2 单店日限 ≤50 款、失败重试 ≤3 次（写入 `SKILL.md`）。
- **不自动提交**：目录当前非 git 仓库，用户要求不自动 `git commit` / `git push`；每个任务收尾为「测试通过 + 变更摘要」。
- **脚本约定**：成功输出单行 JSON 到 stdout；失败输出单行 JSON 到 stderr 且非 0 退出；测试在技能根目录 `python -m pytest tests -q`。
- **B 级待核对常量**：SKU 三个写接口 `/sku/editPrice`、`/sku/editStock`、`/sku/editCode` 及请求字段名（`price` / `stock_num` / `code`）集中放 `resources/config/connector.json`，实机验收先 `--dry-run` 核对路径；路径不符只改配置，不改代码。

## Review Focus

1. **选项别名**：Base 里料材质是日常名 `["棉","涤纶","氨纶"]`，平台 784 选项名却是「聚氨酯弹性纤维（氨纶）」→ 解析必须支持括号别名且唯一命中，命中不到记缺口，不能写空/写错。
2. **`product_format_new` 三层壳**：detail 读回是「JSON 字符串 → 以属性 ID 为键的 dict → 大写键条目（`Value/Name/PropertyId/PropertyName`）」→ 归一化漏任一层都会让属性提交被静默忽略（平台仍回 ok，但 no-op）。
3. **no-op 与 `update_time`**：同值提交平台回 ok 但零变化，`update_time` 恒为 `2026-12-17T11:13:54+08:00` → 任何「接口 ok 即成功」或「update_time 变了才成功」的判断都是误报；判据只能是逐字段期望值 vs 回读值。
4. **准入异常组合**：`check_status=3` 已上架、`status=2` 回收站、`*/2/*` 审核中、状态字段缺失、detail 查询失败 → 一律 skip/hold 且不发出任何写请求；任何代码路径都不得调用删草稿。
5. **品牌与标题组**：品牌搜索只认完整名 `ANGE QUYANG`；改品牌必须带标题组 5 键同批；前缀是否可空由 `recommend_name_rule`（`satisfy_prefix` / `property_ids`）判定，规则要求前缀而标题缺失时记缺口不硬写。

---

### Task 1: 项目骨架、配置契约与公共 CLI 输出

**Files:**
- Create: `conftest.py`, `scripts/__init__.py`, `scripts/common/__init__.py`, `scripts/common/cli_io.py`, `scripts/common/config.py`, `resources/config/connector.json`, `resources/config/mapping.json`
- Test: `tests/common/test_config.py`, `tests/common/test_cli_io.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `cli_io.UsageError(ValueError)`；`cli_io.emit(payload: dict) -> None`（`ensure_ascii=False` 单行 JSON + 换行）；`cli_io.run_cli(fn: Callable[[list[str] | None], dict], argv: list[str] | None = None) -> int`
  - `config.SKILL_ROOT: Path`（技能根目录）；`config.ConfigError(ValueError)`；`config.load_config(path: Path | None = None) -> dict`；`config.load_mapping(path: Path | None = None) -> dict`

- [ ] **Step 1: 写配置文件**

`resources/config/connector.json` 固定键（值按实测）：
```json
{
  "base_token": "Ru6JbLDJxaLnMasGdKkc7wbknEd",
  "tables": {
    "products": "tbl5l1mweC1x4hu2", "field_rows": "tblX7Jekjy6FvsWW", "skus": "tbl8qG5utml5h6Wm",
    "assets": "tblwKE13r1Sg9bGm", "runs": "tblFWKoJNzk3XnLo", "batches": "tblOn1qcsFY9iizh",
    "deploy": "tblnjDDOv3qO0cJ8", "platform_fields": "tblec76W24ihoLpT", "platform_options": "tblsnQeudTiNAsUc",
    "field_rules": "tbli6JZUbuB4gApQ", "rule_candidates": "tblLTVkZRljjcE5y", "rule_gaps": "tblC1suEWWj6J6Tm",
    "observations": "tbl1Y3EaY5tnB8ui"
  },
  "endpoints": {
    "shop_category": "/shop/getShopCategory", "cate_property": "/product/getCatePropertyV2",
    "update_rule": "/product/getProductUpdateRule", "brand_list": "/brand/list",
    "freight_list": "/freightTemplate/list", "product_detail": "/product/detail",
    "product_edit": "/product/editV2", "sku_price": "/sku/editPrice",
    "sku_stock": "/sku/editStock", "sku_code": "/sku/editCode"
  },
  "sku_fields": {"price": "price", "stock": "stock_num", "code": "code"},
  "stock_mode": "absolute",
  "default_shop": {"name": "深圳ANGE服饰5号店", "group": "深圳ANGE"},
  "brand": {"fallback_name": "无品牌", "fallback_id": 596120136},
  "title": {"hanzi_weight": 2},
  "home_dir": "~/.doudian-listing-connector",
  "stale_snapshot_max_days": 3,
  "draft_daily_limit": 50,
  "draft_max_retry": 3
}
```
`resources/config/mapping.json` 固定键：
```json
{
  "cleared_keys": ["流行元素", "图案", "功能", "安全等级", "是否加大码", "下摆设计", "是否含填充物", "辅料材质"],
  "base_fact_keys": {"price": "草稿价", "stock": "初始库存", "delivery": "首次上新现货发货时间",
                     "height": "身高", "weight": "体重区间", "size_template": "尺码表模板ID", "postage": "包邮"},
  "sku_columns": {"color": "颜色", "size": "尺码", "code": "商品编码"},
  "new_product_fields": [
    {"name": "目标店铺", "type": "select", "options": ["深圳ANGE服饰5号店"]},
    {"name": "规则快照指纹", "type": "text"},
    {"name": "资料版本号", "type": "number"},
    {"name": "运费模板ID", "type": "number"}
  ],
  "measure_templates": {"785": {"template_id": 873, "name_module": 1854, "percent_module": 1855, "percent_unit_id": 15, "percent_unit_name": "%"}}
}
```
`conftest.py`：把技能根目录加入 `sys.path`（`sys.path.insert(0, str(Path(__file__).parent))`），保证 `python -m pytest tests -q` 可 `import scripts.*`。

- [ ] **Step 2: 写失败测试**

```python
# tests/common/test_config.py
import json
from scripts.common import config

def test_load_config_contract():
    cfg = config.load_config()
    assert cfg["base_token"] == "Ru6JbLDJxaLnMasGdKkc7wbknEd"
    assert len(cfg["tables"]) == 13
    assert cfg["endpoints"]["product_edit"] == "/product/editV2"
    assert cfg["endpoints"]["product_detail"] == "/product/detail"
    assert cfg["sku_fields"] == {"price": "price", "stock": "stock_num", "code": "code"}
    assert "delete" not in json.dumps(cfg["endpoints"]).lower()

def test_load_config_missing_key_raises(tmp_path):
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps({"tables": {}}), encoding="utf-8")
    try:
        config.load_config(bad)
    except config.ConfigError as exc:
        assert "base_token" in str(exc) or "endpoints" in str(exc)
    else:
        raise AssertionError("应抛 ConfigError")

def test_load_mapping_cleared_keys():
    m = config.load_mapping()
    assert len(m["cleared_keys"]) == 8 and "图案" in m["cleared_keys"]
```

```python
# tests/common/test_cli_io.py
import json, pytest
from scripts.common import cli_io

def test_run_cli_emits_single_line_and_returns_0(capsys):
    rc = cli_io.run_cli(lambda argv: {"ok": True, "n": 1}, [])
    assert rc == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and json.loads(out)["n"] == 1

def test_usage_error_exit_2(capsys):
    def boom(argv): raise cli_io.UsageError("缺 --product")
    rc = cli_io.run_cli(boom, [])
    assert rc == 2 and json.loads(capsys.readouterr().err)["ok"] is False

def test_error_with_exit_code_attr_exit_3(capsys):
    class E(Exception): exit_code = 3
    def boom(argv): raise E("未授权")
    assert cli_io.run_cli(boom, []) == 3
```

- [ ] **Step 3: 运行测试确认失败**

Run: `python -m pytest tests/common/test_config.py tests/common/test_cli_io.py -q`　Expected: FAIL（模块不存在）。

- [ ] **Step 4: 实现 `cli_io.py` 与 `config.py`**

`run_cli`：`fn(argv)` 返回 payload → `emit` 到 stdout → 返回码 `0`（`payload.get("ok", True)` 为真）；`payload["ok"] is False` → 仍 emit 单行 JSON → 返回 `3`（若 `error_code == "auth_error"`）否则 `1`；`UsageError` → stderr `{"ok": false, "error": {"type": "UsageError", "message": ...}}` 返回 2；其他异常 → 取 `getattr(exc, "exit_code", None) or 1`，stderr 写 `{"ok": false, "error": {"type": type(exc).__name__, "message": str(exc)}}`，返回该码。`load_config` 校验 `base_token`、`endpoints` 含 10 个端点键、`tables` 含 13 个表键，缺失抛 `ConfigError`（列出缺的键）。

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest tests/common/test_config.py tests/common/test_cli_io.py -q`　Expected: PASS。

---

### Task 2: `scripts/common/doudian_cli.py` 连接器封装与脱敏

**Files:**
- Create: `scripts/common/doudian_cli.py`
- Test: `tests/common/test_doudian_cli.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `class DoudianError(RuntimeError)`：属性 `exit_code: int | None`、`code: str | None`、`body: dict`、`raw: str | None`；property `is_permission_denied -> bool`
  - `class AuthError(DoudianError)`
  - `class DoudianCli:` `__init__(self, exec=_exec, exe="doudian-open-cli")`；`api(self, method: str, path: str, data: dict | None = None, *, dry_run: bool = False) -> Any`（返回信封 `data` 字段）；`auth_status(self) -> dict`（只含 `{"authorized": bool, "kind": str | None, "expires_at": str | None}`）
  - `error_text(exc: BaseException) -> str`

- [ ] **Step 1: 写失败测试**

```python
# tests/common/test_doudian_cli.py
import json
from scripts.common.doudian_cli import DoudianCli, DoudianError, AuthError, error_text

def _cli(handler):
    calls = []
    def ex(argv):
        calls.append(list(argv))
        return handler(argv)
    return DoudianCli(exec=ex), calls

def test_api_unwraps_data_and_passes_data_file():
    seen = {}
    def h(argv):
        i = argv.index("--data")
        seen["path"] = open(argv[i + 1][1:], encoding="utf-8").read()
        return 0, json.dumps({"ok": True, "dry_run": False, "data": {"product_id": "1"}, "meta": {}}), ""
    cli, calls = _cli(h)
    assert cli.api("POST", "/product/detail", {"product_id": "1"}) == {"product_id": "1"}
    assert json.loads(seen["path"]) == {"product_id": "1"}
    assert calls[0][:3] == ["doudian-open-cli", "api", "POST"] and "--path" in calls[0]

def test_dry_run_flag_only_when_true():
    cli, calls = _cli(lambda a: (0, json.dumps({"ok": True, "dry_run": True, "data": None}), ""))
    cli.api("POST", "/product/editV2", {}, dry_run=True)
    cli.api("POST", "/product/editV2", {})
    assert "--dry-run" in calls[0] and "--dry-run" not in calls[1]

def test_exit_3_is_auth_error():
    cli, _ = _cli(lambda a: (3, "", json.dumps({"code": "auth.expired", "message": "授权过期"})))
    try:
        cli.api("POST", "/product/detail", {})
    except AuthError as exc:
        assert exc.exit_code == 3 and isinstance(exc, DoudianError)
    else:
        raise AssertionError("应抛 AuthError")

def test_ok_false_with_permission_denied():
    cli, _ = _cli(lambda a: (1, "", json.dumps({"code": "isv.app-permissions-insufficient", "message": "无权限"})))
    try:
        cli.api("POST", "/product/getComponentTemplate", {})
    except DoudianError as exc:
        assert exc.is_permission_denied
    else:
        raise AssertionError("应抛 DoudianError")

def test_auth_status_normalizes():
    payload = {"ok": True, "identity": {"kind": "authorized", "app_key": "k", "expires_at": "2026-12-24T14:18:11Z"},
               "data": {"authenticated": True}}
    cli, _ = _cli(lambda a: (0, json.dumps(payload), ""))
    assert cli.auth_status() == {"authorized": True, "kind": "authorized", "expires_at": "2026-12-24T14:18:11Z"}
    cli2, _ = _cli(lambda a: (0, json.dumps({"ok": True, "identity": {"kind": "generic"}, "data": {"authenticated": True}}), ""))
    assert cli2.auth_status()["authorized"] is False

def test_error_text_masks_tokens():
    exc = DoudianError("失败 access_token=abc123 app_secret: s3cr3t\n第二行")
    out = error_text(exc)
    assert "abc123" not in out and "s3cr3t" not in out and "\n" not in out
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/common/test_doudian_cli.py -q`　Expected: FAIL（模块不存在）。

- [ ] **Step 3: 实现**

移植 `doudian-listing-api/scripts/draft/doudian_cli.py` 的 `_exec`（超时 120s→退出码 124；`OSError`→127）、`_parse_error`、`_load_json`、`api`（data 写 UTF-8 临时文件经 `--data @<posix路径>`，用完删除）。改造：退出码 3 或错误码/消息含 `auth|unauthorized|token|expired` 时抛 `AuthError`；`api` 返回 `result["data"]`（无 `data` 键返回信封）；删除 `init_generic/logout`；`auth_status` 只返回上述三键且 `authorized = bool(data.get("authenticated")) and identity.get("kind") == "authorized"`；`error_text` 先对 `raw or str(exc)` 用正则 `(?i)(app_secret|access_token|authorization|cookie|token|verification_url)\s*[=:]\s*\S+` 替换为 `\1=***`，再取首行截断 300 字符。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/common/test_doudian_cli.py -q`　Expected: PASS。

---

### Task 3: `scripts/common/base_repo.py` Base 读写层与共享假件

**Files:**
- Create: `scripts/common/base_repo.py`, `tests/fakes.py`（`tests/__init__.py` 可空）
- Test: `tests/common/test_base_repo.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `class BaseRepoError(RuntimeError)`
  - `class BaseRepo(token: str, tables: dict[str, str], exec=None)`：
    - `list_records(table_key: str, filter: dict | None = None) -> list[dict]`（每行含 `record_id`；单选读回 `["x"]` 归一为 `"x"`；200 条一页 offset 翻页）
    - `get_record(table_key: str, rid: str) -> dict`
    - `create_record(table_key: str, fields: dict) -> str`
    - `update_record(table_key: str, rid: str, fields: dict) -> None`
    - `upsert_by(table_key: str, match: dict, fields: dict) -> str`（命中 >1 抛 `BaseRepoError`；无命中创建；命中则更新）
    - `list_fields(table_key: str) -> list[dict]`（`[{"id","name","type"}]`）
    - `create_field(table_key: str, name: str, field_type: str, options: list[str] | None = None) -> None`
  - `tests/fakes.py`：`FakeCli(responses=None, handler=None)`（支持三种形态：可调用 `handler(method, path, data)`；dict 路由 `{(method, path): callable|value}`；未命中抛 `AssertionError`；记录 `calls: list[tuple[method, path, data]]`，`auth_status()` 默认返回 authorized）；`FakeRepo(BaseRepo)`（内存表，构造函数接受 `products=[] / fields=[] / skus=[] / runs=[] / columns=TABLE_COLUMNS / tables={}`，`list_records` 接受英文表 key 或中文表名，自动 `record_id` 自增，`list_fields`/`create_field` 按 `columns` 维护）；`sample_detail(**overrides) -> dict`（复刻 §2.6 实测读回形态）

- [ ] **Step 1: 写失败测试**

```python
# tests/common/test_base_repo.py
import json
from scripts.common.base_repo import BaseRepo, BaseRepoError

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
            return 0, json.dumps({"ok": True, "data": {"fields": ["Keys", "V"], "record_id_list": [r["record_id"] for r in rows],
                                "data": [[r["Keys"], r["V"]] for r in rows], "has_more": False}}), ""
        if cmd == "+record-batch-create":
            body = json.loads(argv[argv.index("--json") + 1])
            ids = []
            for i, rec in enumerate(body["create_records"]):
                rid = f"rec{len(store['tbl1']) + i + 1}"
                store["tbl1"].append({"record_id": rid, **rec}); ids.append(rid)
            return 0, json.dumps({"ok": True, "data": {"record_id_list": ids}}), ""
        if cmd == "+record-batch-update":
            body = json.loads(argv[argv.index("--json") + 1])
            for rid, patch in body["update_records"].items():
                row = next(r for r in store["tbl1"] if r["record_id"] == rid); row.update(patch)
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
            created.append(argv); return 0, json.dumps({"ok": True, "data": {}}), ""
    repo = BaseRepo("b", {"products": "t1"}, exec=ex)
    repo.create_field("products", "目标店铺", "select", ["店A"])
    assert created == []
```

`tests/fakes.py` 的 `sample_detail` 必含：`product_format_new` 为 **JSON 字符串**、其值为 `{ "785": [{"Value":0,"Name":"棉44.6%","PropertyId":785,"PropertyName":"面料材质","diy_type":1,"measure_info":{"template_id":873,"values":[{"module_id":1854,"value":"棉","unit_id":0,"unit_name":"","prefix":"","suffix":"","prefix_id":0,"suffix_id":0,"value_id":0},{"module_id":1855,"value":"44.6","unit_id":15,"unit_name":"%","prefix":"","suffix":"","prefix_id":0,"suffix_id":0,"value_id":0}]}}, ...], "784": [{"Value":25708,"Name":"涤纶",...},{"Value":678071,"Name":"聚氨酯弹性纤维（氨纶）",...},{"Value":19165,"Name":"棉",...}], ...}`；`pic` 3 个 URL、`main_pic_3_4` 1 个 URL、`main_image_three_to_four` 为 JSON 字符串列表、`white_back_ground_pic_url`、`description` 为含 `<img src="...">` 的 HTML、`size_info_template_id=7720105927739654426`、`freight_id=0`、`delivery_delay_day=2`、`status=0/check_status=1/draft_status=1`、`spec_prices` 4 条含 `sku_id/price=9999900/stock_num=0/code/sell_properties[{perperty_id,property_name,value_name,remark}]/spec_detail_ids`、`update_time="2026-12-17T11:13:54+08:00"`、`property_pics=null`、`category_property_pics=null`。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/common/test_base_repo.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现 `BaseRepo`**

复用 `doudian-listing-playwright/scripts/prep/base/runner.py` 的「`lark-cli` → `--as user --format json`，`--json/--fields` 字面量改走 cwd 下临时 `@file`，非 0 退出或 `ok != True` 抛 `BaseRepoError`」与 `store.py` 的 `_row_dict`（重名列用 `field_id_list` 区分）、`_unwrap`（单选 `["x"]`→`"x"`）、`_flt`（`{"logic":"and","conditions":[[field,"==",value],...]}`）。命令名：`+record-list` / `+record-batch-create`（`{"create_records":[...]}`）/ `+record-batch-update`（`{"update_records":{rid:fields}}`）/ `+field-list` / `+field-create`（body 以 `lark-cli base +field-create --help` 实际 schema 为准；`field_type` 到 lark 类型的映射放模块常量 `_LARK_FIELD_TYPES`）。`get_record` 用 `+record-list` 加 `record_id == rid` 过滤后取唯一行，无行抛 `BaseRepoError`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/common/test_base_repo.py -q`　Expected: PASS。

---

### Task 4: `scripts/align/guard.py` 准入矩阵与不删草稿护栏

**Files:**
- Create: `scripts/align/__init__.py`, `scripts/align/guard.py`
- Test: `tests/align/test_guard.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `@dataclass(frozen=True) class Decision: action: str  # "write" | "skip" | "hold"; code: str; reason: str`
  - `decide(status: Any, check_status: Any, draft_status: Any) -> Decision`
  - `from_detail(detail: dict | None) -> Decision`
  - `class GuardBlocked(RuntimeError)`（属性 `action/code/reason`）；`require_writable(decision: Decision) -> None`

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_guard.py
import pathlib
from scripts.align import guard

def test_matrix():
    cases = {
        (0, 1, 1): ("write", "draft_writable"),
        (0, 1, 0): ("write", "no_draft_writable"),
        (0, 3, 1): ("skip", "on_sale"),
        (0, 3, 0): ("skip", "on_sale"),
        (1, 1, 1): ("skip", "delisted"),
        (2, 1, 0): ("skip", "in_recycle_bin"),
        (0, 2, 1): ("hold", "under_review"),
    }
    for args, (act, code) in cases.items():
        d = guard.decide(*args)
        assert (d.action, d.code) == (act, code), args

def test_missing_or_none_holds():
    assert guard.decide(None, 1, 1).action == "hold"
    assert guard.decide("0", 1, 1).action == "hold"   # 非 int 不猜
    assert guard.from_detail(None).code == "detail_unavailable"
    assert guard.from_detail({}).action == "hold"

def test_on_sale_never_writable_even_with_weird_combo():
    assert guard.decide(2, 3, 1).action == "skip"
    assert guard.decide(1, 3, 0).action == "skip"

def test_require_writable_raises():
    try:
        guard.require_writable(guard.decide(0, 3, 1))
    except guard.GuardBlocked as exc:
        assert exc.code == "on_sale"
    else:
        raise AssertionError("应抛 GuardBlocked")

def test_no_delete_draft_action_anywhere():
    root = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "align"
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.glob("*.py"))
    for word in ("/product/del", "deleteDraft", "删草稿(", "del_draft("):
        assert word not in text
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_guard.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现 `decide` / `from_detail` / `require_writable`**

判定优先级（固定）：`detail` 非 dict → hold `detail_unavailable`；三字段任一非 `int`（排除 `bool`）→ hold `status_unknown`；`check_status == 3` → skip `on_sale`（「已上架在售，红线一律跳过」）；`status == 2` → skip `in_recycle_bin`（「已进回收站，先人工恢复，恢复后再判定」）；`status == 1` → skip `delisted`（「已下架，本期不处理」）；`check_status == 2` → hold `under_review`（「草稿审核中，等审核结束」）；`status == 0 and check_status == 1` 且 `draft_status == 1` → write `draft_writable`；`draft_status == 0` → write `no_draft_writable`；其余 hold `status_unexpected`（附原始三元组）。模块内不出现任何「删草稿」相关名字。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_guard.py -q`　Expected: PASS。

---

### Task 5: `scripts/align/snapshot.py` 详情归一化、`product_format_new` 合并与留底

**Files:**
- Create: `scripts/align/snapshot.py`
- Test: `tests/align/test_snapshot.py`

**Interfaces:**
- Consumes: `tests/fakes.sample_detail`（仅测试）
- Produces:
  - `class SnapshotError(ValueError)`
  - `normalize_format_new(raw: Any) -> list[dict]`：输入可为 JSON 字符串 / `{pid: [...]}` dict / list；输出按 `property_id` 升序，条目固定为 `{"property_id": int, "name": str, "value": int, "diy_type": int, "measure_info": dict | None}`（不带 `PropertyId/PropertyName`）
  - `merge_format_new(current: list[dict], overrides: dict[int, list[dict]], protected: set[int]) -> dict[str, list[dict]]`：以 current 为底，仅替换 `overrides` 中的属性；`protected` 中属性的输出必须与 current 深度相等（否则抛 `SnapshotError`）；输出键为字符串 pid，条目只含 `value/name/diy_type/measure_info` 四键
  - `snapshot_detail(detail: dict) -> dict`：快照结构固定为
    ```python
    {"product_id": str, "title_group": {"name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id"},
     "size_info_template_id": int, "freight_id": int, "delivery_delay_day": int,
     "images": {"main": list[str], "main_3_4": list[str], "white_bg": str, "detail": list[str]},
     "specs": [{"property_id": int, "name": str, "values": [{"name", "value_id", "detail_id"}]}],
     "skus": [{"sku_id": int, "price": int, "stock": int, "code": str, "attrs": {属性名: 值名}, "detail_ids": [int], "remarks": {属性名: str}}],
     "format_new": [list[dict] 同 normalize_format_new],
     "property_pics": {str(pid): list[str]},
     "status": {"status": Any, "check_status": Any, "draft_status": Any}, "update_time": Any}
    ```
  - `fingerprint(snapshot: dict) -> str`：`sha256:` + 规范化 JSON（`sort_keys=True, separators=(",",":")`）的 sha256，**排除 `update_time`**
  - `save_backup(snapshot: dict, root: Path, product_id: str, now: str) -> Path`：写 `<root>/<product_id>-<时间戳>.json`，返回路径

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_snapshot.py
import json
from scripts.align import snapshot
from tests.fakes import sample_detail

def test_normalize_format_new_accepts_json_string_upper_keys_and_string_measure_info():
    raw = json.dumps({"785": [{"Value": 0, "Name": "棉44.6%", "PropertyId": 785, "PropertyName": "面料材质",
                               "diy_type": 1, "measure_info": json.dumps({"template_id": 873, "values": []})}]})
    out = snapshot.normalize_format_new(raw)
    assert out == [{"property_id": 785, "name": "棉44.6%", "value": 0, "diy_type": 1,
                    "measure_info": {"template_id": 873, "values": []}}]
    assert "PropertyId" not in json.dumps(out)

def test_snapshot_detail_reads_real_readback_shapes():
    snap = snapshot.snapshot_detail(sample_detail())
    assert snap["title_group"]["standard_brand_id"] == 1054236641
    assert snap["size_info_template_id"] == 7720105927739654426
    assert snap["images"]["main"] and len(snap["images"]["main"]) == 3
    assert snap["images"]["main_3_4"] == ["https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_2c481e9401bc7d42efa1d59591e2368e_sx_275209_www2000-2666"]
    assert len(snap["images"]["detail"]) == 11
    assert [s["code"] for s in snap["skus"]] == ["wt2610139201", "wt2610139202", "wt2610139203", "wt2610139204"]
    assert snap["skus"][0]["attrs"] == {"颜色分类": "蓝色", "尺码大小": "XS"}
    assert snap["skus"][0]["remarks"]["尺码大小"] == "80-95斤 卡码往小拍"
    assert {e["property_id"] for e in snap["format_new"]} >= {785, 784}
    assert snap["format_new"][-1].keys() == {"property_id", "name", "value", "diy_type", "measure_info"}

def test_merge_preserves_cleared_and_unmanaged_entries():
    cur = snapshot.normalize_format_new(sample_detail()["product_format_new"])
    ov = {784: [{"property_id": 784, "name": "棉", "value": 19165, "diy_type": 0, "measure_info": None}]}
    merged = snapshot.merge_format_new(cur, ov, protected={2592})
    assert merged["784"] == [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]
    assert merged["2592"] == [{"value": e["value"], "name": e["name"], "diy_type": e["diy_type"], "measure_info": e["measure_info"]}
                              for e in cur if e["property_id"] == 2592]
    assert "PropertyId" not in json.dumps(merged)
    try:
        snapshot.merge_format_new(cur, {2592: []}, protected={2592})
    except snapshot.SnapshotError:
        pass
    else:
        raise AssertionError("改动受保护属性应报错")

def test_fingerprint_ignores_update_time_but_detects_content():
    a = snapshot.snapshot_detail(sample_detail()); b = snapshot.snapshot_detail(sample_detail())
    b["update_time"] = "2030-01-01T00:00:00+08:00"
    assert snapshot.fingerprint(a) == snapshot.fingerprint(b)
    b["title_group"]["name"] += "X"
    assert snapshot.fingerprint(a) != snapshot.fingerprint(b)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_snapshot.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现**

- `normalize_format_new`：`raw` 为 str 先 `json.loads`；为 dict 则逐 `(pid, entries)` 展开；为 list 则用条目自身 `PropertyId`。每项取值兼容大小写（`value|Value`、`name|Name`、`property_id|PropertyId`、`diy_type`）；`measure_info` 为 str 时再 `json.loads`；`property_id` 缺失抛 `SnapshotError`。
- `snapshot_detail`：`main_3_4` 取 `main_pic_3_4`（list）否则解析 `main_image_three_to_four`（JSON 字符串列表）；`detail` 用正则 `<img[^>]+src="([^"]+)"` 从 `description` 按序提取；`images.main` 取 `pic`；`property_pics` 取 `property_pics` 优先、否则 `category_property_pics`，值 `urls` 列表；`skus` 取 `spec_prices`（`attrs` 从 `sell_properties[].property_name/value_name`，`remarks` 取非空 `remark`）；`format_new = normalize_format_new(detail.get("product_format_new"))`。
- `merge_format_new`：`out = {str(e["property_id"]): [四键]}`；对 `overrides` 按 `entry["property_id"]` 归一四键后替换/追加；对 `protected` 比较替换前后规范化 JSON 不相等则抛 `SnapshotError`。
- `fingerprint`：复制快照去掉 `update_time` 后 `json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=False)` 再 `hashlib.sha256(...).hexdigest()`，前缀 `sha256:`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_snapshot.py -q`　Expected: PASS。

---

---

### Task 6: `scripts/align/facts.py` Base 事实解析（价格/成分/时效/选项/品牌）

**Files:**
- Create: `scripts/align/facts.py`
- Test: `tests/align/test_facts.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `class FactError(ValueError)`
  - `parse_price(text: Any) -> int`：元→分，`Decimal` 计算，必须 >0 且 ≤2 位小数
  - `parse_stock(text: Any) -> int`：非负整数（含 `"0"`）
  - `parse_delay(text: Any, allowed: list[int]) -> int`：接受 `{"小时": 48}` / `48` / `"48小时"`，按 `{0: 9999, 24: 1, 48: 2}` 换算，结果必须在 `allowed` 内
  - `parse_height(text: Any) -> dict` → `{"min": int, "max": int}`（兼容 `{"最小","最大"}` 或 `{"min","max"}`）
  - `parse_weight(text: Any) -> dict[str, dict]` → `{"XS": {"min": 80, "max": 95}, ...}`（兼容中文键）
  - `parse_composition(text: str) -> list[dict]` → `[{"name": "棉", "pct": "44.6"}]`（`pct` 为规范化 Decimal 字符串，去掉尾零）；支持「百分比在前 `44.6%棉 55.4%低弹丝`」与「名称在前 `棉65% 涤纶30% 氨纶5%`」两种写法；合计必须等于 100，否则 `FactError`
  - `option_lookup(options: list[dict], value: str) -> dict | None` → `{"value_id": int, "name": str}`；匹配顺序：精确 `name` → 大小写不敏感精确 → 括号别名（选项名含 `（X）`/`(X)` 时 `X` 也是别名；输入含括号时同样拆出主名与别名）→ 别名大小写不敏感；多义（不同 `value_id` 命中多个）返回 `None`
  - `lookup_brand_id(lookup: Callable[[str], list[dict]], name: str) -> dict | None` → `{"brand_id": int, "matched_name": str, "query": str}`；`lookup(query)` 返回品牌列表（每项可含 `brand_id/name_cn/name_en/brand_name_c_n/brand_name_e_n`）；按 `[完整名, 去空格, 前2词, 前3词]` 去重依次查，结果对四名字段做精确/大小写不敏感匹配，唯一 `brand_id` 才算命中；`"无品牌"` 直接返回 `{"brand_id": 596120136, "matched_name": "无品牌", "query": "无品牌"}`
  - `build_facts(field_rows: dict[str, dict], sku_rows: list[dict], product: dict, mapping: dict) -> dict` → `{"fields": {字段键: 值}（仅 状态=="已填" 且值非空）, "skus": [{"code","color","size"}], "product": {"草稿ID", "运费模板ID", "标题", "类目", "资料版本号"}, "gaps": [{"key","reason"}]}`；`sku_rows` 为 SKU图片明细行（原始列名经 `mapping["sku_columns"]` 取）；`field_rows` 为 `{字段键: 行}`（值取 `行["值"]`）

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_facts.py
import pytest
from scripts.align import facts

def test_price_and_stock_decimal_safe():
    assert facts.parse_price("99999") == 9999900
    assert facts.parse_price("99.9") == 9990
    assert facts.parse_price(0.1) == 10  # 浮点不经手，Decimal(str(0.1))
    for bad in ("0", "-1", "1.234", "abc", ""):
        with pytest.raises(facts.FactError):
            facts.parse_price(bad)
    assert facts.parse_stock("0") == 0 and facts.parse_stock(5) == 5
    for bad in ("-1", "1.5", ""):
        with pytest.raises(facts.FactError):
            facts.parse_stock(bad)

def test_delay_mapping():
    assert facts.parse_delay({"小时": 48}, [9999, 1, 2]) == 2
    assert facts.parse_delay({"小时": 24}, [9999, 1, 2]) == 1
    assert facts.parse_delay({"小时": 0}, [9999, 1, 2]) == 9999
    with pytest.raises(facts.FactError):
        facts.parse_delay({"小时": 12}, [9999, 1, 2])

def test_composition_both_orders_sum_100():
    a = facts.parse_composition("44.6%棉 55.4%低弹丝")
    assert a == [{"name": "棉", "pct": "44.6"}, {"name": "低弹丝", "pct": "55.4"}]
    b = facts.parse_composition("棉65% 涤纶30% 氨纶5%")
    assert [x["name"] for x in b] == ["棉", "涤纶", "氨纶"] and b[2]["pct"] == "5"
    with pytest.raises(facts.FactError):
        facts.parse_composition("44%棉 55.4%低弹丝")

def test_option_alias_resolves_polyurethane():
    opts = [{"value_id": 25708, "name": "涤纶"}, {"value_id": 678071, "name": "聚氨酯弹性纤维（氨纶）"},
            {"value_id": 19165, "name": "棉"}]
    assert facts.option_lookup(opts, "氨纶") == {"value_id": 678071, "name": "聚氨酯弹性纤维（氨纶）"}
    assert facts.option_lookup(opts, "涤纶")["value_id"] == 25708
    assert facts.option_lookup(opts, "锦纶") is None   # 不在选项 ≠ 猜

def test_option_ambiguous_alias_returns_none():
    opts = [{"value_id": 1, "name": "棉（A）"}, {"value_id": 2, "name": "麻（A）"}]
    assert facts.option_lookup(opts, "A") is None

def test_brand_lookup_full_name_then_variants():
    pool = {"ANGE QUYANG": [{"brand_id": 1054236641, "name_en": "ANGE QUYANG"}],
            "ANGE": [{"brand_id": 9, "name_cn": "安歌"}]}
    calls = []
    def lookup(q):
        calls.append(q)
        return pool.get(q, [])
    hit = facts.lookup_brand_id(lookup, "ANGE QUYANG")
    assert hit == {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": "ANGE QUYANG"}
    assert calls == ["ANGE QUYANG"]
    # 变体：完整名查不到时去空格/截词
    calls.clear()
    hit = facts.lookup_brand_id(lambda q: [{"brand_id": 5, "name_en": "ANGE QUYANG"}] if q == "ANGE QUYANG" else [], "ANGE  QUYANG")
    assert hit["brand_id"] == 5 and calls[0] == "ANGE  QUYANG"
    assert facts.lookup_brand_id(lambda q: [], "不存在的品牌") is None
    assert facts.lookup_brand_id(lambda q: [], "无品牌")["brand_id"] == 596120136

def test_build_facts_only_confirmed_and_skus():
    rows = {"品牌": {"值": "ANGE QUYANG", "状态": "已填"}, "图案": {"值": "卡通", "状态": "待确认"},
            "身高": {"值": '{"最小":155,"最大":175}', "状态": "已填"}, "空值": {"值": "", "状态": "已填"}}
    skus = [{"颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}]
    out = facts.build_facts(rows, skus, {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": "T", "类目": "服装 > 女装 > 卫衣", "资料版本号": 3},
                            {"sku_columns": {"color": "颜色", "size": "尺码", "code": "商品编码"}})
    assert out["fields"] == {"品牌": "ANGE QUYANG", "身高": '{"最小":155,"最大":175}'}
    assert out["skus"] == [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}]
    assert out["product"]["草稿ID"] == "3860049392476226009"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_facts.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现**

金额与百分比一律 `Decimal`（`Decimal(str(raw))`），比较用 Decimal；`parse_composition` 用两条正则（`(\d+(?:\.\d+)?)%\s*([^\s\d%]+)` 与 `([^\s\d%]+?)\s*(\d+(?:\.\d+)?)%`）按首次匹配位置择一，逐项 `name.strip()`；`option_lookup` 先建 `value_id -> 别名集合`（全名、去括号后的主名、括号内别名，均 `strip().casefold()`），按输入同样展开候选取交集，交集只对应唯一 `value_id` 才返回，其 `name` 返回选项原始 `name`。`lookup_brand_id` 变体：`name`、`"".join(name.split())`、`" ".join(tokens[:2])`、`" ".join(tokens[:3])`，去重且跳过空串/长度 <2 的变体；`无品牌` 走 `config` 调用方传入前的固定值 596120136（与 `connector.json` 一致）。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_facts.py -q`　Expected: PASS。

---

### Task 7: `scripts/align/target.py` 目标态构建（标题组/属性条目/图片/时效/尺码/SKU）

**Files:**
- Create: `scripts/align/target.py`
- Test: `tests/align/test_target.py`

**Interfaces:**
- Consumes: `facts.parse_price/parse_stock/parse_delay/parse_composition/option_lookup/lookup_brand_id`（Task 6）；schema 属性列表为 `/product/getCatePropertyV2` 的 `schema["data"]`（每项含 `property_id/property_name/type/required/diy_type/options/multi_select_max/measure_templates`）
- Produces:
  - `class TargetError(ValueError)`
  - `build_target(facts: dict, snapshot: dict, schema_props: list[dict], rule: dict, mapping: dict, config: dict, *, brand_lookup: Callable[[str], dict | None] | None = None, material_urls: dict | None = None) -> dict`，返回：
    ```python
    {
      "title_group": {"name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id"} | None,
      "format_new_ops": {int_pid: [entry四键...]},     # 仅「由 Base 已填字段管理的属性」，不含清场与未填
      "cleared_pids": set[int],                        # 由 mapping["cleared_keys"] 按属性名映射出的 pid
      "images": {"main", "main_3_4", "white_bg", "detail"} | None,
      "property_pics": {str(pid): [urls]} | None,
      "freight_id": int | None,
      "delivery_delay_day": int | None,
      "size_info_template_id": int | None,
      "size_rows": [{"尺码": str, "身高": {"min","max"} | None, "体重": {"min","max"} | None}],
      "skus": [{"code": str, "color": str, "size": str, "attrs": {"颜色分类": color, "尺码大小": size},
                "price": int | None, "stock": int | None}],
      "gaps": [{"key": str, "reason": str}],
    }
    ```
  - `format_new_entry(prop: dict, value: Any, mapping: dict) -> list[dict]`：按控件类型生成条目（见实现要点），无法解析抛 `FactError`
  - `title_prefix_ok(title: str, brand_name: str, rule: dict) -> bool`：`recommend_name_rule.satisfy_prefix` 为假 → True；为真且 `property_ids` 含 1687 → 标题须以品牌名开头；为真且不含 1687 → True
  - `weighted_len(text: str, hanzi_weight: int = 2) -> int`：`ord(ch) > 127` 记 `hanzi_weight`，其余记 1

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_target.py
from scripts.align import target
from tests.fakes import SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG

def _facts(**fields):
    base = {"品牌": "ANGE QUYANG", "货号": "wt26101392", "面料材质": "44.6%棉 55.4%低弹丝",
            "里料材质": '["棉", "涤纶", "氨纶"]', "里料材质成分含量": "棉65% 涤纶30% 氨纶5%",
            "弹力": "微弹力", "首次上新现货发货时间": '{"小时":48}'}
    base.update(fields)
    return {"fields": base, "skus": [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}],
            "product": {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": "曲阳 ANGE SUNNY 火柴人刺绣卫衣", "类目": "服装 > 女装 > 卫衣", "资料版本号": 1}, "gaps": []}

def _snap():
    return {"title_group": {"name": "旧标题", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 596120136},
            "size_info_template_id": 7720105927739654426, "freight_id": 0, "delivery_delay_day": 2, "images": {}, "format_new": [], "property_pics": {}}

def _brand(q):
    return {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": q} if q == "ANGE QUYANG" else None

def test_format_new_785_measure_equals_verified_t5_shape():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    e = out["format_new_ops"][785]
    assert [x["name"] for x in e] == ["棉44.6%", "低弹丝55.4%"]
    assert e[0]["diy_type"] == 1 and e[0]["value"] == 0
    mi = e[0]["measure_info"]
    assert mi["template_id"] == 873 and mi["values"][0]["module_id"] == 1854 and mi["values"][0]["value"] == "棉"
    assert mi["values"][1] == {"module_id": 1855, "value": "44.6", "unit_id": 15, "unit_name": "%", "prefix": "", "suffix": "", "prefix_id": 0, "suffix_id": 0, "value_id": 0}
    assert set(e[0]) == {"value", "name", "diy_type", "measure_info"}

def test_784_alias_and_clear_via_abstract():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    vals = {x["name"]: x["value"] for x in out["format_new_ops"][784]}
    assert vals == {"棉": 19165, "涤纶": 25708, "聚氨酯弹性纤维（氨纶）": 678071}
    assert all(x["diy_type"] == 0 for x in out["format_new_ops"][784])
    assert out["cleared_pids"] == {1869, 810, 2707, 5820, 2909, 5894, 3989, 1766}

def test_text_property_and_select():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    assert out["format_new_ops"][3171] == [{"value": 0, "name": "wt26101392", "diy_type": 0, "measure_info": None}]
    assert out["format_new_ops"][2549] == [{"value": 0, "name": "棉65% 涤纶30% 氨纶5%", "diy_type": 0, "measure_info": None}]
    opt = SAMPLE_SCHEMA[[p["property_id"] for p in SAMPLE_SCHEMA].index(660)]
    want = next(o["value_id"] for o in opt["options"] if o["name"] == "微弹力")
    assert out["format_new_ops"][660] == [{"value": want, "name": "微弹力", "diy_type": 0, "measure_info": None}]

def test_bundle_brand_with_title_group_even_if_only_brand_changed():
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    tg = out["title_group"]
    assert tg == {"name": "曲阳 ANGE SUNNY 火柴人刺绣卫衣", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 1054236641}

def test_brand_not_found_is_gap_not_guess():
    out = target.build_target(_facts(品牌="不存在"), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=lambda q: None)
    assert out["title_group"] is None
    assert any(g["key"] == "品牌" for g in out["gaps"])

def test_prefix_rule_blocks_missing_prefix():
    rule = {"recommend_name_rule": {"satisfy_prefix": True, "property_ids": [1687], "title_limit_rule": {"min_length": "15", "max_length": "60"}}}
    out = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, rule, MAPPING, CONFIG, brand_lookup=_brand)
    assert out["title_group"] is None and any(g["key"] == "标题前缀" for g in out["gaps"])
    assert target.title_prefix_ok("ANGE QUYANG 卫衣", "ANGE QUYANG", rule) is True

def test_delivery_size_and_skus():
    out = target.build_target(_facts(草稿价="99999", 初始库存="0"), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    assert out["freight_id"] == 0 and out["delivery_delay_day"] == 2 and out["size_info_template_id"] is None
    assert out["skus"][0]["price"] == 9999900 and out["skus"][0]["stock"] == 0
    # 无价格/库存字段时不生成目标、不猜 0
    out2 = target.build_target(_facts(), _snap(), SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, brand_lookup=_brand)
    assert out2["skus"][0]["price"] is None and out2["skus"][0]["stock"] is None

def test_prefix_missing_fact_gap_text_and_weighted_len():
    assert target.weighted_len("卫衣abc") == 2 * 2 + 3
```

`tests/fakes.py` 追加：`SAMPLE_SCHEMA`（最小属性集：1687 品牌 search 必填；785 面料材质 `multi_value_measure` 必填 `diy_type=1` `measure_templates=[{"template_id":873,"value_modules":[...]}]`；784 里料材质 `multi_select` `diy_type=0` `options=[{"value_id":25708,"name":"涤纶"},{"value_id":678071,"name":"聚氨酯弹性纤维（氨纶）"},{"value_id":19165,"name":"棉"}]` `multi_select_max=5`；2549 里料材质成分含量 `text`；3171 货号 `text`；660 弹力 `select` `options=[{"value_id":..,"name":"微弹力"},...]`；以及 8 个清场属性 1869 图案/810 功能/2707 安全等级/5820 是否加大码/2909 下摆设计/5894 是否含填充物/3989 辅料材质/1766 流行元素）；`SAMPLE_RULE`（`recommend_name_rule={"satisfy_prefix":false,"property_ids":[],"title_limit_rule":{"min_length":"15","max_length":"60"}}`、`fulfillment_rule={"normal_rule":{"delay_options":[9999,1,2]}}`）；模块级 `MAPPING`、`CONFIG` 为 `load_mapping()`/`load_config()`。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_target.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现 `build_target`**

规则：
1. `schema_props` 按 `property_id` 建索引；`name→prop` 映射。`cleared_pids = {p["property_id"] for p in schema_props if p["property_name"] in mapping["cleared_keys"]}`。
2. `format_new_ops`：遍历 schema 属性（跳过 1687 品牌、跳过 `cleared_pids`、跳过 Base 未填的字段键），字段键 = `property_name`（可直接命中 Base 款字段名；如无同名键则不管理该属性，不产生缺口）。按 `type` 生成：
   - `text`：`[{"value":0,"name":str(value),"diy_type":0,"measure_info":None}]`
   - `multi_value_measure`：`parts = parse_composition(value)`；取 `mapping["measure_templates"][str(pid)]`（若 schema 的 `measure_templates[0]["template_id"]` 与之不符记 gap `计量模板变化` 并跳过）；每个成分生成 `{"value":0,"name": f"{name}{pct}%", "diy_type":1, "measure_info": {"template_id": template_id, "values": [名称模块, 百分比模块]}}`，两模块对象键固定为 `module_id, value, unit_id, unit_name, prefix, suffix, prefix_id, suffix_id, value_id`（名称模块 `unit_id=0, unit_name=""`，百分比模块 `unit_id=15, unit_name="%"`，`value` 为规范化 `pct` 字符串）
   - `multi_select`：值解析为 list（JSON 字符串先 `json.loads`；单字符串视作单元素）；逐个 `option_lookup(prop["options"], v)`；命中 → `{"value": hit["value_id"], "name": hit["name"], "diy_type":0, "measure_info":None}`；未命中且 `diy_type` 允许自填 → `{"value":0,"name":v,"diy_type":1,"measure_info":None}`；否则记 gap `{key: 属性名, reason: "选项未命中: v"}` 并整个属性不写入 `format_new_ops`；数量超 `multi_select_max` 记 gap 并跳过该属性
   - `select`：单值取第一个；同上选项解析（不允许自填时未命中记 gap）
   - `measure`：本期不管理，跳过
3. `title_group`：目标 `name` = `facts["product"]["标题"]` 或 snapshot 当前 `name`（两者皆空则不改）。品牌：`fields["品牌"]` 已填时经 `lookup_brand_id` 解析；命中 → `standard_brand_id`；未命中记 gap `品牌` 且 `title_group=None`；`fields` 无品牌但当前 `standard_brand_id` 非 0 → 保持当前；否则 `title_group=None`。前缀校验 `title_prefix_ok(name, brand_name, rule)`：不通过记 gap `标题前缀` 并 `title_group=None`。`title_group` 是否真的需要提交留给 Task 8 与当前快照比对；五键总是齐全（`name_prefix`/`name_suffix` 缺省 `""`，`use_brand_name` 缺省 `False`）。
4. `images` / `property_pics`：`material_urls` 非空才给；取键 `main/main_3_4/white_bg/detail/property_pics`，缺的桶不出现；`main` ≤5、`detail` ≤50，超限记 gap 并忽略该桶；URL 必须以 `https://` 开头否则 gap。
5. `freight_id`：`product["运费模板ID"]` 非空取 int；否则 `fields["包邮"] == "包邮"` 取 0；否则记 gap `运费模板`；否则 None。`delivery_delay_day`：`parse_delay(fields[delivery_key], rule["fulfillment_rule"]["normal_rule"]["delay_options"])`，字段缺失记 gap `发货时效`；解析失败记 gap。`size_info_template_id`：`fields.get("尺码表模板ID")` 存在且为整数则取（`0` 合法），否则 None（保持现状）。
6. `skus`：来源 `facts["skus"]` 按 code 排序；每个 SKU 的 `price` = `0 if None else parse_price(fields[price_key])`（字段缺失 → None，不猜）；`stock` 同理 `parse_stock`；解析失败记 gap 并把该字段置 None；`attrs` 固定 `{"颜色分类": color, "尺码大小": size}`。
7. `size_rows`：按 `facts["skus"]` 尺码（去重，保序）与 `fields["身高"]` / `fields["体重区间"]` 生成；`parse_height`/`parse_weight` 失败记 gap 并将对应项置 None；`体重` 按尺码键取，缺则该码为 None。
8. 所有 `FactError`/`TargetError` 均转为 `gaps` 条目，不抛出（上层 CLI 输出缺口）。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_target.py -q`　Expected: PASS。

---

### Task 8: `scripts/align/plan.py` 差异与有序写入计划

**Files:**
- Create: `scripts/align/plan.py`
- Test: `tests/align/test_plan.py`

**Interfaces:**
- Consumes: `target.build_target` 输出（Task 7）；`snapshot.normalize_format_new/merge_format_new`（Task 5）
- Produces:
  - `OP_ORDER = ["sku_price", "sku_stock", "sku_code", "title_group", "images", "freight", "delivery", "size_info", "format_new", "property_pics"]`
  - `build_plan(target: dict, snapshot: dict, mapping: dict) -> dict` → `{"ops": [op...], "unchanged": [str...], "blocked": [{"key","reason"}]}`；op 形态：
    - `{"kind":"sku_price","sku_id":int,"sku_code":str,"to":int}`；`sku_stock` 同构 `to:int`；`sku_code` `{"kind","sku_id","sku_code","to":str}`
    - `{"kind":"title_group","to":{五键}}`
    - `{"kind":"images","to":{"main":[...]?, "main_3_4":[...]?, "white_bg":str?, "detail":[...]?}}`（只含变化的桶）
    - `{"kind":"freight","to":int}`；`{"kind":"delivery","to":int}`；`{"kind":"size_info","to":int}`
    - `{"kind":"format_new","changed":[int...],"data":{str(pid):[四键...]}}`（`data` 为完整 map，已含当前全量 + 差异覆盖）
    - `{"kind":"property_pics","to":{str(pid):{"urls":[str]}}}`（只含变化的 pid）
  - `plan_hash(plan: dict) -> str`：对 `ops` 规范化 JSON 求 sha256 前 16 位

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_plan.py
import copy
from scripts.align import plan, snapshot, target
from tests.fakes import SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG, sample_detail

def _target_and_snap(**over):
    snap = snapshot.snapshot_detail(sample_detail(**over))
    facts = {"fields": {"品牌": "ANGE QUYANG", "货号": "wt26101392", "面料材质": "44.6%棉 55.4%低弹丝",
                        "里料材质": '["棉", "涤纶", "氨纶"]', "里料材质成分含量": "棉65% 涤纶30% 氨纶5%",
                        "弹力": "微弹力", "首次上新现货发货时间": '{"小时":48}', "草稿价": "99999", "初始库存": "0"},
             "skus": [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}],
             "product": {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": snap["title_group"]["name"], "类目": "服装 > 女装 > 卫衣", "资料版本号": 1}, "gaps": []}
    tg = target.build_target(facts, snap, SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG,
                             brand_lookup=lambda q: {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": q} if q == "ANGE QUYANG" else None)
    return tg, snap

def test_order_skus_first_and_product_fields_last():
    tg, snap = _target_and_snap()
    tg["format_new_ops"][784] = [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]
    p = plan.build_plan(tg, snap, MAPPING)
    kinds = [op["kind"] for op in p["ops"]]
    assert kinds.index("sku_price") < kinds.index("sku_stock") < kinds.index("sku_code") < kinds.index("title_group")
    assert kinds[-1] == "format_new"
    # 仅 784 有差异；785 与当前一致不进 changed，但全量 map 必须含 785 原值
    fmt_op = next(op for op in p["ops"] if op["kind"] == "format_new")
    assert fmt_op["changed"] == [784]
    assert fmt_op["data"]["785"] == [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")}
                                     for e in snap["format_new"] if e["property_id"] == 785]

def test_unchanged_sku_price_not_emitted():
    tg, snap = _target_and_snap()
    # 快照价 9999900 分 == Base 99999 元，同值不产生 op
    assert all(op["kind"] != "sku_price" for op in plan.build_plan(tg, snap, MAPPING)["ops"])
    tg["skus"][0]["price"] = 1234500
    p = plan.build_plan(tg, snap, MAPPING)
    op = next(op for op in p["ops"] if op["kind"] == "sku_price")
    assert op["sku_id"] == snap["skus"][0]["sku_id"] and op["to"] == 1234500 and op["sku_code"] == "wt2610139201"

def test_cleared_props_never_in_plan_even_if_target_has_them():
    tg, snap = _target_and_snap()
    tg["format_new_ops"][1869] = [{"value": 1, "name": "卡通", "diy_type": 0, "measure_info": None}]  # 图案在清场名单
    p = plan.build_plan(tg, snap, MAPPING)
    fmt = next(op for op in p["ops"] if op["kind"] == "format_new")
    assert 1869 not in fmt["changed"]
    assert fmt["data"]["1869"] == [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")}
                                   for e in snap["format_new"] if e["property_id"] == 1869]

def test_title_group_brand_only_change_still_full_five_keys():
    tg, snap = _target_and_snap()
    # 当前品牌 1054236641 与目标一致 → 标题组无变化
    assert all(op["kind"] != "title_group" for op in plan.build_plan(tg, snap, MAPPING)["ops"])
    tg["title_group"]["standard_brand_id"] = 596120136
    op = next(op for op in plan.build_plan(tg, snap, MAPPING)["ops"] if op["kind"] == "title_group")
    assert set(op["to"]) == {"name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id"}

def test_sku_not_in_draft_is_blocked_not_guessed():
    tg, snap = _target_and_snap()
    tg["skus"][0]["attrs"] = {"颜色分类": "蓝色", "尺码大小": "XXL"}
    p = plan.build_plan(tg, snap, MAPPING)
    assert not [op for op in p["ops"] if op["kind"].startswith("sku_")]
    assert any(b["key"] == "sku:wt2610139201" for b in p["blocked"])

def test_no_change_plan_is_empty():
    tg, snap = _target_and_snap()
    tg["format_new_ops"] = {pid: [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")} for e in snap["format_new"] if e["property_id"] == pid]
                            for pid in {e["property_id"] for e in snap["format_new"]}}
    p = plan.build_plan(tg, snap, MAPPING)
    assert p["ops"] == [] and p["blocked"] == []
    assert plan.plan_hash(p) == plan.plan_hash({"ops": [], "unchanged": [], "blocked": []})
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_plan.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现 `build_plan`**

逐项：
- SKU：`snap_by_code = {s["code"]: s}`；对 `target["skus"]` 按 code 顺序：code 不在 → `blocked` `sku:<code>`「草稿中无此商家编码的 SKU，不新建规格」；命中则逐个比较 `price/stock/code`（`code` 比较：`s["code"]` 恒等于；价格/库存为 None 跳过）；同值不产出；变化按 `sku_price→sku_stock→sku_code` 输出（最后按 `OP_ORDER` 稳定排序，同 kind 保持 Base 顺序）。
- `title_group`：`to` 与 `snapshot["title_group"]` 五键逐一比较（`standard_brand_id` int 比较），任一不同输出 op；全同不输出。
- `images`：`target["images"]` 按桶比较：`main`/`main_3_4`/`detail` 列表逐项相等；`white_bg` 字符串相等；只输出变化桶。
- `freight` / `delivery` / `size_info`：目标非 None 且 != 当前 → op。
- `format_new`：`cleared = target["cleared_pids"]`；候选 `overrides = {pid: entries for pid, entries in target["format_new_ops"].items() if pid not in cleared}`；`cur_by_pid = {e["property_id"]: e for e in snap["format_new"]}`；`changed = sorted(pid for pid, entries in overrides.items() if entries != ([{k: e[k] for k in ("value","name","diy_type","measure_info")} for e in snap["format_new"] if e["property_id"] == pid]))`；若 `changed` 非空：`data = snapshot.merge_format_new(snap["format_new"], {pid: overrides[pid] for pid in changed}, protected=set(cleared))` → 输出 op。
- `property_pics`：`target["property_pics"]` 与 `snapshot["property_pics"]` 逐 pid 比较（列表相等即同），有变化 pid 输出 `{"pid": {"urls": [...]}}`。
- `unchanged` 记录：`"sku:<sid>:<field>"`、`"title_group"`、`"images:<bucket>"`、`"freight"`、`"delivery"`、`"size_info"`、`"format_new:" + ",".join(sorted(unchanged pids))`、`"property_pics"`（简单、供摘要用，测试只依赖 `ops/blocked/unchanged==[]` 语义）。
- `ops` 最终按 `OP_ORDER` 稳定排序；`blocked` 汇合 `target["gaps"]` 与 SKU 未命中项，去重。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_plan.py -q`　Expected: PASS。

---

### Task 9: `scripts/align/payload.py` 请求体构造（`commit:false` 强约束）

**Files:**
- Create: `scripts/align/payload.py`
- Test: `tests/align/test_payload.py`

**Interfaces:**
- Consumes: `config["endpoints"]`、`config["sku_fields"]`、`config["stock_mode"]`；op（Task 8）
- Produces:
  - `class PayloadError(ValueError)`
  - `build_call(op: dict, *, product_id: str, config: dict) -> dict` → `{"method": "POST", "path": str, "data": dict}`；未知 kind 抛 `PayloadError`
  - `stock_payload(sku_id: int, current: int, target: int, config: dict) -> dict`：`stock_mode == "absolute"` → `{"sku_id": sku_id, value_key: target}`；`"delta"` → `{"sku_id", value_key: target - current, "incremental": True, "idempotent_id": sha256(f"{sku_id}:{current}->{target}").hexdigest()[:16]}`
  - `verify_op(op: dict, current: dict, *, stock_mode: str = "absolute") -> list[str]`：用 `snapshot_detail` 之后的快照断言 op 的期望值是否已落库，返回不一致描述列表（空 = 通过）

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_payload.py
import json, pytest
from scripts.align import payload, snapshot
from tests.fakes import CONFIG, sample_detail

def test_every_call_has_commit_false_and_correct_path():
    ops = [
        {"kind": "title_group", "to": {"name": "n", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 596120136}},
        {"kind": "images", "to": {"main": ["https://a/1.jpg"], "white_bg": "https://a/0.jpg"}},
        {"kind": "freight", "to": 0}, {"kind": "delivery", "to": 2}, {"kind": "size_info", "to": 7720105927739654426},
        {"kind": "format_new", "changed": [784], "data": {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}},
        {"kind": "property_pics", "to": {"785": {"urls": ["https://a/w.jpg"]}}},
    ]
    for op in ops:
        call = payload.build_call(op, product_id="3860049392476226009", config=CONFIG)
        assert call["method"] == "POST" and call["path"] == "/product/editV2"
        assert call["data"]["commit"] is False and call["data"]["product_id"] == "3860049392476226009"

def test_title_and_images_keys():
    tg = payload.build_call({"kind": "title_group", "to": {"name": "n", "name_prefix": "", "name_suffix": "", "use_brand_name": False, "standard_brand_id": 1054236641}}, product_id="1", config=CONFIG)["data"]
    assert set(tg) == {"product_id", "commit", "name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id"}
    im = payload.build_call({"kind": "images", "to": {"main": ["https://a/1.jpg", "https://a/2.jpg"], "detail": ["https://a/d1.jpg"], "main_3_4": ["https://a/3.jpg"]}}, product_id="1", config=CONFIG)["data"]
    assert im["pic"] == "https://a/1.jpg|https://a/2.jpg"
    assert im["description"] == "https://a/d1.jpg"
    assert im["main_image_three_to_four"] == "https://a/3.jpg"

def test_format_new_is_json_string_of_lowercase_entries():
    call = payload.build_call({"kind": "format_new", "changed": [784], "data": {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}}, product_id="1", config=CONFIG)
    s = call["data"]["product_format_new"]
    assert isinstance(s, str) and json.loads(s) == {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}

def test_sku_paths_and_bodies():
    assert payload.build_call({"kind": "sku_price", "sku_id": 7, "sku_code": "c1", "to": 123}, product_id="1", config=CONFIG) == {"method": "POST", "path": "/sku/editPrice", "data": {"sku_id": 7, "price": 123}}
    assert payload.build_call({"kind": "sku_code", "sku_id": 7, "sku_code": "c1", "to": "c2"}, product_id="1", config=CONFIG)["data"] == {"sku_id": 7, "code": "c2"}
    assert payload.build_call({"kind": "sku_stock", "sku_id": 7, "sku_code": "c1", "to": 5}, product_id="1", config=CONFIG)["data"] == {"sku_id": 7, "stock_num": 5}

def test_delta_stock_mode_is_incremental_with_idempotent_id():
    cfg = {**CONFIG, "stock_mode": "delta"}
    p = payload.stock_payload(7, 2, 5, cfg)
    assert p["stock_num"] == 3 and p["incremental"] is True and len(p["idempotent_id"]) == 16

def test_unknown_op_and_missing_commit_guard():
    with pytest.raises(payload.PayloadError):
        payload.build_call({"kind": "delete_draft"}, product_id="1", config=CONFIG)

def test_verify_op_detects_noop_not_applied():
    snap = snapshot.snapshot_detail(sample_detail())
    cur = snapshot.snapshot_detail(sample_detail())  # 回读无变化 = 平台 no-op
    op = {"kind": "format_new", "changed": [784], "data": {"784": [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}}
    assert payload.verify_op(op, cur) != []
    assert payload.verify_op({"kind": "sku_price", "sku_id": snap["skus"][0]["sku_id"], "to": 9999900}, cur) == []
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_payload.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现**

- `sku_price`：path `endpoints["sku_price"]`，data `{"sku_id": op["sku_id"], sku_fields["price"]: int(op["to"])}`；`sku_code`：`{"sku_id", sku_fields["code"]: str(op["to"])}`；`sku_stock`：经 `stock_payload(op["sku_id"], current=0, target=op["to"], config)`——绝对模式忽略 current；delta 模式由调用方把 current 放进 `op.get("current")`（Task 10 传入），`stock_payload` 取 `op.get("current", 0)`。
- `title_group`/`images`/`freight`/`delivery`/`size_info`/`format_new`/`property_pics` 全部走 `endpoints["product_edit"]`，data 必带 `"product_id": str(product_id)`（detail 的 `product_id` 为字符串 `"3860049392476226009"`）与 `"commit": False`。字段映射：`title_group→name/name_prefix/name_suffix/use_brand_name/standard_brand_id`；`images.main→pic`（`"|".join`）、`images.main_3_4→main_image_three_to_four`（`"|".join`）、`images.white_bg→white_back_ground_pic_url`、`images.detail→description`（`"|".join`）；`freight→freight_id`；`delivery→delivery_delay_day`；`size_info→size_info_template_id`；`format_new→product_format_new` = `json.dumps(op["data"], ensure_ascii=False, separators=(",", ":"))`；`property_pics→category_property_pics` = `{pid: {"urls": [...]}}`。
- 出口统一守卫：若最终 data 不含 `commit` 或不为 `False`，抛 `PayloadError("commit 必须为 false")`。
- `verify_op`：对 `title_group` 比五键；`images` 比对应桶；`freight/delivery/size_info` 比 int；`format_new` 对每个 changed pid 比较 `[{k: e[k] for k in 四键} for e in current["format_new"] if pid]` == `data[str(pid)]`；`property_pics` 比 `{pid: urls}`；SKU 三 kind 按 `sku_id` 在 `current["skus"]` 找条目比 `price/stock/code`；找不到 SKU 记不一致。返回中文描述列表如 `["format_new 784 未生效: 期望 棉/19165，实际 涤纶/25708"]`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_payload.py -q`　Expected: PASS。

---

### Task 10: `scripts/align/apply.py` 有序写入、回读断言、护栏与 Base 回写

**Files:**
- Create: `scripts/align/apply.py`
- Test: `tests/align/test_apply.py`

**Interfaces:**
- Consumes: `payload.build_call/verify_op`（Task 9）、`snapshot.snapshot_detail/fingerprint/save_backup`（Task 5）、`DoudianCli`（Task 2）、`BaseRepo`（Task 3）、`plan.plan_hash`（Task 8）
- Produces:
  - `class BatchAbort(RuntimeError)`（属性 `code: str`）：版本冲突 / 计数减少 / 认证失败 → 立即停整批
  - `class ProductFailure(RuntimeError)`（属性 `status: str`、`reason: str`）：单款失败（阻塞 / 已存有差异 / 保存未知），不影响其他款
  - `apply_plan(cli, repo, *, product_rid: str, product_id: str, plan: dict, snapshot: dict, mapping: dict, config: dict, version_at_start: int, now: str) -> dict`
    - 返回 `{"status": "无差异"|"已对齐"|"已存有差异"|"阻塞"|"保存未知", "ops_applied": int, "diffs": [...], "backup": str}`；并已完成 `草稿实验流水` 新增 + `商品资料` 回写
  - `counts(snapshot: dict) -> dict`：`{"main": len, "main_3_4": len, "detail": len, "skus": len, "format_new": len, "property_pics": len, "property_pics_urls": int}`
  - `write_run(repo, *, product_rid, product_id, draft_id, run_status, plan_hash_value, diffs, unchanged, elapsed, evidence, now) -> str`（流水键 = `sha256(f"{product_rid}|{product_id}|{plan_hash_value}")[:16]`；`草稿实验流水` 状态枚举用实测值 `已存草稿/已存有差异/保存未知/阻塞`）

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_apply.py
import copy, json, pytest
from scripts.align import apply, plan as plan_mod, snapshot, target
from tests.fakes import CONFIG, MAPPING, SAMPLE_RULE, SAMPLE_SCHEMA, FakeCli, FakeRepo, sample_detail

def _setup_and_plan(tmp_path):
    detail = sample_detail()
    snap = snapshot.snapshot_detail(detail)
    facts = {"fields": {"品牌": "ANGE QUYANG", "货号": "wt26101392", "面料材质": "44.6%棉 55.4%低弹丝",
                        "里料材质": '["棉", "涤纶", "氨纶"]', "里料材质成分含量": "棉65% 涤纶30% 氨纶5%",
                        "弹力": "微弹力", "首次上新现货发货时间": '{"小时":48}', "草稿价": "88888", "初始库存": "0"},
             "skus": [{"code": "wt2610139201", "color": "蓝色", "size": "XS"}],
             "product": {"草稿ID": "3860049392476226009", "运费模板ID": None, "标题": snap["title_group"]["name"], "类目": "服装 > 女装 > 卫衣", "资料版本号": 1}, "gaps": []}
    tg = target.build_target(facts, snap, SAMPLE_SCHEMA, SAMPLE_RULE, MAPPING, CONFIG,
                             brand_lookup=lambda q: {"brand_id": 1054236641, "matched_name": "ANGE QUYANG", "query": q} if q == "ANGE QUYANG" else None)
    tg["format_new_ops"] = {784: [{"value": 19165, "name": "棉", "diy_type": 0, "measure_info": None}]}
    return snap, plan_mod.build_plan(tg, snap, MAPPING), detail

def _patching_cli(detail, reducer=None):
    state = {"detail": copy.deepcopy(detail), "calls": []}
    def handler(method, path, data):
        state["calls"].append((path, data))
        d = state["detail"]
        if path == "/product/detail":
            return copy.deepcopy(reducer(d) if reducer else d)
        if path == "/sku/editPrice":
            for sp in d["spec_prices"]:
                if sp["sku_id"] == data["sku_id"]: sp["price"] = data["price"]
            return None
        if path == "/product/editV2":
            assert data["commit"] is False
            if "product_format_new" in data:
                fmt = json.loads(data["product_format_new"])
                d["product_format_new"] = json.dumps({k: [{**{"Value": e["value"], "Name": e["name"], "PropertyId": int(k), "PropertyName": "x"}, "diy_type": e["diy_type"], "measure_info": e["measure_info"]} for e in v] for k, v in fmt.items()})
            return None
        raise AssertionError(path)
    return FakeCli(handler), state

def test_flow_orders_writes_and_verifies(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    cli, state = _patching_cli(detail)
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    res = apply.apply_plan(cli, repo, product_rid="recP", product_id="3860049392476226009", plan=pl, snapshot=snap,
                           mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert res["status"] == "已对齐" and res["ops_applied"] == len(pl["ops"]) and res["ops_applied"] >= 1
    assert state["calls"][0][0] == "/sku/editPrice"   # SKU 先写
    assert state["calls"][1] == ("/product/detail", {"product_id": "3860049392476226009", "show_draft": "true"})
    written = repo.tables["草稿实验流水"]
    assert len(written) == 1 and written[0]["状态"] == "已存草稿"
    assert repo.get_record("products", "recP")["字段差异摘要"].startswith("已对齐")

def test_noop_platform_is_detected_as_diff_not_success(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    def handler(method, path, data):
        if path == "/product/detail":
            return copy.deepcopy(detail)          # 回读永远不变 = 平台 no-op
        return None                             # 写接口回 ok
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.ProductFailure) as ei:
        apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.status == "已存有差异"
    row = repo.tables["草稿实验流水"][-1]
    assert row["状态"] == "已存有差异" and row["核对结果JSON"]

def test_count_reduction_aborts_batch(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    def reducer(d):
        d["pic"] = []   # 回读图片数 3→0（即便被改字段本身已生效）
        return d
    cli, _ = _patching_cli(detail, reducer)
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.BatchAbort) as ei:
        apply.apply_plan(cli, repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.code == "count_reduced"
    assert repo.tables["草稿实验流水"][-1]["状态"] == "保存未知"

def test_version_conflict_aborts_before_base_write(tmp_path):
    snap, pl, detail = _setup_and_plan(tmp_path)
    cli, _ = _patching_cli(detail)
    # 写期间资料版本号被段 1 改成 2
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 2}])
    with pytest.raises(apply.BatchAbort) as ei:
        apply.apply_plan(cli, repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.code == "version_conflict"
    assert repo.tables.get("草稿实验流水", []) == []

def test_auth_error_propagates_as_batch_abort(tmp_path):
    from scripts.common.doudian_cli import AuthError
    snap, pl, detail = _setup_and_plan(tmp_path)
    def handler(method, path, data):
        raise AuthError("授权过期", exit_code=3)
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    with pytest.raises(apply.BatchAbort) as ei:
        apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009", plan=pl,
                         snapshot=snap, mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert ei.value.code == "auth_error"

def test_empty_plan_records_noop_run_without_writes(tmp_path):
    detail = sample_detail(); snap = snapshot.snapshot_detail(detail)
    calls = []
    def handler(method, path, data):
        calls.append(path); return None
    repo = FakeRepo(products=[{"record_id": "recP", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1}])
    res = apply.apply_plan(FakeCli(handler), repo, product_rid="recP", product_id="3860049392476226009",
                           plan={"ops": [], "unchanged": ["title_group"], "blocked": []}, snapshot=snap,
                           mapping=MAPPING, config=CONFIG, version_at_start=1, now="2026-12-22T20:00:00+08:00")
    assert res["status"] == "无差异" and calls == []
    assert repo.tables["草稿实验流水"][-1]["状态"] == "已存草稿"
```

`tests/fakes.py` 的 `FakeRepo` 接口：`FakeRepo(products=[...], runs=[], tables=None)`，`tables` 属性是 `{表中文名: list[dict]}`，方法签名同 `BaseRepo`（`list_records(table_key)` 接受中文表名别名映射：`products/商品资料`、`runs/草稿实验流水` 等；`create_record` 自动生成 `record_id`；`update_record` 就地合并）。`FakeCli(handler)`：`api(method, path, data=None, dry_run=False)` 调用 `handler(method, path, data)`；`auth_status()` 返回 `{"authorized": True, "kind": "authorized", "expires_at": "2026-12-24T14:18:11Z"}`。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_apply.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现 `apply_plan`**

流程固定：
1. `if not plan["ops"]`：不调用任何写接口；`write_run(..., run_status="已存草稿", diffs=[], unchanged=plan["unchanged"])`；返回 `{"status": "无差异", ...}`。
2. `backup = snapshot.save_backup(snapshot, Path(config["home_dir"]).expanduser() / "backup", product_id, now)`。
3. 逐 op 顺序执行：`call = payload.build_call(op, product_id=product_id, config=config)`；`op_ctx = {**op, "current": 当前快照值}`（delta 库存用）；调用 `cli.api(call["method"], call["path"], call["data"])`。
   - 抛 `AuthError` → `write_run` 状态 `保存未知`（原因 auth）→ 抛 `BatchAbort("auth_error")`；
   - 抛 `DoudianError` 且 `exit_code in (124, 127)`（超时/网络，结果不明）→ 立即 `detail` 回读一次并 `verify_op`；通过则继续下一 op；不通过则 `write_run` 状态 `保存未知` 并抛 `ProductFailure("保存未知", ...)`（**不重发**）；
   - 其他 `DoudianError`（业务失败）→ `write_run` 状态 `阻塞`，`reason=error_text(exc)` → 抛 `ProductFailure("阻塞", ...)`；后续 op 不再执行；
   - 每次写成功后 `detail = cli.api("POST", endpoints["product_detail"], {"product_id": product_id, "show_draft": "true"})`，`cur = snapshot.snapshot_detail(detail)`；`mismatches = payload.verify_op(op, cur, stock_mode=config["stock_mode"])`；不一致 → `write_run` 状态 `已存有差异`（核对结果JSON 记 mismatches）→ 抛 `ProductFailure("已存有差异", ...)`；一致则 `ops_applied += 1`。
4. 每个 op 后的回读都做 `counts(cur)` 与 `counts(snapshot)` 比较：`main/main_3_4/detail/skus/format_new/property_pics/property_pics_urls` 任一 **小于** 基线（property_pics 比较基线为 0 时跳过该项）→ `write_run` 状态 `保存未知`（原因 `count_reduced`，核对结果记减少项）→ 抛 `BatchAbort("count_reduced")`。
5. 全部通过后：重读商品资料（`repo.get_record("products", product_rid)`），`int(资料版本号 or 0) != version_at_start` → 抛 `BatchAbort("version_conflict")`（不写 Base 流水）。否则 `write_run(..., run_status="已存草稿", diffs=[], unchanged=plan["unchanged"], evidence={"backup": str(backup), "verified": True, "ops": ops_applied})`，更新 `商品资料.字段差异摘要` 为 `f"已对齐 {ops_applied} 项；无差异 {len(plan['unchanged'])} 项"`；返回 `{"status": "已对齐", ...}`。
6. `write_run`：`草稿实验流水` 新增行，列：`流水键`（幂等：同键已存在则改为 update 该行）、`关联商品` link `[{"id": product_rid}]`、`草稿ID`、`店铺`（`config["default_shop"]["name"]`）、`状态`、`核对结果JSON`（`json.dumps({"diffs": diffs, "unchanged": unchanged}, ensure_ascii=False)`）、`技术证据`（`json.dumps(evidence, ensure_ascii=False)`）、`计划Hash`、`阶段耗时JSON`（`json.dumps({"total_seconds": elapsed})`）、`身份键`（= 草稿ID）、`操作负责人` 留空不写。阻塞时同时更新 `商品资料.草稿状态 = "阻塞"`、`阻塞原因 = reason[:500]`；`已存有差异` 时不改 `草稿状态`，仅更新 `字段差异摘要`。
7. 日志与异常消息均经 `error_text` 脱敏，不落任何 token/URL 参数。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_apply.py -q`　Expected: PASS。

---

### Task 11: `scripts/align/cli.py` 段 3 编排入口

**Files:**
- Create: `scripts/align/cli.py`
- Test: `tests/align/test_cli.py`

**Interfaces:**
- Consumes: 以上全部（Task 2–10）+ `scripts/rules/cache.resolve_snapshot`（Task 12，先按签名 `resolve_snapshot(cli, *, cid, path, shop, group, root, today, now) -> dict` 以延迟导入调用；Task 12 落地后联调）
- Produces:
  - `main(argv: list[str] | None = None, *, cli=None, repo=None, config: dict | None = None, mapping: dict | None = None, today: str | None = None) -> dict`（可注入依赖；返回汇总 payload）
  - CLI：`python -m scripts.align.cli --product <商品资料record_id|款式键|草稿ID> [--dry-run]` 或 `--batch <批次record_id>`（可重复 `--product`）

- [ ] **Step 1: 写失败测试**

```python
# tests/align/test_cli.py
import copy, json, tempfile
from scripts.align import cli as align_cli, snapshot
from tests.fakes import CONFIG, MAPPING, SAMPLE_RULE, SAMPLE_SCHEMA, FakeCli, FakeRepo, sample_detail, _rule_cli

FIELDS = [{"record_id": "f1", "字段键": "品牌", "值": "ANGE QUYANG", "状态": "已填"},
          {"record_id": "f2", "字段键": "类目", "值": "1000003351", "状态": "已填"},
          {"record_id": "f3", "字段键": "货号", "值": "wt26101392", "状态": "已填"}]
PRODUCT = {"record_id": "recP", "款式键": "wt26101392", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存",
           "资料版本号": 1, "规则快照指纹": "", "已确认": True, "类目": "服装 > 女装 > 卫衣", "标题": "旧标题", "目标店铺": "深圳ANGE服饰5号店"}

def _run(handler, products=None, argv=None):
    repo = FakeRepo(products=products or [PRODUCT], fields=FIELDS, skus=[{"record_id": "s1", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}])
    cfg = {**CONFIG, "home_dir": tempfile.mkdtemp(prefix="connector-test-")}
    return align_cli.main(argv or ["--product", "recP", "--dry-run"], cli=FakeCli(handler), repo=repo, config=cfg, mapping=MAPPING, today="2026-12-22")

def _routes(detail, on_write):
    rules_cli = _rule_cli()
    def h(method, path, data):
        if path in ("/shop/getShopCategory", "/product/getCatePropertyV2", "/product/getProductUpdateRule", "/freightTemplate/list"):
            return rules_cli.api(method, path, data)
        if path == "/product/detail":
            return copy.deepcopy(detail)
        return on_write(method, path, data)
    return h

def test_dry_run_never_writes():
    calls = []
    detail = sample_detail()
    def on_write(method, path, data):
        calls.append(path); raise AssertionError("dry-run 不应写: " + path)
    out = _run(_routes(detail, on_write))
    assert out["ok"] is True and out["products"][0]["action"] == "write" and out["products"][0]["dry_run"] is True and calls == []

def test_on_sale_product_skipped_recorded_and_no_write():
    calls = []
    detail = sample_detail(status=0, check_status=3, draft_status=1)
    def on_write(method, path, data):
        calls.append(path); raise AssertionError("已上架不得写")
    out = _run(_routes(detail, on_write))
    item = out["products"][0]
    assert item["action"] == "skip" and item["code"] == "on_sale" and calls == []

def test_missing_draft_id_or_unconfirmed_is_hold():
    p = {**PRODUCT, "草稿ID": "", "草稿状态": "填充中"}
    out = _run(lambda *a: None, products=[p])
    assert out["products"][0]["action"] == "hold" and out["products"][0]["code"] in ("missing_draft_id", "draft_not_ready")

def test_auth_error_stops_batch_exit_3(monkeypatch):
    from scripts.common.doudian_cli import AuthError
    def h(method, path, data): raise AuthError("授权过期", exit_code=3)
    repo = FakeRepo(products=[PRODUCT], fields=FIELDS, skus=[])
    out = align_cli.main(["--product", "recP"], cli=FakeCli(h), repo=repo, config=CONFIG, mapping=MAPPING, today="2026-12-22")
    assert out["ok"] is False and out.get("error_code") == "auth_error"

def test_no_qualification_category_held():
    # resolve_snapshot 抛 RulesError(no_qualification) → 该款 hold，不写
    def h(method, path, data):
        if path == "/shop/getShopCategory": return []
        raise AssertionError("不应继续")
    out = _run(h)
    assert out["products"][0]["action"] == "hold" and out["products"][0]["code"] in ("no_qualification", "snapshot_unavailable")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/align/test_cli.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现 `main`**

1. 参数解析用 `argparse`（`--product` 可多次、`--batch`、`--dry-run`）；`argv` 解析错误抛 `UsageError`；`main` 被模块入口 `python -m scripts.align.cli` 用 `run_cli(main, sys.argv[1:])` 包裹（`main` 返回 dict）。
2. 启动：`auth = cli.auth_status()`；`not auth["authorized"]` → 返回 `{"ok": False, "error_code": "auth_error", "hint": "doudian-open-cli init --kind authorized --no-wait", "products": []}`（模块入口据此返回退出码 3）。**任何 Base 写入之前先做此检查**。
3. 选款：`--product` 依次按 `record_id`、`款式键`、`草稿ID` 匹配 `商品资料`（同值多行 → `hold` `duplicate_product`）；`--batch` 按 `商品资料.批次` 外链含该 rid 过滤；找不到 → `UsageError`。
4. 每款独立 try：
   - 读取记录：`草稿ID` 空 → hold `missing_draft_id`；`草稿状态 != "草稿已保存"` → hold `draft_not_ready`；`资料版本号` 非 int → hold `missing_version`。
   - 解析 cid：`款字段表` 行 `字段键=="类目"` 且值为纯数字 → 用该值；否则 `商品资料.类目` 为纯数字 → 用；否则当作路径，经 `resolve_snapshot(cli, cid=0/…, path=类目, …)`（Task 12 的 `find_leaf_category`，由 `rules.fetch.find_leaf_category(cli, path)` 提供）解析，`RulesError(no_qualification)` → hold `no_qualification`。路径文本如 `"服装 > 女装 > 卫衣"`。
   - 拉取/缓存快照：`resolve_snapshot(cli, cid=cid, path=path, shop=config["default_shop"]["name"], group=config["default_shop"]["group"], root=Path(config["home_dir"]).expanduser() / "rules-cache", today=today, now=now)`；`source=="stale_fallback"` → 把 warning 带入结果；`规则快照指纹` 非空且 != `snapshot["fingerprint"]` → hold `fingerprint_mismatch`（先重跑段 1）；为空 → warning `未记录快照指纹`。
   - 读 detail：`POST /product/detail {"product_id": int(草稿ID), "show_draft": "true"}`（失败 → hold `detail_unavailable`）；`guard.from_detail(detail)`：`skip`/`hold` → 记流水（`write_run` 状态 `阻塞`，`核对结果JSON` 记 `{"code": code, "reason": reason}`，仅非 dry-run 时写 Base）并输出该款结果；不继续。
   - 读事实：`repo.list_records("field_rows", {"logic":"and","conditions":[["款","contains", product_rid]]})`（或全表过滤 `行["款"]` 含 product_rid——按 `FakeRepo` 通用方式：`list_records("field_rows")` 后用 `_linked(row, "款", product_rid)` 过滤）；`repo.list_records("skus")` 同法按 `关联商品` 过滤；`facts.build_facts(...)`。
   - 读素材 URL：最新一条 `草稿实验流水` 中 `状态=="已存草稿"` 且 `草稿ID==草稿ID` 的 `技术证据`（JSON 字符串）里的 `material_urls`（缺失则 None）。
   - 快照转换：`schema_props = fetch.snapshot_to_schema_props(snapshot)`；`rule = fetch.snapshot_to_rule(snapshot)`；随后 `target.build_target(facts, snapshot_detail, schema_props, rule, mapping, config, brand_lookup=..., material_urls=urls)`。
   - `brand_lookup = lambda q: cli.api("POST", endpoints["brand_list"], {"category_id": cid, "query": q})` 返回的品牌池经 `facts.lookup_brand_id` 适配：`lambda q: (lambda d: (d or {}).get("auth_brand_list", []) + (d or {}).get("brand_list", []))(cli.api(...))`。
   - `plan.build_plan(target, snapshot_detail, mapping)`；`--dry-run` → 输出 `{"rid","款式键","草稿ID","action":"write","dry_run":True,"ops":[kind...],"blocked":[...],"warnings":[...]}`，不写 Base、不调写接口。
   - 非 dry-run：`apply.apply_plan(...)`，捕获 `ProductFailure` 记录并继续下一款；`BatchAbort(code)` → 若有剩余款，停止循环并把剩余款标 `aborted`，返回 `ok=False`（`code=="auth_error"` 模块入口退出码 3，其余 1）；`reason` 经 `error_text` 脱敏。
   - 成功输出 `{"rid","款式键","草稿ID","action":"write","status","ops_applied","ops":[...],"warnings":[...]}`。
5. 输出 `{"ok": not aborted, "products": [...], "auth": {"expires_at": auth["expires_at"]}}`；绝不输出任何 token / 原始请求体 / 完整 detail。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/align/test_cli.py -q`　Expected: PASS。

---

### Task 12: 段 0 `scripts/rules/fetch.py`（接口拉取、快照归一化、指纹）与 `cache.py`

**Files:**
- Create: `scripts/rules/__init__.py`, `scripts/rules/fetch.py`, `scripts/rules/cache.py`
- Test: `tests/rules/test_fetch.py`, `tests/rules/test_cache.py`

**Interfaces:**
- Consumes: `DoudianCli`（Task 2）；`fact option` 不需要
- Produces（`fetch.py`）：
  - `class RulesError(RuntimeError)`：`kind ∈ {"auth","network","no_qualification","schema"}`，`message` 中文
  - `find_leaf_category(cli, path: str) -> dict`：`{"id": int, "path": str}`；从 `cid=0` 逐级 `/shop/getShopCategory {"cid": cid}`（响应 `data` 为 list 或 dict 的 `category_list/list/data`），按节点 `name` 匹配、跳过 `enable is False`；末级须 `is_leaf`；未命中抛 `RulesError(kind="no_qualification", "...")`；多个命中取第一个并在 message 提示
  - `fetch_schema(cli, cid: int) -> list[dict]`：`POST /product/getCatePropertyV2 {"category_leaf_id": cid}`，取 `data["data"]`（list）或 `data` list；缺失抛 `RulesError("schema")`
  - `fetch_update_rule(cli, cid: int) -> dict`：`POST /product/getProductUpdateRule {"category_id": cid}`；非 dict 抛 `RulesError("schema")`
  - `fetch_freight_ids(cli) -> list[int]`：`GET /freightTemplate/list {"page": n, "size": 100}`，读 `data["List"][].template.id`、`data["Count"]`；到末页停
  - `build_snapshot(cli, *, cid: int, path: str, shop: str, shop_group: str, now: str) -> dict`：按 Global Constraints 顺序拉取并归一化，结构见下；`fingerprint = "sha256:" + sha256(规范化 JSON，排除 fingerprint/fetched_at)`
  - `snapshot_fingerprint(snapshot: dict) -> str`
  - `snapshot_to_schema_props(snapshot: dict) -> list[dict]`：把快照 `fields` 还原为目标构建所需的 schema 属性列表（`property_id/property_name/type(平台原 type)/required/diy_type(1 if allow_custom else 0)/options[{"value_id","name"}]/multi_select_max/measure_templates`；`type` 映射回平台名：`enum→select`、`multi_enum→multi_select`、`text→text`、`composition→multi_value_measure`、`search→select`）
  - `snapshot_to_rule(snapshot: dict) -> dict`：`{"recommend_name_rule": {"satisfy_prefix", "property_ids", "title_limit_rule": {"min_length","max_length"}}, "fulfillment_rule": {"normal_rule": {"delay_options"}}, "product_spec_rule": {...}, "component_template_rule": {...}}`（只含 `target/plan` 使用的部分）
  - 快照结构（固定键）：
    ```python
    {"shop": str, "shop_group": str, "category_path": str, "category_leaf_id": int, "fetched_at": now,
     "fingerprint": "sha256:...", "shop_category_allowed": True,
     "fields": [{"property_id": int, "name": str, "type": "enum|multi_enum|text|composition|measure|search",
                 "required": bool, "allow_custom": bool, "multi_max": int,
                 "options": [{"value_id": int, "name": str}], "measure_templates": list,
                 "affects_title_prefix": bool}],
     "spec": {"dimensions": [{"name": str, "allow_custom": bool, "values": [str]}],
              "limits": {"max_spec_num": int, "spec_combination_limit": int, "spec_single_limit": int}},
     "delivery": {"options": [int]},
     "title_rule": {"satisfy_prefix": bool, "property_ids": [int], "min_length": int, "max_length": int},
     "size_dimensions": {"useful": [str], "other": [str]}}
    ```
    归一化规则：produce `type` 映射 `select→enum`、`multi_select→multi_enum`、`text→text`、`multi_value_measure→composition`、`measure→measure`，`property_name=="品牌"` 一律 `search`；`required = bool(prop.get("required"))`；`allow_custom = flag(prop.get("diy_type"))`（`_flag`: True/1/"1"/"true"）；`multi_max = int(prop.get("multi_select_max") or 0)`；`options` 保序取 `[{"value_id": int(o["value_id"]), "name": str(o["name"])}]`（无 `value_id` 跳过）；`affects_title_prefix = property_id in rule.recommend_name_rule.property_ids`；`spec.dimensions` 来自 `rule.product_spec_rule.required_spec_details`（`name=sell_property_name`、`allow_custom=support_diy`、`values=[property_values[].sell_property_value_name]`）；`limits` 取 `max_spec_num_limit/spec_combination_limit/spec_single_limit`（int，缺则 0）；`delivery.options = [int(x) for x in rule.fulfillment_rule.normal_rule.delay_options]`；`title_rule` 取 `recommend_name_rule` 的 `satisfy_prefix/property_ids/title_limit_rule.{min_length,max_length}`（字符串转 int）；`size_dimensions` 取 `component_template_rule.size_dimensions.{useful_dimensions,other_dimensions}`。
- Produces（`cache.py`）：
  - `resolve_snapshot(cli, *, cid: int, path: str, shop: str, group: str, root: Path, today: str, now: str) -> dict` → `{"snapshot": dict, "source": "live"|"cache"|"stale_fallback", "changed": bool, "warnings": [str]}`；缓存文件 `root/<group>/<cid>.json`，内容 `{"saved_at": now, "date": today, "snapshot": ...}`
  - 行为：同 `date == today` → 直接返回缓存（`source="cache"`，不触网，`changed=False`）；否则 live `build_snapshot`；成功后与旧缓存指纹比较得 `changed`，写回缓存；live 抛 `RulesError(kind="network")` → 旧缓存存在且 `today - date(cache["date"]) <= stale_snapshot_max_days`（3）→ 返回旧快照 `source="stale_fallback"` + warning `"规则快照过期（回退 YYYY-MM-DD），规则可能过期"`；无缓存或超 3 天 → 抛 `RulesError("network", "规则接口不可用且无≤3天快照，停批")`；`auth`/`no_qualification`/`schema` 错误一律直接抛出，不兜底。

- [ ] **Step 1: 写失败测试**

```python
# tests/rules/test_fetch.py
import pytest
from scripts.common.doudian_cli import AuthError
from scripts.rules import fetch
from tests.fakes import FakeCli, SCHEMA_RESPONSE, RULE_RESPONSE, SHOPCAT_TREE, FREIGHT_RESPONSE

def _cli():
    return FakeCli({
        ("POST", "/shop/getShopCategory"): lambda d: SHOPCAT_TREE.get(d["cid"], []),
        ("POST", "/product/getCatePropertyV2"): lambda d: SCHEMA_RESPONSE,
        ("POST", "/product/getProductUpdateRule"): lambda d: RULE_RESPONSE,
        ("GET", "/freightTemplate/list"): lambda d: FREIGHT_RESPONSE,
    })

def test_find_leaf_category_walks_tree():
    assert fetch.find_leaf_category(_cli(), "服装 > 女装 > 卫衣") == {"id": 1000003351, "path": "服装 > 女装 > 卫衣"}
    with pytest.raises(fetch.RulesError) as ei:
        fetch.find_leaf_category(_cli(), "服装 > 男装 > 卫衣")
    assert ei.value.kind == "no_qualification"

def test_build_snapshot_normalizes_fields_and_rules():
    snap = fetch.build_snapshot(_cli(), cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")
    assert snap["fingerprint"].startswith("sha256:")
    by = {f["property_id"]: f for f in snap["fields"]}
    assert by[1687]["type"] == "search" and by[1687]["required"] is True
    assert by[785]["type"] == "composition" and by[785]["allow_custom"] is True and by[785]["measure_templates"][0]["template_id"] == 873
    assert by[784]["type"] == "multi_enum" and by[784]["multi_max"] == 5 and {"value_id": 678071, "name": "聚氨酯弹性纤维（氨纶）"} in by[784]["options"]
    assert by[3171]["type"] == "text" and by[3171]["allow_custom"] is False
    assert by[1687]["affects_title_prefix"] is False
    assert snap["spec"]["limits"] == {"max_spec_num": 3, "spec_combination_limit": 450, "spec_single_limit": 200}
    assert snap["delivery"]["options"] == [9999, 1, 2]
    assert snap["title_rule"] == {"satisfy_prefix": False, "property_ids": [], "min_length": 15, "max_length": 60}
    assert snap["size_dimensions"]["useful"][:2] == ["身高(cm)", "体重(斤)"]
    assert snap["shop_category_allowed"] is True

def test_fingerprint_stable_and_roundtrip_helpers():
    a = fetch.build_snapshot(_cli(), cid=1000003351, path="p", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")
    b = fetch.build_snapshot(_cli(), cid=1000003351, path="p", shop="店", shop_group="组", now="2026-12-23T10:00:00+08:00")
    assert fetch.snapshot_fingerprint(a) == fetch.snapshot_fingerprint(b) == a["fingerprint"]
    props = fetch.snapshot_to_schema_props(a)
    assert next(p for p in props if p["property_id"] == 784)["type"] == "multi_select"
    assert fetch.snapshot_to_rule(a)["fulfillment_rule"]["normal_rule"]["delay_options"] == [9999, 1, 2]

def test_auth_error_is_not_swallowed():
    def boom(method, path, data): raise AuthError("过期", exit_code=3)
    with pytest.raises(AuthError):
        fetch.build_snapshot(FakeCli(boom), cid=1000003351, path="p", shop="店", shop_group="组", now="t")
```

```python
# tests/rules/test_cache.py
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
```

`tests/fakes.py` 追加 `SCHEMA_RESPONSE`（`{"tpl_type": 0, "data": [...]}` 最小属性集：品牌 1687 `type=select, required=1, options=[]`；785 `type=multi_value_measure, required=1, diy_type=1, measure_templates=[...]`；784 `multi_select, diy_type=0, multi_select_max=5, options=[...]`；3171 `text, diy_type=0`；2549 `text`；660 `select`）、`RULE_RESPONSE`（实测 14 组中的最小子集：`recommend_name_rule`、`product_spec_rule.required_spec_details` 含 `sell_property_name/property_values[].sell_property_value_name/support_diy`、`max_spec_num_limit=3`、`spec_combination_limit=450`、`spec_single_limit=200`、`fulfillment_rule.normal_rule.delay_options=[9999,1,2]`、`component_template_rule.size_dimensions.useful_dimensions/other_dimensions`、`component_template_rule.support_template_sub_type="clothing"`）、`SHOPCAT_TREE`（`0→[{id:1000003282,name:"服装",is_leaf:False}]`，`1000003282→[{id:1000003285,name:"女装",...,}]`，`1000003285→[{id:1000003351,name:"卫衣",is_leaf:True},{id:1000003331,name:"夹克",is_leaf:True}]`）、`FREIGHT_RESPONSE`（`{"Count": 1, "List": [{"template": {"id": 0}}]}`）。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/rules -q`　Expected: FAIL。

- [ ] **Step 3: 实现 `fetch.py` 与 `cache.py`**

按 Interfaces 实现；`build_snapshot` 第 1 步先调 `/shop/getShopCategory {"cid": 0}` 到逐级确认 `cid` 在可选类目树中（用 `find_leaf_category(cli, path)`，其 `id` 必须等于 `cid`，不等抛 `RulesError("no_qualification")`），再依次拉 schema、rule。`cache.py` 日期差用 `datetime.date.fromisoformat(today) - date.fromisoformat(cache["date"])`；写缓存前 `mkdir(parents=True, exist_ok=True)`。`_flag` 与 `_nodes` 直接移植 `doudian-listing-api/scripts/draft/live_category.py` 的同名函数。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/rules -q`　Expected: PASS。

---

### Task 13: 段 0 落库 `scripts/rules/store_rules.py` 与 `scripts/rules/cli.py`

**Files:**
- Create: `scripts/rules/store_rules.py`, `scripts/rules/cli.py`
- Test: `tests/rules/test_store_rules.py`, `tests/rules/test_rules_cli.py`

**Interfaces:**
- Consumes: `BaseRepo`（Task 3）、`fetch/cache`（Task 12）
- Produces（`store_rules.py`）：
  - `write_snapshot(repo, snapshot: dict, *, version: str) -> dict[str, int]`：幂等写 6 张字典表，返回 `{表key: 写入行数}`（`platform_fields / platform_options / field_rules / rule_candidates / rule_gaps / observations`），重复调用不新增重复行
  - 列映射（**只写下列列，其余留空；所有 upsert 以业务键去重**）：
    - `platform_fields`（`平台字段字典`）：`叶子类目`=str(cid)、`字段键`=f"property:{property_id}"、`平台字段名`=name、`字段身份`=str(property_id)、`控件类型`=枚举映射（`enum/search→enum`、`multi_enum→multi_enum`、`text→text`、`composition/measure→range`、`unknown` 兜底 `unknown`）、`必填条件JSON`=json(`{"required": required, "multi_max": multi_max}`)、`允许自定义`=allow_custom、`字典版本`=version、`采集状态`=`"身份已核"`、`适用店铺`=shop_group
    - `platform_options`（`平台选项字典`）：`所属平台字段`=link 到该字段行 record_id、`显示名称`=option.name、`平台选项身份`=str(value_id)、`选项记录键`=f"{cid}:{property_id}:{value_id}"、`字典版本`=version、`核验状态`=`"标签已读"`、`选项来源`=`"当前菜单"`
    - `field_rules`（`字段填写规则`）规则编号固定 6 条：`title-length:{cid}`（`{"min_length","max_length","hanzi_weight":2}`，范围级别=`类目`，目标字段键=`name`）、`delivery-options:{cid}`（`{"options":[9999,1,2]}`，目标字段键=`delivery_delay_day`）、`spec-limits:{cid}`（`spec.limits`，目标字段键=`specs`）、`cleared-8`（`{"keys":["流行元素","图案","功能","安全等级","是否加大码","下摆设计","是否含填充物","辅料材质"]}`，范围级别=`通用`，目标字段键=`product_format_new`）、`size-template-id-only`（`{"field":"size_info_template_id"}`，通用，目标字段键=`size_info_template_id`）、`commit-false-only`（`{"commit":false}`，通用，目标字段键=`*`）；每条写 `规则编号、适用店铺、叶子类目(cid 或 "")、范围级别、状态="已生效"、业务已确认=True、技术已核验=True、解释器已校验=True、规则内容JSON、配置指纹=sha256(规则内容JSON)[:16]、版本=version`
    - `rule_candidates`（`规则候选`）：固定 2 条：`brand-full-name-query:{cid}`（`候选依据` 说明「/brand/list 需完整名，实测 ANGE QUYANG 命中 1054236641，传 ANGE 不命中；变体降级」，`状态="candidate"`、`规则内容JSON` 含 `{"queries":["full","no_space","first2","first3"]}`）、`measured-comp-785:{cid}`（`{"property_id":785,"measure_template_id":873,"name_module":1854,"percent_module":1855,"unit_id":15}`，仅当 schema 里 785 的 `measure_templates[0].template_id == 873` 时写）；每条写 `候选键`、`字段键`、`店铺`（=shop_group）、`叶子类目`=str(cid)、`状态`、`规则内容JSON`、`目标值与ID JSON`、`候选依据`、`版本`=version
    - `rule_gaps`（`规则缺口补料`）：发现即写：`品牌无候选需搜索`（当品牌 options 为空）、`面料属性图必填`（当 785 存在且 `property_pic_rule.required`，但快照不保留 `property_pic_rule` → 仅对 `fields` 中 `composition` 类型且 `required` 的字段写一条 `属性图必填:{property_id}` 缺口）；每条写 `缺口编号=f"{cid}:{kind}"`、`字段键`、`缺口类型`（`无映射`/`缺事实`，按上两类分别用 `无映射`（品牌无候选）/`缺事实`（属性图待补））、`状态="待补"`、`补充说明`、`来源证据=f"rules snapshot {snapshot['fingerprint'][:19]}"`
    - `observations`（`现场字段观察`）：每个属性一行：`观察键=f"{cid}:{property_id}"`、`字段键=f"property:{property_id}"`、`平台字段名`→列名 `字段名称`=name、`叶子类目`=str(cid)、`店铺`=shop_group、`控件类型` 同上、`选项与ID JSON`=json(options)、`观察完整性`=`"已完整读取当前范围"`、`验证层级`=`"本次发现"`、`页面阶段`=`"草稿编辑"`、`观察时间`=snapshot.fetched_at、`证据Hash`=sha256(json(options))[:16]、`单位`=""（如果 `measure_templates` 含 unit name 则填首个 unit_name）
  - 表列名以 Base 实际字段名为准（中文），若某关键字列在 Base 中不存在，`BaseRepo` 会经 `list_fields` 暴露——实现时对每张表先 `list_fields` 取合法列名，过滤掉不在表里的键，在返回附加 `"skipped_columns": [...]`（测试用 `FakeRepo.list_fields` 返回真实列名清单 `TABLE_COLUMNS` 校验无键被丢）
- Produces（`rules/cli.py`）：`main(argv=None, *, cli=None, repo=None, config=None, today=None) -> dict`；参数 `--category <cid> --path "<路径>" [--shop 名] [--group 组] [--no-write]`；流程：`auth_status` 检查（未授权返回 `error_code="auth_error"` 退出码 3）→ `cache.resolve_snapshot` → 非 `--no-write` 时 `store_rules.write_snapshot(repo, snapshot, version=f"{today}:{fingerprint[:12]}")` → 输出 `{"ok": True, "fingerprint": ..., "source": ..., "changed": bool, "warnings": [...], "rows": {...}}`。`RulesError` 转 `{"ok": False, "error_code": err.kind, "message": ...}`，auth→退出码 3，其余 1。

- [ ] **Step 1: 写失败测试**

```python
# tests/rules/test_store_rules.py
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
```

```python
# tests/rules/test_rules_cli.py
from scripts.rules import cli as rules_cli
from tests.fakes import CONFIG, FakeRepo, TABLE_COLUMNS, _rule_cli

def test_rules_cli_no_write_and_write(tmp_path):
    cli = _rule_cli()
    repo = FakeRepo(columns=TABLE_COLUMNS)
    out = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣", "--no-write"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out["ok"] is True and out["fingerprint"].startswith("sha256:") and repo.tables == {}
    out2 = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out2["rows"]["platform_fields"] > 0 and len(repo.tables["平台字段字典"]) > 0

def test_rules_cli_unauthorized(tmp_path):
    from tests.fakes import FakeCli
    cli = FakeCli(lambda *a: None); cli.auth_status = lambda: {"authorized": False, "kind": None, "expires_at": None}
    out = rules_cli.main(["--category", "1", "--path", "x"], cli=cli, repo=FakeRepo(columns=TABLE_COLUMNS), config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out["ok"] is False and out["error_code"] == "auth_error"
```

`tests/fakes.py` 追加 `_rule_cli()`（返回带 `SHOPCAT_TREE/SCHEMA_RESPONSE/RULE_RESPONSE/FREIGHT_RESPONSE` 路由的 `FakeCli`）、`TABLE_COLUMNS`（13 张表的真实列名清单，取自 §6.1：`平台字段字典` 14 列、`平台选项字典` 11 列、`字段填写规则` 14 列、`规则候选` 24 列、`规则缺口补料` 14 列、`现场字段观察` 17 列，列名逐字用设计文档 §6.1 表中列出的中文名）；`FakeRepo` 的 `list_fields(table_key)` 返回 `[{"id": f.f{n}, "name": n, "type": "text"} for n in columns]`，`create_field` 追加列。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/rules/test_store_rules.py tests/rules/test_rules_cli.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现**

`write_snapshot` 用 `repo.upsert_by(table_key, 业务键dict, 字段dict)`；字段字典构造前用 `_allowed(fields, columns)` 过滤；`version` 仅在行不存在时或版本变化时更新（upsert 天然更新即可）。`rules/cli.py` 参数解析失败抛 `cli_io.UsageError`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/rules -q`　Expected: PASS。

---

### Task 14: 段 1 增量 `scripts/prep/catalog_fields.py`（补 4 个字段）

**Files:**
- Create: `scripts/prep/__init__.py`, `scripts/prep/catalog_fields.py`
- Test: `tests/prep/test_catalog_fields.py`

**Interfaces:**
- Consumes: `BaseRepo`（Task 3）、`mapping["new_product_fields"]`（Task 1）
- Produces:
  - `ensure_product_fields(repo, mapping: dict) -> tuple[dict[str, str], list[str]]`：对 `商品资料` 逐项检查 `list_fields("products")`，缺则 `repo.create_field("products", name, type, options)`；第一项返回 `{字段名: "created"|"exists"}`；**只增不改**，同名已存在但类型与预期不符时不改，记入第二项 `warnings`
  - `bump_version(repo, product_rid: str, *, fingerprint: str | None = None, updates: dict | None = None) -> int`：读取 `商品资料` 记录当前 `资料版本号`（None→0），把 `资料版本号` 置 `cur+1`；`fingerprint` 非空写入 `规则快照指纹`；`updates` 内键值一并写入；返回新版本号

- [ ] **Step 1: 写失败测试**

```python
# tests/prep/test_catalog_fields.py
from scripts.prep import catalog_fields
from scripts.common import config
from tests.fakes import FakeRepo, TABLE_COLUMNS

def test_ensure_fields_creates_missing_and_is_idempotent():
    repo = FakeRepo(columns=TABLE_COLUMNS)
    created, warnings = catalog_fields.ensure_product_fields(repo, config.load_mapping())
    assert created == {"目标店铺": "created", "规则快照指纹": "created", "资料版本号": "created", "运费模板ID": "created"}
    again, _ = catalog_fields.ensure_product_fields(repo, config.load_mapping())
    assert again == {k: "exists" for k in created}
    names = [f["name"] for f in repo.list_fields("products")]
    assert "资料版本号" in names and "目标店铺" in names

def test_bump_version_increments_and_sets_fingerprint():
    repo = FakeRepo(products=[{"record_id": "recP", "资料版本号": 2}], columns=TABLE_COLUMNS)
    v = catalog_fields.bump_version(repo, "recP", fingerprint="sha256:abc", updates={"阻塞原因": ""})
    assert v == 3
    row = repo.get_record("products", "recP")
    assert row["资料版本号"] == 3 and row["规则快照指纹"] == "sha256:abc"
    assert catalog_fields.bump_version(repo, "recP") == 4
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/prep/test_catalog_fields.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现**

对齐 `lark-cli base +field-create` 的实际请求 schema（别名：`select→"select"`、`text→"text"`、`number→"number"`，放模块常量 `_LARK_TYPE` 并写注释）；`FakeRepo.create_field` 在测试中按 `repo.list_fields` 可见即可。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/prep/test_catalog_fields.py -q`　Expected: PASS。

---

### Task 15: 段 1 `scripts/prep/readiness.py`（就绪度 + 写入格式预校验）与 `scripts/prep/cli.py`

**Files:**
- Create: `scripts/prep/readiness.py`, `scripts/prep/cli.py`
- Test: `tests/prep/test_readiness.py`, `tests/prep/test_prep_cli.py`

**Interfaces:**
- Consumes: `facts.parse_composition/parse_height/parse_weight/option_lookup`（Task 6）、`config/mapping`、`rules.fetch/cache`（Task 12）、`catalog_fields`（Task 14）
- Produces（`readiness.py`）：
  - `evaluate(field_rows: dict[str, dict], snapshot: dict, mapping: dict, *, title: str = "", hanzi_weight: int = 2) -> dict`
    - 返回 `{"required_total": int, "required_ready": int, "required_missing": [{"key","reason"}], "optional_total": int, "optional_filled": int, "errors": [{"key","reason"}], "ok": bool, "summary": str}`
    - 必填 = `snapshot["fields"]` 中 `required` 的属性（按 `property_name` 找同名 `field_rows` 行）；可选 = 非必填且 `property_name` 不在 `cleared_keys` 的属性；已填 = 该行存在且 `状态=="已填"` 且值非空；`required_ready` 仅统计「已填且该属性不在 `errors` 中」的必填项；`ok = not required_missing and not errors`
    - `errors` = `precheck(...)` 结果
    - `summary` 固定格式：`必填字段 {required_total} 个 ｜ 已就绪 {required_ready} ｜ 缺 {n}；可选字段 {optional_total} 个 ｜ 已填 {optional_filled}`，`n>0` 时在「缺 {n}」后追加 `（{'、'.join(missing keys)}）`
  - `precheck(field_rows: dict[str, dict], snapshot: dict, mapping: dict, *, title: str = "", hanzi_weight: int = 2) -> list[dict]`：返回错误 `[{"key","reason"}]`，规则：
    1. `composition` 属性（如面料材质）：`facts.parse_composition` 失败或合计 ≠ 100 → 错误 `含量合计≠100%`；`multi_value_measure` 的数值项必须 0<pct≤100；成分名非空；不因成分是否在选项内报错（785 是 enum_diy 自填）
    2. `multi_enum` 属性：已填值数量 > `multi_max`（>0 时）→ 错误 `超多选上限`
    3. 清场 8 字段：即使已填也不计入 `required_ready/optional_filled`，也不报错
    4. `title` 非空时按 `title_rule`：`weighted_len(title, hanzi_weight)` 不在 `[min_length, max_length]` → 错误 `标题长度 X 不在 15–60`
  - `write_result(repo, product_rid: str, result: dict) -> None`：更新 `商品资料`：`缺项数 = len(required_missing)`（number）、`阻塞原因 = result["summary"] if (result["required_missing"] or result["errors"]) else ""`；其他字段不动
- Produces（`prep/cli.py`）：`main(argv=None, *, cli=None, repo=None, config=None, mapping=None, today=None) -> dict`
  - 参数：`--ensure-fields`、`--set-freight <int>`、`--product <rid|款式键>`（可多次；缺省处理全表商品资料）
  - 流程：`auth_status` 未授权 → `error_code="auth_error"`（退出码 3）；`--ensure-fields` → `catalog_fields.ensure_product_fields`；对每个商品：解析 cid（同 Task 11 规则：款字段 `类目` 纯数字 → 商品资料 `类目` 纯数字 → 路径经 `rules.fetch.find_leaf_category`）；`resolve_snapshot`（shop/group 用 `商品资料.目标店铺` 或 `config["default_shop"]`）；`field_rows` → `evaluate/precheck`（`title = 商品资料.标题 or ""`）；`write_result` + `catalog_fields.bump_version(repo, rid, fingerprint=fp, updates={"目标店铺": 目标店铺（空则默认）} | ({"运费模板ID": int(args.set_freight)} if args.set_freight else {}))`，**仅当** `规则快照指纹`/`阻塞原因`/`缺项数`/`运费模板ID`/`目标店铺` 任一有变化才 bump；`resolve_snapshot` 抛 `RulesError(no_qualification)` → 该款 `阻塞原因="本店无该类目资质"`、继续其他款；`AuthError` → 停批。
  - 输出 `{"ok": True, "fields": {...}, "products": [{"rid","款式键","version","summary","ok","changed": bool,"warnings":[...]}]}`

- [ ] **Step 1: 写失败测试**

```python
# tests/prep/test_readiness.py
from scripts.rules import fetch
from scripts.prep import readiness
from tests.fakes import MAPPING, _rule_cli

def _snap():
    return fetch.build_snapshot(_rule_cli(), cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")

def test_required_missing_and_summary_text():
    rows = {"品牌": {"值": "ANGE QUYANG", "状态": "已填"}}
    res = readiness.evaluate(rows, _snap(), MAPPING)
    assert res["required_total"] == 2 and res["required_ready"] == 1
    assert res["required_missing"][0]["key"] == "面料材质"
    assert res["summary"] == "必填字段 2 个 ｜ 已就绪 1 ｜ 缺 1（面料材质）；可选字段 4 个 ｜ 已填 0"
    assert res["ok"] is False

def test_composition_sum_and_multi_max_and_title_len():
    rows = {"品牌": {"值": "X", "状态": "已填"}, "面料材质": {"值": "44%棉 55.4%低弹丝", "状态": "已填"},
            "里料材质": {"值": '["棉","涤纶","氨纶","锦纶","羊毛","真丝"]', "状态": "已填"}}
    res = readiness.evaluate(rows, _snap(), MAPPING, title="短标题")
    reasons = {e["key"]: e["reason"] for e in res["errors"]}
    assert "含量合计" in reasons["面料材质"]
    assert "多选上限" in reasons["里料材质"]
    assert "标题长度" in reasons["title"]
    assert "面料材质" in {m["key"] for m in res["required_missing"]}  # 合计不合规不算就绪

def test_cleared_keys_ignored_even_if_filled():
    rows = {"品牌": {"值": "X", "状态": "已填"}, "面料材质": {"值": "44.6%棉 55.4%低弹丝", "状态": "已填"},
            "图案": {"值": "卡通", "状态": "已填"}}
    res = readiness.evaluate(rows, _snap(), MAPPING)
    assert "图案" not in {m["key"] for m in res["required_missing"]}
    assert res["optional_filled"] == 0   # 清场字段即使已填也不计入可选已填；面料材质是必填不计可选
```

说明：最小测试快照（`SCHEMA_RESPONSE`）含 6 个业务属性（品牌、面料材质必填；里料材质、货号、里料材质成分含量、弹力可选）+ 8 个清场属性 → `optional_total == 4`。

```python
# tests/prep/test_prep_cli.py
from scripts.prep import cli as prep_cli
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeCli, FakeRepo, _rule_cli

def test_prep_cli_ensure_fields_and_versions(tmp_path, monkeypatch):
    cli = _rule_cli()
    def fake_resolve(*a, **k):
        from scripts.rules import fetch
        snap = fetch.build_snapshot(cli, cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="2026-12-22T10:00:00+08:00")
        return {"snapshot": snap, "source": "cache", "changed": False, "warnings": []}
    monkeypatch.setattr("scripts.rules.cache.resolve_snapshot", fake_resolve)
    repo = FakeRepo(columns=TABLE_COLUMNS, products=[{"record_id": "recP", "款式键": "wt26101392", "类目": "服装 > 女装 > 卫衣", "标题": "一个合规长度范围内的测试商品标题", "目标店铺": "", "规则快照指纹": "", "资料版本号": 0}],
                    fields=[{"record_id": "f1", "款": [{"id": "recP"}], "字段键": "品牌", "值": "ANGE QUYANG", "状态": "已填"},
                            {"record_id": "f2", "款": [{"id": "recP"}], "字段键": "类目", "值": "1000003351", "状态": "已填"}])
    out = prep_cli.main(["--ensure-fields", "--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out["products"][0]["changed"] is True
    row = repo.get_record("products", "recP")
    assert row["资料版本号"] == 1 and row["规则快照指纹"].startswith("sha256:") and row["目标店铺"] == "深圳ANGE服饰5号店"
    assert "缺 1（面料材质）" in row["阻塞原因"] and row["缺项数"] == 1
    out2 = prep_cli.main(["--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out2["products"][0]["changed"] is False and repo.get_record("products", "recP")["资料版本号"] == 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/prep/test_readiness.py tests/prep/test_prep_cli.py -q`　Expected: FAIL。

- [ ] **Step 3: 实现**

`required_ready` 对 `composition` 属性要求 `precheck` 不报该属性错误；`optional_filled` 仅统计 `optional_total` 对应集合中 `状态=="已填"` 且值非空的行。“仅有变化才 bump”比较：`new_fields = {"目标店铺": ..., "规则快照指纹": fp, "阻塞原因": ..., "缺项数": ...}` 与当前记录对应值逐项比较，任一不等才调用 `bump_version`（`运费模板ID` 同理）。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/prep -q`　Expected: PASS。

---

### Task 16: 段 2 `scripts/draft/ticket.py`（建草稿工单）与 `writeback.py`（草稿ID/素材 URL 回写）

**Files:**
- Create: `scripts/draft/__init__.py`, `scripts/draft/ticket.py`, `scripts/draft/writeback.py`
- Test: `tests/draft/test_ticket.py`, `tests/draft/test_writeback.py`

**Interfaces:**
- Consumes: `facts.parse_height/parse_weight/parse_price/parse_stock`（Task 6）、`BaseRepo`（Task 3）、`config/mapping`
- Produces（`ticket.py`）：
  - `class TicketError(ValueError)`
  - `build_ticket(repo, product_rid: str, *, field_rows: dict[str, dict], sku_rows: list[dict], schema_props: list[dict], snapshot: dict, mapping: dict, config: dict, material_urls: dict | None = None) -> dict`
    - 返回：
      ```python
      {"product_rid": str, "draft_id": str, "category_path": str, "category_leaf_id": int,
       "slots": {"main": [str], "detail": [str], "more": [str]},
       "expect": {"title": str, "brand": str, "delivery_delay_day": int | None, "freight_id": int | None,
                  "specs": {"颜色分类": [str], "尺码大小": [str]},
                  "attributes": {属性名: 原值}（仅已填、非清场、非标题/品牌/价格库存）,
                  "size_rows": [{"尺码", "身高": {"min","max"} | None, "体重": {"min","max"} | None}]},
       "clear": [...8 个清场字段...], "skus": [{"code","color","size"}],
       "steps": [str...]}
      ```
    - 槽位：`material_urls` 为空时三槽为空列表；`main` 上限 5、`detail` 上限 50、`more` 仅 `.jpg/.jpeg/.png` URL；显式 `main` 超过 5 或 `detail` 超过 50 抛 `TicketError`；`main` 缺省由 `material_urls["main"]` 按序填充，未满 5 且存在 `white_bg` 时追加白底图（已满 5 则不再追加白底，不报错）；`slots.detail` 取 `material_urls["detail"]`；`slots.more` 取 `material_urls["more"]` 或 `material_urls["water_label"]`。
    - `attrs`：从 `fields` 取尺码顺序（`sku_rows` 的 `尺码` 列保序去重）与颜色（`颜色` 列去重）；`size_rows` 用 `facts.parse_height(fields.get(身高))`、`facts.parse_weight(fields.get(体重区间))` 逐码映射，解析失败该码对应项为 None。
    - `steps` 固定 7 条中文操作步骤（按 §5.2：打开 `/ffa/g/create` → 按槽位上传 → 点「确认信息，继续生成」→ 核对类目 `category_path` 与 AI 候选 → 用 `expect` 覆盖 AI 猜测项并清空 8 清场项与 AI 估算的尺码表数值 → 保存草稿不提交审核 → 记下商品 ID 执行 writeback），并在其中带「单店日限 ≤50 款、串行错峰、失败重试 ≤3 次」提示。
  - CLI：`python -m scripts.draft.ticket --product <rid> [--material-urls @file]` 输出工单 JSON。
- Produces（`writeback.py`）：
  - `class WritebackError(ValueError)`
  - `validate_material_urls(material_urls: dict) -> dict`：仅允许键 `main/main_3_4/white_bg/detail/more/property_pics`；URL 必须 `https://` 开头；`main` ≤5、`detail` ≤50；`property_pics` 值 `{str(pid): [urls]}`；非法抛 `WritebackError`
  - `writeback(repo, product_rid: str, *, draft_id: str, material_urls: dict, now: str, config: dict, mapping: dict) -> dict`
    - `draft_id` 必须全数字（`str(int(draft_id)) == draft_id` 且非空），否则 `WritebackError`
    - 读 `商品资料`：`草稿状态 != "草稿已保存"` 且 `草稿ID` 为空 → 允许首次回写；已有 `草稿ID` 且 != `draft_id` → 抛 `WritebackError("已有不同草稿ID，拒绝覆盖；确需更换请人工处理")`；相同 → 幂等（更新流水，不重复 bump）
    - 更新 `商品资料`：`草稿ID = draft_id`、`草稿状态 = "草稿已保存"`、`资料版本号 = cur + 1`（仅首次或 draft_id 变化时 +1；幂等重放不 +1）
    - 新增或更新 `草稿实验流水`（业务键 `流水键 = sha256(f"{product_rid}|{draft_id}|段2")[:16]`）：`状态="已存草稿"`、`草稿ID`、`草稿URL = f"https://fxg.jinritemai.com/ffa/g/create?product_id={draft_id}&entrance=draft"`、`关联商品` link、`店铺 = 目标店铺 or default_shop.name`、`技术证据 = json({"stage": "draft_created", "material_urls": material_urls})`、`身份键 = draft_id`、`操作负责人` 不写
    - 返回 `{"ok": True, "product_rid", "draft_id", "version": new_version, "idempotent": bool}`
  - CLI：`python -m scripts.draft.writeback --product <rid> --draft-id <id> --material-urls @file`

- [ ] **Step 1: 写失败测试**

```python
# tests/draft/test_ticket.py
import pytest
from scripts.draft import ticket
from scripts.rules import fetch
from tests.fakes import CONFIG, MAPPING, _rule_cli

def _schema():
    return fetch.snapshot_to_schema_props(fetch.build_snapshot(_rule_cli(), cid=1000003351, path="p", shop="店", shop_group="组", now="t"))

def _fields():
    return {"品牌": {"值": "ANGE QUYANG", "状态": "已填"}, "面料材质": {"值": "44.6%棉 55.4%低弹丝", "状态": "已填"},
            "弹力": {"值": "微弹力", "状态": "已填"}, "图案": {"值": "卡通", "状态": "已填"},
            "身高": {"值": '{"最小":155,"最大":175}', "状态": "已填"},
            "体重区间": {"值": '{"XS":{"最小":80,"最大":95},"S":{"最小":95,"最大":105}}', "状态": "已填"},
            "首次上新现货发货时间": {"值": '{"小时":48}', "状态": "已填"}, "包邮": {"值": "包邮", "状态": "已填"}}

def test_ticket_slots_caps_and_clear_and_size_rows():
    skus = [{"颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}, {"颜色": "蓝色", "尺码": "S", "商品编码": "wt2610139202"}]
    urls = {"main": [f"https://x/{i}.jpg" for i in range(5)], "white_bg": "https://x/w.jpg", "detail": [f"https://x/d{i}.jpg" for i in range(2)]}
    t = ticket.build_ticket(None, "recP", field_rows=_fields(), sku_rows=skus, schema_props=_schema(), snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG, material_urls=urls)
    assert len(t["slots"]["main"]) == 5 and "https://x/w.jpg" not in t["slots"]["main"]  # 已满 5 不再加白底
    assert t["expect"]["brand"] == "ANGE QUYANG" and t["expect"]["delivery_delay_day"] == 2 and t["expect"]["freight_id"] == 0
    assert t["expect"]["size_rows"][0] == {"尺码": "XS", "身高": {"min": 155, "max": 175}, "体重": {"min": 80, "max": 95}}
    assert t["expect"]["size_rows"][1]["体重"] == {"min": 95, "max": 105}
    assert t["clear"] == MAPPING["cleared_keys"] and "图案" not in t["expect"]["attributes"]
    assert len(t["steps"]) == 7
    bad = {"main": [f"https://x/{i}.jpg" for i in range(6)]}
    with pytest.raises(ticket.TicketError):
        ticket.build_ticket(None, "recP", field_rows=_fields(), sku_rows=skus, schema_props=_schema(), snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG, material_urls=bad)
    bad2 = {"detail": ["https://x/a.gif"]}
    with pytest.raises(ticket.TicketError):
        ticket.build_ticket(None, "recP", field_rows=_fields(), sku_rows=skus, schema_props=_schema(), snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG, material_urls=bad2)
```

```python
# tests/draft/test_writeback.py
import json, pytest
from scripts.draft import writeback as wb
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeRepo

def _repo(**p):
    base = {"record_id": "recP", "草稿ID": "", "草稿状态": "填充中", "资料版本号": 1, "目标店铺": "深圳ANGE服饰5号店"}
    base.update(p)
    return FakeRepo(products=[base], columns=TABLE_COLUMNS)

def test_writeback_first_time_sets_fields_and_material_urls():
    repo = _repo()
    urls = {"main": ["https://a/1.jpg"], "detail": ["https://a/d1.jpg"], "property_pics": {"785": ["https://a/w.jpg"]}}
    out = wb.writeback(repo, "recP", draft_id="3860049392476226009", material_urls=urls, now="2026-12-22T20:00:00+08:00", config=CONFIG, mapping=MAPPING)
    assert out["ok"] and out["version"] == 2 and out["idempotent"] is False
    p = repo.get_record("products", "recP")
    assert p["草稿ID"] == "3860049392476226009" and p["草稿状态"] == "草稿已保存"
    run = repo.tables["草稿实验流水"][0]
    assert run["状态"] == "已存草稿" and run["草稿ID"] == "3860049392476226009"
    assert json.loads(run["技术证据"])["material_urls"] == urls
    # 幂等重放不重复 bump、不新增行
    again = wb.writeback(repo, "recP", draft_id="3860049392476226009", material_urls=urls, now="2026-12-22T20:05:00+08:00", config=CONFIG, mapping=MAPPING)
    assert again["idempotent"] is True and again["version"] == 2 and len(repo.tables["草稿实验流水"]) == 1

def test_writeback_refuses_overwrite_and_bad_inputs():
    repo = _repo(草稿ID="3860049392476226009", 草稿状态="草稿已保存")
    with pytest.raises(wb.WritebackError):
        wb.writeback(repo, "recP", draft_id="1111111111111111111", material_urls={}, now="t", config=CONFIG, mapping=MAPPING)
    with pytest.raises(wb.WritebackError):
        wb.writeback(repo, "recP", draft_id="abc", material_urls={}, now="t", config=CONFIG, mapping=MAPPING)
    with pytest.raises(wb.WritebackError):
        wb.validate_material_urls({"main": ["http://insecure/1.jpg"]})
    with pytest.raises(wb.WritebackError):
        wb.validate_material_urls({"main": [f"https://a/{i}.jpg" for i in range(6)]})
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/draft -q`　Expected: FAIL。

- [ ] **Step 3: 实现**

按 Interfaces 实现；`ticket.py` 的 `attrs` 只收 `fields` 中已填、非清场、非（品牌/草稿价/初始库存/身高/体重区间/首次上新现货发货时间/包邮/类目/货号 之外仅属性类）——具体口径：`attributes = {k: v for k, v in field_rows.items() if 状态=="已填" and k not in mapping["cleared_keys"] and k not in {"品牌","草稿价","初始库存","身高","体重区间","首次上新现货发货时间","包邮","类目"}}`。CLI 入口用 `cli_io.run_cli` 包裹。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/draft -q`　Expected: PASS。

---

### Task 17: 端到端集成测试与 `SKILL.md` / `README.md`

**Files:**
- Create: `SKILL.md`, `README.md`
- Test: `tests/test_e2e.py`

**Interfaces:**
- Consumes: 全部模块 CLI/`main`（Task 11/13/15/16）
- Produces: 可在无网络下跑通的「段 0 → 段 1 → 段 2 回写 → 段 3（dry-run + 实写）」集成测试；技能入口文档

- [ ] **Step 1: 写失败测试 `tests/test_e2e.py`**

```python
# tests/test_e2e.py
import copy, json
from scripts.align import cli as align_cli, snapshot
from scripts.draft import ticket, writeback as wb
from scripts.prep import cli as prep_cli
from scripts.rules import cli as rules_cli
from tests.fakes import CONFIG, MAPPING, TABLE_COLUMNS, FakeCli, FakeRepo, _rule_cli, sample_detail

def _stateful_cli(detail):
    state = {"detail": copy.deepcopy(detail), "calls": []}
    base = _rule_cli()
    def handler(method, path, data):
        state["calls"].append((path, data))
        if path == "/product/detail":
            return copy.deepcopy(state["detail"])
        if path == "/product/editV2":
            assert data["commit"] is False
            d = state["detail"]
            for k in ("name", "name_prefix", "name_suffix", "use_brand_name", "standard_brand_id", "freight_id",
                      "delivery_delay_day", "size_info_template_id", "pic", "main_image_three_to_four",
                      "white_back_ground_pic_url", "description", "standard_brand_id"):
                if k in data and k not in ("pic", "description", "main_image_three_to_four"):
                    d[k] = data[k]
            if "product_format_new" in data:
                fmt = json.loads(data["product_format_new"])
                d["product_format_new"] = json.dumps({k: [{"Value": e["value"], "Name": e["name"], "PropertyId": int(k),
                                                           "PropertyName": "p", "diy_type": e["diy_type"], "measure_info": e["measure_info"]} for e in v]
                                                      for k, v in fmt.items()})
            if "category_property_pics" in data:
                d["property_pics"] = data["category_property_pics"]
            return None
        if path.startswith("/sku/"):
            return None
        if path == "/brand/list":
            return {"auth_brand_list": [], "brand_list": [{"brand_id": 1054236641, "name_en": "ANGE QUYANG"}]} if data.get("query") == "ANGE QUYANG" else {"auth_brand_list": [], "brand_list": []}
        return base.api(method, path, data)
    return FakeCli(handler), state

def test_full_chain_single_product(tmp_path, monkeypatch):
    detail = sample_detail()
    cli, state = _stateful_cli(detail)
    repo = FakeRepo(columns=TABLE_COLUMNS,
                    products=[{"record_id": "recP", "款式键": "wt26101392", "类目": "服装 > 女装 > 卫衣", "标题": detail["name"],
                               "草稿ID": "", "草稿状态": "填充中", "资料版本号": 0, "目标店铺": "", "规则快照指纹": "", "已确认": True}],
                    fields=[{"record_id": "f1", "款": [{"id": "recP"}], "字段键": "类目", "值": "服装 > 女装 > 卫衣", "状态": "已填"},
                            {"record_id": "f2", "款": [{"id": "recP"}], "字段键": "品牌", "值": "ANGE QUYANG", "状态": "已填"},
                            {"record_id": "f3", "款": [{"id": "recP"}], "字段键": "面料材质", "值": "44.6%棉 55.45%低弹丝", "状态": "已填"},
                            {"record_id": "f4", "款": [{"id": "recP"}], "字段键": "里料材质", "值": '["棉"]', "状态": "已填"}],
                    skus=[{"record_id": "s1", "关联商品": [{"id": "recP"}], "颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}])
    # 段 0
    out0 = rules_cli.main(["--category", "1000003351", "--path", "服装 > 女装 > 卫衣"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, today="2026-12-22")
    assert out0["ok"] and len(repo.tables["平台字段字典"]) > 0
    # 段 1
    out1 = prep_cli.main(["--ensure-fields", "--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out1["products"][0]["ok"] is False  # 44.6+55.45 ≠ 100，被预校验拦下
    assert repo.get_record("products", "recP")["资料版本号"] == 1
    # 段 2：工单 + 回写
    repo.update_record("products", "recP", {"资料版本号": 1})
    snap = snapshot.snapshot_detail(detail)
    t = ticket.build_ticket(repo, "recP", field_rows={"品牌": {"值": "ANGE QUYANG", "状态": "已填"}}, sku_rows=[{"颜色": "蓝色", "尺码": "XS", "商品编码": "wt2610139201"}], schema_props=[], snapshot={"category_leaf_id": 1000003351}, mapping=MAPPING, config=CONFIG)
    assert t["clear"] == MAPPING["cleared_keys"]
    wb.writeback(repo, "recP", draft_id=detail["product_id"], material_urls={"main": [], "property_pics": {"785": ["https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_bcff81c5f48b412fffe61d5550206f10_sx_269615_www1200-1200"]}}, now="2026-12-22T20:00:00+08:00", config=CONFIG, mapping=MAPPING)
    rec = repo.get_record("products", "recP")
    assert rec["草稿状态"] == "草稿已保存" and rec["资料版本号"] == 2
    # 段 3 dry-run 不写
    out3 = align_cli.main(["--product", "recP", "--dry-run"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out3["ok"] and out3["products"][0]["dry_run"] is True
    writes_before = [p for p, _ in state["calls"] if p not in ("/product/detail", "/brand/list", "/shop/getShopCategory", "/product/getCatePropertyV2", "/product/getProductUpdateRule", "/freightTemplate/list")]
    assert writes_before == []
    # 段 3 实写
    out4 = align_cli.main(["--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    item = out4["products"][0]
    assert out4["ok"] and item["status"] == "已对齐"
    assert "format_new" in item["ops"]
    # 里料材质 784 已从三项改为仅「棉」，面料材质 785 因含量≠100% 记缺口未写
    after_fmt = snapshot.normalize_format_new(state["detail"]["product_format_new"])
    assert [(e["property_id"], e["name"], e["value"]) for e in after_fmt if e["property_id"] == 784] == [(784, "棉", 19165)]
    # 8 个清场字段保持原值
    before = snapshot.normalize_format_new(detail["product_format_new"])
    after = snapshot.normalize_format_new(state["detail"]["product_format_new"])
    from scripts.common import config as cfgmod
    cleared_names = set(cfgmod.load_mapping()["cleared_keys"])
    from scripts.rules import fetch
    props = fetch.snapshot_to_schema_props(fetch.build_snapshot(cli, cid=1000003351, path="服装 > 女装 > 卫衣", shop="店", shop_group="组", now="t"))
    cleared_pids = {p["property_id"] for p in props if p["property_name"] in cleared_names}
    for pid in cleared_pids:
        b = [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")} for e in before if e["property_id"] == pid]
        a = [{k: e[k] for k in ("value", "name", "diy_type", "measure_info")} for e in after if e["property_id"] == pid]
        assert a == b, pid
    # 写调用顺序：SKU 在 editV2 之前，且无任何 delete 路径
    write_paths = [p for p, _ in state["calls"] if p not in ("/product/detail", "/brand/list")]
    assert all("delete" not in p.lower() and "del" != p.split("/")[-1][:3].lower() for p in write_paths)

def test_e2e_on_sale_product_not_written(tmp_path):
    detail = sample_detail(check_status=3)
    cli, state = _stateful_cli(detail)
    repo = FakeRepo(columns=TABLE_COLUMNS,
                    products=[{"record_id": "recP", "款式键": "x", "类目": "服装 > 女装 > 卫衣", "标题": "t", "草稿ID": "3860049392476226009", "草稿状态": "草稿已保存", "资料版本号": 1, "规则快照指纹": "", "目标店铺": "深圳ANGE服饰5号店"}],
                    fields=[])
    out = align_cli.main(["--product", "recP"], cli=cli, repo=repo, config={**CONFIG, "home_dir": str(tmp_path)}, mapping=MAPPING, today="2026-12-22")
    assert out["products"][0]["action"] == "skip" and out["products"][0]["code"] == "on_sale"
    assert all(p in ("/product/detail", "/shop/getShopCategory", "/product/getCatePropertyV2", "/product/getProductUpdateRule") for p, _ in state["calls"])
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_e2e.py -q`　Expected: FAIL（模块/文档未齐）。

- [ ] **Step 3: 跑通并修复联调问题**

Run: `python -m pytest tests -q`　Expected: 全部 PASS。若 `align/cli` 对 `resolve_snapshot` 参数（`root`、`today`、`shop/group` 来源）与 `rules/cache` 实际签名不一致，按 Task 12 Interfaces 的签名为准修 `align/cli`。

- [ ] **Step 4: 写 `SKILL.md` 与 `README.md`**

`SKILL.md` frontmatter：
```yaml
---
name: doudian-listing-connector
description: 安歌服饰抖店全自动上架（连接器版）。用本机 doudian-open-cli 商家授权 + 飞书 Base 真源，执行段 0 规则快照、段 1 字段就绪度/预校验、段 2 建草稿工单与草稿ID回写、段 3 连接器数据对齐（commit:false 直写草稿 + 回读断言）。当用户要上新抖店、对齐草稿字段、用连接器写属性/SKU、或检查授权状态时使用。
---
```
正文必须包含（简洁条目，不重复实现细节）：红线（不碰已上架、不删草稿、不提交审核、不批量上架、不在 Base/日志留密钥）；开工授权检查（`doudian-open-cli auth status`，未授权/过期给出 `doudian-open-cli init --kind authorized --no-wait` 并把 `verification_url` 交店长同意；一店一凭据，切店先 `auth logout`）；段序命令清单（每条给 `python -m scripts.<rules|prep|draft|align>.cli ...` 的确切命令行，写操作前提醒展示 `--dry-run` diff 并经人工确认）；段 2 浏览器操作要点（`/ffa/g/create` 三槽位上限、AI 预填复核、清空 AI 猜测/估算值与 8 清场项、只存草稿不提审、类目核对；单店日限 50、串行错峰、失败重试 ≤3 次、耗时约 10 分钟/款）；失败语义与 Base 回写位置（`草稿实验流水` / `商品资料` / 6 张字典表）；禁止自动执行写操作时如何只读。

`README.md`：一句话定位、与 `doudian-listing-playwright` / `doudian-listing-api` 的分工、目录结构、环境要求（Python 3.12、已登录的 `lark-cli`、`doudian-open-cli` authorized）、Base 13 表清单与 4 个新增字段、测试命令 `python -m pytest tests -q`、已知 B 级待核对常量（SKU 端点路径/字段名）与遗留业务项（真实售价与可售库存、Q19/Q21 旧草稿去留、逐码不同身高需模板侧方案）。

- [ ] **Step 5: 全量测试**

Run: `python -m pytest tests -q`　Expected: 全部 PASS；`python -c "import pathlib; t=pathlib.Path('SKILL.md').read_text(encoding='utf-8'); assert '不删草稿' in t and 'commit' in t"` 通过。

---

## 验收与实机只读核对

全量测试通过后按序执行；**标注「写」的步骤需先向用户展示将要变更的 Base/商品并获逐条确认**，只读步骤可直接跑：

- [ ] `python -m pytest tests -q` 全部通过。
- [ ] `doudian-open-cli auth status --output json` 为 `authorized` 且 `expires_at` 未过期；未授权则停在授权步骤，不进入后续。
- [ ] 只读：`python -m scripts.rules.cli --category 1000003351 --path "服装 > 女装 > 卫衣" --no-write` 输出 `fingerprint`，与实测快照对齐（33 属性 / 4 规格上限 / 时效 `9999/1/2`）。
- [ ] 只读：`python -m scripts.align.cli --product <商品资料中 wt26101392 的 record_id> --dry-run` 对草稿 `3860049392476226009` 只读输出 `ops` 与 `blocked`，不产生任何写调用；核对 SKU 三接口路径（`/sku/editPrice` `/sku/editStock` `/sku/editCode`）字段名与平台文档，不符只改 `resources/config/connector.json`。
- [ ] 写（需确认）：`python -m scripts.prep.cli --ensure-fields` 为 `商品资料` 增加 4 个字段（目标店铺 / 规则快照指纹 / 资料版本号 / 运费模板ID），只增不改。
- [ ] 写（需确认）：`python -m scripts.rules.cli --category 1000003351 --path "服装 > 女装 > 卫衣"` 将快照写入 6 张预留字典表，重复执行不新增重复行。
- [ ] 写（需确认）：段 2 回写（若草稿已存在则只做 `--dry-run` 工单核对，不覆盖已有草稿ID）与段 3 实写单款 `wt26101392`；写前展示 `ops` diff，写后核对 `草稿实验流水` 新增 1 条、`商品资料.字段差异摘要` 更新、8 个清场属性与图片/SKU/属性总数未减少。
- [ ] 10 件小批量与第二家店验证留待单店单款全链路验收通过后另行安排（不在本轮实现范围）。

