# doudian-listing-connector（安歌服饰抖店全自动上架 · 连接器版）

用本机 `doudian-open-cli`（商家授权模式）+ 飞书 Base 真源，完成「段 0 规则快照 → 段 1 资料就绪度 → 段 2 建草稿工单与回写 → 段 3 连接器对齐草稿」四段流程。

## 节点流转流程图

> 支持 Mermaid 的 Markdown 查看器（VS Code、Typora、GitHub 等）可直接渲染为流程图。

```mermaid
flowchart TD
    START(["开始：抖店上新任务"]) --> AUTH{"dou dian auth status<br/>已授权且未过期？"}
    AUTH -->|否| AUTH_FIX["提示店长执行<br/>doudian-open-cli init --kind authorized<br/>获取授权"] --> AUTH
    AUTH -->|是| BASE{"本地 base_state.json<br/>与 11 张表已就绪？"}
    BASE -->|否| BOOT["base_bootstrap.ensure_base<br/>建 Base → 表 → 关联/公式 → 视图 → 仪表盘 → 自动化<br/>分步落盘，可续跑"]
    BOOT --> S0
    BASE -->|是| S0["段 0 规则快照<br/>scripts.rules.cli --category ..."]
    S0 --> FP{"快照指纹未变？"}
    FP -->|是：跳过写库| S1
    FP -->|否：--force 或首次| W0["写 6 张字典表<br/>平台字段 / 平台选项 / 字段填写规则<br/>规则候选 / 规则缺口补料 / 现场字段观察"] --> S1
    S1["段 1 补字段与预校验<br/>scripts.prep.cli --ensure-fields<br/>scripts.prep.cli --product ..."] --> READY{"商品资料就绪？"}
    READY -->|否| FILL["回写缺项数 / 阻塞原因<br/>补款字段表、SKU明细与素材信息"] --> S1
    READY -->|是| TICKET["段 2 建草稿工单<br/>scripts.draft.ticket --product ..."]
    TICKET --> BROWSER["抖店建品页：上传素材 → 核对覆盖 → 清场<br/>只点「保存草稿」，记录草稿ID"]
    BROWSER --> WB["段 2 回写<br/>scripts.draft.writeback --draft-id ...<br/>写草稿ID / 状态 / 版本号 / 流水"]
    WB --> DRY["段 3 演练（只读）<br/>scripts.align.cli --product ... --dry-run"]
    DRY --> NONE{"ops 为空？"}
    NONE -->|是：action=none| ARCHIVE
    NONE -->|否| CONFIRM{"用户确认 diff？"}
    CONFIRM -->|否，回看结果| DRY
    CONFIRM -->|是| ALIGN["段 3 对齐（写，commit:false）<br/>≤5 款直接执行；>5 款自动分批 --no-dispatch"]
    ALIGN --> LOG["回读断言 + 写草稿实验流水<br/>已存草稿 / 已存有差异 / 保存未知 / 阻塞"]
    LOG --> ARCHIVE["商品资料勾选「归档」<br/>自动化填写「归档日期」"]
    ARCHIVE --> END(["结束"])
```

## 与另外两版的分工

- `doudian-listing-playwright`：浏览器自动化版，负责在抖店页面里真正点「上传素材 / 确认生成 / 保存草稿」。本技能段 2 的浏览器操作**统一使用 Ego Browser（`ego-browser` 技能）**，不使用豆包内置浏览器或其他自动化工具。
- `doudian-listing-api`：原生开放平台 API 版，提供规则读取与实测口径。
- 本技能（连接器版）：只封装本机 `doudian-open-cli` 的授权会话与返回信封，负责规则快照落库、Base 就绪度预校验、段 2 工单与草稿ID回写、段 3 对已有草稿做 `commit:false` 字段对齐与回读断言。**不删草稿、不碰已上架、不提交审核、不发布上架。**

## 目录结构

