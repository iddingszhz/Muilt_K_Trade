# 策略目录

> 每个策略回答一个问题：**在哪买、在哪卖**。
> 它**不回答**「能不能做」（五层卡片 L1–L5）、「做多大」（`system/scripts/mtf` 三步裁决）。
> 三者冲突时页面并列展示，绝不静默合并。

## 一、怎么加一个策略

在 `system/strategies/` 下建 `sNN_你的策略名.py`，写两个东西即可，不用改 `_registry.py`：

```python
from mtf import indicators as I      # 可直接复用 sma/ema/atr/dmi/macd/rsi/donchian_pct/swings/structure

META = {
    "id": "my_strategy",             # 唯一，前端 localStorage 用它记忆选择
    "name": "我的策略",
    "desc": "一句话说明规则",
    "timeframe": "daily",            # daily / weekly / monthly
    "color": "#8b8d97",              # 图上标记色
    "order": 6,                      # 切换器里的排序
    "params": {"atr_mult": 0.5},     # 参数会原样写进 data.json，用于留痕复现
}

def build(bars, ctx):
    # bars: [{t,o,h,l,c,v,amt}]，按日期升序；最后一根盘中时可能是未完成 bar
    # ctx:  {code, name, price, atr, ma20, ma60, confirmed, last_date, mode, state}
    return {"points": [...], "bands": [...]}
```

文件名必须以 `s` 开头、以 `.py` 结尾，否则不会被发现。加载或计算失败只降级该策略，不影响看板。

## 二、输出契约（前后端唯一约定）

### points（买卖点）

| 字段 | 取值 | 说明 |
|---|---|---|
| `t` | `"2026-10-30"` | 交易日 |
| `price` | `23.11` | 触发价 |
| `side` | `buy` / `sell` | 方向 |
| `kind` | `swing_low` / `ma_golden` / … | 子类型，前端只用来说明 |
| `state` | `triggered` / `pending` / `invalid` | 已触发 / 等待触发 / 已失效 |
| `reason` | 文本 | 一句话依据，显示在点位表里 |
| `strength` | `1` / `2` | 1=弱信号（虚线），2=强信号（实线） |

**未完成 bar 纪律**：`confirmed=False`（日线盘中）时，落在当日的最新点由 registry 强制降为 `pending`，
不允许标 `triggered`——与 `state.py:_is_confirmed` 同一套规则，避免把 10:49 的价格当成收盘价。

### bands（买卖带）

| 字段 | 取值 | 说明 |
|---|---|---|
| `id` | `Z1` / `DC20` / … | 唯一 |
| `side` | `buy` / `sell` / `exit` | `exit` = 离场/破位预警 |
| `label` | 文本 | 图上标签 |
| `top` / `bot` | 价格 | 上沿 / 下沿 |
| `state` | `armed` / `in` / `broken` | 待触发 / 价格在带内 / 已破 |
| `reason` | 文本 | 成立依据 |

registry 会自动补缺省字段、翻转 `bot>top`、截断到最近 30 个点。

## 三、现有策略

| 文件 | id | 规则 | 依据文档 |
|---|---|---|---|
| `s01_swing_structure.py` | `swing_structure` | 摆动高低点 ± 0.5×ATR；**吸收原 `build_plan_zones`，观察区 R1/R2/R3/Z1/Z2/Z3/R4 即其产物** | swing_trading/K线形态.md |
| `s02_ma_cross.py` | `ma_cross` | MA5/MA10 金叉死叉，MA20/MA60 过滤 | 趋势跟踪/均线系统.md |
| `s03_donchian_break.py` | `donchian_break` | 20 日新高入场 / 10 日新低离场（海龟 System 1） | 海龟交易法/核心规则.md |
| `s04_macd_divergence.py` | `macd_divergence` | 摆动点与 DIF 的顶/底背离 | swing_trading/MACD背离.md |
| `s05_rsi_reversion.py` | `rsi_reversion` | RSI 30/70 穿越 + BOLL 通道确认 | 震荡交易/均值回归.md |

## 四、验证

```bash
cd dashboard/goertek && python3 _build/rebuild.py --no-fetch
```

终端会打印每个策略的点数与买卖带；页面「五层流程」页顶部的策略切换条可逐个切换查看。
`data.json` 的 `strategies.items[]` 即全部结果，`params` 一并落盘，便于事后复现。
