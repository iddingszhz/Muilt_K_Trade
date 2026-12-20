# 01 成熟实践调查：公司工程实践（OpenAI / Anthropic / Google）

> Phase 1 交付物｜调查日期：2026-11-22｜标注体系：【事实】来源明确支持｜【推断】基于事实的设计判断｜【类比】借用模型解释问题，注明边界
> 每项实践格式：来源与链接 → 是什么 → 解决什么问题 → 实际证据 → 适用于本系统的场景 → 不适用/风险/限制 → 采纳建议 → 影响范围与复杂度
> 映射锚点：T2（decision 无受控更新通道）、⑤（流水线不具备自动运行）、复盘 0 份 / Outcome Bias、T9（多标的扩展计划）、T11（无自动化测试）

---

## P1. Workflow vs Agent 的取舍（Anthropic《Building effective agents》）

- **来源与链接**：Anthropic Engineering Blog，Erik Schluntz & Barry Zhang，2024-12-19。https://www.anthropic.com/engineering/building-effective-agents
- **是什么**：区分五种模式——prompt chaining / routing / parallelization / orchestrator-workers / evaluator-optimizer，再加"自主 Agent"。核心主张：最成功的落地"不使用复杂框架或专门库"，而是**简单、可组合的模式**；能 workflow 解决的不上 agent。
- **解决什么问题**：团队倾向把一切塞进"自主 Agent"，导致不可控、不可调试、成本失控。
- **实际证据**：【事实】原文主张"complexity adds value but also cost"（复杂度有收益也有代价）；附录给了客服、coding 两类案例。
- **适用于本系统的场景**：
  - 用户确认⑤"流水线不具备自动运行" → 直接对应本文核心判断：**确定性环节（行情拉取、指标计算、看板重建）应固化为 workflow 代码（已是 rebuild.py），只有"综合研判/解释"才交给 AI**。系统现状实际上已经是这个形态——大盘页/多周期/策略全自动，多 Agent 研判手动触发，这个边界是对的。
  - 任务书 §6.2 的"确定性代码 vs AI"表格与本文完全同构，说明该划分是业界共识而非拍脑袋。
- **不适用/风险/限制**：本文面向通用 Agent 应用；投资决策的"数据→结论"链条中，哪些环节算"综合研判"有灰区（如新闻解释），需在 Phase 4 逐项裁定。
- **采纳建议**：**采纳**（作为 Phase 3/4 的功能架构第一原则）。影响范围：全局架构。复杂度：低（是纪律不是代码）。

---

## P2. Context Engineering：上下文是有限资源（Anthropic《Effective context engineering for AI agents》）

- **来源与链接**：Anthropic Engineering Blog，2025-09-29。https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- **是什么**：把上下文当作类似"内存"的有限资源管理：attention budget（注意力预算）、context rot（上下文腐化）；给出四种策略——**just-in-time 检索**（按需取信息而非预先全塞）、**压缩**（compaction）、**结构化笔记**（agent 自维护 memory 文件）、**子代理隔离**（sub-agent contexts）。
- **解决什么问题**：上下文塞得越多模型表现越差；"把所有文档一次性给模型"不可扩展。
- **实际证据**：【事实】原文以 Claude Code 为例：读文件按行号范围取、用 grep 定位而非全量加载；curl 命令按需查文档而非内置全部文档。
- **适用于本系统的场景**：
  - 【推断】本系统协议 `工作流协议.md` 650 行全文 + 知识库 + 数据文件会在一次会话全部进入上下文，属于典型的"预先全塞"反模式。可借鉴 just-in-time：协议拆为"路由层（短）+ 各流程细节文件（按触发词加载）"；知识库同理（现在是 26 个 md，可按方法论索引加载）。
  - 结构化笔记 → 与现状高度吻合：`mtf_state.json` / `执行口径.json` 本质就是 agent 结构化笔记，方向正确；缺的是"AI 运行记录"这一类笔记（Phase 0 #10）。
- **不适用/风险/限制**：本系统规模小（单持仓、26 个知识文件），过度拆分文档会增加 AI 找不到入口的风险；需要保留一份短的总索引。
- **采纳建议**：**借鉴**（协议分层化列入 Phase 4 设计，不急于改）。影响范围：工作流协议结构、知识库索引。复杂度：中。

---

