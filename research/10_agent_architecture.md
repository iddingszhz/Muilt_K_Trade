# 10 Agent 架构（Workflow vs Agent / 任务模型 / Memory / Context）

> Phase 4 交付物｜设计日期：2026-11-22
> 设计立场（Phase 1 结论落地）：单 Agent 默认 + 多 Agent 深度档；确定性环节零 AI；条款工具化；文件即 trace

---

## 1. Workflow vs Agent 分工矩阵（任务书 §6.2 的工程化版本）

| 任务 | 执行者 | 触发 | 上下文范围 | 失败兜底 |
|---|---|---|---|---|
| 行情拉取/降级 | rebuild.py（代码） | 定时/手动 | 无 LLM | 四级数据源 |
| 收盘比对/pnl/过期判定 | daily_check.py（代码） | 收盘后/手动 | 无 LLM | 退回上日 today.json 并标 stale |
| 数据新鲜度/断言 | data_quality.py（代码） | 随 daily_check | 无 LLM | 显式列出失败断言 |
| 快速研判（大盘解读/新闻解读/盘中快问） | **单 Agent**（会话） | 用户触发词 | 路由层+当次数据 | 数据缺失标记流程 |
| 深度研究（12 角色 5 阶段） | **多 Agent**（会话） | 用户显式请求 | 完整数据包+历史结算 | phase-* 断点续跑 |
| 裁决落盘 | update.py --decision（代码） | 分析结束 | 无 LLM；AI 只草拟 | 校验失败非 0 退出 |
| 结算归因 | 单 Agent 草稿 + 用户确认 | 事件触发/触发词 | 计划原貌+流水+价格路径 | 确认前不落盘 |
| 复盘报告 | 单 Agent | 触发词 | 模板+结算记录 | 模板兜底 |
| 策略计算 | rebuild.py + 策略库（代码） | 随重建 | 无 LLM | 单策略降级（现状） |

**判断准则**（给未来 AI 会话的硬规则）：凡"输出可断言、结果需一致、重复执行"的任务 → 代码；凡"需要解释、综合、生成假设"的任务 → AI。违反此表的 PR 不予合并。

## 2. Agent 任务模型（Agent Task Model）

每次 AI 任务 = 一个 AgentRun 记录（文件即 trace，Phase 1 A8/H7）：

```markdown
# AgentRun 2026-11-22-mt-deep-gortek
- task_id: AR-20261122-01
- mode: deep（12角色）| quick
- goal: 歌尔股份本轮反弹有效性重估（触发：PHASE_EXPIRED 预警 T1 剩 39 天）
- data_cutoff: 2026-11-21 15:00（日线）／11-22 15:31（快照）
- inputs: [执行口径.json as_of, mtf_state.json, today/11-21.json, agent_runs/AR-20261119-*.md]
- tools_used: [hithink-finance MCP×3次, cn-web-search×2次]   ← 只记类别与次数，不记全文（安全摘要）
- result: 裁决一句话 + 指向 phase-* 目录
- failure: 无｜429 中断于 Phase 2，从 40-trader 恢复（断点续跑）
- user_intervention: 无｜"用户否决 X，改 Y"（intervention recording，Phase 1 H6）
- outputs: [phase-20261122/, agent.json, decision 草案 → PENDING_APPROVAL]
```

**任务生命周期**：`DRAFT(会话进行) → COMPLETED(产出+收口校验通过) / FAILED(失败原因归档) / SUPERSEDED(用户重跑)`
- 收口校验 = MAST 三类自检清单（Phase 1 H2）具体化：
  1. Specification：本次 goal/inputs/cutoff 是否在开工时声明？未声明 → 补记
  2. Misalignment：各角色结论是否互相引用同一数据截止？冲突是否显式列出？
  3. Verification：agent.json 校验（现状）+ **decision 草案与执行口径 diff 预览**（新增）+ 结论引用的数字是否能在数据文件中找到

## 3. Memory 架构（五分区，任务书 §6.4 落地）

