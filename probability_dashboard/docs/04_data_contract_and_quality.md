# 04 · 数据契约与数据质量

> 2026-12-07｜实现：`probability_dashboard/engine/data.py`、`store.py`、`config.json`
> 原则：每个字段都有来源、时间、口径；缺失只标注，不填补；冲突保留原值。

---

## 1. 数据源与授权

| 项 | 内容 | 等级 |
|---|---|---|
| 行情源 | 同花顺 hithink-finance REST，`https://fuyao.aicubes.cn/api/a-share/prices/historical` | 【码】 |
| 认证 | `X-api-key`，取自 `HITHINK_FINANCE_API_KEY` 环境变量或 `~/Library/Application Support/hithink-finance/credentials.env` | 【码】 |
| 复权 | `adjust=forward`（前复权），必要时切 `backward`（后复权） | 【码】 |
| 区间上限 | 单次 ≤ 10 年；本系统取 9 年 | 【码】 |
| 指数（基准） | 东财 push2his（2005 起）→ 新浪 getKLineData（3000 根，约 12 年）→ 同花顺（近 5 年）三级 | 【码】 |
| 指数用途 | **既是展示层，也是超额事件定义的基准**（缺失则整体报错，不降级成绝对收益） | 【码】 |
| 商业使用/再分发 | 【待】未确认 API 条款，仅本地个人使用 | 【待】 |

降级链：网络 → `probability_dashboard/data/bars/<code>.csv` 本地缓存 → `system/data/kline_cache/<code>/daily.csv` 旧缓存。
三级全失败 → **报错退出**，不生成任何虚构数据。

---

## 2. 字段字典：行情（canonical bars）

| 字段 | 类型 | 单位 | 来源 | 说明 |
|---|---|---|---|---|
| `date` | str | `YYYY-MM-DD` | API `date_ms` 按 +08:00 转换 | 交易日 |
| `open/high/low/close` | float | 元 | API `*_price` | 复权口径见 meta |
| `volume` | float | **股** | API `volume` | 已是股，非手 |
| `amount` | float | 元 | API `turnover` | 成交额 |
| `adjust` | str | — | meta | `forward` / `backward` / `none` |
| `price_basis` | str | — | meta | 中文口径名，写进预测契约 |
| `fetched_at` | str | ISO8601+08 | meta | 抓取时间 |
| `intraday_bar_dropped` | bool | — | meta | 是否剔除了未收盘 bar |
| `display_price` | float | 元 | meta | 前复权最新价（仅展示/决策用） |
| `forward_nonpositive_bars` | int | 根 | meta | 前复权非正价格根数 |

指数序列（`data/bars/index_000001SH.csv`）字段同上，另记：
`source`（东财/新浪/同花顺）、`adjust=none`、`intraday_bar_dropped`。
**缓存纪律：短序列永不覆盖长序列**（东财偶发失败会退回 5 年，若不设此规则会污染基准）。

---

## 3. 字段字典：特征（feat_v1，12 项）

| 特征 | 中文 | 组 | 定义 | 缺失原因 |
|---|---|---|---|---|
| `trend_ma20` | 偏离20日均线 | trend | close/MA20−1 | 前 19 根 |
| `slope_ma20` | 20日均线斜率 | trend | MA20(t)/MA20(t−5)−1 | 前 24 根 |
| `dist_ma60` | 偏离60日均线 | trend | close/MA60−1 | 前 59 根 |
| `mom5` | 5日动量 | momentum | close(t)/close(t−5)−1 | 前 5 根 |
| `mom20` | 20日动量 | momentum | close(t)/close(t−20)−1 | 前 20 根 |
| `rsi_n` | RSI14(中心化) | oscillator | (RSI14−50)/50 | 前 14 根 |
| `macd_atr` | MACD柱/ATR | oscillator | MACD_hist/ATR14 | ATR=0 |
| `vol_ratio` | 量比(对数) | volume | ln(V/MA20(V)) | MA20(V)=0 |
| `vol_z20` | 成交量Z值 | volume | (V−MA20(V))/STD20(V) | STD=0 |
| `atr_pct` | ATR占价比 | volatility | ATR14/close | ATR=0 |
| `rv_5_20` | 短期波动扩张 | volatility | RV5/RV20 | RV20=0 |
| `range_pos` | 60日区间位置 | position | (close−min60)/(max60−min60) | 区间=0 |

`valid_from` = 第一根 12 项全非空的 bar（实测第 59 根）。
指标计算**复用** `system/scripts/mtf/indicators.py`（sma/atr/rsi/macd），不重复实现。

---

## 4. 预测契约（对应任务书 §4.1，全部落库）