## P3. 多 Agent 研究系统的真实收益与代价（Anthropic《How we built our multi-agent research system》）

- **来源与链接**：Anthropic Engineering Blog，2025-06-13。https://www.anthropic.com/engineering/built-multi-agent-research-system
- **是什么**：Claude Research 背后的 orchestrator-worker 架构复盘：Lead Agent 拆解任务 → 并行子代理 → 汇总。内部评测中多智能体比单 Agent Claude Opus 4 **高出 90.2%**（breadth-first 多向研究任务）；但**多智能体 token 消耗约为普通聊天的 15 倍**，只在并行可拆、广度优先的任务上占优。
- **解决什么问题**："多 Agent 到底什么时候值得用"——给出可量化边界。
- **实际证据**：【事实】90.2% 提升与 15× token 成本均出自原文（多个转述源一致，见 SOURCES）。
- **适用于本系统的场景**：
  - 直接回答任务书 §8-2"多 Agent 是否带来真实增益"：**增益存在的前提是"广度优先、并行可拆"**。本系统 12 角色 5 阶段流程，角色间是"同一问题的不同视角"，并非并行独立子任务，且每日/每次运行的收益窗口有限。多 Agent 适合的时机是"个股深度研究"（低频、广度大），不适合"每日全量分析"。
  - orchestrator-worker 模式 → 本系统的"主理人 + 分析师/风险团队"已经是该模式，问题不在模式而在**收口**（产物没有进入决策状态，见 T2）。
- **不适用/风险/限制**：90.2% 是 Anthropic 内部研究评测，非本系统可复现数字；A股数据获取路径与 Claude Research 的搜索任务差异大。
- **采纳建议**：**借鉴**——多 Agent 保留为"深度研究档位"（低频），日常监控走确定性脚本；Phase 2 用使用记录验证。影响范围：多 Agent 触发词定位。复杂度：低（定位调整）。

---

## P4. 失败自省与质量回归（Anthropic《A postmortem of three recent issues》）

- **来源与链接**：Anthropic Engineering Blog，2025-09-17 前后发布。https://www.anthropic.com/engineering/a-postmortem-of-three-recent-issues
- **是什么**：Claude 2025-08~09 "响应质量下降"事件复盘：三个基础设施 bug（请求路由错服务器、输出 token 约束错位、TPU 编译器数值精度）导致"模型变笨"但**无内部告警触发**，靠社区反馈才发现；修复后建立质量回归检测。
- **解决什么问题**：质量类回归（非崩溃类）没有天然报错，必须有专门检测机制。
- **实际证据**：【事实】三 bug 与"无告警、社区先行"结论见原文与多家转述（腾讯云、知乎、bilibili，日期 2025-09-17~18）。
- **适用于本系统的场景**：
  - 【类比，边界：本文是基础设施事故复盘，本系统是单机文件系统】映射点：**分析质量退化同样无天然报错**——例如数据源字段变更导致指标静默算错、复权口径漂移（系统历史上已有 ADX 18.75→19.42 双实现漂移教训）。需要低成本"质量回归检测"：对指标输出做边界断言（价格区间、指标范围）、对看板渲染做 NaN/undefined 扫描（sync_agent 已做部分）。
  - "社区反馈才发现" → 本系统的对应物是用户自己：Phase 0 审计发现的状态矛盾就是"用户先发现"。应把用户纠错通道固定化（发现即记录，而非口头改）。
- **不适用/风险/限制**：本系统规模远小，不需要 infra 级可观测性；照搬会过度设计。
- **采纳建议**：**借鉴**（T11 对应项：加轻量数据/质量断言，列入 Phase 4 Evals 设计）。影响范围：rebuild.py、sync_agent.py。复杂度：中。

---

## P5. Agent 记忆的自管理（Anthropic memory tool + context editing）

- **来源与链接**：Anthropic Developer Platform，memory tool / context editing（developer preview，2025-10 发布；clear_tool_uses_20250919 / clear_thinking_20251015 策略见官方 Cookbook）。
  - https://docs.anthropic.com/en/docs/agents-and-tools/tool-use/memory-tool（待验证：文档 URL 可能随版本变动）
