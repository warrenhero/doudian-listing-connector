# 开发交接记录 — doudian-listing-connector

更新日期：2026-12-22（第二轮继续开发）

## 1. 当前状态

- 设计文档：`docs/安歌服饰-抖店全自动上架-连接器方案设计-20261222.md`（v0.6）
- 开发计划：`docs/superpowers/plans/2026-12-22-doudian-listing-connector.md`
- 计划内 Task 1–17 已全部实现。
- 独立 reviewer 复查完成：2 Critical、12 Important、6 Minor；已执行 fix pass，修复全部 Critical、11 条 Important、Minor #15/#16。
- **本轮继续开发已处理**：
  - 评审遗留 Minor #17–#20 全部修复（见 §2「本轮变更」）。
  - B 级 SKU 写接口按抖店开放平台官方文档核对并修正配置：库存接口由不存在的 `/sku/editStock` 改为官方 `/sku/syncStock`（见 §2）。
  - Known limitation（Ruling #8）按原裁决保留现状。
- 全量测试：`python -m pytest tests -q` → **113 passed**（新增 `tests/test_continue_fixes.py` 10 条回归 + 批量化/载荷目录/错误信息 4 条回归）。
- 当前目录不是 git 仓库；未执行任何 git commit / push。
- 未执行任何实机写操作（抖店接口写、Base 写）；仅完成实机只读核对。
- **2026-12-22 Base 重构**：新建连接器版专用 Base「抖店上新·连接器版」`Wn0QbZkWdaHiu8so79rc42wanmd`，11 张表 / 89 列（删除素材原件、部署信息及旧图片工作流列；删除流水.身份键、观察.店铺/选项与ID JSON），配置与 `config.py` 已切换；真实商品数据已迁移，段 0 重新落库、段 1/2/3 演练均通过；详见 `docs/连接器版Base设计-20261222.md`。

## 2. 已实现代码结构

- `scripts/common/`
  - `cli_io.py`：统一 stdout JSON / stderr 单行 JSON 出口；异常消息经脱敏。
  - `config.py`：加载 `resources/config/connector.json` 与 `mapping.json`；`shop_group(config, shop)` 统一解析规则缓存分组（默认店铺→`default_shop.group`；`config.shops` 映射；未知店铺按店名隔离，不落默认分组）。
  - `doudian_cli.py`：本机 `doudian-open-cli` 封装（authorized 商家授权模式，`api` / `auth_status`，临时 `--data @file`，脱敏 `mask_text` / `error_text`）。
  - `base_repo.py`：通过 `lark-cli` 读写 Base；`--json` 载荷统一写临时文件走 `@file`，载荷目录在系统 Temp（`<系统Temp>/doudian-listing-connector/.lark_payload`，位于 lark-cli 文件白名单内），用完清理；`upsert_many` 批量幂等 upsert（1 次读表 + ≤200 条/片批量新增/更新）；错误信息解析 lark-cli JSON 的 `error.message`（≤500 字）。
- `scripts/align/`
  - `guard.py`：草稿/上架状态准入（禁止删草稿、禁止碰已上架）。
  - `snapshot.py`：详情归一化、`format_new` 合并保护、指纹与备份；`save_backup` 同秒重名自动追加序号不覆盖。
  - `facts.py`：Base 事实解析（价格/库存/时效/身高/体重/成分/选项/品牌，拒绝 NaN/Infinity）。
  - `target.py`：目标态构建（标题组/属性/图片/运费/时效/尺码模板/SKU，保留 facts 缺口）。
  - `plan.py`：差异计划（SKU 按规格组合匹配，空编码不产生清空 op）。
  - `payload.py`：写接口载荷（`commit:false`，stock 模式 absolute/delta + 幂等键）。
  - `apply.py`：有序写、回读校验、计数减少检查（先于 verify）、保存未知/阻塞、版本冲突与流水回写；`apply_plan(..., shop=)` 记录目标店铺。
  - `cli.py`：段 3 编排入口（按商品资料 `目标店铺` 解析缓存分组并传入 `apply_plan`）。
- `scripts/rules/`
  - `fetch.py`：店铺类目/属性/更新规则/运费模板拉取与快照；网络/超时/OSError 转 `RulesError("network")`；path 与 cid 不一致直接 `no_qualification`。
  - `cache.py`：同日缓存、变化检测、≤3 天过期回退、授权错误不兜底。
  - `store_rules.py`：规则快照幂等写入 Base 字典表；每表 1 次 `list_fields` + `upsert_many`（1 次读表 + 分片批量写），不再逐条 upsert。
  - `cli.py`：段 0 入口（`--no-write` 只读；`--shop` 未给 `--group` 时按 `shop_group` 解析）。