```json
{
  "prediction_id": "sha1(symbol|as_of|horizon|threshold|model_version|mode)[:16]",
  "symbol": "002241", "name": "歌尔股份", "market": "CN_A",
  "as_of": "2026-12-07T10:20:31+08:00",
  "data_cutoff": "2026-12-04T15:00:00+08:00",
  "horizon_trading_days": 5,
  "event_definition": {
    "basis": "excess", "benchmark": "000001.SH",
    "up_excess_gt": 0.02, "down_excess_lt": -0.02, "flat_between": [-0.02, 0.02],
    "price_basis": "前复权",
    "definition": "r = 个股h日收益 − 上证同期收益；r > +阈值 记跑赢 …"
  },
  "probabilities": {"up": 0.336, "flat": 0.365, "down": 0.299},
  "baselines": {
    "m0_base_rate": {"up": 0.329, "flat": 0.365, "down": 0.306},
    "m1_regime_freq": {"up": 0.314, "flat": 0.376, "down": 0.310}
  },
  "uncertainty": {"method": "bootstrap_ci_未实现_v1", "interval": null},
  "model": {"model_id": "m0", "version": "1.0.0", "active_model": "M0",
            "active_reason": "未通过增益门槛 …", "model_status": "degraded",
            "train_n": 1622, "code_commit": "…"},
  "validation": {"sample_size": 1622, "brier_score": 0.6701,
                 "brier_base": 0.6682, "calibration_status": "verified",
                 "edge_status": "no_significant_gain"},
  "data_quality": {"status": "valid", "warnings": ["…"]},
  "probs_by_model": {"M0": {...}, "M1": {...}, "M2": {...}},
  "mode": "live",
  "created_at": "2026-12-07T10:20:31+08:00"
}
```

- **写入语义**：append-only JSONL，同 `prediction_id` 重复写入直接跳过（幂等）。
- **不可覆盖**：复盘只追加 `outcomes.jsonl`，从不回写 `predictions.jsonl`。
- **两种 mode**：`live`（每轮新增）与 `walk_forward_oos`（回测口径，最近 150 个/格，用于复盘）。

---

## 5. 结果契约（ForecastOutcome）

```json
{
  "prediction_id": "…", "symbol": "002241", "horizon_trading_days": 5,
  "as_of": "…", "evaluation_time": "…",
  "realized_return": 0.0213, "realized_class": "flat",
  "brier_score_contribution": 0.9012, "log_loss_contribution": 1.0116,
  "evaluation_status": "evaluated", "mode": "walk_forward_oos", "note": "…"
}
```

到期前不得标记 `evaluated`。当前 `pending = 12`（12 条 live 预测等待到期）。

---

## 6. 数据质量规则（自动执行）

| 规则 | 级别 | 处理 |
|---|---|---|
| `DUPLICATE_DATE` 重复日期 | error | 标记，不自动去重 |
| `NON_POSITIVE_PRICE` 非正价格 | **error** | 前复权出现则整体切后复权序列 |
| `OHLC_INCONSISTENT` 高低价与开收矛盾 | error | 标记 |
| `MISSING_BARS` 区间内缺交易日 | warn | 标记 + 列出样例（不填补） |
| `ZERO_VOLUME` 零成交量 | warn | 标记 |
| `PRICE_JUMP` 单日 >±21% | info | 标记（复权/异常复核） |
| `STALE_DATA` 最后 bar 滞后 >5 天 | warn | 标记 |
| `INTRADAY_BAR_DROPPED` 剔除未收盘 bar | info | 记录 |

状态合成：任一 error → `invalid`；有 warn → `valid_with_warnings`；否则 `valid`。
**训练索引只接受特征完整的行**，缺失行跳过（并计数 `skipped_missing_features`），
绝不填均值后再当真实观测。

---

## 7. 时间口径（三个时间不能混）

| 时间 | 含义 | 例 |
|---|---|---|
| `observed_at` | 数据自身时间（bar 日期） | 2026-12-04 |
| `benchmark_at` | 基准序列对应日期（须与 bar 同日，否则该时点不算超额） | 2026-12-04 |
| `available_at` / `fetched_at` | 系统真正拿到的时间 | 2026-12-07 10:20 |
| `as_of` | 预测生成时间 | 2026-12-07 10:20 |
| `data_cutoff` | 预测所用数据的最后时间 | 2026-12-04 15:00 |

回测中三者对齐为 bar 收盘时刻；实盘中 `data_cutoff` 永远早于或等于 `as_of`。

---

## 8. 复现性清单（每次预测都存）

- 数据版本：`fetched_at` + 行数 + 首末日期
- 特征版本：`feat_v1`
- 模型版本：`mlr_v1 v1.0.0` + 超参（l2/lr/epochs/refit_every）
- 参数版本：`config.json` 的 `version`
- 随机种子：`20261207`（本实现全批量梯度下降，无采样随机性，种子仅用于 bootstrap）
- 代码版本：`git rev-parse --short HEAD`
- 预测时间与数据截止时间

---

## 9. 已知数据缺口（诚实清单）

1. **无财报/公告/事件数据**：任务书 §5.1 的基本面与事件维度未接入。
2. **无资金流、龙虎榜、板块轮动**：虽然 `market.py` 能取，但未进模型。
3. **无真实交易日历**：用三只票的日期并集近似，可能把个别票的停牌误判为全市场缺失。
4. **无退市/成分股调整处理**：三只票均未退市，样本存在幸存者偏差。
5. **无分红送转事件表**：只依赖复权价格，不单独记录除权日。
