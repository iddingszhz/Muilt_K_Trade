# 09 数据模型（实体与关系）

> Phase 4 交付物｜设计日期：2026-11-22｜原则：文件体系不变；口径 schema **只增不改**；每类实体一个唯一写入口

---

## 1. 实体关系总图

```mermaid
erDiagram
    ACCOUNT ||--o{ DECISION : "本金/风控参数约束"
    POSITION ||--|| ACCOUNT : "当前持仓"
    DECISION ||--o{ PLAN : "裁决生成计划"
    PLAN ||--o{ TRIGGER : "触发阶梯"
    TRIGGER ||--o{ PRICE_EVENT : "每日比对"
    DECISION ||--o{ SETTLEMENT : "到期结算"
    SETTLEMENT }o--|| TRADE : "对照流水"
    DECISION }o--o{ AGENT_RUN : "由分析产出"
    STRATEGY ||--o{ BACKTEST_RUN : "验证"
    STRATEGY }o--|| STRATEGY_STATUS : "生命周期"
    DATA_FILE ||--o{ FRESHNESS : "新鲜度判定"
```

【事实】实体继承现状：ACCOUNT/POSITION/TRIGGER/STRATEGY 的核心字段已在执行口径.json、策略库、回测引擎中存在，本模型只做**关系显式化 + 增量字段**。

## 2. 实体定义与 schema 增量

### 2.1 Account（既有，不动）
- 存储：执行口径.json `risk.*`
- 字段：account_principal / single_stock_cap / single_trade_loss_cap / daily_loss_cap / market_env_*
- 唯一写入口：人工（用户声明）

### 2.2 Position（既有，增量）
- 存储：执行口径.json `position.*`
- 既有：shares/cost/as_of/status/history[]/pnl
- **增量**：
  - `pnl.last_refreshed`（ISO 时间戳——修复"随重建刷新"注释失真，daily_check 重算时更新）
- 唯一写入口：`update.py --持仓`（现状）+ `daily_check.py`（仅 pnl.last_refreshed 与 pnl 数值）

### 2.3 Decision（既有 + 核心增量，修复 T2）
- 存储：执行口径.json `decision.*` + `previous_decision.*`（现状保留）
- 既有：action/target_shares/confidence/window/phases/ladder/event_nodes/hard_constraints/fundamental_falsification
- **增量**：
```json
"decision.status": "ACTIVE",
"decision.status_history": [
  {"at": "ISO时间", "from": "DRAFT", "to": "ACTIVE", "by": "USER_APPROVED",
   "note": "update.py --decision 批准；diff 预览见终端输出"}
],
"decision.source_run": "agent_runs/2026-11-19-multicharacter.md",
"decision.superseded_at": null,
"decision.user_override": {"at": null, "reason": null}
```
- 生命周期：DRAFT → PENDING_APPROVAL → ACTIVE → (EXECUTED 部分) → INVALIDATED / COMPLETED → REVIEWED（见 08 §2.1）
- 唯一写入口：`update.py --decision`（生命周期流转）+ 结算流（→ REVIEWED）
- 【兼容】11-06 HOLD 与 11-19 SELL 并存结构不变：11-19 裁决若要生效即走 --decision 将其置为 ACTIVE，旧裁决自动转 superseded（status_history 留痕）——呼应用户确认①"两个时点的裁决"

### 2.4 Plan（交易计划 md，增量）
- 存储：`trading/trade_plans/YYYY-MM-DD-{name}-交易计划.md` front-matter
- **增量**：
```yaml
---
status: ACTIVE        # Draft/Active/Triggered/Executed/Invalidated/Completed/Reviewed
version: 2
linked_decision: "2026-11-06T11:10:00+08:00"
frozen_section: 计划原貌（执行差异比对基准，事后禁改）
---
```
- 唯一写入口：--decision 命令 + 结算流

