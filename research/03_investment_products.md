# 03 投资产品拆解：成熟产品的信息架构与用户流程

> Phase 1 交付物｜调查日期：2026-11-22｜标注体系：【事实】/【推断】/【类比】
> 方法：以官方站点/文档与可靠二手综述为证据（个人产品无法逐一登录截图，页面细节以官方文档为准，未获取到的细节标"待验证"）
> 映射锚点：S1-S8 用户场景（任务书 §4）、T9 多标的、复盘缺口、机会发现

---

## I1. TradingView：全球最大自主交易员社区平台

- **来源与链接**：https://www.tradingview.com/ ；官方功能文档与 Pine Script 文档；平台概况（成立 2011，用户超 1 亿，见百度百科词条 2025-2026 更新）。
- **信息架构与用户流程**【事实+推断】：
  - 核心导航围绕"看什么"组织：Supercharts（图表）、Watchlist（自选）、Screener（筛选器）、Heatmap（热力图）、News、Calendar、Community（观点流）、Alerts（警报）。
  - **Watchlist 是个人化的枢纽**：列可自定义字段（涨跌幅、市值、自建列），从 watchlist 一键进图表/警报。
  - **Screener 是机会发现引擎**：预置数百个筛选模板（突破 52 周高、RSI 超卖、放量等）+ 自定义条件保存；结果可"加入 watchlist"。
  - **Alerts 是事件驱动监控**：价格/指标/绘图条件触发 → 应用通知/webhook，不必盯盘。Pine Script 警报 webhook 是通往程序化执行的标准桥（多源一致）。
  - 【推断】其设计哲学：**图表为中心、列表为入口、警报为外呼**——用户任务（找机会/看持仓/等触发）各自有专用页面，互不混装。
- **适用于本系统的场景**：
  - S3 机会发现：**"自选清单 + 触发条件"组合**（自选清单.md 已存在但无触发能力）→ 最小实现 = 每只自选股挂"突破/跌破价 + 均线位"静态规则，由确定性脚本每日收盘比对（响应用户确认⑤：脚本可自动跑）。
  - S1 市场检查：Heatmap/指数概览的"一眼多资产"结构 → 大盘页已有，维持。
- **不适用/风险/限制**：TradingView 重"行情与图表"，无决策生命周期概念；A股数据在其上有额外收费墙；不可照搬社区/社交层。
- **采纳建议**：**借鉴**（Watchlist 字段化 + 静态触发条件；警报 webhook 概念用于未来通知）。影响范围：Discover 设计（Phase 3）。复杂度：中。

---

## I2. OpenBB：开源金融研究平台（数据层 + 工作台 + Agent 接入）

- **来源与链接**：https://openbb.co/ ；https://github.com/OpenBB-finance/OpenBB ；backends-for-openbb / openbb-agents 开源仓库。
- **信息架构与用户流程**【事实+推断】：
  - 定位演进：OpenBB Terminal（CLI）→ **OpenBB Platform**（Python 数据层：统一接口封装多 provider，`obb.equity.price.historical(...)` 一套 API 背后可切换数据源）→ **OpenBB Workspace**（企业工作台：widget 面板化，数据/图表/AI Copilot 并列）。
  - **数据层的 provider 抽象**是它最有工程价值的部分：数据源可插拔、统一 schema、failover 由平台处理。
  - **AI agents 开源接入**：OpenBB 开源了 Workspace 后端与 AI Agent 集成部分（转述源：CSDN 2026-06-10），agents 可调用平台全部数据函数。
- **适用于本系统的场景**：
  - **T9（多标的扩展）的直接参照**：本系统数据获取散落在 rebuild.py / mtf/fetch.py / m30_fetch.py / 各 skill，各自处理"代码-源-复权-缓存"。OpenBB 式统一数据层 = 一个 `datafeed.py`：`get_daily(code) / get_snapshot(code) / get_index(...)` 统一出口，内部走第0层→降级链，K线缓存按 code 目录化（已有 `K线缓存/002241/` 布局，天然支持多标的）。
  - Workspace widget 思想 → Phase 3 首页"Today"卡片化设计参照。
- **不适用/风险/限制**：OpenBB 主打美股/加密 provider，A股 provider 生态弱（需自建）；Workspace 是企业产品，个人照搬过度。
- **采纳建议**：**采纳**（统一数据层抽象，多标的前置条件）。影响范围：系统/脚本重构（Phase 4+）。复杂度：高（涉及多脚本整合）。

---

## I3. QuantConnect（LEAN 云平台）：策略生命周期管理

- **来源与链接**：https://www.quantconnect.com/ ；https://www.lean.io/ ；LEAN GitHub（Apache-2.0，C# 事件驱动引擎，回测与实盘同一套策略代码）。
- **信息架构与用户流程**【事实+推断】：
  - 用户旅程：Research（Jupyter 研究）→ Backtest（参数优化、统计报告）→ **Paper Trading（模拟盘）** → **Live Trading（实盘）**，每个阶段有明确门槛与状态。
  - 平台把"策略"作为一等对象管理：版本、回测记录、绩效归因、部署状态并存。
  - 关键设计：**回测与实盘共用同一策略代码**，消除"回测一套逻辑、实盘另一套"的漂移。
- **适用于本系统的场景**：
  - S8 策略实验室状态机（任务书候选 `Idea → Research → Backtest → Validation → Paper/Shadow → Active → Retired`）在 QC 有成熟先例。本系统现有回测产出（10 配置回测报告、runs/ 目录）处于"Backtest"档，但**策略没有任何状态标记**——s01~s06 全部默认"活跃展示"，没有"哪个策略实际被采纳为观察基准"的记录。
  - 最小落地：`system/strategies/` 增加 `status.json`（每个策略：tested / shadow / active / retired + 依据链接回测报告），五层页策略条据此标注。
