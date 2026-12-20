# SOURCES：Phase 1 来源索引与证据记录

> 索引规则：每条含 链接｜标题｜作者/组织｜日期（可查时）｜引用的具体内容｜对本系统的启示｜核实方式
> 核实方式：〔实地〕= 本次直接访问原文/Fetch；〔转述〕= 经由第三方文章交叉印证；〔待验证〕= 仅单一来源或无法确认

## A. 公司工程实践（对应 01_mature_practices.md）

| # | 来源 | 日期 | 引用内容 | 启示 | 核实 |
|---|---|---|---|---|---|
| A1 | Anthropic《Building effective agents》 https://www.anthropic.com/engineering/building-effective-agents | 2024-12-19（Erik Schluntz & Barry Zhang，转述源知乎 2026-04-30 与百度百科 2024-12-20 一致） | 五种模式（chaining/routing/parallelization/orchestrator-workers/evaluator-optimizer）+ agent；最成功实现用简单可组合模式而非复杂框架 | 确定性 workflow 优先原则；多 Agent 仅限低频深度档 | 〔转述〕原文 URL 多源一致，未逐字读原文 |
| A2 | Anthropic《Effective context engineering for AI agents》 https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents | 2025-09-29（CSDN 时间线综述） | attention budget / context rot；just-in-time 检索、压缩、结构化笔记、子代理隔离四策略 | 协议分层化；状态文件家族分层 | 〔转述〕 |
| A3 | Anthropic《How we built our multi-agent research system》 https://www.anthropic.com/engineering/built-multi-agent-research-system | 2025-06-13 | 多智能体较单 Agent Opus 4 高 90.2%（内部研究评测）；token 消耗约聊天 15 倍；orchestrator-worker 架构；生产可靠性教训 | 多 Agent 增益前提=广度优先并行可拆；日常监控不走多 Agent | 〔转述〕多源（CSDN×2、掘金、知乎）数字一致 |
| A4 | Anthropic《A postmortem of three recent issues》 https://www.anthropic.com/engineering/a-postmortem-of-three-recent-issues | 2025-09-17 前后（腾讯云 2025-09-18、bilibili 2025-09-18、知乎 2025-09-21） | 三基础设施 bug（路由/输出约束/TPU 编译器）致质量退化无告警、社区先行发现 | 质量回归无天然报错 → 需数据/输出断言 | 〔转述〕多源一致 |
| A5 | Anthropic《Claude Code best practices》 https://www.anthropic.com/engineering/claude-code-best-practices | 2025（首发约 2025-04；转述 CSDN 2025-06-19） | CLAUDE.md 项目记忆、plan mode 审批、explore-plan-code-commit、TDD、子代理 | 协议=agent 记忆的定位；HITL 审批范式；intervention recording | 〔转述〕 |
| A6 | Anthropic memory tool / context editing（官方文档+Cookbook） https://docs.anthropic.com/en/docs/agents-and-tools/tool-use/memory-tool | 发布 2025-10（待验证）；clear_tool_uses_20250919 / clear_thinking_20251015 策略〔实地转述 CSDN 2026-05-02〕 | 文件式 agent 自管理记忆；自动上下文清理 | 状态与历史分离（任务书 §6.4）有头部实践背书 | 〔转述〕发布日期待验证 |
| A7 | OpenAI《A practical guide to building agents》 https://openai.com/business/automation/ | 首发 2025-01；2026 扩充版（280 页 PDF 转述，待验证） | agent=模型+工具+指令；单 Agent 起步；编排两模式；guardrails 分层 + HITL | 单 Agent 默认 + guardrails 分层映射本系统校验资产 | 〔转述〕多源（bilibili 2025-04、火山引擎 2025-08、CSDN 2026） |
| A8 | OpenAI《New tools for building agents》 https://openai.com/index/new-tools-for-building-agents/ | 2025-03-11/12（多源一致） | Responses API + Agents SDK + 内置工具 + Tracing/Evaluations 一等公民 | 观测层思想 → 文件即 trace 的最小 Agent Task Center | 〔转述〕 |
| A9 | Google ADK https://adk.dev/ + https://github.com/google/adk-python | 2025-04-09（Google Cloud Next，百度百科/腾讯云一致） | code-first；workflow agents 与 LLM agents 显式二分；事件驱动 Runner；内置 evaluation | 协议中"确定性流程/AI 流程"显式分区 | 〔转述〕+〔实地〕GitHub 搜索结果 |
| A10 | Anthropic MCP 发布 https://www.anthropic.com/news/model-context-protocol | 2024-11-25 | 工具连接开放标准 | 本系统"MCP 优先"方向一致；补权限标签 | 〔转述〕；2025-12 移交中立基金会消息待验证 |