- `scripts/prep/`
  - `catalog_fields.py`：确保商品资料新增 4 字段（目标店铺/规则快照指纹/资料版本号/运费模板ID）。
  - `readiness.py`：就绪度预校验与回写。
  - `cli.py`：段 1 入口（`--ensure-fields` / `--set-freight` / `--product`，仅变化才 bump 版本）。
- `scripts/draft/`
  - `ticket.py`：段 2 建草稿工单（槽位规划含 `main_3_4`、期望值、7 步操作；步骤显式提示 `main_3_4`；支持无扩展名 CDN URL、`water_label` 别名、商品标题/运费模板兜底）。
  - `writeback.py`：段 2 回写（草稿ID/状态/版本 + 素材 URL 证据，幂等重放保留已有素材 URL 并恢复草稿状态）；接受 `water_label` 并归一为 `more`，`main_3_4` 上限 1。
- `SKILL.md`、`README.md`：使用说明与红线约束。
- 配置：`resources/config/connector.json`、`resources/config/mapping.json`（本地含 Base 访问 token，注意不要外传/写入日志）。

### 本轮变更明细

- **Minor #17**：`writeback` 接受 `water_label`（归一为 `more`；同时给 `more` 且不一致时拒绝）；`ticket` 的 `slots` 增加 `main_3_4`（上限 1）并在步骤 2 明确写「主图 main（最多 5，已合并白底图）、3:4 主图 main_3_4（最多 1）、详情图 detail（最多 50）、补充素材 more」，与 `writeback` 口径对齐。
- **Minor #18**：`prep` 的 `no_qualification` 分支改为仅在 `阻塞原因` 变化时 `bump_version` 并记 `changed=True`（重复执行不再虚报变化）；多店规则缓存分组统一用 `config.shop_group`（`prep` / `align` / `rules` 三处）。
- **Minor #19**：`snapshot.save_backup` 同秒同商品重名时追加 `-1`、`-2`… 序号，不再覆盖前一份备份。
- **Minor #20**：`BaseRepo._json_cmd` 统一 `@file`（不再有 inline/长度阈值分支），调用后清理文件与空目录；`subprocess` 超时 120s 保持。载荷目录实机验证后改为系统 Temp（`~/.doudian-listing-connector` 不在 lark-cli 白名单，会报 invalid_argument）。
- **实机执行中追加修复（2026-12-22）**：
  - 载荷目录迁到系统 Temp，并在 `LarkRunner` 错误中提取 lark-cli JSON 的 `error.message`（原 300 字截断看不到根因）。
  - `BaseRepo` 新增 `batch_create` / `batch_update`（每片 ≤200）与 `upsert_many`（业务键索引 + 差异比较，未变化不写）；`store_rules.write_snapshot` 全部改用 `upsert_many`。段 0 从「299.73s 超时失败（临时 token 过期）」降为「40.35s 成功；幂等重跑 26.18s」。
- **B 级 SKU 接口核对（官方文档 2026-12-22）**：
  - `POST /sku/editPrice`：请求参数 `sku_id` + `price`（分，必填）→ 与现配置一致。
  - `POST /sku/syncStock`：官方库存接口（**不存在 `/sku/editStock`**）；参数 `sku_id` + `stock_num`（必填），`incremental` 默认 `false` 即全量覆盖，增量时必传 `idempotent_id` → 配置 `sku_stock` 改为 `/sku/syncStock`；absolute 模式载荷 `{sku_id, stock_num}` 合法，delta 模式载荷已含 `incremental: true` + `idempotent_id`。
  - `POST /sku/editCode`：请求参数 `sku_id` + `code` → 与现配置一致。

## 3. 测试

- 全量：`python -m pytest tests -q` → **130 passed**（本机用 `D:\Program Files\anaconda3\python.exe`，Python 3.12.7，pytest 9.1.1；默认 PATH 上的 python 无 pytest）。
- 回归补充：`tests/test_review_fixes.py`（14 条 reviewer 修复回归）、`tests/test_continue_fixes.py`（12 条本轮回归）、`tests/test_followup_features.py`（13 条：多选按含量降序、段 0 指纹快路径/`--force`/`--timing`、段 3 五款分批与进度日志、跨命令子命令拆分/子命令失败中止、Base token 过期 hold/abort、Timer 静默、`prep` 空文本 None 比较等）、`tests/common/test_base_repo.py`（新增 `@file` 载荷、`upsert_many` 分批/幂等/重复键、空值等价、token 过期读重试 1 次/写不重试先回读 4 条）。
- 覆盖模块：`tests/common`、`tests/align`、`tests/rules`、`tests/prep`、`tests/draft`、`tests/test_e2e.py`、`tests/test_review_fixes.py`、`tests/test_continue_fixes.py`、`tests/test_followup_features.py`。

