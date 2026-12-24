---
name: doudian-listing-connector
description: 安歌服饰抖店全自动上架（连接器版）。用本机 doudian-open-cli 商家授权 + 飞书 Base 真源，执行段 0 规则快照、段 1 字段就绪度/预校验、段 2 建草稿工单与草稿ID回写、段 3 连接器数据对齐（commit:false 直写草稿 + 回读断言）。当用户要上新抖店、对齐草稿字段、用连接器写属性/SKU、或检查授权状态时使用。
---

# 抖店全自动上架 · 连接器版

## 红线（任何情况下不得越过）

- 不碰已上架商品：`check_status=3` 一律 `skip`；`status=1` 已下架、`status=2` 回收站一律跳过或人工处理。
- 不删草稿、不删除商品、不调用任何删除类接口（`/product/del`、deleteDraft 等一律不出现且不新增）。
- 不提交审核、不发布、不批量上架：所有连接器写接口固定 `commit:false`，只写草稿。
- 不在 Base、日志、文档、命令行输出中留下 `base_token`、app secret、access token、cookie、verification_url 等敏感值（错误文本已脱敏）。
- `--dry-run` / `--no-write` 只读；标注「写」的命令必须先向用户展示将要变更的 Base 记录或商品 diff，并经逐条人工确认后再执行。
- 不自动 commit / push；不得复制本技能到其他目录。
- 浏览器操作只使用 **Ego Browser**（`ego-browser` 技能），不使用豆包内置浏览器或其他浏览器自动化工具。

## 开工：授权检查（必做）

```bash
doudian-open-cli auth status --output json
```

- 返回 `identity.kind=authorized` 且 `expires_at` 未过期 → 可继续。
- 未授权或过期：提示店长执行 `doudian-open-cli init --kind authorized --no-wait`，把返回的 `verification_url` 原样交给店长本人在飞书/抖店同意；绝不由脚本代点或把 URL 写进 Base。
- 一店一凭据：切店前先 `doudian-open-cli auth logout`，再重新授权。
- 本技能所有 CLI 启动时也会自查 `auth_status`，未授权返回 `error_code=auth_error` 且退出码 3。

## Base 初始化（首次运行自动创建）

- Base 的全部规则写在 `resources/config/base_schema.json`：11 张表（5 业务 + 6 字典）、字段/选项/关联/公式、视图筛选与可见列、仪表盘「上新总览」7 个组件、自动化「勾选归档自动填归档日期」。`connector.json` 不再内嵌 `base_token`/`tables`。
- 部署专属 ID 存本机 `~/.doudian-listing-connector/base_state.json`（base_token / base_url / tables / views / dashboard / blocks / workflow）。
- 首次运行任一会访问 Base 的命令时，若状态文件不存在或表未齐，会自动调用 `scripts.common.base_bootstrap.ensure_base()`：新建 Base「抖店上新·连接器版」→ 建表 → 补关联与公式列 → 建视图并配置筛选/排序/分组/可见列 → 建仪表盘与布局 → 建自动化并启用；每完成一步立即落盘，中途失败可重跑续建，已存在的不重复创建。
- 手动初始化 / 检查状态：
  - `python -m scripts.common.base_bootstrap`（已就绪则直接返回现有 base_token 与表 ID）
  - `python -m scripts.common.base_bootstrap --check`（只检查，不写）
- 换账号或重建 Base：把 `~/.doudian-listing-connector/base_state.json` 改名或删除，再执行上面的初始化命令（或任一 CLI），会按 schema 新建一套 Base。
- **不要随意重置 Base**：`base_state.json` 丢失/重建会得到一套空表（旧草稿 ID 与业务数据不会自动迁回）；确需重建前先备份 `商品资料/款字段表/SKU明细/草稿实验流水`，重建后用备份回填再继续，否则会出现 Base 空表但抖店已有草稿的割裂状态。
- 缓存复用：`rules-cache/` 同日快照直接命中；段 0 写库状态按 `base_token+表ID` 隔离，换 Base 自动失效重写；`prep --ensure-fields` 成功后写本地标记（`~/.doudian-listing-connector/ensure-fields/`），同一 Base 再次运行自动跳过 schema 检查（确需复查加 `--force-ensure-fields`）。
- 修改 Base 结构：改 `base_schema.json` 只影响之后新建的 Base；已建部署不会自动改旧表，需手动同步或重建。

## 段序命令清单（写操作前先展示 diff 并获人工确认）