## B. 论文与 Harness 研究（对应 02_ai_agent_harness.md）

| # | 来源 | 日期 | 引用内容 | 启示 | 核实 |
|---|---|---|---|---|---|
| B1 | TradingAgents 论文 arXiv:2412.20138（Xiao, Sun, Luo, Wang；UCLA 等） http://arxiv.org/pdf/2412.20138v7 | v1 2024-12（v7 转述 CSDN 2025-09-01） | 分析师/多空辩论/交易员/风控角色结构与动态讨论 | 本系统 12 角色同源验证；辩论收口结构 | 〔转述〕 |
| B2 | TradingAgents GitHub https://github.com/TauricResearch/TradingAgents | 实地访问 2026-11-22；v0.7.1（2026-10） | 【实地核实】LangGraph 编排；Memory log 默认开启（决策落盘→到期结算→反思→PM 引用）；Checkpoint resume（SQLite 节点级）；PM 审批必经；仅供研究声明 | 决策记忆结算闭环 = T2 与复盘缺口的最直接参照 | 〔实地〕 |
| B3 | MAST 论文《Why Do Multi-Agent LLM Systems Fail?》 arXiv:2503.13657 https://arxiv.org/abs/2503.13657 | v1 2025-03-17 / v3 2025-10-26（Cemri, Pan 等，Berkeley 等） | 3 大类失败（Specification / Inter-Agent Misalignment / Task Verification）17 模式；标注可降失败率约 15.6%（此数字转述，待验证） | 收口自检清单；本系统已发生失败各占一类 | 〔实地〕arXiv 页面 +〔转述〕 |
| B4 | Harness Engineering 综述（澎湃） https://www.thepaper.cn/newsDetail_forward_32974281 | 2026-04-16 | prompt→context→harness engineering 演进；harness=执行骨架 | "条款工具化"设计原则 | 〔转述〕概念新，不作成熟结论 |
| B5 | 《Context Engineering for AI Agents in Open-Source Software》（腾讯云转述） https://cloud.tencent.com/developer/article/2708516 | 2025-10-24（转述标注） | agent 专用 README 设计：任务路由、机器可查命令表、按需分层 | 协议分层（入口/流程/参考三层） | 〔转述〕原文 arXiv 编号待验证 |
| B6 | 验证分层综合原则（OpenAI 观测层 + Google ADK eval + Anthropic postmortem 交叉） | 见 A4/A8/A9 | 结构校验→规则校验→语义抽检→人工抽检四层 | T11 对应：先补数值断言层 | 〔综合〕无单一论文 |
| B7 | Claude Code 干预留痕与审批（同 A5） | 2025 | plan mode 审批、CLAUDE.md 偏好沉淀 | decision 层增加 user_override 记录位 | 〔转述〕 |

## C. 投资产品（对应 03_investment_products.md）

