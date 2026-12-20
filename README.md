# 投资系统

> A 股交易系统骨架（示例标的 **歌尔股份 002241**）：把数据获取、多 Agent 分析、持仓口径、买卖点策略与 Web 看板串成一条链。
> 所有历史数据以本地文件形式留在仓库里，AI 按协议回溯。

- **AI 唯一指令源**：[工作流协议.md](工作流协议.md)（v3.0.0，2026-11-19）。所有分析 / 决策 / 复盘以它为准；本 README 只是导航速查。
- **总入口**：`update.py`（刷新数据 + 重建看板）。
- **看板产物**：`看板/<标的>/<标的>_5layer.html`（单文件，双击即开，**禁止手改**，由构建脚本生成）。

---

## 〇、Fork 后快速上手

1. **填入持仓**：把 `trading/config/执行口径.json` 的 `position.shares` / `position.cost` 改为你自己的值，
   或直接运行 `python3 update.py --持仓 你的股数@你的成本`。持仓清单 / 账户配置 / 交易习惯按需修改。
2. **配置数据源**：行情走项目约定的数据 Skill；如需推送，复制 `trading/config/推送配置.json.example`
   为 `trading/config/推送配置.json` 并填入你自己的 Webhook（该文件已被 `.gitignore` 忽略，不会入库）。
3. **生成看板**：`python3 update.py`（联网拉数 + 重建）或 `python3 update.py --no-fetch`（离线用本地缓存重建）。
   看板 HTML 为构建产物，运行后生成，无需手动编辑。
4. **路径约定**：所有脚本用 `__file__` 推导仓库根目录，克隆到任意路径均可直接运行，无需改绝对路径。

---

## 一、快速开始

```bash
# 纯刷新：刷新行情数据 + 重建看板（自动判定盘中/收盘口径）——最常用
python3 update.py

# 更新持仓（自动备份 + history 留痕）后重建看板
python3 update.py --持仓 600股@26.50

# 口径参数（互斥，可叠加在 --持仓 后）
python3 update.py --live          # 强制盘中口径
python3 update.py --close         # 强制收盘口径
python3 update.py --no-fetch      # 离线重建，只用本地缓存
python3 update.py --持仓 600股@26.50 --dry-run   # 只预览变更，不落盘不重建

# 旧入口（等价重建，兼容旧习惯）
cd dashboard/goertek && python3 _build/rebuild.py [--live|--close|--no-fetch]
```

> 定时任务「执行看板更新」走的就是无参数的 `python3 update.py`；非交易日不产生新行情，数据停在最近收盘日。
> 成功判据：`EXIT_CODE 0` + 终端出现「完成：…<标的>_5layer.html」+ 观察区/策略/大盘诊断齐全 + HTML 无 `【数据缺失】`。

---

## 二、核心原则（摘要）

1. **数据由 Skills 获取**，每个 skill 负责一个维度，产出 Markdown 到对应目录。
2. **AI 按协议调度**，交易日收盘后依序调用、聚合、研判。
3. **数据获取层级不可跳级**：`hithink-finance（同花顺官方，首选）` → skill → 缺失则 `stock-mtl-v5` → `cn-web-search` → 全失败标注「数据缺失」（原国泰海通兜底层已于 2026-11-22 弃用）。
4. **不伪造数据**：任何层级失败都标注 `【数据缺失】`，不填模拟值。
5. **强制完整性 Checkpoint**：每个 skill 产出后扫描 `【数据缺失】`，有标记必须先兜底补全，才能进下一步。
6. **30 分钟 K 线仅展示层**：只出图与日内参考，**不参与三周期裁决**。

---

## 三、目录结构

