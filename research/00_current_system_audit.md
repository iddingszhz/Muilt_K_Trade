# Phase 0 · 项目现状审计报告（只读）

> 审计日期：2026-11-22｜审计方式：只读（文件阅读 + `sync_agent.py --check` 等无副作用校验），未修改任何代码 / 配置 / 数据 / 生成产物
> 依据：《投资系统产品研究与重构开发任务书》§9 Phase 0
> 事实 / 推断标注：文中【事实】= 直接来自文件或命令输出；【推断】= 审计判断

---

## 0. 结论摘要（TL;DR）

1. **系统核心链路是真实可用的**：`update.py → rebuild.py → goertek_5layer.html` 四页看板链路完整，数据源四级降级健壮，执行口径状态机（window_state / phases / risk_check）实现质量高，策略注册表契约清晰。【事实】
2. **"当前状态"多源并存（用户裁决：属两个时点的正常快照，非矛盾）**：11-19 多 Agent 终裁 SELL/清仓（agent.json）与执行口径 decision HOLD_CONDITIONAL（11-06）并存，且持仓 600 股 vs 分析时 300 股的分叉同屏展示。**用户确认：这是两个时间的裁决，不构成矛盾**；但 decision 缺受控更新通道的观察项（T2）仍保留，供 Phase 2/4 评估。【事实+用户确认】
3. **协议规定的每日流水线在实践中大面积未执行**：复盘 0 份、交易日志 0 份、消息面 1 份（2026-07-01）、仓位 1 份（2026-06-30）。**用户确认原因：收盘后流水线不具备自动运行条件**（依赖 AI 会话人工触发）。Phase 2 关键约束：监控类功能应走"确定性脚本 + 事件驱动"，不应依赖 AI 全量流水线。【事实+用户确认】
4. **安全隐患（已处置）**：`opencode.json` 明文含 API Key（sk-fuyao-…）且被 git 跟踪。**2026-11-22 已按用户指示删除全部 fuyao MCP 配置**；git 历史仍含旧 key，彻底消除需轮换 key 或重写历史。看板 rebuild.py 走 `HITHINK_FINANCE_API_KEY` 凭据链，不受影响。【事实】
5. **兜底链条断裂（已处置）**：协议第 4 层"国泰海通金融数据查询" skill 路径不存在。**2026-11-22 用户确认弃用该层**：协议升级 v3.0.1，README、系统接口规范同步标记弃用。【事实】
6. 总体判断：**这是一个"看板+口径"子系统已成型、"研究→决策→复盘"闭环未闭环**的系统。重构方向（任务书 §13 决策工作台）与现状缺口高度吻合。

---

## 1. 审计范围与方法

| 对象 | 方式 |
|---|---|
| README.md、工作流协议.md（v3.0.0 全文）、opencode.json | 通读 |
| update.py（248 行）、看板 _build/rebuild.py（789 行）、sync_agent.py、market.py 产出、mtf/execution.py | 通读/核查 |
| 执行口径.json、持仓清单.md、agent.json、data.json、mtf_state.json | 交叉比对 |
| 交易计划 5 份、分析交付 phase-* 7 个批次、知识库 6 子域 26 文件、归档 | 抽样+清单 |
| 数据目录覆盖统计、skill 路径存在性、git 跟踪状态 | 只读命令 |
| `python3 dashboard/goertek/_build/sync_agent.py --check` | 无副作用校验（EXIT=0 通过） |

---

## 2. 当前架构图

