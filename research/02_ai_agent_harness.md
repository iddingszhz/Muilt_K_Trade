# 02 AI Coding Agent / Harness 研究论文与开源实现

> Phase 1 交付物｜调查日期：2026-11-22｜标注体系：【事实】/【推断】/【类比】（同 01 号文档）
> 映射锚点：T2（decision 无受控更新通道）、T11（无自动化测试）、多 Agent 收口、复盘学习闭环、Agent Task Center

---

## H1. TradingAgents：金融多 Agent 的角色分工与"决策记忆"（最贴近本系统的开源实现）

- **来源与链接**：
  - 论文：Xiao, Sun, Luo, Wang. *TradingAgents: Multi-Agents LLM Financial Trading Framework*. arXiv:2412.20138（v1 2024-12，v7 转述见 CSDN 2025-09-01）http://arxiv.org/pdf/2412.20138v7
  - 仓库：https://github.com/TauricResearch/TradingAgents （本次已实地 Fetch README 核实）
- **是什么**：模拟交易公司分工的多 Agent 框架（基于 LangGraph）：分析师团队（基本面/情绪/新闻/技术）→ 研究员多空辩论 → 交易员 → 风险管理团队 + Portfolio Manager **审批交易提案**后才进模拟交易所。README 明确声明仅供研究、不构成投资建议。
- **解决什么问题**：单次 LLM 分析缺乏角色对抗与风险制衡；多轮辩论产生更稳的决策结构。
- **实际证据**（2026-11-22 实地 Fetch）【事实】：
  - 四分析师 + 多空研究员辩论 + 交易员 + 风险团队 + Portfolio Manager 审批，与本系统 12 角色结构**高度同源**（本系统 phase-* 产物命名 11-tech/21-bull/40-trader/51-53-risk/60-risk-director 与之几乎一一对应）。
  - **Memory log（默认开启）**：每次运行追加决策至 `~/.tradingagents/memory/trading_memory.md`；**后续运行会"结算"已过持有期的历史决策**（算实际收益和相对基准 alpha）并生成反思段落；Portfolio Manager 读取同 ticker 近期决策与其他 ticker 的教训。
  - **Checkpoint resume（`--checkpoint`）**：LangGraph 每节点存状态，崩溃从最后成功步骤恢复，成功后自动清除。
  - 当前版本 v0.7.1（2026-10）；多 Provider 支持。
- **适用于本系统的场景**：
  1. **决策记忆闭环（直接补 T2 与复盘缺口）**："每次裁决落盘 → 到期结算 → 生成反思 → 供下次裁决引用"正是本系统缺的"研究→决策→复盘→学习"闭环的可复制实现。映射：agent.json 落盘后，应在 decision 到期/触发时**结算并追加到复盘记录**，新裁决 prompt 中引用历史结算。
  2. **断点续跑**：本系统 11-06 曾因 429 中断靠手工披露续跑——LangGraph 式 checkpoint 思路可降级为"phase-* 目录 + 步骤清单"，已完成步骤标记，中断续跑不重复分析。
  3. Portfolio Manager 审批位 → 对应本系统"用户批准"（任务书 §6.8）：审批不是角色装饰，是流程必经节点。
- **不适用/风险/限制**：TradingAgents 面向美股全自动模拟盘；A股 T+1/涨跌停/整手无原生支持（本系统回测 README 已验证过同类结论）；多 LLM API 成本高；其"辩论轮次"对本系统单股小资金场景可能过度。
- **采纳建议**：**采纳**（决策记忆结算闭环）+ **借鉴**（checkpoint resume 的文件化降级版；审批必经节点）。影响范围：协议 S1-S5 收口章节、复盘体系。复杂度：中。

---

## H2. MAST：多 Agent 系统失败分类学（Why Do Multi-Agent LLM Systems Fail?）

- **来源与链接**：Cemri, Pan, Yang, Agrawal 等（UC Berkeley 等），arXiv:2503.13657，v1 2025-03-17 / v3 2025-10-26。https://arxiv.org/abs/2503.13657
- **是什么**：对多个真实框架（LangGraph、AutoGen、CrewAI、MetaGPT、OctoTools）建 audit 库，归纳出 **MAST 分类法**：3 大类失败——① Specification Issues（系统设计/任务规范问题）② Inter-Agent Misalignment（角色间失准：不听话、信息丢失、重启、无关推论）③ Task Verification（验证缺失：过早停止、结果未验证）；17 个失败模式；用该分类法标注系统可**降低失败率约 15.6%**（转述源：CSDN/ICLR 2025 报道）。
- **解决什么问题**：多 Agent 系统的失败无共同语言，无法系统化定位与预防。
- **实际证据**：【事实】三大类+17 模式结构来自论文摘要与多篇独立转述；15.6% 为二次转述，**待验证**。
- **适用于本系统的场景**（对照 Phase 0 实测）：
  - **Task Verification 类失败已实际发生**：11-19 多 Agent 分析完成但结论未进 decision（过早停止/结果未验证）；协议里"分析结束≠任务结束"条款正是对该失败模式的修补条款，但只有约定没有机制。
  - **Inter-Agent Misalignment 类**：11-06 流程披露"成员 429 中断，主理人按同一角色结构补齐"——信息在角色间传递靠人工，丢失/失真无检测。
  - **Specification 类**：协议 v3 目录章节重组笔误（系统/系统/、个人交易/个人交易/）就是 spec 质量问题。
  - → Phase 4 的 Agent 架构设计应内置 MAST 自检清单：每次多 Agent 运行收口时检查三类失败信号。
