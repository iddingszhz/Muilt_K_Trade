# 04 开源项目对比调查

> Phase 1 交付物｜调查日期：2026-11-22｜标注体系：【事实】/【推断】/【类比】
> 调查方式：GitHub 仓库 README/文档级调查（TradingAgents、Ghostfolio 本次实地 Fetch 核实；其余以官方站点与多源转述核实，未逐行读源码的标注"待验证"）
> 映射锚点：T9 多标的、T2 决策通道、S8 Labs、现自建回测器的关系

---

## O1. TradingAgents（Tauric Research）——多 Agent 金融分析框架

- **来源与链接**：https://github.com/TauricResearch/TradingAgents ｜论文 arXiv:2412.20138（详见 02-H1）
- **定位与目标用户**：研究者/量化爱好者；模拟交易公司分工的多 Agent 决策框架，**仅供研究，明确声明不构成投资建议**。
- **核心信息架构/模块**【事实，本次 Fetch】：
  - Analyst Team（fundamentals / sentiment / news / technical 四分析师）→ Researcher Team（多空辩论）→ Trader（择时择量）→ Risk Management（三角色辩论式风控）→ **Portfolio Manager 审批**后送模拟交易所。
  - 基于 LangGraph（节点式编排）；多 LLM Provider（OpenAI/Anthropic/Google/DeepSeek/Qwen/GLM/Ollama 本地等）。
  - **Memory log 默认开启**：决策落盘 markdown；到期自动"结算"历史决策（算实际收益与 alpha）生成反思；PM 读取历史教训。**Checkpoint resume** 可选（SQLite，节点级恢复）。
  - 版本 v0.7.1（2026-10）；GitHub 星标超 71,400（2026-05 初，百度百科转述）。
- **许可证/活跃度**：仓库有 LICENSE 文件（具体条款页面未逐字显示，社区普遍记录为 Apache-2.0——**待复核**）；活跃度高（v0.7.x 快速迭代）。
- **可借鉴点**：角色分工表、辩论收口、决策记忆结算、断点续跑、审批必经节点（详见 02-H1 四条映射）。
- **不适合照搬**：全自动决策链（本系统交易必须用户批准）；其数据层偏美股（A股覆盖有限，转述源明确提及）；高频角色辩论的成本。
- **与现有系统的对照**：本系统 12 角色结构与该框架同源，但**缺它三样东西**：决策记忆结算、断点续跑、把"审批"做成流程节点而非口头约定。
- **结论**：**借鉴为主**——它验证了"角色对抗 + 记忆沉淀"路线有效性；本系统不需要引入 LangGraph 依赖。

---

## O2. OpenBB（OpenBB-finance）

- **来源与链接**：https://github.com/OpenBB-finance/OpenBB ；https://openbb.co/ ；backends-for-openbb、openbb-agents 仓库
- **定位与目标用户**："Open Data Platform for analysts, quants and AI agents"（仓库自述）；分析师/量化/个人研究者的开源金融数据与研究平台。
- **核心信息架构/模块**【事实+推断】：
  - **OpenBB Platform**：Python 数据层，统一函数接口 + **provider 插件体系**（同一下调多数据源），结果统一 schema；
  - **OpenBB Workspace**：widget 化研究工作台 + AI Copilot；企业版，后端与 agent 集成已开源（backends-for-openbb）；
  - openbb-agents：R&D 性质的 LLM agent 玩具场（转述源 2024-12：定位 experimental）。
- **数据模型与数据来源**：provider 抽象屏蔽差异；数据函数覆盖股票/基金/宏观/新闻。
- **用户主要流程**：装 provider → 数据函数调用 → workspace widget 组装 → agent 调数据函数生成分析。
- **许可证/活跃度**：AGPL-3.0（社区普遍记录，**待复核**——AGPL 对集成方式有传染性约束，个人自用无碍）；公司化运营，活跃。
- **可借鉴点**：**provider 抽象 = 本系统数据源降级链的正规化方向**（T9 多标的的前置工程）；widget 信息架构参考。
- **不适合照搬**：Python 包依赖链重；A股 provider 生态弱；Workspace 企业版边界不清。
- **结论**：**借鉴**（数据层抽象设计；不引入框架）。

---

## O3. QuantConnect LEAN

- **来源与链接**：https://github.com/QuantConnect/Lean ；https://www.lean.io/
- **定位与目标用户**："world's leading open-source quantitative trading technology"（官方自述）；算法交易者。
- **核心信息架构/模块**【事实，官方站点+多源转述】：
  - C# 事件驱动引擎，Python/C# 双语言策略，**回测与实盘同一套策略代码**（核心卖点）；
  - 多资产（股票/期货/期权/外汇/加密），模块化 brokerage/data feed 插件；
  - 数百个官方示例策略；lean CLI（本地 Docker 回测）。
- **风险与验证机制**：参数优化、out-of-sample、paper→live 阶梯。
- **许可证/活跃度**：Apache-2.0【事实，官方仓库普遍记录，**待复核**】；高度活跃。
- **可借鉴点**：
  1. **事件驱动架构**：`OnData/OnOrderEvent` 回调模型——本系统"计划触发"（C1-C6/T1/E1 条件单）本质是同一模型的文件版；
  2. **Paper/Shadow 阶段**：策略上线前先模拟跟踪（任务书 S8 候选流程有此档，本系统完全缺失）；
  3. 回测-实盘同代码的"零漂移"原则 → 本系统铁律"后端算前端渲染"同源。
