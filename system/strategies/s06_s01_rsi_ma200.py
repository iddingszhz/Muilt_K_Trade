# -*- coding: utf-8 -*-
"""
s06 s01 + RSI / MA200 过滤器
================================================================
在 s01 摆动结构的买入信号上叠两个过滤器，并允许卖出叠加 RSI 止盈。

【为什么阈值不是 30 / 70】
用户原话是「买点 RSI<30、卖点 RSI>70，加 MA200 作开仓方向」。
照字面实现后实测为 **0 笔成交**，诊断（scripts/backtest/diag_rsi.py）给出了原因：

    s01 的 Z1 买点 = 收盘首次回到「现价下方最近摆动低点 ±0.5×ATR」。
    这是浅回踩，不是暴跌。
    · 52 个 Z1 买点里，入场当天 RSI14 中位数 40.6，只有 10% 低于 30；
    · 只有 21%（11/52）站上 MA200 —— 因为摆动低点大多形成于均线下方；
    · 「站上 MA200 且 RSI<30」的交集 = 0 笔。

    根因：真跌到 RSI<30 时，价格通常已经跌破那个摆动低点，
    Z1 带随之作废并换成更低的锚 —— 两个条件在物理上互斥，不是参数没调好。

所以默认值取实测最优（见下方参数表），并把用户原话的值保留为可选项，
改一行即可复现「0 笔」这个结论。

【实测对照（002241 · 2016-11-11~2026-10-30 · 单笔 2 万 · 本金 10 万）】
    配置                          笔数   累计    剔除最大单笔  最大单笔占比
    s01_z3 基线                    52   41.3%     12.9%        30%
    + RSI<45 锚定低点  ★默认       45   45.0%     16.6%        32%
    + RSI<50 入场日                47   42.0%     13.5%        32%
    + MA200 开仓方向               18   28.1%      3.1%        53%
    + MA200 + RSI<45               9   25.5%      0.6%        73%
    + RSI<30 入场日                 5   -4.7%     -7.0%        —
    + MA200 + RSI<30（用户原话）      0       —        —         —
    + RSI>70 才放行（用户原话）        15   63.3%    -28.1%        87%   ← 伪优势

最后一行要特别注意：63.3% 看着最高，但 15 笔里 12 笔是止损，
全部利润来自 2018-11 那一笔（+9.1 万）。剔掉它立刻变 -28.1%。
这种「一笔定生死」不能当结论，所以卖出门控默认关闭。

【参数怎么调】
    RSI_BUY      买入 RSI 上限。45 = 实测最优；30 = 用户原话（仅 5 笔，亏损）
    RSI_SRC      "anchor" 用 Z1 锚定摆动低点那天的 RSI（默认，更贴近「这个支撑位是不是砸出来的」）
                 "entry"  用入场当天的 RSI
    MA_MODE      "none" 默认；"ma200" 开启开仓方向过滤（本票上减分，换票可再试）
    EXIT         卖出规则 z3 / r4 / ma60
    RSI_EXIT     "off" 默认 / "add" RSI>70 额外止盈 / "gate" 字面门控（会把止损锁死，必须配 HARD_ATR）
    HARD_ATR     硬止损（入场价 − N×入场日 ATR），不受 RSI 门控。门控模式下必须设，否则无止损

依据：knowledge/tech_indicators/RSI.md、knowledge/trading_methodology/swing_trading/K线形态.md
"""

import importlib.util
import os

from mtf import indicators as I

META = {
    "id": "s01_rsi_ma200",
    "name": "s01+RSI 过滤",
    "desc": "在 s01 摆动结构买点上叠 RSI 超卖确认与 MA200 方向过滤；阈值经实测校准，非教科书的 30/70",
    "timeframe": "daily",
    "color": "#ab47bc",
    "order": 6,
    "params": {"rsi_n": 14, "rsi_buy": 45, "rsi_src": "anchor",
               "ma_mode": "none", "exit": "z3", "rsi_sell": 70},
}

# ---- 默认参数（= 实测最优，见文件头对照表）----
PARAMS = {
    "rsi_n": 14,
    "rsi_buy": 45,          # 买入要求 RSI < 45；30 = 用户原话（实测仅 5 笔且亏损）
    "rsi_src": "anchor",    # anchor / entry
    "ma_mode": "none",      # none / ma200
    "exit": "z3",           # z3 / r4 / ma60
    "rsi_exit": "off",      # off / add / gate
    "rsi_sell": 70.0,
    "hard_atr": None,       # 门控模式下建议 3.0
}

_ANCHOR_WIN = 60            # 往前多少根内找 Z1 锚定的摆动低点
_ANCHOR_TOL = 0.02          # 价格匹配容差（前复权价两位小数）