## 4. 实机执行记录（2026-12-22）

实机只读核对：

- `doudian-open-cli auth status --output json`：`ok=true`，`kind=authorized`，到期 `2026-12-24T14:18:11Z`。
- `python -m scripts.rules.cli ... --no-write`：缓存命中，指纹 `sha256:a5860f6a185bbc808afeb81abed8061c6552a211c9e90b6141d8ed776edd066a`。
- `python -m scripts.align.cli --product reczz28hxl2fsan3 --dry-run`（段 1 之前）：`hold / missing_version`。

实机写执行（用户确认「执行」后）：

| 步骤 | 命令 | 结果 | 耗时 |
|---|---|---|---|
| 段 0 第 1 次 | `rules.cli --category 1000003351 --path "服装 > 女装 > 卫衣"` | 失败：lark-cli 拒绝 `@file`（载荷目录不在白名单） | 10.83s |
| 段 0 第 2 次（优化前） | 同上 | 失败：299.73s 后 `temporary token expired`；部分写入 6 字段 + 76 选项 | 299.73s |
| 段 0 第 3 次（批量化后） | 同上 | 成功：`platform_fields 33 / platform_options 1029 / field_rules 6 / rule_candidates 2 / rule_gaps 2 / observations 33`，`skipped_columns []` | 40.35s |
| 段 0 幂等重跑 | 同上 | 成功、结果一致（未产生重复行，Base 实查 33/1029/6/2/2/33） | 26.18s |
| 段 1 | `prep.cli --ensure-fields --product reczz28hxl2fsan3` | 成功：4 个字段均为 `created`；`资料版本号=1`；`必填 2｜已就绪 2｜缺 0；可选 23｜已填 22`；warnings 空 | 21.24s |
| 段 3 演练 | `align.cli --product reczz28hxl2fsan3 --dry-run` | 成功：`action=write`，`ops=["format_new"]`，`blocked=[]`，`warnings=[]` | 9.45s |
| 计划明细只读探针 | 复算 plan 打印差异 | `plan_hash=342db36794b54671`；仅 `format_new` 的 784（里料材质）顺序差异；SKU 价格/库存/编码、标题组、运费、时效均 unchanged；载荷 3014 字节（23 个 pid 合并） | 5.66s |

一次完整执行流程的异常/耗时分析与优化意见见 `docs/实机执行观察-20261222.md`，原始输出在 `docs/run-logs/`。

### 4.1 第二轮实机验证（用户拍板 4 项后续需求 + 实机写段 3）

| 步骤 | 命令 | 结果 | 耗时 |
|---|---|---|---|
| 段 0 带 `--timing` | `rules.cli --category 1000003351 --path "服装 > 女装 > 卫衣" --timing` | 成功，写库并生成快路径状态文件；`lark_cli 18` 次（field-list 6、record-list 11、record-batch-update 1）；`store.platform_options 10.16s` 最长；`observations` 33 条全部 update（`单位` 字段 `""` vs Base 读回 `None`） | 30.36s |
| 段 0 快路径命中 | 同上（无 `--force`） | 成功：`store.skipped=true, reason=fingerprint_unchanged`，仅调用 `doudian_cli:auth_status 1`；stderr `[段0] 快照指纹未变（…），跳过写库（上次落库 …）` | **0.56s** |
| 段 0 `--force`（修 `_same_value` 后） | 同上 + `--force --timing` | 成功：6 张表全部 `新增 0，更新 0`（`lark_cli 17` 次、0 写调用）；`observations` 4.16s→1.55s | 25.57s |
| 段 1 带 `--timing` 第 1 次 | `prep.cli --product reczz28hxl2fsan3 --ensure-fields --timing` | 成功但暴露误判：`changed=true, version 1→2`（`阻塞原因` 空文本 `""` vs Base 读回 `None` 不相等 → 误 bump） | 8.23s |
| 段 1 修复后重跑 | 同上 | 成功：`changed=false, version=2`，零写调用（`lark_cli 3` 次，全部只读） | 6.48s |
| 段 3 dry-run 带 `--timing` | `align.cli --product reczz28hxl2fsan3 --dry-run --timing` | 成功：`action=write, ops=["format_new"]`；`batches=[{index:1,count:1,products:1,elapsed_sec:5.661,status:done}]`；stderr `[段3] 批次 1/1 开始/完成` | 8.15s |
| **段 3 实写** | `align.cli --product reczz28hxl2fsan3 --timing` | 成功：`status=已对齐, ops_applied=1, ops=["format_new"]`；`/product/editV2` 1 次（`commit:false`）+ 回读断言通过；写 `草稿实验流水`（流水键 `b9e149271d12fd8c`，状态 `已存草稿`，`技术证据.verified=true, ops=1`，`核对结果JSON.diffs=[]`）并回写 `商品资料.字段差异摘要="已对齐 1 项；无差异 15 项"` | 15.30s |
| 段 3 写后复核 | `align.cli --product reczz28hxl2fsan3 --dry-run --timing` | 成功：`ops=[]`（无剩余差异）；只读探针 `plan_hash=4f53cda18c2baa0c`，`unchanged` 含全部 SKU、标题组、运费、时效与 23 个 format_new pid | 7.19s |