| 段 | 命令 | 读/写 |
|---|---|---|
| 预处理一条命令（推荐入口） | `python -m scripts.prepare --product <rid\|款式键> [--images-dir <素材目录> --job-out <job.json>] [--material-urls @urls.json] [--ensure-fields] [--timing]` | **单进程**串联 段 0 只读快照（`rules --no-write`）→ 段 1 预校验（按段 1 规则幂等回写：仅语义变化才 bump 版本）→ 段 2 工单 → 段 3 dry-run；同一 `cli/auth` 与一次预读的表缓存（`base_reads` 每表最多读 1 次），约 10s 出齐 `ready/blockers/rules/prep/ticket/align/stage_seconds`；不建草稿、不写抖店、零写接口；`align.ops_detail` 直接用于向用户确认 |
| 段 0 规则快照 | `python -m scripts.rules.cli --category <叶子类目cid> --path "服装 > 女装 > 卫衣" --no-write [--timing]` | 只读，输出版本指纹 |
| 段 0 落库（写） | `python -m scripts.rules.cli --category <cid> --path "<类目路径>" [--force] [--timing]` | 写 6 张字典表，幂等；指纹未变自动跳过写库（状态文件 `~/.doudian-listing-connector/rules-store-state.json`，`--force` 强制重写）；平台选项字典全量入库 |
| 段 1 补字段（写） | `python -m scripts.prep.cli --ensure-fields --product <商品资料rid或款式键> [--force-ensure-fields] [--timing]` | 仅增 4 个字段，不改存量列；同一 Base 成功后本地缓存标记，后续可省略 `--ensure-fields` |
| 段 1 预校验（写） | `python -m scripts.prep.cli --product <rid或款式键> [--set-freight <模板ID>] [--timing]` | 回写缺项数/阻塞原因/版本号（仅语义变化才 bump）；缺省处理全表；全表字段一次读入内存分组 |
| 段 2 工单（只读） | `python -m scripts.draft.ticket --product <rid|款式键> [--material-urls @urls.json] [--images-dir <本地素材目录> --job-out <job.json>]`；批量：`--product <款1> --product <款2> ... [--images-root <素材库根>] --job-out-dir <目录>` | 输出槽位/期望值/清场清单/`attribute_meta`/7 步操作；`--job-out` 生成浏览器唯一执行 job；批量模式一次读表、按 `<root>/<款式键>/03_成图` 扫图并每款写 `<款式键>.json` |
| 段 2 回写（写） | `python -m scripts.draft.writeback --product <rid> --draft-id <纯数字草稿ID> [--material-urls @urls.json]` | 写草稿ID/状态/版本号 + 流水 + material_urls |
| 段 3 演练（只读） | `python -m scripts.align.cli --product <rid|款式键|草稿ID> --dry-run [--timing]` | 输出 `ops`/`ops_detail`/`blocked`/`warnings`，零写调用；`ops_detail` 每条带中文属性名与 `from → to` 及 `summary`，无需再展开 job/plan |
| 段 3 对齐（写） | `python -m scripts.align.cli --product <同上> [--timing]` | 写草稿 + 回读断言 + 写 `草稿实验流水`；多个 `/product/editV2` 字段合并为 **1 次** `editV2` 调用、全部写完后只回读 **1 次** `detail(show_draft=true)` 统一校验（`SKU 价/库存/编码` 仍逐条调 `/sku/*`）；写前做双数据层预检（草稿页版本 vs 平台副本 SKU id）；多商品按 `align_batch_size`（默认 5 款）自动分批输出 `batches` |
| 段 3 批次 | `python -m scripts.align.cli --batch <批次record_id> --dry-run [--timing]`（先演练再实写） | 可重复 `--product` |

