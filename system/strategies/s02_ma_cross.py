# -*- coding: utf-8 -*-
"""
s02 均线系统 —— MA5/MA10 金叉死叉 + MA20/MA60 方向过滤

规则：
  买点 = MA5 上穿 MA10，且收盘在 MA20 之上（趋势过滤），strength 2；否则 strength 1（弱信号）
  卖点 = MA5 下穿 MA10
  买入带 = MA20 ± 0.5×ATR（回踩买带，仅在价格站上 MA60 时成立）
  离场带 = MA60 ± 0.5×ATR（跌破即中期趋势失效）
依据：knowledge/trading_methodology/trend_following/均线系统.md、knowledge/tech_indicators/MA系列.md
"""

from mtf import indicators as I

META = {
    "id": "ma_cross",
    "name": "均线系统",
    "desc": "MA5/MA10 金叉死叉，MA20/MA60 做方向过滤与回踩买带",
    "timeframe": "daily",
    "color": "#42a5f5",
    "order": 2,
    "params": {"fast": 5, "slow": 10, "trend": 20, "long": 60, "atr_mult": 0.5},
}

FAST, SLOW, TREND, LONG = 5, 10, 20, 60


def build(bars, ctx):
    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]
    t = [b["t"] for b in bars]
    px = c[-1]
    atr = I.last(I.atr(h, l, c, 14)) or 0.0

    ma5, ma10 = I.sma(c, FAST), I.sma(c, SLOW)
    ma20, ma60 = I.sma(c, TREND), I.sma(c, LONG)

    pts = []
    for i in range(1, len(c)):
        vals = (ma5[i], ma10[i], ma5[i - 1], ma10[i - 1])
        if any(not I._valid(v) for v in vals):
            continue
        up = ma5[i - 1] <= ma10[i - 1] and ma5[i] > ma10[i]
        dn = ma5[i - 1] >= ma10[i - 1] and ma5[i] < ma10[i]
        if up:
            ok_trend = I._valid(ma20[i]) and c[i] > ma20[i]
            pts.append({"t": t[i], "price": I.r2(c[i]), "side": "buy", "kind": "ma_golden",
                        "state": "triggered", "strength": 2 if ok_trend else 1,
                        "reason": (f"MA{FAST} 上穿 MA{SLOW}（{I.r2(ma5[i])} > {I.r2(ma10[i])}）"
                                   + ("，且站上 MA20 → 顺势金叉" if ok_trend else "，但在 MA20 下方 → 弱信号"))})
        elif dn:
            ok_trend = I._valid(ma20[i]) and c[i] < ma20[i]
            pts.append({"t": t[i], "price": I.r2(c[i]), "side": "sell", "kind": "ma_dead",
                        "state": "triggered", "strength": 2 if ok_trend else 1,
                        "reason": (f"MA{FAST} 下穿 MA{SLOW}（{I.r2(ma5[i])} < {I.r2(ma10[i])}）"
                                   + ("，且在 MA20 下方 → 顺势死叉" if ok_trend else "，但在 MA20 上方 → 回调信号"))})

    bands = []
    if I._valid(ma20[-1]) and atr:
        above_long = I._valid(ma60[-1]) and px > ma60[-1]
        bands.append({
            "id": "MA20", "side": "buy" if above_long else "sell",
            "label": f"MA20 回踩{'买入' if above_long else '压制'}带",
            "top": I.r2(ma20[-1] + 0.5 * atr), "bot": I.r2(ma20[-1] - 0.5 * atr),
            "state": "in" if abs(px - ma20[-1]) <= 0.5 * atr else "armed",
            "reason": f"MA20 {I.r2(ma20[-1])} ± 0.5×ATR（{I.r2(atr)}）；"
                      f"{'价格在 MA60 上方，回踩即买' if above_long else '价格在 MA60 下方，反抽即卖'}",
        })
    if I._valid(ma60[-1]) and atr:
        bands.append({
            "id": "MA60", "side": "exit", "label": "MA60 趋势线（跌破离场）",
            "top": I.r2(ma60[-1] + 0.5 * atr), "bot": I.r2(ma60[-1] - 0.5 * atr),
            "state": "broken" if px < ma60[-1] else "armed",
            "reason": f"MA60 {I.r2(ma60[-1])} ± 0.5×ATR；中期格局线，收盘跌破即趋势失效",
        })

    return {"points": pts[-12:], "bands": bands}
