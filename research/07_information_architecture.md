# 07 信息架构

> Phase 3 交付物｜设计日期：2026-11-22
> 设计约束（来自 Phase 0-2）：① 与现有资产兼容、演进不推倒（任务书工程验收）；② 按用户任务组织导航、按工程模块组织内部（任务书 §6.1）；③ 自动化限于确定性脚本（用户确认⑤）；④ 无新依赖、文件体系不变（Phase 1 结论）；⑤ Discover 降级 P1、Labs 瘦身（Phase 2 证据）。

---

## 1. 导航树

```mermaid
graph TB
    ROOT[投资决策工作台<br/>单一 HTML 入口 · 现单文件架构延续]

    ROOT --> TODAY[0 · Today 今日]
    ROOT --> INST[1 · 标的 · 歌尔股份<br/>现有四页整体迁移保留]
    ROOT --> DEC[2 · Decisions 决策]
    ROOT --> JRN[3 · Journal 复盘]
    ROOT --> LABS[4 · Labs 系统]

    INST --> P1[五层流程<br/>+策略切换（现状）]
    INST --> P2[多 Agent 分析（现状）]
    INST --> P3[多周期买卖点<br/>+30min（现状）]
    INST --> P4[大盘分析（现状）]

    TODAY --> C1[市场环境卡<br/>状态+vs昨日变化]
    TODAY --> C2[持仓聚焦卡<br/>浮盈亏/红线距离/下一触发]
    TODAY --> C3[触发警报卡<br/>今日收盘 vs C1-C6 比对结果]
    TODAY --> C4[待办卡<br/>时间档到期/数据过期/分析积压]

    DEC --> D1[当前裁决卡]
    DEC --> D2[计划列表<br/>版本+status 生命周期]
    DEC --> D3[触发阶梯表<br/>C1-C6/T1/E1 实时状态]
    DEC --> D4[批准与变更留痕]

    JRN --> J1[决策结算记录<br/>append-only]
    JRN --> J2[交易记录<br/>来自流水/]
    JRN --> J3[复盘报告]
    JRN --> J4[改进规则]

    LABS --> L1[Strategy Lab<br/>策略 status+回测入口]
    LABS --> L2[数据质量<br/>源新鲜度+断言结果]
    LABS --> L3[Agent Runs<br/>运行记录]
    LABS --> L4[设置与文档<br/>协议/配置链接]

    DSC[5 · Discover<br/>自选覆盖+机会队列<br/>P1 · V2 前不出现] -.-> ROOT
```

**与现状的映射（兼容性设计）**【推断】：
- `goertek_5layer.html` 四页 = 新 IA 的"标的·歌尔股份"节点，**页面本身不动**，仅导航入口改挂；
- 新增 Today / Decisions / Journal / Labs 四个节点，数据全部来自**既有文件**（执行口径.json、decision 触发比对结果、agent.json、流水、mtf_state、策略 status），无新数据源；
- 沿用单文件 HTML + rebuild 注入模式（@@DATA@@ 机制不变）。

## 2. 页面职责与主要组件

### 2.0 Today（新，MVP）
| 项 | 设计 |
|---|---|
| 职责 | 30 秒了解状态、3 分钟明确今天做什么（任务书 §5.1）；**变化与风险优先，不堆指标** |
| 数据源 | 每日脚本产出 `system/data/today/YYYY-MM-DD.json`（新增）：收盘比对结果 + pnl 重算 + 时间档状态 + 数据新鲜度 |
| 组件 | ① 市场环境卡（state label + vs 上次变化一句话）② 持仓聚焦卡（pnl/仓位/红线距离进度条）③ **触发警报卡（核心新增：命中=红色、逼近<1.5ATR=琥珀、安全=灰）** ④ 待办卡（T1/E1 倒计时、数据过期清单） |
| 降级 | 脚本未跑 → 显示最后可用日期 + "今日未刷新"（沿用现有 stale 标记纪律） |

### 2.1 标的（现状迁移，零改动）
四页维持现状（五层/多Agent/多周期/大盘）；唯一改动 = 导航入口归组。多标的落地时（V2）整节点复制。

### 2.2 Decisions（新，MVP 只做 D1+D3）
| 项 | 设计 |
|---|---|
| 职责 | 承载任务书 S5 决策生命周期；让"当前该执行什么"有唯一答案 |
| 数据源 | 执行口径.json decision/exit + execution.py window_state/phase_states + **新增** 价格比对结果 |
| 组件 | D1 当前裁决卡（action/target/window 状态徽章）；D2 计划列表（每份 md 一个 status 字段：Draft/Active/Triggered/Executed/Invalidated/Completed/Reviewed + 版本号，与 decision.decided_at 关联）——**D2 列表 V1 完整化**；D3 触发阶梯表（六档触发位 × 现价 → 状态列：PASSED/ARMED/NEAR/WATCH）；D4 变更留痕（history + user_override） |
| 关键交互 | 触发位点击展开"触发规则原文 + 依据"（Progressive Disclosure 三级，任务书 §6.7） |