```mermaid
graph TB
    subgraph 入口层
        UPDATE[update.py 总入口<br/>--持仓 N股@价格]
        REBUILD[rebuild.py<br/>看板主构建]
        SYNC[sync_agent.py<br/>agent.json 校验+重建]
        MTFCLI[mtf CLI<br/>python3 -m mtf]
        MKT[market.py<br/>大盘取数+判定]
    end

    subgraph 数据源层["数据源（第0层→降级链）"]
        H0[hithink-finance REST/MCP<br/>同花顺官方·首选]
        H1[东方财富公开行情]
        H2[腾讯行情 qfq]
        H3[本地 data.json 缓存]
        AK[akshare 新浪源<br/>30min 展示层]
    end

    subgraph 状态源层["状态与口径（多源，存在分叉）"]
        CAL[执行口径.json<br/>★声明为唯一口径<br/>v1.2]
        AGENT[agent.json<br/>多Agent结论快照]
        PLIST[持仓清单.md<br/>人工快照·已停更]
        MSTATE[mtf_state.json<br/>三周期裁决状态]
        MKH[market_history.json<br/>大盘判断存档]
    end

    subgraph 代码层
        EXEC[mtf/execution.py<br/>口径读取+状态机+风控校验]
        STRAT[系统/策略/ s01~s06<br/>_registry 自动发现]
        BACKTEST[system/scripts/backtest/<br/>自建A股回测引擎]
    end

    subgraph 产物层
        DATA[data.json 看板数据]
        HTML[goertek_5layer.html<br/>四页单文件看板]
        SKILLMD[系统/数据/ 各子域 md<br/>Skills 产出]
        PHASE[analysis/trading-agent/<br/>phase-YYYYMMDD 多Agent产物]
        PLAN[个人交易/交易计划/*.md]
    end

    subgraph AI流程["AI 按协议执行（非代码）"]
        PIPE[收盘后流水线 Step0-9<br/>实测大面积未运行]
        PRE[盘前分析 PreStep0-10]
        MA[多Agent分析 12角色5阶段]
    end

    UPDATE --> REBUILD
    SYNC --> REBUILD
    H0 -->|1| REBUILD
    H1 -->|2降级| REBUILD
    H2 -->|3降级| REBUILD
    H3 -->|4兜底| REBUILD
    AK --> REBUILD
    MKT --> REBUILD
    REBUILD --> DATA --> HTML
    CAL --> EXEC --> REBUILD
    AGENT --> REBUILD
    MSTATE --> REBUILD
    STRAT --> REBUILD
    CAL --> MSTATE
    MA --> PHASE -->|人工提炼| AGENT
    MA -.->|协议要求但无机制| CAL
    PRE --> PLAN
    PIPE --> SKILLMD
    BACKTEST --> STRAT
```

【事实】架构图基于代码实际 import / 路径推导绘制，非 README 转述。

---

## 3. 功能清单与覆盖状态（文档描述 vs 实际实现）

图例：✅ 已实现且在用｜🟡 部分实现｜❌ 文档有、实际无｜⚠️ 实现但已失效/停更