- `--timing`：所有阶段在 stderr 输出 `{"timing": {...}}` JSON 行（各阶段耗时、`lark_cli`/`doudian_cli` 子命令调用次数），stdout JSON 增加 `timing` 字段；段 0 另在 stderr 输出分表分批进度日志（`[段0] <表>: 开始/现有…/第 i/n 批完成`），段 3 输出 `[段3] 批次 i/n 开始/完成`。
- 跨命令自动拆分：段 3 真实 CLI 选中商品数 > `align_batch_size`（默认 5）时，自动把每批作为独立子命令执行（`python -m scripts.align.cli --product <rid>... --no-dispatch`，独立进程/独立 token 窗口，子命令超时 `align_chunk_timeout_sec` 默认 290s），汇总 `products`/`batches`/`timing.children`；某个子命令失败（auth/abort/异常）立即停止后续子命令，剩余款标 `aborted`。单款≤5 或进程内注入调用（测试）不分发。
- 临时 token 过期策略（Base/lark-cli）：读写命令自动识别 `temporary token expired`。**读命令**（`+record-list`、`+field-list`）自动重试 1 次（`lark_cli_retry`）；**写命令**（`+record-batch-create`、`+record-batch-update`、`+field-create`）不自动重试，先回读核对写入是否生效（`lark_write_readback_ok` 视为成功继续；`lark_write_readback_miss` 抛 `TokenExpiredError`）。段 3 遇未生效的写：已进入实写阶段记该款 `保存未知`，读阶段记 `hold/base_token_expired`，立即中止后续款并输出 `error_code=base_token_expired`（退出码 1，可幂等重跑；`timing.calls` 含 `lark_token_expired`/`lark_write_token_expired` 等计数）。
- 段 3 无差异：计划 `ops=[]` 且无硬阻塞（`sku:*`/`specs:extra`/`clear:*`）时 `action="none"`（dry-run 与实写一致），实写返回 `status="无差异"`、`ops_applied=0`；所有计划结果均带 16 位 `plan_hash` 便于核对。若有硬阻塞且无写入项，返回 `action="hold"`、`code="plan_blocked"`，不得误报无差异。
- 段 3 硬阻塞：草稿规格组合与 Base 不一致（缺 `sku:*` 或出现 `specs:extra`）、清场字段 AI 残留非空（`clear:<pid>`）时阻塞。连接器**不新增/删除规格/SKU、不修改尺码模板内容、不写不删清场字段**，这些必须由段 2 浏览器修正后重新保存草稿。
- 段 3 双数据层预检：**仅当本次计划含 `sku_price/sku_stock/sku_code`** 时，才再读一次不带 `show_draft` 的 `/product/detail`（平台副本，无 SKU 写入时不额外调用），与草稿页版本比对 `sku_id` 集合：不一致 → `action="hold", code="draft_version_mismatch"`，**不发任何写接口**（流水记 `阻塞`），提示先在草稿页点「保存草稿」让平台副本同步（或在草稿页直接填 SKU 价/编码）后重跑；一致 → 正常写；平台副本读取失败 → 仅 warning 跳过预检。原因：草稿页那套 `sku_id` 调 `/sku/editPrice|syncStock|editCode` 会报 `RPC_FAIL_BATCH_GET_SKU_RELATE_PRODUCT_03`。
- 日常单款推荐先用 `python -m scripts.prepare --product <rid|款式键>` 一条命令看齐段 0~段 3 dry-run（约 10s 内）；需要写字典表（段 0 落库）、段 2 回写、段 3 实写时再单独调用对应命令（实写前仍须展示 `align.ops_detail` 并获确认）。
- 多选属性（`multi_select`）：目标值默认按同款 `<属性名>成分/含量` 的含量从高到低排序（如里料材质 `棉65% 涤纶30% 氨纶5%` → `[棉, 涤纶, 氨纶]`）；无成分事实或选项无法对应含量时保持原顺序；计量多值属性（如面料材质）按既有口径。

段 3 实写前必须先用 `--dry-run` 输出 `ops`（SKU 价/库存/编码 → 标题组 → 图片 → 运费/时效/尺码模板 → 属性 → 属性图）、`ops_detail`（差异明细：属性名/字段名、`from`、`to`、`summary`）与 `blocked` 给用户确认，直接展示 `ops_detail` 即可，不需要另跑解析脚本展开；任何一步不确定就停在只读。

## 段 2 / 段 3 分工（最小浏览器建草稿 + 连接器对齐）

**唯一事实来源**：用 `python -m scripts.draft.ticket --product <rid> --images-dir <素材目录> --job-out <job.json>` 生成 job。不要手写 `job.json`；`job.clear` 为固定 8 项清场，`job.attributes` 已剔除清场字段，`job.attribute_meta` 标明平台选项外需自定义的值，`job.size_rows` 为每码身高/体重区间，`job.skus` 带 `price/stock`。