### 2.3 Journal（新，V1）
| 项 | 设计 |
|---|---|
| 职责 | 决策结算与复盘的制度化落点（S7）；append-only，事后不可改写 |
| 数据源 | **新增** `trading/position_mgmt/decision_ledger.md`（append-only 结算账本）+ 流水导入产物 + 复盘报告 |
| 组件 | J1 结算记录卡（每条：裁决原貌快照→结算期价格路径→结果→归因[数据/分析/执行/纪律/运气]→教训一句）；J2 交易记录（流水 xlsx 解析产物，KPI 按标签聚合——journal 类产品模式，Phase 1 I4）；J3 复盘报告列表；J4 改进规则（"教训→协议/配置修改"的链接记录） |
| 纪律 | AI 只能追加；修改历史 = 违规（任务书 S7 要求） |

### 2.4 Labs（新，分批）
| 组件 | 落地批次 | 内容 |
|---|---|---|
| L2 数据质量 | **MVP** | 数据源新鲜度矩阵（各文件 as_of 一眼可见——直接修复"三处过期数据被引用"痛点）；断言结果（指标边界/NaN） |
| L1 Strategy Lab | V1 | 策略 status（tested/shadow/active/retired）+ 回测报告链接（LEAN 状态机模式） |
| L3 Agent Runs | V1 | 运行记录列表（文件即 trace 模板：task id/输入/截止/结果/失败/干预） |
| L4 设置 | V1 | 协议/配置/模板的只读入口（文档索引，不承载内容） |

### 2.5 Discover（P1/V2，不进 MVP）
自选股数据覆盖 + 静态触发条件 + 机会队列；依赖统一数据层（多标的抽象），与 T9 同批。

## 3. 关键用户流程图

### 流程 1：每日收盘检查（WF-1，确定性）
```
用户（可选 cron）：python3 update.py
  └→ rebuild.py（现状不变）
      └→ 【新增脚本 daily_check.py】收盘价 vs ladder/红线比对
         → pnl 重算回写 → T1/E1 过期判定 → 新鲜度断言
         → 写 today/YYYY-MM-DD.json → 看板 Today 页
  └→ EXIT_CODE 0 + 无【数据缺失】= 成功（沿用现有判据）
命中触发位 → Today 红色警报卡 + 可选企业微信推送（现有 smart_notifier 复用，V1）
```

### 流程 2：决策流（WF-2）
```
"多Agent分析XX" → 多 Agent 5 阶段（现状）→ phase-* 落盘（现状）
  → 【新增】运行记录文件（agent_runs/，文件即 trace）
  → 【新增命令】python3 update.py --决策 <裁决摘要|文件>
      校验（结构+MAST 自检+与现口径 diff 预览）→ 用户确认 → 备份+history 留痕 → 落 decision
  → agent.json 同步（现状 S2-S5）→ 计划 md status=Active → 重建
```

### 流程 3：结算复盘流（WF-3）
```
触发：decision 到期 / 用户说"复盘"
  → 读取计划原貌 + 流水 + 价格序列 → 差异计算（脚本）
  → AI 归因草稿（五类 taxonomy）→ 用户确认
  → append 到 decision_ledger.md + status=Reviewed → Journal 页
```

## 4. MVP / 后续阶段 / 不做清单

### MVP（P0）——闭环带最小版
| # | 项 | 来源 | 复杂度 |
|---|---|---|---|
| 1 | pnl 随重建自动刷新 | 05 排序 #3（15.0） | 低 |
| 2 | daily_check.py 价格触发比对 + Today 触发警报卡 | #1（13.3） | 中 |
| 3 | update.py --decision 受控更新命令 | #2（7.5） | 中 |
| 4 | Today 最小页（环境/持仓/警报/待办四卡） | Journey 断点 3 | 中 |
| 5 | 计划 md status 字段 + 与 decision 关联 | #7（3.5） | 低 |
| 6 | Labs·数据质量矩阵（文件 as_of 一览） | 痛点 3 | 低 |

**MVP 验收**：任何一天打开工作台，能回答"持仓什么状态/今天有没有触发/裁决是否有效/数据是否新鲜"四问；触发位被收盘价命中当日必见警报。

### V1（决策闭环补全）
决策记忆结算（decision_ledger）+ Journal 页 + diff 视图强化 + Agent Runs 模板 + 协议分层（入口/流程/参考）+ 数据质量断言 + 推送复用。

### V2（多标的扩展）
统一数据层 provider 抽象（T9）+ 标的节点复制 + 自选覆盖与静态触发 + Discover + Strategy Lab 完整状态机 + MTL/深度分析二选一收尾（用户确认⑥）。

### 明确不做
见 `06_product_definition.md` §4 十条（自动下单/数据库化/引入框架/目标管理/全市场 Scanner/短线模式/社区/流水线自动化/机构级统计/AI 算指标）。

## 5. 兼容与迁移要点（详案在 Phase 4）

- 新增文件仅三类：`system/scripts/daily_check.py`、`system/data/today/`、`trading/position_mgmt/decision_ledger.md` + 计划 md 加 status 字段——不动现有口径 schema（只增不改）；
- 看板 template.html 追加节点页，现有四页组件零改动；
- 所有裁决写入走新命令，与 update.py --持仓 同级纪律（备份+history+校验）；
- 回滚路径：新增文件删除即回滚，口径变更靠既有备份目录恢复【推断：迁移风险低，因全程增量】。