### 4.2 第三轮实现（跨命令自动拆分、token 过期重试、无差异 action=none）

- **跨命令自动拆分**（`scripts/align/cli.py`）：真实 CLI 选中商品数 > `align_batch_size`（5）时，按批生成独立子命令 `python -m scripts.align.cli --product <rid>... [--dry-run] [--timing] --no-dispatch`（`cwd` 项目根，超时 `align_chunk_timeout_sec=290s`），逐个子进程执行并汇总 `products`/`batches`/`auth`/`timing.children`；父进程 `timing.calls` 累加子命令调用数；子命令失败（auth/abort/非 JSON/超时）立即停止后续子命令，剩余款标 `aborted`；单批 ≤5 或测试注入 cli/repo 时保持进程内 5 款分批（不派生子命令）。`--no-dispatch` 为隐藏参数供子命令使用。
- **临时 token 过期策略**（`scripts/common/base_repo.py`）：
  - `LarkRunner` 识别 `temporary token expired` 等标记抛 `TokenExpiredError`。
  - 读命令（`+record-list`/`+field-list`）：自动重试 1 次（计数 `lark_cli_retry`、`lark_token_expired`），仍失败再抛。
  - 写命令（`+record-batch-create`/`+record-batch-update`/`+field-create`）：不自动重试；捕获 `TokenExpiredError` 后先回读核对（创建按字段匹配、更新按字段比对、建字段按名称），确认已生效则记 `lark_write_readback_ok` 并返回成功（创建回读返回 record_id）；未生效记 `lark_write_readback_miss` 并抛 `TokenExpiredError`。
  - 段 3 捕获 `TokenExpiredError`：写阶段已进入 `apply_plan` 的款记 `action="write", status="保存未知"`，读阶段记 `action="hold", code="base_token_expired"`；立即中止后续款标 `aborted/base_token_expired`，返回 `ok=false, error_code=base_token_expired`（退出码 1，幂等重跑可恢复）。
- **无差异 `action` 语义**：计划 `ops=[]` 时 `action="none"`（dry-run 与实写一致），实写 `status="无差异", ops_applied=0`；每个计划结果附 16 位 `plan_hash`。
- 实机复核（2026-12-22）：`align.cli --product reczz28hxl2fsan3 --dry-run --timing` 返回 `action="none", ops=[], plan_hash="4f53cda18c2baa0c"`（8.09s）；带 `--no-dispatch` 子命令模式实跑成功（无 timing 标志 5.75s 批次耗时）。
- 真实多商品子命令拆分、真实 token 过期重试与写读回均尚未在实机触发（当前 Base 仅 1 款且 token 未过期），由单测覆盖（12 款 5/5/2 拆分、子命令失败中止、读重试/写读回生效与未生效）。

## 5. 待完成 / 未验证事项

### 5.1 实机写验收（均需用户逐条确认后执行）

1. ~~段 0 落库~~ → **已完成**（可幂等重跑；指纹未变自动跳过）。
2. ~~段 1 补字段与就绪度~~ → **已完成**（`资料版本号=2`、4 个字段已建；重跑无误 bump）。
3. ~~只读 `align --dry-run`~~ → **已完成**，结果为 `ops=["format_new"]`、`blocked=[]`。
4. 段 2 回写：现有 `草稿ID=3860049392476226009` 已在 Base，若仅核对可只跑只读 `ticket --product reczz28hxl2fsan3`；若要补素材 URL 则需人工确认后执行 `writeback`。
5. ~~待用户确认后执行 — 段 3 实写~~ → **已完成（2026-12-22）**：`POST /product/editV2`（`commit:false`）写入 `product_format_new`，仅 pid=784「里料材质」顺序由草稿 `[涤纶, 聚氨酯弹性纤维（氨纶）, 棉]` 对齐为 `[棉, 涤纶, 聚氨酯弹性纤维（氨纶）]`（按成分含量 65/30/5 降序）；4 个 SKU、标题组、图片、运费、时效、尺码模板未变；写后回读断言通过。
6. ~~验收真实草稿写后回读~~ → **已完成**：写后 `dry-run` 得 `ops=[]`，流水 `diffs=[]`、`verified=true`，商品资料 `字段差异摘要="已对齐 1 项；无差异 15 项"`。

