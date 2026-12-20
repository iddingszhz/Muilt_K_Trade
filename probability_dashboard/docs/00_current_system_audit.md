# 00 · 现有系统审计（P0，只读）

> 审计时间：2026-12-07｜审计方式：只读代码与数据，未修改任何既有文件
> 证据等级标记：**【码】** 代码/接口实测验证　**【档】** 文档描述　**【推】** 审计推断　**【待】** 待确认
> 本次审计新增的目录只有 `概率看板/`，既有目录、脚本、数据、看板产物一律未动。

---

## 1. 结论摘要

| 项 | 结论 | 等级 |
|---|---|---|
| 项目定位 | 单标的（002241 歌尔股份）为主的个人 A 股决策系统，数据→分析→看板→持仓口径闭环 | 【档】【码】 |
| 行情数据源 | 同花顺 hithink-finance REST（`fuyao.aicubes.cn`），前复权日线，Key 存于 `~/Library/Application Support/hithink-finance/credentials.env` | 【码】 |
| 历史深度 | 个股日线单次请求上限 **10 年**（实测 start 跨 10 年即报 1003）；指数历史仅 **近 5 年**（实测报 "recent five years only"） | 【码】 |
| 复权口径 | 前复权；**但 300390 前复权序列早期出现 77 根非正价格**（累计分红导致），收益率不可用 | 【码】 |
| 指标库 | `system/scripts/mtf/indicators.py` 为唯一指标实现（Pine 口径、纯 stdlib、None 对齐），被策略注册表复用 | 【码】 |
| 回测引擎 | `system/scripts/backtest/engine.py` 自建 A 股撮合：T+1、涨跌停、印花税分段、100 股整手、佣金万 2.5 最低 5 元 | 【码】 |
| 概率/校准能力 | **审计前完全不存在**（全仓 grep `brier|calibration|logistic|prob_up` 无命中） | 【码】 |
| 看板 | `看板/<名称>/<名称>_5layer.html` 单文件，由 `_build/rebuild.py` 生成；黑底 + Vercel mesh 风格 | 【码】 |
| 持仓口径 | `trading/config/执行口径.json` 为唯一来源（002241：600 股 @20.50，2026-11-19） | 【码】 |
| 测试 | `tests/` 下 3 个文件（schema / daily_check / notify），未覆盖指标与回测数值 | 【码】 |

---

## 2. 目录与职责（实测）

```
投资系统/
├── update.py                  总入口：持仓更新 + 调 rebuild.py（subprocess）
├── 工作流协议.md              AI 唯一指令源 v3.0.0
├── 看板/<名称>/_build/        rebuild.py(主构建) market.py(大盘) sync_agent.py(校验)
├── trading/config/执行口径.json 唯一持仓/决策口径
├── system/scripts/mtf/             多周期 CLI + indicators.py（指标唯一实现）
├── system/scripts/backtest/            build_dataset / signals / engine / verify / report / sweep
├── system/strategies/s01~s06 + _registry.py（自动发现）
├── system/data/                 K线缓存(日/周/月/m30) / 大盘 / 回测 / 复盘 …
├── 知识库/ 分析交付/ 归档/
└── 概率看板/                  ← 本次新增（不改动上述任何目录）
```

---

## 3. 数据流（实测链路）

```
hithink REST ──► dashboard/.../_build/rebuild.py fetch_klines_hithink()
                        │  前复权日线 → 回写 system/data/kline_cache/<code>/daily.csv
                        ▼
              mtf/indicators.py（月/周/日三步裁决）
                        │
     system/strategies/s0*（买卖点）──► template.html ──► <名称>_5layer.html
                        │
              执行口径.json（持仓/裁决，只读引用）
```

- **单点数据源**：`rebuild.py` 内三源降级（hithink → 东财 → 腾讯），实测 hithink 偶发 502，降级链可用【码】。
- **重复实现风险**：`analysis/trading-agent/phase-*/build_data.py` 也自建了一套 `def rsi/atr/ema`，与 `mtf/indicators.py` 并存【码】。这是既有技术债，本次不处理。
- **30 分钟 K 线**：`m30_fetch.py` 明确标注展示层、不进裁决【档】【码】。

---

## 4. 可复用模块（本次实际复用）

| 模块 | 复用方式 | 是否改造 |
|---|---|---|
| hithink REST 取数 | `probability_dashboard/engine/data.py` 复用同一 endpoint 与 Key 读取顺序（env → credentials.env） | 否，独立实现以便控制 9 年窗口与复权切换 |
| `mtf/indicators.py` | **直接 import**：sma / atr / rsi / macd 全部复用，不重写 | 否 |
| 回测成本口径 | 佣金/过户费/印花税分段/整手 与 `engine.py` 常量逐项对齐 | 否，参数复制进 `config.json` |
| 持仓口径 | 只读 `执行口径.json`（shares/cost），不写回 | 否 |
| 看板视觉 | 黑底 + mesh 渐变 + 等宽数字，与五层看板同风格 | 否，独立模板 |

---

## 5. 口径冲突与风险清单

| # | 风险 | 证据 | 影响 | 本次处理 |
|---|---|---|---|---|
| R1 | 300390 前复权负价格 | 【码】min(close) = −1.119，77 根非正价 | 收益率符号错误，模型输入被污染（修正前 300390 的 Brier 比基准差 0.008） | 检测到即切后复权序列建模，展示价仍用前复权最新值；`NON_POSITIVE_PRICE` 列为 error 级 |
| R2 | 同花顺指数历史仅 5 年 | 【码】接口 1003 | 超额基准需要覆盖 9 年样本 | **已解决**：改走东财 push2his（2005 起）/ 新浪（3000 根）作为基准，同花顺 5 年作兜底；缓存纪律"短序列不覆盖长序列" |
| R3 | 盘中未收盘 bar | 【码】取数时末根为当日 bar（09:32 实测） | 把盘中价当收盘价会污染当日特征 | 15:05 前自动剔除末根并记 `INTRADAY_BAR_DROPPED` |
| R4 | 指标重复实现 | 【码】phase-*/build_data.py | 同一指标多处实现，口径可能漂移 | 新增代码只 import 指标库；旧文件不动 |
| R5 | 数据缺失 8 个交易日（300390） | 【码】quality_check | 停牌日缺失，成交量特征可能异常 | 只标注不填补；训练索引剔除特征缺失行 |
| R6 | 持仓口径与看板裁决分离 | 【档】README §六 | 概率层可能给出与裁决相反的候选 | 决策页并列展示，不合并、不覆盖裁决 |

---

## 6. 审计未覆盖（诚实声明）

- 【待】本地知识库的实际内容未逐一核对，本次未把它作为数据源。
- 【待】`analysis/trading-agent/phase-*` 的 Agent 结论是否可作为先验，未验证，也未使用。
- 【推】`system/data/review/` 下的历史复盘未结构化，无法直接用于校准统计。
- 【待】券商实际费率、滑点与最小佣金是否与 `engine.py` 假设一致（默认沿用回测口径）。