### 2.5 Trigger / PriceEvent（既有定义，事件显式化）
- 触发定义：执行口径.json `decision.ladder[]` + `exit.risk_red_line/structure_stop` + `decision.phases[]`（T1/E1）——**不再新增存储**
- 事件产物：`system/data/today/YYYY-MM-DD.json`
```json
{
  "date": "2026-11-22", "generated": "15:31:05",
  "close": 21.85, "price_source": "data.json（与看板同源）",
  "triggers": [
    {"id": "C6", "kind": "price", "level": 21.75, "state": "ARMED_NEAR",
     "distance_pct": -0.46, "action_text": "清仓", "evidence": "11-02 摆动低点"},
    {"id": "T1", "kind": "time", "at": "2026-12-31T15:00:00+08:00",
     "state": "PENDING", "days_left": 39, "action_text": "减200股"}
  ],
  "pnl": {"unrealized_pnl": -3355.0, "as_of": "15:31"},
  "freshness": {"执行口径.json": "fresh", "自选清单.md": "expired", "mtf_state": "fresh"},
  "alerts": ["structure 距离 <1.5ATR", "risk_red_line 已被现价跌破"]
}
```
- 唯一写入口：daily_check.py

### 2.6 Settlement（决策结算，新增）
- 存储：`trading/position_mgmt/decision_ledger.md`（append-only；YAML front-matter 头 + 每条 `## 结算 #NNN`）
- 字段：settlement_id / decision_ref(时间戳) / decision_snapshot(裁决要点不可改) / period(起止价) / outcome(执行了什么+结果) / attribution(数据/分析/执行/纪律/运气 五选多) / lesson(一句) / followup(链接到协议/配置修改)
- 唯一写入口：结算流（AI 草稿 → 用户确认 → append）
- 【事实】首条即迁入 11-06 手工 counterfactual（10-30 裁决结算）——存量资产激活

### 2.7 AgentRun（运行记录，新增）
- 存储：`analysis/agent_runs/YYYY-MM-DD-{mode}-{slug}.md`
- 模板字段：task_id / mode(深度|快速) / goal / inputs(数据文件+as_of) / tools_used / result_summary / failure(如有) / user_intervention(如有) / outputs(phase-* 目录 / agent.json)
- 唯一写入口：AI 按协议在分析结束后追加（文件即 trace，Phase 1 A8）

### 2.8 Strategy（既有 + 增量）
- 存储：`system/strategies/status.json`（新增）+ 既有 sNN_*.py
- 字段：id → {status: tested/shadow/active/retired, since, evidence(回测报告路径), notes}
- 唯一写入口：用户手动

### 2.9 Watchlist（既有，增量）
- 存储：自选清单.md
- **增量**（V2，随多标的）：每行后追加可选触发条件 `立讯精密 002475 | 突破35.0 / 跌破30.0`
- 唯一写入口：用户

## 3. 存储布局增量一览

```
投资系统/
├── 个人交易/
│   ├── 配置/执行口径.json        ← v1.3（增量字段）
│   ├── 交易计划/*.md             ← front-matter 增量
│   └── 持仓管理/
│       └── decision_ledger.md    ← ★新增 append-only
├── 系统/
│   ├── scripts/daily_check.py       ← ★新增
│   ├── scripts/data_quality.py      ← ★新增（V1）
│   ├── data/today/               ← ★新增 每日事件 JSON
│   └── strategies/status.json          ← ★新增（V2）
├── 分析交付/
│   └── agent_runs/               ← ★新增 文件即 trace
└── dashboard/goertek/_build/
    ├── template.html             ← 追加 Today/Decisions/Journal/Labs 页
    └── data.json                 ← 注入 today 数据（机制不变）
```

## 4. 模型约束与不变量（实施时作为断言）

1. **单一当前状态**：任何时刻 decision.status 只有一个 ACTIVE；11-19/11-06 类并存必须一个为 superseded【直接修复 Phase 0 §5】
2. **append-only**：decision_ledger.md 与 status_history 只追加；校验脚本比对"上次行数"防止改写
3. **价格同源**：PriceEvent.close 必须来自当日 data.json（唯一价源），不得二次拉取
4. **写入口唯一**：每实体一个写路径；脚本写路径在文件头注释声明
5. **向后兼容**：所有新字段读取端必须 `.get()` 容错；旧字段永不改语义
