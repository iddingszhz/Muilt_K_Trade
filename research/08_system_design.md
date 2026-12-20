# 08 系统设计（功能架构 / 状态机 / 事件模型 / 原型 / 迁移）

> Phase 4 交付物｜设计日期：2026-11-22｜**本阶段仍不开发**——本文档是实施蓝图
> 依据：06 产品定义（定位/非目标/工作流）+ 07 信息架构（导航/组件/MVP）+ Phase 0-2 全部证据

---

## 1. 功能架构（目标态）

```mermaid
graph TB
    subgraph 确定性层["确定性层（脚本，可定时可离线）"]
        REBUILD[rebuild.py 链<br/>数据源降级/指标/策略/大盘<br/>现状保留]
        DC[daily_check.py 新增<br/>收盘比对/pnl重算/时间档判定]
        DQ[data_quality.py 新增<br/>新鲜度矩阵+断言]
    end

    subgraph AI层["AI 层（会话内，按协议）"]
        MA[多 Agent 深度档]
        QA[快速研判档]
        REV[复盘归因]
    end

    subgraph 状态层["状态与记忆（文件体系）"]
        CAL[执行口径.json<br/>schema 只增不改]
        LG[decision_ledger.md<br/>append-only 新增]
        TR[agent_runs/*.md 新增<br/>文件即 trace]
        TJ[today/*.json 新增]
    end

    subgraph 呈现层["呈现（单文件看板演进）"]
        T[Today 页新增]
        INST[标的四页<br/>现状零改动]
        DEC[Decisions 页新增]
        JRN[Journal 页新增]
        LABS[Labs 页新增]
    end

    REBUILD --> TJ
    DC --> TJ
    DC --> CAL
    DQ --> TJ
    CAL --> DC
    CAL --> DEC
    TJ --> T
    MA --> TR
    QA --> TR
    MA -->|受控命令| CAL
    MA -->|同步| INST
    REV --> LG
    LG --> JRN
    LG -.->|下次裁决引用| MA
    REBUILD --> INST
```

**架构原则**（对应 Phase 1 结论编号）：
1. 确定性层不依赖 AI（P1/P6/ADK 二分法）；AI 层不写状态文件，**只通过受控命令**（"条款工具化"H3）
2. 状态层分五类：当前状态（口径）/不可变事件（ledger、流水）/可版本化计划（计划 md）/AI 运行记录（agent_runs）/知识库（06 §4 Memory 五分法）
3. 呈现层单文件 HTML 演进，@@DATA@@ 注入机制不变

---

## 2. 状态机设计

### 2.1 Decision Lifecycle（核心新增，修复 T2）

```
                    ┌──────────────┐
   研究产出裁决 ──→ │ DRAFT（AI 草拟）│
                    └──────┬───────┘
              update.py --decision 校验+预览diff
                           ↓
                    ┌──────────────┐   用户拒绝/修改
                    │ PENDING_APPROVAL│────────→ 回 DRAFT（记录原因 user_override）
                    └──────┬───────┘
                      用户批准
                           ↓
  ┌──→ ┌──────────────┐  触发位命中/时间档到期 → 执行确认   ┌────────────┐
  │    │ ACTIVE（现行） │ ────────────────────────────→ │ EXECUTED部分 │
  │    └──────┬───────┘                                 └─────┬──────┘
  │ 失效条件命中   │                                        │ 全部执行完
  │ （structure 等）↓                                       ↓
  │    ┌──────────────┐   到期/失效/执行完 → 结算复盘    ┌────────────┐
  └─── │ INVALIDATED  │ ──────────────────────────→  │  REVIEWED  │
       └──────────────┘     （append decision_ledger）  └────────────┘
```

- 状态存储：`decision.status` 新字段 + `status_history[]`（每次变化：时间/原因/操作者）
- 与 execution.py 现有 window_state（NOT_STARTED/IN_WINDOW/OVERDUE/EXPIRED）**并存**：window_state 管"执行窗口"，status 管"裁决生命周期"，二者独立演化
- REVIEWED 状态由 WF-3 结算完成时写入；**只有 REVIEWED 的裁决才有 ledger 记录**

### 2.2 Plan（交易计划 md）状态
`Draft → Active → Triggered → Executed(部分/全部) → Invalidated / Completed → Reviewed`
- 存储：计划 md front-matter 新增 `status` + `linked_decision`（指向 decision.decided_at）+ `version`
- 由 `update.py --decision` 与结算流自动推进；AI/用户手改需在 status_history 说明

