# -*- coding: utf-8 -*-
"""
s04 MACD 背离 —— 价格与 DIF 的顶/底背离

规则：
  底背离（买）= 最近两个摆动低点中，后一个价格更低但 DIF 更高
  顶背离（卖）= 最近两个摆动高点中，后一个价格更高但 DIF 更低
  只取「最近一段」摆动点配对，不要求连续，避免长序列里翻旧账
  买入带 = 最近一次底背离低点 ± 0.5×ATR；卖出带 = 最近一次顶背离高点 ± 0.5×ATR
依据：knowledge/trading_methodology/swing_trading/MACD背离.md、knowledge/tech_indicators/MACD.md
"""

from mtf import indicators as I

META = {
    "id": "macd_divergence",
    "name": "MACD 背离",
    "desc": "摆动高低点与 DIF 的方向背离：价格新低而 DIF 抬高即底背离",
    "timeframe": "daily",
    "color": "#ab47bc",
    "order": 4,
    "params": {"lookback": 3, "atr_mult": 0.5, "fast": 12, "slow": 26, "sig": 9},
}

LB = 3


def build(bars, ctx):
    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]
    t = [b["t"] for b in bars]
    px = c[-1]
    atr = I.last(I.atr(h, l, c, 14)) or 0.0
    dif, dea, hist = I.macd(c, 12, 26, 9)

    pts = I.swings(h, l, lookback=LB)
    lows = [p for p in pts if p[2] == "L"]
    highs = [p for p in pts if p[2] == "H"]

    out = []
    # 底背离：相邻两个摆动低点
    for a, b in zip(lows, lows[1:]):
        ia, ib = a[0], b[0]
        if not (I._valid(dif[ia]) and I._valid(dif[ib])):
            continue
        if b[1] < a[1] and dif[ib] > dif[ia]:
            out.append({"t": t[ib], "price": I.r2(b[1]), "side": "buy", "kind": "bottom_div",
                        "state": "triggered", "strength": 2,
                        "reason": (f"价格新低 {I.r2(a[1])} → {I.r2(b[1])}，"
                                   f"但 DIF 抬高 {I.r2(dif[ia], 3)} → {I.r2(dif[ib], 3)}（底背离）")})
    # 顶背离：相邻两个摆动高点
    for a, b in zip(highs, highs[1:]):
        ia, ib = a[0], b[0]
        if not (I._valid(dif[ia]) and I._valid(dif[ib])):
            continue
        if b[1] > a[1] and dif[ib] < dif[ia]:
            out.append({"t": t[ib], "price": I.r2(b[1]), "side": "sell", "kind": "top_div",
                        "state": "triggered", "strength": 2,
                        "reason": (f"价格新高 {I.r2(a[1])} → {I.r2(b[1])}，"
                                   f"但 DIF 走低 {I.r2(dif[ia], 3)} → {I.r2(dif[ib], 3)}（顶背离）")})

    out.sort(key=lambda x: x["t"])

    bands = []
    last_buy = next((p for p in reversed(out) if p["side"] == "buy"), None)
    last_sell = next((p for p in reversed(out) if p["side"] == "sell"), None)
    if last_buy and atr:
        bands.append({
            "id": "DIVB", "side": "buy", "label": "底背离买入带",
            "top": I.r2(last_buy["price"] + 0.5 * atr), "bot": I.r2(last_buy["price"] - 0.5 * atr),
            "state": "in" if abs(px - last_buy["price"]) <= 0.5 * atr else "armed",
            "reason": f"最近底背离低点 {last_buy['price']}（{last_buy['t']}）± 0.5×ATR",
        })
    if last_sell and atr:
        bands.append({
            "id": "DIVS", "side": "sell", "label": "顶背离卖出带",
            "top": I.r2(last_sell["price"] + 0.5 * atr), "bot": I.r2(last_sell["price"] - 0.5 * atr),
            "state": "in" if abs(px - last_sell["price"]) <= 0.5 * atr else "armed",
            "reason": f"最近顶背离高点 {last_sell['price']}（{last_sell['t']}）± 0.5×ATR",
        })

    return {"points": out[-12:], "bands": bands}