**段 2 浏览器必须完成（连接器接口做不到的部分）**：
1. 上传素材 → 填工单标题 →「确认信息，继续生成」→ 等 AI 预填 → 核对/手动选择类目 = `category_path`。
2. **规格精确**：颜色分类按 `job.colors`（蓝色）、尺码大小按 `job.sizes` 顺序（XS,S,M,L）修改/增删值；连接器不支持增删规格或新建 SKU。
3. **清空 `job.clear` 8 个清场字段**：流行元素/图案/功能/安全等级/是否加大码/下摆设计/是否含填充物/辅料材质；AI 预填的非空值也必须清掉，连接器不写不删，残留会在段 3 `clear:<pid>` 阻塞。
4. **尺码表**：先清空 AI 估算的衣长/胸围/肩宽/袖长等数值，再按 `job.size_rows` 填每个尺码的身高/体重区间（每码独立区间）；连接器只能写模板 ID，改不了模板内容。
5. 只点「保存草稿」不提交审核、不上架；记下纯数字草稿ID，保存断点，立即执行 `scripts.draft.writeback` 回写 Base。

**段 3 连接器负责（浏览器无需手填，保持 AI 预填/留空均可）**：品牌、标题组、全部非清场属性（货号/面料材质/里料材质/工艺/版型/袖型/衣长/适用年龄等）、发货时效、运费模板、SKU 价格/库存/商家编码、属性图、尺码模板 ID。流程固定先 `align --dry-run` 展示 `ops/blocked`，用户确认后再实写，最后复跑 dry-run 确认 `ops=[]` 且无硬阻塞。

**段 2 浏览器操作要点（Ego Browser）**：
- **浏览器工具（硬性要求）**：段 2 涉及任何抖店页面操作时，必须使用 **Ego Browser** 技能（`skill://ego-browser`）：开始前先运行 `ego-browser skill` 阅读当前版本用法，再通过 `ego-browser nodejs` 脚本（Windows 用 UTF-8 `.mjs` 文件 + `ego-browser nodejs -e "await import('file:///...')"`) 操作；**禁止使用豆包内置浏览器、其他内置浏览工具或 Playwright 等替代**。优先使用用户已登录的站点会话；需要登录、验证码或人工接管时调用 `task.handOff()` 交用户处理，不得猜测凭据。
- **段 2 固定流程（默认单进程一条命令跑完三段）**：`scripts/draft/ego_flow.mjs` 在**同一次** `ego-browser nodejs` 调用里串联 `ego_create.mjs`（打开建品页→上传主图/详情/更多资料→填标题→选类目→确认生成并等 AI 预填完成）→ `ego_fields.mjs`（清 8 个清场字段→颜色/尺码规格→3:4 主图→尺码表身高/体重区间并清空衣长/胸围/肩宽/袖长）→ `ego_save.mjs`（只点保存草稿→草稿箱抓取纯数字草稿ID→落断点），复用同一个 task/page，省掉两次进程启动与重复 useTaskSpace：
  `ego-browser nodejs -e "globalThis.__DD_ARGS={jobPath:'E:/.../job/job.json',space:'dd-<款号>'}; await import('file:///<技能目录>/scripts/draft/ego_flow.mjs')"`
  输出含 `draft_id`、`candidates`、`steps_ms`（create/fields/save/total）及三段各自结果；每一步仍写 `browser-checkpoints/<款号>.json`。续跑/排查时可单独跑三段脚本：`ego_create.mjs`、`ego_fields.mjs`（参数同 flow）、`ego_save.mjs`（`{styleKey:'<款号>',space:'dd-<款号>',jobPath:'...'}`）；flow 也支持 `from:"fields"`（已生成从字段阶段续跑）与 `save:false`（只到字段阶段）。只有脚本报错/页面改版时才退回单步 Ego 脚本排查。
