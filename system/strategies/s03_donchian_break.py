# -*- coding: utf-8 -*-
"""
s03 通道突破（海龟）—— 20 日唐奇安上轨入场 / 10 日下轨离场

规则（海龟原版参数，System 1）：
  买点 = 收盘突破前 20 日最高（不含当日），且当前空仓 → 入场
  卖点 = 持仓中收盘跌破前 10 日最低 → 离场
  状态机保证买卖点严格交替，不会连续多日重复标记同一个突破
  买入带 = 20 日上轨 ± 0.3×ATR（突破带）
  离场带 = 10 日下轨 ± 0.3×ATR（破位带）
依据：knowledge/trading_methodology/turtle_trading/核心规则.md、knowledge/trading_methodology/trend_following/通道突破.md
"""

from mtf import indicators as I

META = {
    "id": "donchian_break",
    "name": "通道突破（海龟）",
    "desc": "20 日新高入场、10 日新低离场，严格交替的突破系统",
    "timeframe": "daily",
    "color": "#ffa726",
    "order": 3,
    "params": {"entry": 20, "exit": 10, "atr_mult": 0.3},
}

N_ENTRY, N_EXIT = 20, 10


def build(bars, ctx):
    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]
    t = [b["t"] for b in bars]
    px = c[-1]
    atr = I.last(I.atr(h, l, c, 14)) or 0.0

    pts = []
    in_long = False          # 状态机：0 空仓 / 1 持多
    for i in range(N_ENTRY, len(c)):
        hi = max(h[i - N_ENTRY:i])          # 不含当日
        lo = min(l[i - N_EXIT:i])
        if not in_long and c[i] > hi:
            pts.append({"t": t[i], "price": I.r2(c[i]), "side": "buy", "kind": "donchian_up",
                        "state": "triggered", "strength": 2,
                        "reason": f"收盘 {I.r2(c[i])} 突破前 {N_ENTRY} 日最高 {I.r2(hi)}"})
            in_long = True
        elif in_long and c[i] < lo:
            pts.append({"t": t[i], "price": I.r2(c[i]), "side": "sell", "kind": "donchian_dn",
                        "state": "triggered", "strength": 2,
                        "reason": f"收盘 {I.r2(c[i])} 跌破前 {N_EXIT} 日最低 {I.r2(lo)}"})
            in_long = False

    hi_now = max(h[-N_ENTRY:]) if len(h) >= N_ENTRY else None
    lo_now = min(l[-N_EXIT:]) if len(l) >= N_EXIT else None

    bands = []
    if hi_now and atr:
        bands.append({
            "id": "DC20", "side": "buy", "label": f"{N_ENTRY} 日上轨突破带",
            "top": I.r2(hi_now + 0.3 * atr), "bot": I.r2(hi_now - 0.3 * atr),
            "state": "broken" if px > hi_now else "armed",
            "reason": f"前 {N_ENTRY} 日最高 {I.r2(hi_now)} ± 0.3×ATR；收盘站上即入场信号",
        })
    if lo_now and atr:
        bands.append({
            "id": "DC10", "side": "exit", "label": f"{N_EXIT} 日下轨破位带",
            "top": I.r2(lo_now + 0.3 * atr), "bot": I.r2(lo_now - 0.3 * atr),
            "state": "broken" if px < lo_now else "armed",
            "reason": f"前 {N_EXIT} 日最低 {I.r2(lo_now)} ± 0.3×ATR；持仓者收盘跌破即离场",
        })

    return {"points": pts[-12:], "bands": bands}