| 功能 | 文档声明 | 实际状态 | 证据 |
|---|---|---|---|
| update.py 总入口（--持仓/备份/留痕/重算） | ✅ | ✅ 代码完整，11-19 实际使用过 | 执行口径.json history 11-19 条目 |
| 四页看板重建（五层/多Agent/多周期/大盘） | ✅ | ✅ data.json 11-21 15:31 生成，klines 698 根至 11-20 | data.json |
| 数据源四级降级 | ✅ | ✅ hithink→东财→腾讯→本地，代码+日志齐全 | rebuild.py fetch_klines() |
| 执行口径状态机（窗口/逐档过期/风控校验） | ✅ | ✅ execution.py 实现完整，质量高 | execution.py |
| 策略库 s01~s06 自动注册 | ✅ | ✅ 6 个策略全部算出 | data.json.strategies.items |
| 多周期三步裁决 + 30min 展示层 | ✅ | ✅ M-1/W-1/D0 → TRIPLE_BEAR | mtf_state.json |
| 大盘页七段框架 + 每日存档 | ✅ | ✅ 16 份 md，最新 11-20 | system/data/market/ |
| sync_agent 结构校验 | ✅ | ✅ 本次 --check 通过（12 角色/2 轮辩论/12 来源） | 命令输出 |
| **多 Agent 结论 → 执行口径 decision 更新** | 协议称"裁决由多 Agent 流程另行更新" | ❌ **无代码/无流程步骤承载**：11-19 终裁 SELL 未写回 decision | decision.decided_at 仍为 11-06 |
| 收盘后流水线 Step3 消息面 | ✅ | ⚠️ 仅 1 份（2026-07-01） | system/data/sector_news/ |
| 收盘后流水线 Step6 仓位分析 | ✅ | ⚠️ 仅 1 份（2026-06-30） | system/data/position/ |
| Step8 复盘报告 | ✅ | ❌ 0 份（复盘目录空） | system/data/review/ |
| Step9 交易日志 | ✅ | ❌ 0 份，全库无"交易日志"文件 | find 结果 |
| 交易流水分析（xlsx） | ✅ | ❌ 流水目录空，依赖为 0 | trading/transactions/ |
| 持仓管理目录 | ✅ | ❌ 空 | trading/position_mgmt/ |
| 盘前分析流程 | ✅ | 🟡 5 份计划（10-26~11-06），手动低频 | trading/trade_plans/ |
| 数据完整性 Checkpoint | ✅（AI 行为约定） | 🟡 纯文本标记，无机器校验/测试 | 协议 §Checkpoint |
| 第4层 国泰海通兜底 | ✅ | ❌→**已弃用**（2026-11-22 用户确认）：skill 删除，协议 v3.0.1 / README / 接口规范已标记 | 本节修订 |
| opencode.json 明文 Key | — | ❌→**已修复**（2026-11-22）：fuyao MCP 配置全部删除 | 本节修订 |
| 其余 skills（大盘/消息/技术/position/review/深度/题材/MTL/cn-web-search） | ✅ | ✅ 路径均存在（opencode 生态） | ls 结果 |
| 观察区自动重算 + 角色翻转 | ✅ | ✅ rebuild.py build_plan_zones 完整 | 代码 |
| 模板禁硬编码 | ✅ | ✅ grep 未命中任何账户数字 | grep 验证 |

---

## 4. 数据流 / 状态源 / 存储 / 运行入口

### 4.1 运行入口（全部核实）

| 入口 | 命令 | 副作用 |
|---|---|---|
| 总入口 | `python3 update.py [--持仓 N股@价格] [--live/--close/--no-fetch] [--dry-run]` | 写口径（仅 --持仓）+ 重建 |
| 旧入口 | `cd dashboard/goertek && python3 _build/rebuild.py [flags]` | 写 data.json + HTML + 回写缓存 |
| Agent 同步 | `python3 _build/sync_agent.py [--check/--no-fetch]` | 校验失败非0退出（本次 --check 无副作用） |
| 多周期 | `python3 -m mtf [code] [name]` | 写多周期分析 md + mtf_state.json |
| 大盘单跑 | `python3 _build/market.py` | 写 market.json + 大盘 md |
| 回测 | build_dataset → signals → engine → report | 写 system/data/backtest/runs/ |

### 4.2 状态源清单与"单一口径"真实达成度

| 状态 | 声明权威源 | 实际还散落在 | 当前是否一致 |
|---|---|---|---|
| 持仓股数/成本 | 执行口径.json.position | 持仓清单.md（停更于 11-02，600股）、agent.json.position_at_analysis（11-19，300股）、mtf_state.holdings（600股✓） | ❌ 三处分叉 |
| 当前决策 | 执行口径.json.decision | agent.json.verdict（11-19 SELL 清仓 vs decision 11-06 HOLD_CONDITIONAL target 400） | ❌ **实时矛盾，同屏展示** |
| 技术裁决 | mtf_state.json | 执行口径.json.mtf_gate（快照，TRIPLE_BEAR ✓） | ✓ |
| 大盘状态 | market.json + market_history.json | 执行口径.json.risk.market_env_state（11-06 快照） | 🟡 时点旧 |
| 浮盈亏 | 执行口径.json.position.pnl | mtf_state.holdings.pnl（price=21.0 旧缓存） | ❌ 两个不同价格两套数字 |

【推断】"唯一口径"原则在**程序读取层**已基本达成（execution.py 收口成功），但在 **AI 写入层**没有机制保障——decision 的更新没有像 --持仓那样的受控命令，也没有收口校验，靠协议文字自觉。