- **不适用/风险/限制**：MAST 样本来自通用任务 benchmark，投资场景特有失败（数据口径错）未被覆盖，需增补本系统特有模式（如复权口径混用）。
- **采纳建议**：**采纳**（作为 Agent 收口校验的设计清单）。影响范围：sync_agent.py 校验扩展 / 协议。复杂度：低。

---

## H3. Harness Engineering：从"提示词工程"到"驾驭工程"

- **来源与链接**：概念由 Andrej Karpathy 2025 年中推广（context engineering 推文）；2026 年出现系统化综述文章，如澎湃《一文带你看懂 Harness Engineering》（2026-04-16）https://www.thepaper.cn/newsDetail_forward_32974281 ；百度百科"上下文工程"词条将其列为 2026 年演进概念。
- **是什么**：Harness = Agent 的执行骨架（工具集、上下文注入、权限、循环、验证、恢复）。主张：与其优化单次提示，不如工程化整个执行环境——agent 的产出质量主要由 harness 决定。
- **解决什么问题**：同一个模型在不同 harness 下表现天差地别，差异不在模型而在环境工程。
- **实际证据**：【事实】概念演进时间线（prompt engineering → context engineering → harness engineering）来自综述文章；Karpathy 原推为二手转述，**待验证**。
- **适用于本系统的场景**：【推断】本系统的 harness 就是 `工作流协议.md + skills + 数据目录布局 + 看板构建链`。Phase 0 结论"程序读取层收口成功、AI 写入层靠自觉"本质是 **harness 中'写路径'缺少工具约束**。借鉴方向：把协议中的纪律条款尽量转化为 harness 机制（校验脚本、模板、受控命令），而不是依赖 AI 阅读理解协议文字——例如 decision 更新做成受控命令（类比 update.py --持仓 的成功先例）。
- **不适用/风险/限制**：概念新且缺乏严格论文支撑，设计时不应引用为"成熟结论"，只作方向参考。
- **采纳建议**：**借鉴**（"条款工具化"原则：凡是靠 AI 自觉的规则，优先改造成脚本/校验/模板）。影响范围：Phase 4 系统设计全局原则。复杂度：中。

---

## H4. 面向 Agent 的项目文档设计（Context Engineering for AI Agents in Open-Source Software）

- **来源与链接**：*Context Engineering for AI Agents in Open-Source Software*，2025-10-24（转述源：腾讯云开发者社区 2026-07-13，见 SOURCES；论文原 arXiv 编号**待验证**）。
- **是什么**：研究"给 agent 读的 README"如何设计：传统 README 为人写，agent 需要不同的入口——明确任务路由、机器可查的命令表、按需展开的细节分层。
- **解决什么问题**：agent 在大仓库里找不到、找错、找多上下文。
- **实际证据**：【事实】核心主张来自转述；与本机可验证事实一致：Claude Code 用 CLAUDE.md 作为 agent 专用文档入口（见 01-P5 关联）。
- **适用于本系统的场景**：`工作流协议.md` 正是本系统的"agent README"，但它是单文件 650 行，触发词表、数据层级、目录结构、各流程细节混在一起。按本文主张应拆为：**入口层（路由+触发词表，<100 行）→ 流程层（按需加载）→ 参考层（数据字典/接口规范）**。README.md（人读）与协议（agent 读）的分工已经存在，方向对。
- **不适用/风险/限制**：拆分会引入"AI 忘了加载细节文件"的新失败模式（MAST Specification 类）；需要路由表强约束。
- **采纳建议**：**借鉴**（协议分层，与 01-P2 合并为同一行动项，Phase 4 执行）。影响范围：工作流协议结构。复杂度：中。

---

## H5. Verification 优先于生成（Agent 评测通用原则）