```
SKILL.md                 技能入口（红线 / 授权 / 命令清单 / 浏览器要点 / 失败语义）
README.md                本文件
resources/config/
  connector.json         10 个接口端点、SKU 字段名、默认店铺、缓存/限流参数（不含部署 ID）
  base_schema.json       Base 结构唯一声明：11 张表/字段/关联/公式/视图/仪表盘/归档自动化
  mapping.json           清场字段、Base 事实→字段映射、SKU 列名、4 个新增字段、785 计量模板
scripts/
  common/                cli_io（JSON 出口与退出码）、config、base_bootstrap（首次运行自建 Base）、doudian_cli（授权封装+脱敏）、base_repo（lark-cli 读写）
  rules/                 fetch（拉取+归一化+指纹）、cache（同日缓存/≤3天回退）、store_rules（6 表幂等）、cli
  prep/                  catalog_fields（补 4 字段+版本号）、readiness（就绪度+写入格式预校验）、cli
  draft/                 ticket（建草稿工单 + --images-dir/--job-out 单向生成浏览器 job）、writeback（草稿ID/版本号/material_urls 回写）、ego_helpers.mjs（Ego Browser 控件脚本帮手与断点）
  align/                 guard（准入矩阵）、snapshot、facts、target、plan、payload、apply、cli
tests/                   pytest 全套（含 FakeCli/FakeRepo 与实测形态样本，离线可跑）
docs/                    方案设计文档与开发计划
```

## 环境要求

- Python 3.12（仅标准库 + pytest）
- `lark-cli` 已登录并可使用 `--as user` 访问 Base
- `doudian-open-cli` 已 `authorized` 授权且未过期（`doudian-open-cli auth status --output json`）
- `ego-browser` 可用且已登录对应抖店后台；段 2 操作前端先运行 `ego-browser skill` 阅读用法

## Base：11 张表（2026-12-22 重构，连接器版专用）

当前部署 Base：**抖店上新·连接器版**（`Wn0QbZkWdaHiu8so79rc42wanmd`，https://lgl15jq57c.feishu.cn/base/Wn0QbZkWdaHiu8so79rc42wanmd ），完整设计与字段用途见 `docs/连接器版Base设计-20261222.md`。

- **首次运行自动建 Base**：结构声明在 `resources/config/base_schema.json`，部署 ID 存 `~/.doudian-listing-connector/base_state.json`；状态缺失时任一 CLI 会自动按 schema 建 Base / 表 / 关联 / 公式 / 视图 / 仪表盘 / 自动化，分步落盘可续跑。手动入口：`python -m scripts.common.base_bootstrap`（`--check` 只检查）。
- 业务表 5 张：`商品资料`（15 列，含 `目标店铺`/`规则快照指纹`/`资料版本号`/`运费模板ID`、`批次` 关联及归档字段 `归档`/`归档日期`）、`款字段表`（6 列，含公式列 `款式键`）、`SKU明细`（4 列）、`草稿实验流水`（11 列，含只读 `创建时间`）、`批次表`（2 列）
- 段 0 字典表 6 张：`平台字段字典`、`平台选项字典`、`字段填写规则`、`规则候选`、`规则缺口补料`、`现场字段观察`
- 视图：商品资料 `商品台账` / `待补资料` / 上新进度（看板）/ `按批次汇总`；款字段表 `字段明细` / `按款式筛选`；仪表盘 `上新总览`（指标卡 + 状态分布 + 商品台账）
- 自动化：Workflow「勾选归档自动填归档日期」（`wkfCll2asIQFD7EU`）——勾选商品资料 `归档` 后自动把 `归档日期` 写为当天，日期仍可手动修改
- 旧版遗留表 `素材原件`、`部署信息` 及图片工作流中间列已从配置中移除；旧 Base「抖店上新资料准备」保留未动。

## 运行与测试

```bash
python -m pytest tests -q
python -m scripts.prep.cli --ensure-fields
python -m scripts.rules.cli --category 1000003351 --path "服装 > 女装 > 卫衣" [--force] [--timing]
python -m scripts.align.cli --product <rid|款式键|草稿ID> --dry-run [--timing]
python -m scripts.align.cli --product <rid|款式键|草稿ID> [--timing]
```