- **不适用/风险/限制**：QC 面向程序化交易，本系统手动决策为主；其机构化统计（Sharpe/换手/滑点）对单股波段过重。
- **采纳建议**：**借鉴**（策略状态机 + 回测报告关联；不引入其引擎）。影响范围：策略注册表、回测流程。复杂度：低-中。

---

## I4. 交易日志类产品（TraderSync / Edgewonk / Tradervue）：把"决策过程"变成数据

- **来源与链接**：
  - https://tradingjournal.com/ （2026 年对比评测门户）
  - https://www.stockbrokers.com/review/tools/tradersync （2026-08-14 评测）
  - https://edgewonk.com/ ；https://lightspeed.com/trading-platforms/trader-tools/tradervue
  - 二手综述：微信公众号文章《收盘后最怕的不是亏钱，而是不知道为什么亏——17 个代表性产品结构化比较》（2026-07-24，见 SOURCES）
- **信息架构与用户流程**【事实，来自评测与官方站点】：
  - 共同核心：自动导入成交（券商对接/CSV）→ **逐笔打标签**（策略、情绪、错误类型、市场环境）→ 聚合分析（按标签的胜率/盈亏比/最大不利偏移 MAE）→ 复盘笔记与截图 → **Playbook**（把"什么条件下用什么打法"显式化，事后检验 playbook 命中率）。
  - Edgewonk 特色：情绪与纪律评分、自定义"上行/下行潜能"指标；TraderSync 特色：错误归类与教练式反馈；Tradervue：社区分享与评论。
  - 综述文总结：其价值"不是再提供行情，而是把决策过程变成可分析的数据"。
- **适用于本系统的场景**：
  - **S7 复盘与学习的直接设计参照**，与本系统缺口（复盘 0 份）精确对应：
    1. **交易前计划固化**：本系统交易计划 md 已是"事前快照"，缺的是把计划要素（触发价/失效条件/假设）结构化，供事后自动比对执行差异；
    2. **错误归类体系**：借鉴 TraderSync 的错误 taxonomy（数据错/分析错/执行错/纪律错/运气），任务书 S7 的错误归因可直接采用类似分类；
    3. **决策质量 ≠ 结果**：journal 产品的标签分析天然实现 Outcome Bias 防线（好决策亏钱 / 坏决策赚钱都可见）——任务书 §7.4。
  - 10-30 裁决的 counterfactual 分析（执行口径 previous_decision）已是一次手工版 journal 分析，验证了价值。
- **不适用/风险/限制**：这类产品假设"逐笔交易"高频记录，本系统单持仓低频，playbook 机制价值更大而统计指标价值较小；A股券商对接不存在，导入靠手工。
- **采纳建议**：**采纳**（错误归类 taxonomy + 计划固化比对，进 Phase 2 S7 建模）。影响范围：Journal 设计。复杂度：中。

---

## I5. Ghostfolio / Wealthfolio：自托管组合追踪的边界

- **来源与链接**：
  - https://github.com/ghostfolio/ghostfolio （本次实地 Fetch：**AGPL v3**，Angular+NestJS+Prisma+Nx+TS，官方 Docker 镜像，强调 self-hosting 与隐私/数据所有权）
  - https://wealthfolio.app/ （开源桌面投资追踪器，本地优先）
- **信息架构与用户流程**【事实】：
  - Ghostfolio 定位"个人持续使用的财富管理软件"：账户聚合、持仓明细、绩效与回撤、资产配置视图；设计为"personal use in continuous operation"（个人长期运行）。
  - Wealthfolio 桌面端、数据本地存储。
- **适用于本系统的场景**：
  - S2 Portfolio 场景的参照系：账户/资金/资产变化、绩效与回撤——本系统目前只有单持仓+本金 10 万，组合层信息极薄（执行口径.json 仅有 position_pct_of_principal）。
  - 【推断】它们的"账户 → 持仓 → 资产配置"三层结构值得借鉴，但本系统真实需求（单持仓 + 未来第二只标的）用**文件体系 + 看板页**即可承载，不必引入数据库应用。Ghostfolio 的价值在验证"个人自托管 + 数据所有权"路线可行性——与本系统 本地文件库路线一致。
- **不适用/风险/限制**：NestJS+PostgreSQL 全栈应用对本系统是巨大的运维负担；数据源以欧美市场为主。
- **采纳建议**：**借鉴**（三层资产结构用于 Phase 3 Portfolio 页设计；不引入其应用）。影响范围：信息架构。复杂度：低（借鉴层）。

---

## I6. 综合：成熟产品信息架构对"个人投资决策工作台"的启示

【推断】综合 I1-I5，成熟产品共同遵守的 5 条结构规律：

1. **按用户任务分页**（看什么/找什么/等什么/记什么各有其页），没有一家把"分析引擎内部结构"当导航——直接支持任务书 §8-1 假设（本看板按工程模块分页，应重组）。
2. **列表是枢纽**（watchlist / positions / journal），单标的深度页永远从列表进入——本系统单股看板缺少"上一层的列表"，第二只标的出现时必然要补。
3. **警报/条件外呼**让用户不必盯盘——对应用户确认⑤：监控必须是确定性脚本能力而非 AI 会话。
4. **交易前计划与事后复盘是两个显式对象**，中间靠"标签/分类"连接——journal 类产品的核心抽象。
5. **策略有生命周期状态**，从回测到启用有门槛记录——QC 先例。

→ 这五条将作为 Phase 3 信息架构（`06/07` 文档）的外部证据基础。