- **不适合照搬**：C#/.NET + Docker 对个人文件型系统过重；**本项目回测 README 已实测并记录 freqtrade 不可行的三条证据，同理 LEAN 对 A 股 T+1/整手/印花税也无原生支持**——自建轻量回测器（现状）是对的选择。
- **结论**：**借鉴概念**（策略状态机、shadow 跟踪、事件驱动表述），**不引入引擎**。现有自建回测器维持。

---

## O4. Ghostfolio

- **来源与链接**：https://github.com/ghostfolio/ghostfolio （本次实地 Fetch）
- **定位与目标用户**：个人财富管理 / 组合追踪；"designed for personal use in continuous operation"。
- **核心信息架构/模块**【事实，本次 Fetch】：账户聚合 → 持仓 → 绩效/回撤/资产配置；Angular + NestJS + PostgreSQL + Prisma + Redis；官方 Docker 多架构镜像；强调 self-hosting（家庭服务器生态支持列表）与隐私/数据所有权。
- **许可证/活跃度**：**AGPL v3**（页面徽章明确）【事实】；活跃（官方云 + 自托管双轨）。
- **可借鉴点**：自托管 + 数据所有权路线对个人投资系统可行性的验证；"账户→持仓→配置"三层结构（详见 03-I5）。
- **不适合照搬**：全栈数据库应用的运维成本对本系统完全不必要。
- **结论**：**借鉴结构**，不引入。

---

## O5. Wealthfolio

- **来源与链接**：https://wealthfolio.app/
- **定位与目标用户**："Private, open-source investment tracker"——桌面端、本地优先的个人投资追踪。
- **核心信息架构**【事实，官方站点】：本地数据存储、投资组合与绩效追踪、桌面应用形态。
- **许可证/活跃度**：开源（具体许可证**待验证**）；个人开发者主导。
- **可借鉴点**：**桌面/本地优先形态**证明"个人投资系统不需要云后端"是可行路线——本系统 本地文件体系同理。
- **不适合照搬**：功能以被动追踪为主，无决策流程概念。
- **结论**：**路线佐证**级参考。

---

## O6. freqtrade（已实测否决的先例，记录于本系统回测 README）

- **来源与链接**：https://github.com/freqtrade/freqtrade ；本系统 `system/scripts/backtest/README.md`（2026-11-02 实测记录）
- **定位**：开源加密货币算法交易机器人（GPL-3.0，社区普遍记录）。
- **关键事实**【事实，本系统 README】：阶段 0 门禁实测三条证据（ashare 不在 ccxt 白名单、本机 tempdir 探测失败、A1 失败即否决）→ 按预定机械化门禁转自建轻量回测器；freqtrade 对 T+1/涨跌停/印花税非对称/100 股整手**全部无原生支持**。
- **可借鉴点**：**"先门禁实测、按预定规则决策、留证据"的技术选型纪律**——这次选型是本系统文档化质量最高的决策之一，应作为今后选型流程的模板。
- **结论**：**纪律模板**（选型方法论），非技术借鉴。

---

## O7. Google adk-python（框架级参照）

- **来源与链接**：https://github.com/google/adk-python ；https://adk.dev/
- **定位**：Google 官方开源 Agent 开发工具包（code-first，workflow agents 与 LLM agents 显式二分，内置评估与部署）。
- **许可证/活跃度**：Apache-2.0【事实，仓库描述】；Google 官方维护。
- **可借鉴点**：workflow/LLM agent 二分法与内置 eval 的框架级地位（详见 01-P8）。
- **不适合照搬**：本系统不引入 Python agent 框架——AI 流程由 WorkBuddy 会话承担，编排已由协议承担。
- **结论**：**概念借鉴**。

---

## 对比总表

| 项目 | 许可证 | 语言/栈 | 与本系统关系 | 采纳级别 |
|---|---|---|---|---|
| TradingAgents | Apache-2.0（待复核） | Python + LangGraph | 12 角色同源；缺它的决策记忆/续跑/审批节点 | 借鉴（闭环设计） |
| OpenBB | AGPL-3.0（待复核） | Python 数据层 + 工作台 | 数据源降级链的正规化方向 | 借鉴（数据层抽象） |
| LEAN | Apache-2.0（待复核） | C# 事件驱动 | 回测已自建；借策略状态机/shadow | 概念借鉴 |
| Ghostfolio | AGPL v3【已核实】 | Angular+NestJS | 自托管路线佐证；三层资产结构 | 借鉴（信息架构） |
| Wealthfolio | 待验证 | 桌面应用 | 本地优先路线佐证 | 路线佐证 |
| freqtrade | GPL-3.0 | Python | 已实测否决；留选型纪律模板 | 纪律模板 |
| adk-python | Apache-2.0 | Python 框架 | workflow/agent 二分 + eval | 概念借鉴 |

**总体结论**：没有任何开源项目适合"引入"，全部价值在**模式借鉴**——这印证了任务书 §0-2 的告诫（不照搬）。本系统文件型架构 + AI 会话执行的形态保持不变，借鉴集中在四个模式：决策记忆闭环（TradingAgents）、数据层抽象（OpenBB）、策略状态机（LEAN）、三层资产结构（Ghostfolio）。