### 4.3 pnl 陈旧问题

执行口径.json 注释称 pnl"随重建刷新"，实际 `update.py` 只在 `--持仓` 时重算 pnl；rebuild.py 不回写口径文件。11-19 之后现价已变（data.json 11-21），pnl 仍停在 22.05 快照。【事实】

---

## 5. 关键发现：一次实时的状态冲突（Phase 0 现场捕获）

以下为审计当天真实状态，可作为重构必要性的直接证据：

```
执行口径.json.decision（2026-11-06）：HOLD_CONDITIONAL，目标 300 股，窗口至 12-31
agent.json.verdict   （2026-11-19）：SELL「减仓/回避型，清仓为默认…目标仓位 0%」
position             （2026-11-19）：600 股 @20.50
agent.position_at_analysis        ：300 股 @21.50  → 看板 position_mismatch=true
持仓清单.md                       ：600 股 @21.00（11-02 停更）
```

- 11-19 的多 Agent 分析完整执行了 S1（28 个文件落盘）与 S2-S3（agent.json 校验通过），但**协议"多 Agent 分析→看板自动同步"整章（Step S1-S5）没有任何一步更新执行口径.json 的 decision**。
- 结果：用户打开看板，第一页说"条件持有 300 股"，第二页说"清仓"，第三页用 600 股算仓位建议——三页三个结论。
- 【推断】这不是用户或 AI 某一次的疏忽，而是状态机设计缺口：decision 缺少与 agent.json 同级的"受控更新命令 + 留痕 + 校验"。任务书 §5.5（Decision Lifecycle）与 §6.5（状态机）正是针对此。

---

## 6. 技术债与重复功能列表

| # | 项 | 类型 | 严重度 | 说明 |
|---|---|---|---|---|
| T1 | opencode.json 明文 API Key 且被 git 跟踪 | 安全 | **高** | 违反协议"Key 不写入任何文件"；仓库若推送过远端即泄露（本仓库未见 remote，待确认） |
| T2 | decision 无受控更新通道 | 流程/架构 | **高** | 见 §5；协议缺口 |
| T3 | 持仓清单.md 兜底快照停更 20 天 | 数据一致性 | 中 | 自称兜底但无自动刷新机制，兜底已失效 |
| T4 | git 跟踪大量生成产物/缓存（data.json、goertek_5layer.html、market_raw_*、daily.csv 等 15+ 文件） | 工程卫生 | 中 | 每次 rebuild 产生大 diff 噪音，掩盖真实代码变更 |
| T5 | mtf 目录 3 个 .bak、K线缓存目录 1 个 .bak、__pycache__ 入库 | 工程卫生 | 低 | 归档纪律已建立但旧备份未清理 |
| T6 | 协议 v3.0.0 目录章节残留重组笔误（"system/system/data/"、"trading/trading/config/"、"分析交付/（原 分析交付/）"） | 文档 | 低 | 误导性低但损害"协议=唯一指令源"可信度 |
| T7 | 第4层兜底 skill 缺失 | 数据链 | 中 | 兜底链条实际为 0→1→2→3→缺失 |
| T8 | m30_fetch 依赖 akshare 外部源（新浪），失败仅降级展示 | 依赖 | 低 | 设计上已隔离（展示层不进裁决） |
| T9 | 单股硬编码：SECID/TENCENT_CODE/NAME/THSCODE 写死 rebuild.py，看板目录名即标的 | 架构 | 中 | 扩展第二只标的需重构；当前单持仓下可接受（待 Phase 2/3 裁定范围） |
| T10 | update.py 与 rebuild.py 双入口 | 重复 | 低 | update.py 为薄封装，可接受 |
| T11 | 无任何自动化测试（回测 verify.py 除外） | 工程质量 | 中 | execution/registry/zone 计算无单测；已有 ADX 双实现漂移的前科记录 |
| T12 | pnl"随重建刷新"注释与实际行为不符 | 文档 | 低 | 引导用户误信数据新鲜度 |