- **条件等待替代固定 sleep**：`scripts/draft/*.mjs` 已无任何 `waitForTimeout` 硬等，全部改为 `waitForFunction` / `waitForSelector` 判条件（含 `ego_helpers.mjs` 的 `clickWhenEnabled` 等按钮非 disabled、`waitUploadsIdle` 先等「上传中」出现再等消失、`waitStable(readFn)` 列表内容连续两次一致、`ensureCategory` 推荐项命中后已选文本变化/弹窗关闭、`typeIntoRect` 等焦点进入输入框且值等于目标、尺码表单元格值回读一致、草稿箱刷新后 ID 列表稳定等）；新脚本不要再写 `waitForTimeout` 硬等结果。
- 抖店建品页 DOM 要点（可复用帮手见 `scripts/draft/ego_helpers.mjs`）：
  - 属性字段容器统一 `[attr-field-id="属性名"]`；普通单选点 `.ecom-g-select-selector`，选项 `.ecom-g-select-item-option`。
  - 品牌是可搜索下拉：点开后向 `.ecom-g-select-selection-search-input` 输入完整名 `ANGE QUYANG`，等后台结果后选精确项。
  - 树形多选（里料材质）：先聚焦字段内 `input` 再用键盘输入关键词过滤虚拟列表，点 `.ecom-g-select-tree-title` 精确项，逐项选择。
  - 自定义值（如 `适用年龄=18岁以上` 平台无内置选项）：输入后点下拉里的「+新建…」按钮（`.styles_newSKU__tOwhj`）→ 填 `input[placeholder="请输入自定义属性"]` → 点 `img[alt="确认"]` → 重新打开下拉选中新值（新建后不会自动选中）。
  - 类目推荐与「确认信息，继续生成」按钮异步出现；类目未选中时按钮 disabled，必须等 AI 推荐或手动选择到工单类目。
  - 规格值是 cascader；删旧值后按 `job.sizes` 顺序逐项添加，避免顺序错乱导致 SKU 映射错位。
- **断点**：每个大步骤后把 `style_key/draft_id/step/uploaded/checkpoint` 写入 `~/.doudian-listing-connector/browser-checkpoints/<款号>.json`（`ego_helpers.mjs` 提供 `loadCheckpoint/saveCheckpoint`）。Ego 任务空间结束后页面变量不保留：已存草稿则带 `product_id` 重新打开 `https://fxg.jinritemai.com/ffa/g/create?product_id=<草稿ID>&entrance=draft`，未存草稿则从上传重做；不能凭记忆继续。
- 节奏：单店日限 ≤50 款，串行错峰执行，失败重试 ≤3 次；单款浏览器三段脚本顺利时约 3–4 分钟（首次/页面改版另计）。

## 失败语义与 Base 回写位置

- `scripts.align.cli`：单款 `ProductFailure`（`阻塞`/`已存有差异`/`保存未知`）只影响该款并继续下一款；`BatchAbort`（`auth_error`/`version_conflict`/`count_reduced`）立即停整批并标记剩余款 `aborted`，`auth_error` 退出码 3，其余 1。
- 段 3 写合并 + 单次回读：`apply._build_steps` 把相邻的 `/product/editV2` 字段操作合并为 1 次 `editV2` 调用（字段冲突才拆开），`/sku/editPrice|syncStock|editCode` 仍逐条调用但不再逐条回读；全部写调用完成后只回读 1 次 `detail(show_draft=true)` 并统一做 `count_reduced` 与 `verify_op`。语义保持不变：写调用业务报错→`阻塞`（回写商品资料）；退出码 124/127 视为结果未知；回读失败→`保存未知`；校验不一致→`已存有差异`；流水 `技术证据` 增记 `write_calls`/`readbacks`。
- 身份与版本：`草稿实验流水` 以 `流水键` 幂等 upsert；段 3 写前落盘备份到 `~/.doudian-listing-connector/backup/<草稿ID>-<时间>.json`；全部 op 通过且 `商品资料.资料版本号` 未变才写 `已存草稿` 与 `字段差异摘要=已对齐 N 项`。
- Base 回写位置：
  - `商品资料`：`目标店铺`、`规则快照指纹`、`资料版本号`、`运费模板ID`（4 个新增字段），以及 `草稿ID`、`草稿状态`、`缺项数`、`阻塞原因`、`字段差异摘要`。
  - `草稿实验流水`：段 2 `已存草稿`（技术证据存 `material_urls`）；段 3 `已存草稿` / `已存有差异` / `保存未知` / `阻塞`（`核对结果JSON`、`技术证据`、`计划Hash`）。
  - 6 张字典表：`平台字段字典`、`平台选项字典`、`字段填写规则`、`规则候选`、`规则缺口补料`、`现场字段观察`（段 0 只写这 6 张）。
- 本地缓存：`~/.doudian-listing-connector/rules-cache/<店铺组>/<cid>.json`（同日复用；网络失败仅允许 ≤3 天旧快照回退并带 warning；授权错误绝不回退）。
- 写入格式：`/product/editV2` 固定 `commit:false`；`product_format_new` 提交为小写键 JSON 字符串（`{property_id: [{value,name,diy_type,measure_info}]}`），提交全量 map；只提交 Base 已填且非清场的属性，不改的存量属性原样保留。
- 卡住时：只读命令（`auth status`、`rules --no-write`、`align --dry-run`）可随时运行；任何写命令先停，向用户展示 diff 并确认。