| # | 来源 | 日期 | 引用内容 | 启示 | 核实 |
|---|---|---|---|---|---|
| C1 | TradingView 官方 https://www.tradingview.com/ + 百度百科词条 + awesome-pinescript GitHub | 平台 2011 年成立；用户超 1 亿（2025） | Watchlist 自定义字段/Screener templates/Alerts（价格+指标+webhook）/Heatmap；Pine 警报 webhook 是程序化执行标准桥 | 自选+静态触发条件；脚本化监控；按任务分页哲学 | 〔转述〕页面细节未逐一登录验证 |
| C2 | OpenBB https://openbb.co/ + https://github.com/OpenBB-finance/OpenBB + backends-for-openbb + openbb-agents | 访问 2026-11-22；公司 2022 成立（百度百科） | "Open Data Platform for analysts, quants and AI agents"；provider 抽象数据层；Workspace widget；agent 集成开源 | 统一数据层 = T9 前置工程 | 〔转述〕+〔实地〕搜索结果页 |
| C3 | QuantConnect https://www.quantconnect.com/ + LEAN https://www.lean.io/ | 访问 2026-11-22 | 事件驱动引擎；回测与实盘同一套策略代码；Research→Backtest→Paper→Live 阶梯 | 策略状态机 + shadow 跟踪档 | 〔转述〕官方站点自述 |
| C4 | TradingJournal.com https://tradingjournal.com/ | 2026（对比门户） | TradeZella/Tradervue/TraderSync/Edgewonk 并列比较 | journal 类目确认 | 〔转述〕 |
| C5 | TraderSync 评测（StockBrokers.com） https://www.stockbrokers.com/review/tools/tradersync | 2026-08-14 | 自动导入成交→逐笔打标签（策略/情绪/错误）→聚合分析→教练式反馈 | 错误 taxonomy；决策质量≠结果 | 〔转述〕 |
| C6 | Edgewonk https://edgewonk.com/ + Tradervue（Lightspeed 页） https://lightspeed.com/trading-platforms/trader-tools/tradervue | 访问 2026-11-22 | 情绪/纪律评分、自定义潜能指标；策略标签与优化 | Playbook 显式化 + 命中率检验 | 〔转述〕官方站点自述 |
| C7 | 微信公众号《收盘后最怕的不是亏钱…17 个代表性产品结构化比较》 https://mp.weixin.qq.com/s?__biz=MzAwMTIzODY3MQ==&mid=2649859253&idx=1&sn=565647256fa3d7d60239f827918951e9&scene=27 | 2026-07-24 | journal 类产品价值="把决策过程变成可分析的数据"；每笔交易关联策略标签/时间/MAE/截图/心理状态/错误 | S7 复盘设计参照 | 〔转述〕 |
| C8 | Ghostfolio https://github.com/ghostfolio/ghostfolio | 实地访问 2026-11-22 | 【实地核实】AGPL v3；"personal use in continuous operation"；self-hosting 专项章节；隐私与数据所有权主张 | 三层资产结构；个人自托管路线可行性 | 〔实地〕 |
| C9 | Wealthfolio https://wealthfolio.app/ | 访问 2026-11-22 | "Private, open-source investment tracker"，本地优先桌面形态 | 个人系统不需云后端的佐证 | 〔转述〕官方站点自述 |

## D. 开源项目补充（对应 04_open_source_projects.md）

| # | 来源 | 引用内容 | 核实 |
|---|---|---|---|
| D1 | Tauric Research GitHub https://github.com/TauricResearch | 仓库族谱与使命声明 | 〔实地〕 |
| D2 | TradingAgents 百度百科 https://baike.baidu.com/item/TradingAgents/67808954 | 2024-12-28 发布；71,400+ stars（2026-05 初）；v0.2.x 迭代记录 | 〔转述〕 |
| D3 | LEAN 多源转述（CSDN 2026-09-05、腾讯云 2025-05-23、lean.io） | C# 事件驱动；Python/C# 双语言；Docker 回测；数百示例策略 | 〔转述〕 |
| D4 | freqtrade 否决证据（本系统 `system/scripts/backtest/README.md`，2026-11-02 实测） | ashare 不在 ccxt 白名单等三条门禁证据；A 股 T+1/整手无原生支持 | 〔实地·本仓库〕 |
| D5 | Google adk-python https://github.com/google/adk-python | "building, evaluating, and deploying" 官方自述；Task API 结构化委派 | 〔实地〕搜索结果页 |

## E. 事实 / 推断 / 待验证 汇总声明

- **〔实地〕核实 3 项**：TradingAgents 仓库（架构/记忆/续跑/版本）、Ghostfolio（许可证/定位/技术栈）、本系统 freqtrade 否决记录。
- **〔转述〕为主的内容**：公司工程文章的具体数字（90.2%、15× token、15.6%）均为多源一致的二手转述，未逐字比对原文——Phase 4 引用决策时若成为关键依据，应回到原文复核。
- **〔待验证〕清单**：① memory tool 发布月份（2025-10，单一时间线源）；② OpenAI 指南 2026 扩充版存在性；③ TradingAgents/OpenBB/LEAN 许可证具体条款（社区普遍记录 Apache-2.0/AGPL，未逐字看 LICENSE 文件，唯 Ghostfolio AGPLv3 已实地核实）；④ B5 论文 arXiv 编号；⑤ MCP 移交中立基金会；⑥ TradingAgents 星标数。
- **未伪造声明**：本文档无任何虚构来源；无法访问的细节（如产品内部页面截图）一律未写。