- **来源与链接**：综合来源：OpenAI Agents 栈观测层（01-P7）、Google ADK 内置 eval（01-P8）、Anthropic postmortem（01-P4）。作为交叉验证的统一原则记录。
- **是什么**：三家头部实践收敛于同一立场：**Agent 系统的可靠性主要来自"事后验证机制"而非"事前提示词优化"**——验证分层为：结构校验（schema）→ 数值/规则校验（deterministic）→ 语义抽检（LLM-as-judge）→ 人工抽检。
- **解决什么问题**：生成不稳定的现实只能靠验证兜底。
- **实际证据**：【事实】分层思想在三家的公开材料中均有独立出处（01 文档已引）；无单一论文可引，故作"综合原则"记录。
- **适用于本系统的场景**：本系统验证资产盘点——
  - 已有：sync_agent 结构校验（schema 层）✔、execution.risk_check 规则校验（规则层）✔、数据完整性 Checkpoint（缺失检测，AI 行为）△
  - 缺：数值边界断言（指标范围/价格合理性）、语义抽检（结论与数据一致性）、**没有一处 LLM-as-judge**
  - 策略铁律"后端算、前端只渲染"（避免 JS 双实现漂移）本身就是 verification 优先的实例——已是好实践。
- **不适用/风险/限制**：LLM-as-judge 成本与误判；个人系统可只做抽查而非全量。
- **采纳建议**：**采纳**（验证四层模型进 Phase 4 Evals 设计；先补数值断言层）。影响范围：rebuild/sync_agent/数据质量。复杂度：中。

---

## H6. Intervention Recording（用户干预留痕）

- **来源与链接**：任务书 §3.2 点名的研究方向；实践出处：Claude Code best practices 中"AI 与人的分工与计划确认"（Anthropic，2025，https://www.anthropic.com/engineering/claude-code-best-practices ）；OpenAI guide 的 HITL checkpoint（01-P6）。
- **是什么**：记录"人对 AI 产出的修改/否决/纠偏"—— intervention 是最宝贵的偏好数据，不留痕则 AI 重复犯错。
- **解决什么问题**：用户改了 AI 的结论但系统不知道为什么，下次给出同样结论。
- **实际证据**：【事实】Claude Code 的 plan mode 审批、CLAUDE.md 偏好沉淀机制均属此范式（多源转述一致）。
- **适用于本系统的场景**：Phase 0 已有现成案例——执行口径.json 的 history[] 记录了 7 次口径变更及原因（"10-26 用户口径（后判定有误）"），这就是 intervention recording 的雏形，且质量不错。缺口：**decision 层的干预没有留痕机制**（用户推翻裁决要走多 Agent 重跑，没有"用户否决原因"字段）。
- **不适用/风险/限制**：留痕增加用户负担；应以"结构化字段 + 可选备注"降低成本。
- **采纳建议**：**采纳**（Decision Lifecycle 增加 user_override 记录位）。影响范围：执行口径 schema。复杂度：低。

---

## H7. Task Specification：把"任务"变成一等对象

- **来源与链接**：任务书 §3.2 点名方向；实践出处：MAST Specification 类（H2）+ OpenAI guide 任务拆解建议（"提示 Agent 分解任务、定义清晰动作"，哔哩哔哩中文转述 2025-04）。
- **是什么**：Agent 任务的规范（目标、范围、输入、数据截止、验收标准）应当结构化，而不是一段自然语言。
- **解决什么问题**：规范不清是 MAST 三大类失败之首。
- **实际证据**：【事实】OpenAI guide 明确建议"提供更小更清晰的步骤以最小化模糊性"。
- **适用于本系统的场景**：本系统触发词表（协议 20+ 条）实际是隐式 task spec。升级方向：每类高频任务定义"输入清单 + 数据截止要求 + 验收标准 + 收口物"，AI 按模板生成任务记录（与 01-P7 文件即 trace 合并落地）。
- **不适用/风险/限制**：模板过多会拖慢低频任务；只对高频任务（复盘、盘前、多 Agent）模板化。
- **采纳建议**：**借鉴**（高频任务模板化，Phase 2/4 落地）。影响范围：协议。复杂度：低。

---

## 小结：Harness 层面对本系统的四条结论

1. **决策记忆闭环**（H1）是单条价值最高的借鉴：裁决落盘 → 到期结算 → 反思 → 反哺下次裁决，同时修复 T2 与复盘缺口。
2. MAST 三类失败（H2）可作为现成的收口自检清单，本系统已发生的失败恰好各占一类。
3. "条款工具化"（H3）：协议纪律尽量转为校验脚本/受控命令/模板，是 Phase 4 的全局设计原则。
4. 验证四层（H5）+ 干预留痕（H6）补齐 T11 与用户偏好沉淀。
