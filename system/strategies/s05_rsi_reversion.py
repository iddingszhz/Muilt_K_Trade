# -*- coding: utf-8 -*-
"""
s05 RSI 均值回归 —— 超卖买入 / 超买卖出，配 BOLL 通道

规则：
  买点 = RSI14 由上向下穿 30（进入超卖区），且收盘在 BOLL 下轨附近（≤ 下轨 +0.5×ATR）
  卖点 = RSI14 由下向上穿 70（进入超买区），且收盘在 BOLL 上轨附近（≥ 上轨 −0.5×ATR）
  只标「穿越那一刻」，不在超卖区里连续多日重复标记
  买入带 = BOLL 下轨 ~ 下轨 + 0.5×ATR；卖出带 = BOLL 上轨 − 0.5×ATR ~ 上轨
依据：knowledge/trading_methodology/range_trading/均值回归.md、knowledge/tech_indicators/RSI.md、BOLL.md
"""

import math

from mtf import indicators as I

META = {
    "id": "rsi_reversion",
    "name": "RSI 均值回归",
    "desc": "RSI 超卖/超买穿越 + BOLL 通道确认，震荡市专用（趋势市会连续打脸）",
    "timeframe": "daily",
    "color": "#26c6da",
    "order": 5,
    "params": {"rsi_n": 14, "low": 30, "high": 70, "boll_n": 20, "boll_k": 2.0, "atr_mult": 0.5},
}


def _boll(closes, n=20, k=2.0):
    mid = I.sma(closes, n)
    up = [None] * len(closes)
    lo = [None] * len(closes)
    for i in range(len(closes)):
        if mid[i] is None or i < n - 1:
            continue
        win = closes[i - n + 1:i + 1]
        mu = mid[i]
        sd = math.sqrt(sum((x - mu) ** 2 for x in win) / n)
        up[i] = mu + k * sd
        lo[i] = mu - k * sd
    return up, mid, lo


def build(bars, ctx):
    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]
    t = [b["t"] for b in bars]
    px = c[-1]
    atr = I.last(I.atr(h, l, c, 14)) or 0.0

    r = I.rsi(c, 14)
    bup, bmid, blo = _boll(c, 20, 2.0)

    pts = []
    for i in range(1, len(c)):
        if not (I._valid(r[i]) and I._valid(r[i - 1])):
            continue
        # 进入超卖
        if r[i - 1] >= 30 and r[i] < 30:
            near_lo = I._valid(blo[i]) and c[i] <= blo[i] + 0.5 * atr
            pts.append({"t": t[i], "price": I.r2(c[i]), "side": "buy", "kind": "rsi_oversold",
                        "state": "triggered", "strength": 2 if near_lo else 1,
                        "reason": (f"RSI14 {I.r2(r[i - 1])} → {I.r2(r[i])} 进入超卖"
                                   + (f"，且贴近 BOLL 下轨 {I.r2(blo[i])}" if near_lo else "，但未贴近 BOLL 下轨 → 弱信号"))})
        # 进入超买
        elif r[i - 1] <= 70 and r[i] > 70:
            near_up = I._valid(bup[i]) and c[i] >= bup[i] - 0.5 * atr
            pts.append({"t": t[i], "price": I.r2(c[i]), "side": "sell", "kind": "rsi_overbought",
                        "state": "triggered", "strength": 2 if near_up else 1,
                        "reason": (f"RSI14 {I.r2(r[i - 1])} → {I.r2(r[i])} 进入超买"
                                   + (f"，且贴近 BOLL 上轨 {I.r2(bup[i])}" if near_up else "，但未贴近 BOLL 上轨 → 弱信号"))})

    bands = []
    if I._valid(blo[-1]) and atr:
        bands.append({
            "id": "BOLL_LO", "side": "buy", "label": "BOLL 下轨买入带",
            "top": I.r2(blo[-1] + 0.5 * atr), "bot": I.r2(blo[-1]),
            "state": "in" if px <= blo[-1] + 0.5 * atr else "armed",
            "reason": f"BOLL 下轨 {I.r2(blo[-1])} ~ +0.5×ATR；RSI 同步进入超卖才成立",
        })
    if I._valid(bup[-1]) and atr:
        bands.append({
            "id": "BOLL_UP", "side": "sell", "label": "BOLL 上轨卖出带",
            "top": I.r2(bup[-1]), "bot": I.r2(bup[-1] - 0.5 * atr),
            "state": "in" if px >= bup[-1] - 0.5 * atr else "armed",
            "reason": f"BOLL 上轨 {I.r2(bup[-1])} − 0.5×ATR ~ 上轨；RSI 同步进入超买才成立",
        })

    return {"points": pts[-12:], "bands": bands}