- **是什么**：把记忆交还给 agent 自管理——提供一个 client-side `memory` 工具，agent 可读写持久记忆文件（Anthropic 风格是文件目录而非向量库）；context editing 自动清除旧工具结果/思考块腾出上下文。
- **解决什么问题**：长周期任务的"上次结论/上次状态"如何在下次会话可靠恢复，且不靠把全部历史塞进上下文。
- **实际证据**：【事实】memory tool 以文件目录为介质、由 agent 主动读写；context editing 两种策略名称来自官方 Cookbook（转述源：CSDN 2026-05-02，见 SOURCES）。发布时间 2025-10 来自第三方时间线综述，**待验证**。
- **适用于本系统的场景**：
  - 本系统"本地文件即记忆体"理念与 memory tool 文件式设计**同构**，说明方向被头部实践认可。缺口在"谁整理"：现在是 AI 按协议散写（系统/数据/ 各目录、执行口径、agent.json 三处状态），没有统一"记忆写入规范"。
  - 建议映射：确立"状态文件家族"分层——①不可变事件（流水/交易日志）②可版本化计划（decision history）③当前状态（执行口径.json 唯一）④AI 运行记录（新增，对应 Phase 0 #10）⑤知识库。这正是任务书 §6.4。
- **不适用/风险/限制**：memory tool 是 API 层能力，本系统不直接调用该 API，借鉴的是设计模式。
- **采纳建议**：**采纳**（§6.4 状态与历史分离，作为 Phase 4 数据模型主轴）。影响范围：全局数据布局。复杂度：中。

---

## P6. 单 Agent + Guardrails 优先（OpenAI《A practical guide to building agents》）

- **来源与链接**：OpenAI，2025-01 首发（约 32 页）；2026 年出现扩充版（280 页 PDF 转述，**待验证**）。
  - 原始 PDF 入口：https://openai.com/business/automation/ （转述源：火山引擎/知乎中文翻译，见 SOURCES）
- **是什么**：定义 agent = 模型 + 工具 + 指令；建议从**单 Agent + 充分工具**起步，复杂时再上编排（manager-worker / decentralized）；guardrails 分层：相关性校验、工具级白名单、输出校验、**人工介入点（HITL checkpoint）**。
- **解决什么问题**：避免一上来搭多 Agent 编排；给出安全边界分层方法。
- **实际证据**：【事实】"单 Agent 起步 / 何时不上多 Agent / guardrails 分层"结构见于多个独立中文转述（哔哩哔哩 2025-04、火山引擎 2025-08、CSDN 2026-03）。
- **适用于本系统的场景**：
  - 本系统多数 AI 任务（盘前分析、复盘、新闻解读）**单 Agent + 工具（skills/MCP）已足够**；12 角色团队应仅保留给"深度研究档位"（与 P3 结论互证）。
  - guardrails 分层 → 映射到本系统已有资产：sync_agent.py 结构校验 = 输出校验层；execution.py risk_check = 规则校验层；**缺的是人工介入点的标准化**（T2：decision 更新应有用户确认步骤，如同 Claude Code 的 plan mode 批准）。
- **不适用/风险/限制**：guide 面向商用自动化场景，本系统是个人决策支持，guardrails 以"留痕 + 确认"为主，不需要拦截式风控。
- **采纳建议**：**采纳**（AI 架构定位：单 Agent 默认 + 多 Agent 可选档；HITL 确认点进 Decision Lifecycle 设计）。影响范围：Phase 3/4。复杂度：低。

---

## P7. Agent 工具栈与可观测性（OpenAI Responses API / Agents SDK）

- **来源与链接**：OpenAI《New tools for building agents》，2025-03-11。https://openai.com/index/new-tools-for-building-agents/
- **是什么**：Responses API（承接模型+工具的统一层）+ Agents SDK（编排）+ 内置工具（web/file/computer）+ **Tracing 与 Evaluations 作为一等公民**。转述源明确将其分层为：模型层 / 执行层 / 工具层 / 编排层 / **观测层（Tracing/Evaluations）**。
- **解决什么问题**：Agent 系统上线后"跑过什么、为什么这样决策、哪里失败"无处可查。
- **实际证据**：【事实】产品组合与分层解读见 CSDN 2026-04-14 转述（见 SOURCES）；发布日期 2025-03-11/12 多源一致。
- **适用于本系统的场景**：
  - 观测层思想 → 任务书 §6.6 Agent Task Center。Phase 0 发现 AI 运行痕迹散落 phase-* 目录、429 中断靠事后手写披露。**不需要建系统级 tracing**，最小可行版本 = 固定一份 `agent_runs/YYYY-MM-DD-任务.md` 模板（task id / 输入 / 数据截止 / 工具调用摘要 / 结果 / 失败原因 / 用户干预），由 AI 按协议在每次分析后追加——文件即 trace。