```
投资系统/
├── README.md                 ← 本文件（汇总速查）
├── 工作流协议.md              ← AI 唯一指令源（v3.0.0）
├── update.py                 ← 总入口：刷新 + 重建看板
├── opencode.json             ← opencode 工具配置
│
├── 个人交易/                  ← 持仓口径与交易行为
│   ├── 配置/
│   │   ├── 执行口径.json      ← 全项目唯一持仓/退出/决策来源（v1.2+；用 update.py 改，勿手改）
│   │   ├── 持仓清单.md        ← 人工可读快照（兜底）
│   │   ├── 账户配置.md        ← 本金 / 券商 / 交易风格
│   │   ├── 交易习惯.md        ← 风格 / 风险参数 / 技术偏好
│   │   ├── 自选清单.md
│   │   └── 系统接口规范.md    ← Skill CLI 调用规范
│   ├── 交易计划/ 流水/ 持仓管理/
│   └── 模板/                  ← 复盘 / 深度分析 / 交易计划模板
│
├── 看板/<标的>/
│   ├── <标的>_5layer.html     ← 产物：四页单文件看板（运行后生成，不入库）
│   └── _build/
│       ├── rebuild.py         ← 主构建脚本（支持 --code/--name 切换标的）
│       ├── market.py          ← 大盘取数 + 判定
│       ├── sync_agent.py      ← 多 Agent 结论校验 + 同步
│       ├── template.html      ← 页面模板
│       ├── agent.json         ← 多 Agent 结论（看板数据源）
│       ├── data.json          ← 行情数据缓存
│       ├── market.json / market_history.json  ← 大盘缓存 / 每日判断存档
│       └── lightweight-charts.js
│
├── 知识库/                    ← 纯 md 参考资料（非机器输入）
│   ├── 交易哲学/ 交易方法论/ 技术指标手册/
│   ├── 风控规则/ 交易心理学/ 名人思想/
│
├── 系统/                      ← 机器代码与机器产出数据
│   ├── m30_fetch.py           ← 30 分钟取数（展示层，不进裁决）
│   ├── 脚本/
│   │   ├── mtf/               ← 多周期 CLI（月M/周W/日D 三步裁决）+ 执行口径读取
│   │   └── 回测/              ← A 股回测引擎（详见 system/scripts/backtest/README.md）
│   ├── 策略/                  ← 买卖点策略库 s01~s06 + _registry.py 自动发现（详见 system/strategies/README.md）
│   └── 数据/                  ← Skills 与脚本写入的分析结果（market/stock_technical/position/review/stock_deep/K线缓存等）
│
├── 分析交付/                  ← 人读产物（脱敏后清空，运行时生成）
│
└── 归档/                      ← 历史备份 / 遗留产物（脱敏后清空，仅保留占位）
```

> **路径约定**：脚本一律经 `__file__` 推导仓库根 `VAULT`（`mtf`/回测 `__file__` dirname×4、看板 `_build` ×3、`m30_fetch.py` ×2）。新增子目录时记得调整层数。

---

## 四、工作流速览

- **收盘后流水线（交易日 15:00–17:00）**：判交易日 → 加载账户/持仓 → 大盘 → 消息面 →（Checkpoint）→ 题材猎手 → 技术面 →（Checkpoint）→ 仓位 → 全量 Checkpoint → 复盘报告 → 交易日志。
- **盘前分析**：任何个股分析请求先走 skill 流程（大盘 → 消息 → 技术 → 多周期 → 题材 → Checkpoint → 生成交易计划），写入 `trading/trade_plans/`，禁止跳过 skill 直接 web search。
- **多 Agent 分析 → 看板强制收口**：Phase 5 之后必须同步 `agent.json`，否则看板不反映最新裁决。
- **持仓更新**：一律用 `update.py --持仓`，`--持仓` 只重算纯算术字段（`risk_red_line`、`pnl`）；**裁决字段 `decision` / `structure_stop` 不动**，需走多 Agent 流程刷新。
- **成本价纪律**：成本价**仅用于损益计算**，禁止作为目标价 / 赔率 / 止损 / 回补条件的决策输入。

---

## 五、看板与策略

看板四页：① 五层流程（L1–L5 + 策略切换）② 多 Agent 分析 ③ 多周期买卖点（含 30min 展示层）④ 大盘分析页。

策略只回答「在哪买、在哪卖」；「能不能做」看五层卡片，「做多大」看 mtf 三步裁决，三者冲突时并列展示、不静默合并。

| id | 文件 | 规则 |
|---|---|---|
| swing_structure | `s01_swing_structure.py` | 摆动高低点 ± 0.5×ATR；观察区 R1/R2/R3/Z1/Z2/Z3/R4 即其产物（默认） |
| ma_cross | `s02_ma_cross.py` | MA5/MA10 金叉死叉，MA20/MA60 过滤 |
| donchian_break | `s03_donchian_break.py` | 20 日新高入 / 10 日新低出（海龟 System 1） |
| macd_divergence | `s04_macd_divergence.py` | 摆动点与 DIF 顶/底背离 |
| rsi_reversion | `s05_rsi_reversion.py` | RSI 30/70 穿越 + BOLL 确认 |
| s01+RSI 过滤 | `s06_s01_rsi_ma200.py` | s01 叠加 RSI/MA200 过滤 |

新增策略：在 `system/strategies/` 建 `sNN_*.py`，实现 `META` + `build(bars, ctx)`，`_registry.py` 自动发现，无需改动注册表。

---

## 六、关键约定

- **裁决与算术分离**：持仓口径文件是唯一决策来源；`update.py` 不改裁决字段。
- **归档 / 分析交付**：本公开仓库中已清空，仅保留占位；运行时由脚本重新生成。
- **涨红跌绿**：A 股习惯，涨用红色、跌用绿色。
- **产物禁手改**：`<标的>_5layer.html` 由 `rebuild.py` 生成，手改会被下次重建覆盖。

---

## 七、版本

工作流协议 v3.0.0（2026-11-19 三大板块重组 + `update.py` 总入口）。版本历史详见 [工作流协议.md](工作流协议.md) 末尾。