**重复/低价值功能候选**（对照任务书 §8-11，供 Phase 2 裁定）：MTL analyze/analyze-pro 与"个股深度分析 skill"产出高度重叠（均为个股 HTML 报告）；盯盘/推送模块（monitor/smart_notifier）在本仓无任何产出痕迹，疑似从未启用。

---

## 7. 风险清单

| # | 风险 | 影响 | 缓解现状 |
|---|---|---|---|
| R1 | 决策状态矛盾导致错误执行（按旧 HOLD 或误读 SELL） | 资金损失 | 无；仅靠用户人脑仲裁 |
| R2 | API Key 泄露 | 数据服务被盗用 | 无 |
| R3 | 口径文件是单点：JSON 手改即破坏全链（execution.py 解析失败会全页降级，但 update.py --持仓 之外无校验通道） | 数据可靠性 | update.py 有备份+格式校验；手改路径无保护 |
| R4 | 复盘/交易日志长期空白 → Outcome Bias 无防线（11-02 counterfactual 分析是唯一一次） | 决策质量不可评估 | 无 |
| R5 | 流水线长期不跑 → 消息面/仓位数据停更于 6-7 月，若 AI 据此分析将引入过期事实 | 分析失真 | Checkpoint 靠 AI 自觉 |
| R6 | iCloud 同步目录（iCloud 云盘目录）+ git + __pycache__ 并存 | 文件竞争/损坏风险（低概率） | 未观察到位移损坏 |
| R7 | 数据源全部为免费/半公开接口，无 SLA；hithink Key 失效则降级到公开接口 | 数据可得性 | 四级降级已实现 |

---

## 8. 任务书 §8 假设的初步对照（Phase 0 视角，Phase 1-2 继续验证）

| 假设 | 初步结论 |
|---|---|
| 1. 看板以工程模块为主而非用户任务？ | **成立**。四页=五层/多Agent/multi_timeframe/market，全是分析维度；"今天该做什么/什么变了"无专门入口 |
| 2. 多 Agent 是否带来真实增益？ | **存疑**。11-19 全流程产物 28 文件，但结论未进入任何执行状态；增益目前只到"看板第二页展示"为止。Phase 2 需复盘每次 phase-* 的实际决策影响 |
| 3. 每日全量分析是否有必要？ | **用户行为已证伪全量日更**：复盘/交易日志 0 份、消息面停更 4 个月。实际在跑的是"重建看板 + 大盘页"这一最小子集 |
| 4. 单股看板限制组合与机会发现？ | 成立但当前不痛：仅 1 只持仓、自选清单存在（未读）；Discover/Scanner 能力为零 |
| 5. 交易计划是否有状态/版本/触发/失效？ | **部分成立**——执行口径.json 有 window_state 状态机+逐档过期+previous_decision 留痕（质量高）；但计划文件本身（md）无状态字段、decision 更新通道断裂（见 T2） |
| 6. 复盘是否衡量决策质量？ | 未实现：仅 1 次反事实分析（10-30 裁决 counterfactual），无制度化复盘 |
| 7. 本地文件状态分散/矛盾？ | 成立，见 §4.2 |
| 8. 数据质量检查是否只测缺失？ | 成立：仅【数据缺失】文本标记，无时效/异常/口径机器校验 |
| 9. 策略/分析/风险/决策边界清楚吗？ | **清楚且执行较好**（三铁律+两页数字不交叉引用纪律）——这是系统做得最好的部分之一 |
| 10. 是否需要 Agent Task Center？ | 待 Phase 2；现状 AI 运行痕迹散落 phase-*，无 task id/状态/失败记录（11-06 流程披露曾记录 429 中断，靠事后手写） |
| 15. 重复功能/失效文档/技术债？ | 见 §6（T1-T12） |

---

## 9. 需用户确认的关键问题