- **不适用/风险/限制**：不采用任何 OpenAI 基础设施（本系统本地文件体系）；只采纳"观测层是一等公民"的设计立场。
- **采纳建议**：**借鉴**（Agent Task Center 以 markdown 模板最小化落地，列入 Phase 4）。影响范围：新增一类记录文件。复杂度：低。

---

## P8. 代码优先的多 Agent 框架与内置评估（Google ADK）

- **来源与链接**：Google Agent Development Kit (ADK)，2025-04-09 Google Cloud Next 发布，开源（github.com/google/adk-python）。
- **是什么**：code-first、模块化的 Agent 开发框架：顺序/并行/循环等 workflow agent 原语 + LLM agent 原语并存；事件驱动 Runner 运行时；**内置 evaluation（评估）与部署**。
- **解决什么问题**：把"确定性编排"（workflow agents）与"模型自主"（LLM agents）放在同一框架的两个显式类别里，并原生支持评估。
- **实际证据**：【事实】定位与特性来自 Google 官方站点 adk.dev 与 github 仓库描述（"building, evaluating, and deploying"），日期 2025-04-09 多源一致（百度百科、腾讯云）。
- **适用于本系统的场景**：
  - workflow agents vs LLM agents 的显式二分 → 任务书 §6.2 的工程化落地参照：本系统"确定性流程"（rebuild/mtf/回测）与"AI 流程"（协议各步骤）应像 ADK 一样**在文档层面就分成两类显式类别**，而不是都写在 650 行协议里。
  - 内置 eval → P4 呼应：评估不是外挂，是框架级组件；本系统至少应有"数据新鲜度 + 输出完整性"两个 eval。
- **不适用/风险/限制**：ADK 是 Python 服务框架，本系统不引入该依赖；仅采纳概念划分。
- **采纳建议**：**借鉴**（协议重组时把"确定性流程 / AI 流程"显式分区）。影响范围：协议结构。复杂度：低。

---

## P9. 工具边界标准化（MCP）

- **来源与链接**：Anthropic《Introducing the Model Context Protocol》，2024-11-25。https://www.anthropic.com/news/model-context-protocol ；2025-12 有移交中立基金会（Agentic AI Foundation / Linux Foundation）的新闻报道（**待验证**，来源：bilibili AI 日报 2025-12-11）。
- **是什么**：模型连接外部数据源/工具的开放标准协议。
- **解决什么问题**：每个工具一套私有集成方式，越加越乱。
- **实际证据**：【事实】本系统已实际使用 MCP：hithink-finance MCP（第0层）+ opencode.json 曾配置 fuyao MCP（2026-11-22 已删除）。
- **适用于本系统的场景**：本系统"MCP 优先"已是协议第0层规则，方向与业界一致。剩余工作是**权限边界**：任务书 §6.8 要求所有自动化可理解、可停止——应在协议中给每类工具标"只读/可写文件/可联网/涉资金"四级权限标签。
- **不适用/风险/限制**：无重大风险；注意 MCP 生态工具质量参差，第0层规则已有"有界重试"约束。
- **采纳建议**：**采纳**（工具权限标签，Phase 4 权限与人工审批设计）。影响范围：协议、Skill 清单。复杂度：低。

---

## 小结：公司实践对本系统的五条直接结论

1. 确定性环节全部固化 workflow（现状正确，**维持**）；AI 只做综合研判（P1/P6）。
2. 多 Agent 保留为低频"深度研究档"，日常监控靠确定性脚本 + 事件驱动（P3，回应假设 2/3）。
3. 状态与历史分离是记忆体设计的主轴，"本地文件即记忆体"方向被头部实践认可，缺的是**写入规范**而非介质更换（P5，任务书 §6.4）。
4. 可观测性以"文件即 trace"最小化落地，不建系统（P7，§6.6）。
5. 质量回归 + eval 是必需品而非奢侈品——质量退化无天然报错（P4/P8，T11）。