- 段 0 支持「快照指纹未变即跳过写库」快路径（状态文件 `~/.doudian-listing-connector/rules-store-state.json`）；`--force` 强制重写；平台选项字典全量入库。
- 段 0/1/3 支持 `--timing`（stderr JSON 行 + stdout `timing` 字段：阶段耗时与 `lark_cli`/`doudian_cli` 调用计数）；段 0 输出分表分批进度，段 3 多商品按 `align_batch_size`（默认 5 款）分批并输出 `batches`。
- 多选属性目标值默认按同款 `<属性名>成分/含量` 由高到低排序（无成分事实保持原顺序）。
- 段 3 跨命令自动拆分：真实 CLI 选中商品数 > `align_batch_size`（5）时每批用独立子命令执行（`--no-dispatch`，超时 `align_chunk_timeout_sec=290s`），汇总 `batches` 与 `timing.children`；某子命令失败即停后续并标 `aborted`。
- 临时 token 过期：读命令（`+record-list`/`+field-list`）自动重试 1 次；写命令不自动重试，先读回核对是否已生效（已生效继续；未生效应报 `TokenExpiredError`，段 3 标 `保存未知`/`hold base_token_expired` 并中止后续款）。计数见 `timing.calls`（`lark_cli_retry`、`lark_token_expired`、`lark_write_token_expired`、`lark_write_readback_ok/miss`）。
- 段 3 无差异（`ops=[]` 且无 `sku:*`/`specs:extra`/`clear:*` 硬阻塞）返回 `action="none"` 并带 `plan_hash`；实写返回 `status="无差异"`、`ops_applied=0`。存在硬阻塞且无写入项时返回 `action="hold"`、`code="plan_blocked"`。
- **段 2 以工单 job 为唯一执行文件**：`python -m scripts.draft.ticket --product <rid> --images-dir <本地素材目录> --job-out <job.json>`；浏览器只做最小建草稿（标题/类目、颜色与尺码精确、清空 8 个清场字段、清空并重填尺码表身高体重、保存草稿）；品牌/非清场属性/发货/运费/SKU 价库存编码由段 3 连接器对齐。
- **段 3 硬阻塞**：草稿多出/缺少规格组合（`specs:extra` / `sku:*`）、清场字段 AI 残留非空（`clear:<pid>`）会阻塞并提示段 2 浏览器修正；连接器不增删规格/SKU、不改尺码模板内容、不写不删清场字段。
- Ego Browser 本轮实测控件点（`[attr-field-id]`、品牌搜索、树形多选搜索、+新建自定义属性、AI 类目异步禁用按钮、规格 cascader）与断点方式已写入 `SKILL.md` 与 `scripts/draft/ego_helpers.mjs`。

## 已知待实机核对项与遗留业务项

- SKU 写接口路径与字段名已按抖店开放平台官方文档核对（集中在 `resources/config/connector.json`，若平台变更只改配置不改代码）：价格 `/sku/editPrice`（`sku_id` + `price`）、库存 `/sku/syncStock`（`sku_id` + `stock_num`，全量更新；官方无 `/sku/editStock`）、编码 `/sku/editCode`（`sku_id` + `code`）。段 3 实写（2026-12-22）已验证 `format_new` 对齐与回读断言；SKU 三项因本次无差异尚未触发真实调用，待后续验收。
- 多店规则缓存分组：`default_shop` 之外的店铺按 `config.shops`（`{"店名": "分组"}`）取分组；未配置时按店名隔离，不再共用默认分组。
- 真实售价与可售库存由业务提供；Base 占位 `99999` / `0` 不会自动当作真实值。
- 段 2 浏览器建草稿仍是人工/半自动环节（约 10 分钟/款）；本轮已验证最小建草稿拆分、真实工单 job 生成（清场 8 项、`适用年龄=18岁以上` 标记 custom、里料材质解析为数组、4 SKU、主图 3/详情 13 本地图扫描），尚未完成新建同款草稿的浏览器收尾与段 3 实写复验。
- 旧草稿去留（Q19/Q21）、逐码不同身高（需模板侧方案）、10 件小批量与第二家店验证留待后续业务确认。