| 分区 | 内容 | 介质 | 写入口 | 只读方 |
|---|---|---|---|---|
| M1 当前状态 | 口径/裁决/持仓 | 执行口径.json | 受控命令 | 全部 |
| M2 不可变事件 | 流水/成交/价格路径 | 流水/*.xlsx、daily.csv | 用户导入/脚本 | 结算/复盘 |
| M3 版本化计划 | 计划 md（原貌冻结） | 交易计划/*.md | --decision | 结算/复盘 |
| M4 AI 记忆 | 结算反思（ledger）+ 运行记录（agent_runs）+ 用户干预 | md 文件 | 结算流/会话 | 下次分析 prompt |
| M5 知识库 | 交易哲学/方法论/指标手册 | 知识库/*.md | 人工 | 分析时按需检索 |

- **文件介质不变**（Phase 1 P5：文件式记忆被头部实践背书）；变化在**写入规范**而非介质
- 【新增纪律】M4 写入 = append-only；M5 检索按索引（见 §4 分层）

## 4. Context Engineering 策略（协议分层）

现状【事实】：协议 650 行单文件，任何分析请求都要完整加载。

**目标态三层**：
```
CLAUDE 层（入口 <100 行）
  ├─ 触发词路由表（现有 20+ 条保留，每条 → 指向流程文件）
  ├─ 核心原则 6 条（数据层级/不伪造/Checkpoint——不变）
  └─ 文件索引（数据字典 → 系统/接口规范.md）

FLOW 层（按触发词加载，仅当次需要）
  ├─ flow_daily.md（收盘流水线）
  ├─ flow_pre.md（盘前分析）
  ├─ flow_multiagent.md（12 角色 + S1-S5 收口 + MAST 自检）
  ├─ flow_settle.md（结算复盘，新增）
  └─ flow_strategy.md（strategies/Labs）

REF 层（按需 grep）
  ├─ 系统接口规范.md（数据字典，现状）
  ├─ 09_data_model.md（schema）
  └─ knowledge/INDEX.md（方法论索引，一行一条：场景→文件）
```
- 【推断】收益：常规复盘/触发响应上下文减 60-80%；风险（MAST Spec 类失败——AI 忘加载细节）由路由表硬约束 + 每个流程文件首行"本文件不可跳过的 3 条铁律"缓解
- 现协议全文归档保留（迁移兼容，08 §6.2）

## 5. Human-in-the-loop 设计

| 节点 | 交互形态 | 类比（Phase 1 证据） |
|---|---|---|
| 裁决批准 | 终端 diff 预览 → 用户 Y/N（--decision 命令内置） | Claude Code plan mode（A5） |
| 裁决否决/修改 | 记录 user_override.reason → 反哺下次分析 | intervention recording（H6） |
| 结算确认 | AI 草稿展示 → 用户逐字段确认/修改 → append | journal 产品工作流（I4） |
| 计划执行 | **永远人工**（券商下单） | 任务书 §6.8 |
| 策略启停 | 用户手动改 status.json | LEAN 阶梯（I3） |

## 6. 可观测性（Agent Task Center 的最小实现）

- **不做**：独立 Task Center 页面（Phase 2 排序 #8 权重低）；改为 Labs·Agent Runs 页 = 目录列表渲染（M1 阶段甚至只做 md 链接）
- 每条记录反向链接：decision.source_run → agent_runs 文件；agent_run.outputs → phase-* 目录——双向可追溯（任务书验收"结论能追溯证据"）
- 失败可定位：RunStatus=FAILED 时必填 failure 字段（阶段/错误类别/数据 cutoff）——对应 MAST Verification 类失败的归档

## 7. 多 Agent 断点续跑（文件化降级版 LangGraph）

- 现状：phase-* 目录已有半成品语义（S1 步骤文件编号 11/12/13...）【事实】
- 设计：每目录新增 `_progress.json`：`{"completed": ["11-tech","12-fund"], "next": "13-news", "data_cutoff": "..."}`
- 续跑规则：AI 开工先读 _progress.json，从 next 步骤继续；已完成的文件不重跑（11-06 式 429 中断不再全量重来）
- 成功收口后 _progress.json 归档入 run 记录