### 2.3 Strategy Lifecycle（V2，Labs）
`Idea → Tested → Shadow → Active → Retired`（LEAN 模式裁剪，Paper 并入 Shadow）
- 存储：`system/strategies/status.json`；五层页策略条按 status 标注；未 Active 的策略默认灰色展示

### 2.4 数据新鲜度状态（DataFreshness）
每类数据文件 → `fresh / stale / expired / missing` 四态，由 data_quality.py 按阈值判定（阈值见 11 文档），Today 页与 Labs 页共用。

---

## 3. 事件模型

事件 = "状态层记录的、可触发下游动作的事实"。全部落盘为 JSON 行，避免内存态。

| 事件 | 触发源 | 记录位置 | 下游动作 |
|---|---|---|---|
| PRICE_TRIGGER_HIT | daily_check 比对命中 ladder/down_*/structure/risk_hard | today/*.json + 口径 alert_history[] | Today 红卡；**提示用户确认执行**（不自动交易） |
| PRICE_TRIGGER_NEAR | 现价距触发位 <1.5×ATR | 同上 | Today 琥珀卡 |
| PHASE_EXPIRED | T1/E1 时间档越过 | today + phase_states（现状） | Today 待办卡 |
| DECISION_STATUS_CHANGED | 受控命令/结算流 | decision.status_history[] | Decisions 页 + 计划 md 推进 |
| PLAN_STATUS_CHANGED | 同上 | 计划 front-matter | Journal 待结算队列 |
| DATA_FRESHNESS_DEGRADED | data_quality 断言失败 | today + Labs 矩阵 | 待办卡 + AI 会话提示 |
| DECISION_SETTLED | WF-3 完成 | decision_ledger.md append | Journal 页；下次裁决 prompt 注入 |

【推断】事件模型刻意保持"文件即事件"——不引入消息队列/守护进程；"订阅方"就是下次 rebuild/daily_check/会话启动时的读取。

---

## 4. 权限与人工审批矩阵（任务书 §6.8）

| 操作 | 执行者 | 审批 | 留痕 | 可撤销 |
|---|---|---|---|---|
| 行情拉取/缓存回写 | 脚本 | 无需 | data.json source 标注 | 下次重建覆盖 |
| pnl/红线重算 | daily_check/update.py | 无需 | 口径 updated + 备份 | 备份目录恢复 |
| **decision 变更** | **AI 草拟，用户批准** | **必须** | status_history + user_override | 备份+git |
| 计划 md status 推进 | 受控命令 | 随 decision | front-matter | git |
| 结算写入 ledger | AI 草稿+用户确认 | 确认后落盘 | append-only | **不可改，只能追加勘误** |
| 交易执行 | **仅用户（券商）** | — | 流水 xlsx | — |
| 策略 status 变更 | 用户 | 手动 | status.json | git |
| 看板重建 | 脚本 | 无需 | generated 时间戳 | 下次重建 |

---

## 5. 页面低保真原型（ASCII wireframe）

### 5.1 Today 页（MVP）
```
┌─ Today · 2026-11-22 15:31 ──────────────── [收盘] 数据新鲜度 ●●●○ ┐
│ ┌─ 市场环境 ─────────┐ ┌─ 持仓聚焦 ────────────────────────────┐ │
│ │ 震荡偏弱（趋势-1.5）│ │ 600股@20.50 现价21.85 浮亏-13.6%    │ │
│ │ vs 上次: 持平       │ │ 红线23.078 已破位 ⚠ 剩余预算已耗尽     │ │
│ └────────────────────┘ │ 仓位 24.3%（上限20% ⚠超限）            │ │
│                        └───────────────────────────────────────┘ │
│ ┌─ 触发警报 ─────────────────────────────────────────────────┐   │
│ │ 🔴 structure 21.75  距现价 -0.46%  跌破则清仓（原摆动低点）   │   │
│ │ 🟡 down_2    22.53  已跌破(PASSED)  应减100股 ←未确认执行     │   │
│ │ ⚪ down_1    23.63  PASSED                                   │   │
│ │ ⚪ T1 时间档   2026-12-31 前未破25.48 → 减200股（剩39天）      │   │
│ └────────────────────────────────────────────────────────────┘   │
│ ┌─ 待办 ─────────────────────────────────────────────────────┐   │
│ │ · 11-19 终裁未落 decision（需走 --decision 或标记作废）        │   │
│ │ · 自选清单 stale（5个月未更新）                               │   │
│ │ · 复盘: 上次裁决无结算记录                                    │   │
│ └────────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────┘
```

### 5.2 Decisions 页（触发阶梯展开 = Progressive Disclosure 三级）
```
┌─ Decisions ──────────────────────────────────────────────┐
│ 当前裁决: HOLD_CONDITIONAL → 300股 (11-06 批准)            │
│ 状态: ACTIVE ｜ 窗口: IN_WINDOW（至 12-31, 剩39天）          │
│ [展开: 裁决依据/硬约束/证伪线]  ← 一级收起，按需展开          │
│                                                           │
│ 触发阶梯:                                                  │
│ │ C5 risk_hard  22.994 │ 🔴 PASSED │ 红线，覆盖其他所有单     │
│ │ C6 structure  21.75  │ 🔴 ARMED近 │ [展开规则原文+依据]     │
│ │ C3 down_1     23.63  │ ⚪ PASSED │ 减200股                │
│ │ T1 时间档    12-31   │ ⏳ 剩39天  │                       │
│                                                           │
│ 计划列表: 2026-11-06 歌尔 ACTIVE v2 │ 2026-10-30 INVALIDATED │
│ 变更留痕: [status_history 展开]                             │
└───────────────────────────────────────────────────────────┘
```

### 5.3 Journal 结算记录卡（append-only）
```
┌─ 决策结算 #001 ─────────────────────────────────────────┐
│ 裁决: 2026-10-30 SELL/清仓@21.85 → EXPIRED_UNEXECUTED      │
│ 结果: 未执行 → 持有至11-06 24.49 少亏约1,670-2,014元          │
│ 归因: 执行(风控失效)+运气(市场反弹) —— 非判断正确             │
│ 教训: → 触发监控缺失（衍生本系统 daily_check 需求）           │
│ 教训落地: 协议/配置修改 #ref ｜ [勘误追加]                    │
└──────────────────────────────────────────────────────────┘
```

---

## 6. 迁移方案与兼容性风险

### 6.1 迁移步骤（全部增量，实施在 Phase 5 排期）
| 步骤 | 动作 | 回滚方式 | 风险 |
|---|---|---|---|
| M1 | 口径 schema 增量：decision.status/status_history + alert_history；计划 md front-matter 加 status/version/linked_decision（只增不改，旧字段不动） | 删除新字段（旧代码 .get() 容错） | 极低 |
| M2 | 新增 daily_check.py（只读口径+行情，产出 today/*.json） | 删文件 | 低 |
| M3 | 新增 update.py --decision（校验+diff 预览+确认+备份+留痕） | 删子命令 | 低 |
| M4 | template.html 追加 Today/Decisions 页（现有四页零改动） | 移除页面节点 | 中（模板改动大，须先 git 快照） |
| M5 | data_quality.py + Labs 页 | 删文件 | 低 |
| M6 | decision_ledger.md 建档 + 首条补录（10-30 counterfactual 迁入） | 删文件 | 低 |
| M7 | 协议升级 v3.1（分层重组 + 新命令/事件登记） | git revert | 中（AI 行为契约变化） |

### 6.2 兼容性风险清单
| 风险 | 缓解 |
|---|---|
| template.html 追加页面破坏现有四页 | 先 git 快照；页面级隔离（新增 tab 不碰现有函数）；重建后目视验收清单（沿用 S4 验收纪律） |
| 口径新字段被旧脚本误读 | 全部新增字段，旧代码均为 .get() 容错；migration 前跑 execution.summary() 快照对比 |
| daily_check 与 rebuild 数据口径漂移 | daily_check 复用 rebuild 落盘的 data.json 价格（唯一价源原则），不单独拉数 |
| update.py --decision 双入口混乱 | 与 --持仓 互斥参数组；协议触发词表更新 |
| AI 行为契约变化（协议重组） | 协议分层后保留全文备份于归档；过渡期双版本共存一版 |
| 现价倒挂（红线已破）在 M2 上线即报红 | 预期行为——上线首日即暴露真实风险，属功能而非 bug（需用户知悉） |

### 6.3 数据兼容性确认
- 执行口径.json v1.2 → v1.3：仅新增字段；11-19 与 11-06 两份裁决并存结构不变（用户确认①）；
- goertek_5layer.html 手改禁令不变；
- git 全程提交粒度 = 每 M 步一 commit，任一步可 revert。