1. **【最高优先】11-19 多 Agent 终裁 SELL/清仓 与 11-06 HOLD_CONDITIONAL 的矛盾，应如何裁决？** 这同时决定了当前 600 股仓位的合法执行依据。审计不代做决策，仅指出：两者必有一个需标记为 superseded。
2. 当前实际持仓确认是 600 股 @20.50 吗？（执行口径与 mtf_state 一致，但 agent.json/持仓清单.md 仍为旧值）
3. `opencode.json` 中的 fuyao API Key 是否需要立即轮换？（已被 git 历史记录；本仓库目前无远端，但历史 commit 含 key）
4. "国泰海通金融数据查询" skill 是已弃用（协议可删该层）还是路径迁移了（协议需更新路径）？
5. 收盘后流水线（消息面/position/review/交易日志）长期未跑：是"确认放弃日更、改为事件驱动"的信号，还是"想跑但太繁琐"？这直接决定 Phase 2 中 S1/S6/S7 场景的优先级。
6. MTL analyze/个股深度分析两套 HTML 报告工具，实际还在用哪套？
7. 是否有计划扩展第二只标的？（决定 T9 单股硬编码的重构优先级）

### 9.1 用户确认记录（2026-11-22，已执行对应处置）

| # | 问题 | 用户答复 | 处置与影响 |
|---|---|---|---|
| 1 | 11-19 SELL 与 11-06 HOLD 的矛盾 | **不矛盾，是两个时间的裁决** | agent.json=分析时点快照、decision=现行裁决，二者各自有效；审计中"实时矛盾"定性下调为"时点快照并存"；T2（decision 无受控更新通道）保留为设计观察项 |
| 2 | 持仓确认 | **600 股 @20.50 准确** | 执行口径/mtf_state 为准；agent.json、持仓清单.md 的旧值属历史快照 |
| 3 | fuyao API Key | **删除，不用了** | ✅ 已删除 opencode.json 全部 fuyao MCP 配置（明文 Key 移除）；git 历史仍含旧 key，如需彻底消除可另行轮换/重写历史 |
| 4 | 国泰海通 skill | **弃用该 skill** | ✅ 协议升级 v3.0.1：数据获取层级、Checkpoint 兜底、深度分析 Step2、Skill 清单均已标记弃用；README、系统接口规范同步修订 |
| 5 | 收盘流水线长期未跑 | **不具备自动运行条件** | 记录为 Phase 2 关键约束：监控/提醒须走确定性脚本+事件驱动，不依赖 AI 全量流水线；S1/S6/S7 场景设计据此裁剪 |
| 6 | MTL vs 个股深度分析 | **常用哪套就用哪套** | 按实际使用为准；两者重叠部分列入 Phase 2 裁剪评估 |
| 7 | 扩展第二只标的 | **有计划** | T9（单股硬编码）升级为重构必答项：Phase 3/4 信息架构与数据模型须按多标的可扩展设计 |

---

## 10. 下一步

按任务书 §9，Phase 0 到此为止。待用户：
1. 审核本报告；
2. 回答 §9 关键问题（至少第 1、2 项，涉及实时决策风险）；
3. 批准后进入 **Phase 1 成熟实践调查**（工程实践 / Agent Harness / 投资产品 / 开源项目四份研究文档）。

**审计期间未修改任何文件。**（`sync_agent.py --check` 为只读校验，EXIT=0）

---

## 11. 审计后处置记录（2026-11-22，经用户确认后执行）

Phase 0 审计本身只读；以下改动在用户逐项确认后执行：

1. `opencode.json`：删除全部 fuyao MCP 配置（含明文 Key），保留空 `mcp` 结构。
2. `工作流协议.md`：升级 v3.0.1 —— 第4层国泰海通兜底弃用（核心原则/层级图/Checkpoint/兜底顺序/深度分析/数据源优先级/Skill 清单 7 处修订）+ 版本历史补录。
3. `README.md`：核心原则第 3 条数据获取层级同步修订。
4. `trading/config/系统接口规范.md`：§四 国泰海通 CLI 模板标记弃用。
5. 本报告：§0/§3 状态更新 + 新增 §9.1 用户确认记录与本节。

看板与持仓数据未做任何改动（rebuild.py 凭据链 `HITHINK_FINANCE_API_KEY` 与被删配置无关，功能不受影响）。