def _load_s01():
    """按文件路径加载 s01 —— 策略目录不在 sys.path 里，不能直接 import。"""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "s01_swing_structure.py")
    spec = importlib.util.spec_from_file_location("_s06_base_s01", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


S01 = _load_s01()


# ---------------------------------------------------------------- 视图

def view(bars, i, rsi=None, lows=None):
    """第 i 根的过滤器所需视图。口径与 scripts/backtest/sweep.py 的缓存完全一致。

    rsi / lows 可外部传入已算好的整条序列，避免逐根重算（否则 O(n²)）。
    """
    z = S01.build_zones(bars[: i + 1], "close")
    by = {x["id"]: x for x in z["items"]}
    z1, z3, r4 = by.get("Z1") or {}, by.get("Z3") or {}, by.get("R4") or {}

    anchor_rsi = None
    if z1.get("bot") is not None and z1.get("top") is not None:
        s1 = (z1["top"] + z1["bot"]) / 2.0
        if lows is None:
            lows = [b["l"] for b in bars]
        if rsi is None:
            rsi = I.rsi([b["c"] for b in bars], 14)
        for j in range(i - 1, max(-1, i - 1 - _ANCHOR_WIN), -1):
            if abs(lows[j] - s1) <= _ANCHOR_TOL and rsi[j] is not None:
                anchor_rsi = rsi[j]
                break

    return {
        "z1_top": z1.get("top"), "z1_bot": z1.get("bot"),
        "z3_bot": z3.get("bot"), "z3_top": z3.get("top"),
        "r4_bot": r4.get("bot"), "r4_top": r4.get("top"),
        "ma60": z.get("ma60"), "atr": z.get("atr") or 0.0,
        "anchor_rsi": anchor_rsi,
    }


def build_zone_cache(bars, progress=None):
    """整条序列一次算好，供回测扫描复用（build_zones 是最贵的一步）。"""
    rsi = I.rsi([b["c"] for b in bars], 14)
    lows = [b["l"] for b in bars]
    out = [None] * len(bars)
    for i in range(len(bars)):
        if i < 130:                     # 与 signals.WARMUP 对齐
            continue
        out[i] = view(bars, i, rsi, lows)
        if progress and i % 400 == 0:
            progress(i)
    return out


# ---------------------------------------------------------------- 信号机

def _dir_ok(params, i, c, ind):
    """开仓方向过滤。生产只用 none / ma200；其余口径供 sweep 研究对照，保留同一实现。"""
    m = params["ma_mode"]
    if m == "none":
        return True
    if m == "ma200_up":                 # 价格在 MA200 上且 MA200 本身在上行
        ma = ind["ma200"]
        if ma[i] is None or ma[i - 20] is None:
            return False
        return c > ma[i] and ma[i] > ma[i - 20]
    ma = ind[m]                         # ma60 / ma120 / ma200
    if ma[i] is None:
        return False
    return c > ma[i]


def gen(bars, params=None, zones=None):
    """返回 (enter, exit, reasons) 三个等长数组。

    zones 传 None 时逐根现算（慢，但无外部依赖）；传缓存则复用。
    状态机与 scripts/backtest/signals.py 的 s01 三变体逐行一致，只多了过滤器。
    """
    p = dict(PARAMS)
    p.update(params or {})
    n = len(bars)
    closes = [b["c"] for b in bars]
    ind = {"rsi": I.rsi(closes, p["rsi_n"]),
           "ma60": I.sma(closes, 60),
           "ma120": I.sma(closes, 120),
           "ma200": I.sma(closes, 200)}

    enter = [0] * n
    exitl = [0] * n
    reasons = [""] * n

    in_pos = False
    stop = None
    entry_px = None
    entry_atr = None
    prev_z1_top = None
    warm = 130

    for i in range(warm, n):
        z = zones[i] if zones is not None else view(bars, i)
        if z is None:
            continue
        c = closes[i]
        r = ind["rsi"][i]
        entered = False

        # ---- 买入：首次进入 Z1 带 + 过滤器 ----
        if z["z1_top"] is not None:
            cross_in = (z["z1_bot"] is not None and z["z1_bot"] <= c <= z["z1_top"]
                        and prev_z1_top is not None and closes[i - 1] > prev_z1_top)
            if cross_in and not in_pos:
                ok = _dir_ok(p, i, c, ind)
                rsi_used, src = r, "入场日"
                if ok and p["rsi_buy"] is not None:
                    if p["rsi_src"] == "anchor" and z["anchor_rsi"] is not None:
                        rsi_used, src = z["anchor_rsi"], "锚定低点"
                    if not (rsi_used is not None and rsi_used < p["rsi_buy"]):
                        ok = False
                if ok:
                    enter[i] = 1
                    reasons[i] = ("收盘 %.2f 进入 Z1 [%.2f,%.2f] · RSI(%s) %.1f"
                                  % (c, z["z1_bot"], z["z1_top"], src,
                                     rsi_used if rsi_used is not None else -1))
                    in_pos, entered = True, True
                    entry_px, entry_atr = c, z["atr"]
                    stop = z["z3_bot"] if z["z3_bot"] is not None else z["z1_bot"]
            prev_z1_top = z["z1_top"]

        if not in_pos:
            continue

        # ---- 追踪止损只上移（入场当根不判，避免自己打自己）----
        if p["exit"] == "z3" and z["z3_bot"] is not None and not entered:
            stop = max(stop, z["z3_bot"]) if stop is not None else z["z3_bot"]
        if entered:
            continue

        # ---- 卖出 ----
        hard = (p["hard_atr"] and entry_atr and entry_px is not None
                and c < entry_px - p["hard_atr"] * entry_atr)

        base_hit, base_why = False, ""
        if p["exit"] == "z3":
            if stop is not None and c < stop:
                base_hit, base_why = True, "收盘 %.2f 跌破追踪止损 %.2f" % (c, stop)
        elif p["exit"] == "r4":
            if z["r4_bot"] is not None and c >= z["r4_bot"]:
                base_hit, base_why = True, "收盘 %.2f 进入 R4 [%.2f,%.2f]" % (
                    c, z["r4_bot"], z["r4_top"])
        elif p["exit"] == "ma60":
            if z["ma60"] and c < z["ma60"]:
                base_hit, base_why = True, "收盘 %.2f 跌破 MA60 %.2f" % (c, z["ma60"])

        hit, why = False, ""
        if hard:
            hit, why = True, "硬止损 -%.1fATR" % p["hard_atr"]
        elif p["rsi_exit"] == "gate":
            if base_hit and r is not None and r > p["rsi_sell"]:
                hit, why = True, base_why + "（RSI %.1f 放行）" % r
        elif p["rsi_exit"] == "add":
            if base_hit:
                hit, why = True, base_why
            elif r is not None and r > p["rsi_sell"]:
                hit, why = True, "RSI %.1f 超买止盈" % r
        else:
            hit, why = base_hit, base_why

        if hit:
            exitl[i] = 1
            reasons[i] = why
            in_pos, stop, entry_px, entry_atr = False, None, None, None

    return enter, exitl, reasons


# ---------------------------------------------------------------- 看板输出

def build(bars, ctx):
    """看板口径：摆动点照旧，但给 Z1 带标上「过滤器是否放行」。"""
    mode = ctx.get("mode") or "close"
    zones = S01.build_zones(bars, mode)
    atr = zones["atr"] or 0.0
    closes = [b["c"] for b in bars]
    px = closes[-1]

    rsi = I.rsi(closes, 14)
    ma200 = I.sma(closes, 200)
    r_now = I.last(rsi)
    m200 = I.last(ma200)

    pts = S01._swing_points(bars, atr)

    # 给买点补上 RSI 说明；顺手标出过滤器是否认可这个点
    for p in pts:
        if p["side"] != "buy":
            continue
        idx = next((k for k, b in enumerate(bars) if b["t"] == p["t"]), None)
        if idx is None or rsi[idx] is None:
            continue
        ok_rsi = PARAMS["rsi_buy"] is None or rsi[idx] < PARAMS["rsi_buy"]
        p["reason"] += "；当日 RSI %.1f%s" % (
            rsi[idx], "" if ok_rsi else "（高于阈值 %.0f，不满足）" % PARAMS["rsi_buy"])

    bands = []
    for z in zones["items"]:
        if z["kind"] != "band":
            continue
        side = {"Z1": "buy", "R4": "sell", "Z3": "exit"}.get(z["id"], "buy")
        label = {"Z1": "Z1 摆动位买入带", "R4": "R4 前高出清带",
                 "Z3": "Z3 破位预警带"}.get(z["id"], z["name"])
        st = "in" if z["role"] == "带内" else ("broken" if z["role"] == "压力" else "armed")

        reason = z["basis"]
        if z["id"] == "Z1":
            gate = []
            if PARAMS["rsi_buy"] is not None:
                gate.append("RSI %.1f %s %.0f" % (
                    r_now if r_now is not None else -1,
                    "<" if (r_now or 99) < PARAMS["rsi_buy"] else "≥",
                    PARAMS["rsi_buy"]))
            if PARAMS["ma_mode"] != "none":
                gate.append("收盘 %s MA200" % ("站上" if (m200 and px > m200) else "跌破"))
            if gate:
                reason += "；过滤器：" + " · ".join(gate)

        bands.append({"id": z["id"], "side": side, "label": label,
                      "top": z["top"], "bot": z["bot"], "state": st,
                      "reason": reason})

    return {"points": pts, "bands": bands, "zones": zones,
            "summary": {"rsi": r_now, "ma200": m200, "px": px}}