### 5.2 连接器形态说明（重要）

- 用户提及豆包「抖店商品」连接器；当前会话无该 MCP 连接器可调用。
- 本实现走本机 `doudian-open-cli`（商家授权模式）经 Python 脚本调用；若后续要求必须通过豆包「抖店商品」连接器，需要另行适配/替换 I/O 层。

### 5.3 计划/评审遗留

- **Known limitation（Ruling #8）**：`counts.format_new` 按 pid 去重、verify 仅核对 changed pids；若平台在目标未变化时删除未 changed pid 内条目，不会被计数减少检测拦截。原因：与计划 test_flow 的「784 三个选项合法改为一个仍视为成功」语义冲突。
- ~~Minor #17–#20~~ → 已全部修复（见 §2）。
- **B 级待实机核对**：SKU 写接口三件套的路径与字段名已对照官方文档（库存接口改为 `/sku/syncStock`）；本轮段 3 实写时 SKU 均为 unchanged，**真实 SKU 写调用仍未触发**（`/sku/editPrice`、`/sku/syncStock`、`/sku/editCode` 待后续款式有差异时验收）。
- ~~784 多选顺序误报~~ → 已按用户拍板改为「多选属性默认按含量从高到低排序」（`scripts/align/target.py` 新增 `_composition_pcts` / `_order_multi_select`，根据同款 `<属性名>成分/含量` 解析百分比稳定降序；无成分事实或选项无对应含量则保持原顺序），不做无序比较。
- 段 0 快路径状态文件：`~/.doudian-listing-connector/rules-store-state.json`（按 `组:类目` 记录指纹/版本/上次落库时间）；`--force` 强制重写；平台选项字典仍全量入库（缓存一天，供不同款读取映射）。
- 段 3 多商品批量：`align_batch_size`（默认 5）分批，输出 `batches` 数组与 `[段3] 批次 i/n 开始/完成` 进度日志；`--timing` 在段 0/1/3 均输出 `timing` 字典与 stderr JSON 行。
- 空值等价修复：Base 空文本读回为 `None` —— `_same_value`（`upsert_many`）与 `prep.cli._same_text_or_value` 均把 `None`/`""` 视为相同，避免段 0 `observations` 无谓全量 update、段 1 空 `阻塞原因` 每次重跑误 bump 版本号。
- 观察项（已处理）：段 3 `ops=[]` 时 `action` 已改为 `"none"` 并附 `plan_hash`（实机 dry-run 已验证）；跨命令自动拆分与 token 过期重试已实现（见 §4.2）；长批量命令仍建议带 `--timing` 观察分段耗时。

## 6. 建议下一步

1. 段 3 已实写并对齐，当前无需重写；后续有商品字段变化时再跑 `align.cli --product <rid>`（建议带 `--timing` 观察分段耗时）。多商品（>5 款）会自动跨命令拆分为每批 5 款的独立子命令；若需单进程内处理可传隐藏参数 `--no-dispatch`（仅排障用）。
2. 如希望进一步压缩段 0 耗时：`platform_options` 1029 条约 10s 为最大头（无法靠快路径跳过首次/`--force`），可评估把选项差异比较结果缓存到本地并只拉取变更，或接受当前「指纹未变即 0.56s」的快路径。
3. 真实验收 SKU 写接口（`/sku/editPrice`、`/sku/syncStock`、`/sku/editCode`）：找一个价格/库存/编码与草稿有差异的测试草稿执行段 3 实写并回读。
4. 真实验收跨命令拆分与 token 过期分支：有 ≥6 款商品时可跑 `align.cli --product ... --dry-run --timing` 观察 `子命令 i/n` 日志与 `timing.children`；真实 token 过期场景罕见，已由单测覆盖（读重试 1 次、写不重试先回读）。
5. 每次写后核对 Base 流水 `草稿实验流水` 状态（`已存草稿 / 已存有差异 / 保存未知 / 阻塞`）与商品资料 `草稿状态`、`字段差异摘要`。
6. 文档口径：`SKILL.md` / `README.md` 已补 `--timing`、`--force`、段 0 快路径、段 3 五款分批/跨命令拆分、token 过期策略、无差异 `action=none` 与多选按含量降序说明。