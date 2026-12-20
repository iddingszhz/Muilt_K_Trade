# -*- coding: utf-8 -*-
"""
三周期状态机 + 三步裁决 + 乘数链

周期职责（核心设计，勿随意改）：
  月线 M ∈ {+1,0,-1}  环境层 —— 12 月 Donchian 位置 + MA12 斜率 + MACD 柱
  周线 W ∈ {+2..-2}   方向层 —— EMA20/50 排列 + ADX + 30 周摆动结构
  日线 D ∈ {+1,0,-1}  结构层 —— 60 日摆动结构 + MA20 + ATR

裁决不是 45 格矩阵，而是三步：
  Step1 硬闸门（4 条）→ Step2 方向由 W 定、D 只做时机开关 → Step3 乘数链算仓位
理由：原矩阵同时回答「能不能做 / 做哪个方向 / 做多大」三件事，补满必然自相矛盾。
"""

import math
from datetime import datetime, timezone, timedelta

from . import indicators as I

TZ_CN = timezone(timedelta(hours=8))

MONTHLY_WINDOW = 24
WEEKLY_WINDOW = 30
DAILY_WINDOW = 60
M30_WINDOW = 60          # 60 根 30min ≈ 7.5 个交易日

# Step2 系数表：W → {D: 系数}
W_COEF = {
    2: {1: 1.0, 0: 0.6, -1: 0.0},
    1: {1: 0.7, 0: 0.5, -1: 0.0},
    0: {1: 0.4, 0: 0.0, -1: 0.4},
    -1: {1: 0.3, 0: 0.0, -1: 0.0},
    -2: {1: 0.0, 0: 0.0, -1: 0.0},
}

M_MULT = {1: 1.0, 0: 0.7, -1: 0.4}

M_LABEL = {1: "牛", 0: "震荡", -1: "熊"}
W_LABEL = {2: "强多", 1: "弱多", 0: "中性", -1: "弱空", -2: "强空"}
D_LABEL = {1: "多头结构", 0: "区间/混浊", -1: "空头结构"}
M30_LABEL = {1: "多头", 0: "震荡", -1: "空头"}


# ---------- 时间 / 完成度 ----------

def _now():
    return datetime.now(TZ_CN)


def _is_confirmed(last_date_str, timeframe, now=None):
    """判断最后一根 bar 是否已收盘确认"""
    now = now or _now()
    if timeframe == "m30":
        # 30min 的 t 是 bar 结束时间（10:00/10:30/…/15:00），<= now 即已收盘
        d = datetime.strptime(str(last_date_str)[:16], "%Y-%m-%d %H:%M").replace(tzinfo=TZ_CN)
        return d <= now
    d = datetime.strptime(last_date_str, "%Y-%m-%d").replace(tzinfo=TZ_CN)
    if timeframe == "daily":
        if d.date() < now.date():
            return True
        # 当日 bar：15:00 后视为确认
        return (now.hour, now.minute) >= (15, 0)
    if timeframe == "weekly":
        return d.isocalendar()[:2] != now.isocalendar()[:2]
    if timeframe == "monthly":
        return (d.year, d.month) != (now.year, now.month)
    return True


def _bar_progress(daily_bars, timeframe, now=None):
    """当前 bar 已走过多少（0~1），只用已收盘的日线计数"""
    now = now or _now()
    if timeframe == "m30":
        # 8 个 30min 槽：[09:30,10:00) [10:00,10:30) [10:30,11:00) [11:00,11:30)
        #             [13:00,13:30) [13:30,14:00) [14:00,14:30) [14:30,15:00)
        hm = now.hour * 60 + now.minute
        for a in (570, 600, 630, 660, 780, 810, 840, 870):
            if a <= hm < a + 30:
                return round((hm - a) / 30.0, 3)
        return 1.0
    if timeframe == "daily":
        return 1.0
    if not daily_bars:
        return 1.0
    if timeframe == "weekly":
        wk = now.isocalendar()[:2]
        n = sum(1 for b in daily_bars
                if datetime.strptime(b["t"], "%Y-%m-%d").isocalendar()[:2] == wk)
        return min(1.0, n / 5.0)
    if timeframe == "monthly":
        n = sum(1 for b in daily_bars
                if datetime.strptime(b["t"], "%Y-%m-%d").strftime("%Y-%m") == now.strftime("%Y-%m"))
        return min(1.0, n / 21.0)
    return 1.0


# ---------- 月线：环境层 ----------

def analyze_monthly(bars):
    # 月线只用 confirmed：月中冻结于上月末，避免未完成 bar 让 M 反复翻转
    confirmed = _is_confirmed(bars[-1]["t"], "monthly")
    src = bars if confirmed else bars[:-1]
    if len(src) < 25:
        src = bars

    c = [b["c"] for b in src]
    h = [b["h"] for b in src]
    l = [b["l"] for b in src]

    ma12 = I.sma(c, 12)
    ma24 = I.sma(c, 24)
    donch = I.donchian_pct(h, l, c, 12)
    _, _, hist = I.macd(c)
    struct, sdet = I.structure(h, l, lookback=2, recent=3, window=MONTHLY_WINDOW)

    slope = None
    if len(ma12) >= 4 and I._valid(ma12[-1]) and I._valid(ma12[-4]) and ma12[-4]:
        slope = (ma12[-1] - ma12[-4]) / ma12[-4]

    score = 0
    votes = []
    if donch is not None:
        if donch >= 0.7:
            score += 1
            votes.append("Donchian≥0.7")
        elif donch <= 0.3:
            score -= 1
            votes.append("Donchian≤0.3")
        else:
            votes.append("Donchian居中")
    if slope is not None:
        if slope > 0:
            score += 1
            votes.append("MA12斜率向上")
        else:
            score -= 1
            votes.append("MA12斜率向下")
    if I._valid(hist[-1]) if hist else False:
        if hist[-1] > 0:
            score += 1
            votes.append("MACD柱为正")
        else:
            score -= 1
            votes.append("MACD柱为负")

    M = 0
    if score >= 2:
        M = 1
    elif score <= -2:
        M = -1

    triple_bear = bool(
        I._valid(ma24[-1]) and c[-1] < ma24[-1]
        and hist and I._valid(hist[-1]) and hist[-1] < 0
        and struct == "LH/LL"
    )

    return {
        "M": M,
        "label": M_LABEL[M],
        "score": score,
        "votes": votes,
        "donchian_pct": I.r2(donch, 3),
        "ma12": I.r2(ma12[-1]),
        "ma24": I.r2(ma24[-1]),
        "ma12_slope_pct": I.r2(slope * 100 if slope is not None else None),
        "macd_hist": I.r2(hist[-1], 3) if hist else None,
        "structure": struct,
        "structure_detail": sdet,
        "triple_bear": triple_bear,
        "close": I.r2(c[-1]),
        "price_now": I.r2(bars[-1]["c"]),
        "last_date": src[-1]["t"],
        "frozen": not confirmed,
        "confirmed": confirmed,
        "bars": len(src),
    }


# ---------- 周线：方向层 ----------

def analyze_weekly(bars, daily_bars, prev=None):
    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]

    ema20 = I.ema(c, 20)
    ema50 = I.ema(c, 50)
    _, _, adx = I.dmi(h, l, c, 14)
    atr14 = I.atr(h, l, c, 14)
    struct, sdet = I.structure(h, l, lookback=3, recent=3, window=WEEKLY_WINDOW)

    e20, e50 = ema20[-1], ema50[-1]
    adx_v = I.last(adx)
    atr_v = I.last(atr14)

    spread = (e20 - e50) / e50 if (I._valid(e20) and I._valid(e50) and e50) else None

    # 排列 + 强度
    if spread is None or abs(spread) < 0.01:
        W_raw = 0
        arr = "缠绕"
    elif spread > 0:
        arr = "多头"
        strong = (adx_v is not None and adx_v >= 25 and struct == "HH/HL")
        W_raw = 2 if strong else 1
    else:
        arr = "空头"
        strong = (adx_v is not None and adx_v >= 25 and struct == "LH/LL")
        W_raw = -2 if strong else -1

    # 死区（hysteresis）：ADX 进 25 退 20；强态跌破 20 降级
    hysteresis_note = None
    if prev and prev.get("W") is not None:
        prevW = prev["W"]
        if abs(prevW) == 2 and adx_v is not None and adx_v < 20 and abs(W_raw) == 2:
            W_raw = int(math.copysign(1, W_raw))
            hysteresis_note = f"ADX {I.r2(adx_v)} < 20，强态降级为弱态（死区）"

    # 锁存（latch）：同一周内最多一次状态变更
    W = W_raw
    now = _now()
    cur_week = "%dW%02d" % now.isocalendar()[:2]
    latch_note = None
    changes = 0
    if prev:
        prev_week = prev.get("latch_week")
        changes = prev.get("latch_changes", 0) or 0
        if prev_week == cur_week:
            if prev.get("W") is not None and W != prev["W"]:
                if changes >= 1:
                    W = prev["W"]
                    latch_note = f"本周已变更 {changes} 次，锁存维持 W={prev['W']}（原判 {W_raw}）"
                else:
                    changes += 1
        else:
            changes = 0

    # provisional 只允许单向降级：弱空 → 强多 这类升级不允许
    downgrade_note = None
    confirmed = _is_confirmed(bars[-1]["t"], "weekly")
    if not confirmed:
        # 未完成周 K 不足以支撑「强态」，强态一律降级为弱态
        if abs(W) == 2:
            downgrade_note = f"周线未确认（进度 {I.r2(_bar_progress(daily_bars, 'weekly', now), 2)}），强态降级为弱态"
            W = int(math.copysign(1, W))
        if prev and prev.get("W") is not None:
            if W * prev["W"] > 0 and abs(W) > abs(prev["W"]):
                W = prev["W"]
                downgrade_note = (downgrade_note or "") + f"；禁止升级（{W_raw} → {prev['W']}）"

    return {
        "W": W,
        "W_raw": W_raw,
        "label": W_LABEL[W],
        "ema20": I.r2(e20),
        "ema50": I.r2(e50),
        "ema_arr": arr,
        "ema_spread_pct": I.r2(spread * 100 if spread is not None else None),
        "adx": I.r2(adx_v),
        "atr": I.r2(atr_v),
        "structure": struct,
        "structure_detail": sdet,
        "donchian20": I.r2(I.donchian_pct(h, l, c, 20), 3),
        "close": I.r2(c[-1]),
        "last_date": bars[-1]["t"],
        "confirmed": confirmed,
        "bar_progress": I.r2(_bar_progress(daily_bars, "weekly", now), 2),
        "hysteresis": hysteresis_note,
        "latch": latch_note,
        "downgrade": downgrade_note,
        "latch_week": cur_week,
        "latch_changes": changes,
        "bars": len(bars),
    }


# ---------- 日线：结构层 ----------

def analyze_daily(bars):
    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]

    ma20 = I.sma(c, 20)
    ma60 = I.sma(c, 60)
    atr14 = I.atr(h, l, c, 14)
    dif, dea, hist = I.macd(c)
    rsi14 = I.rsi(c, 14)
    struct, sdet = I.structure(h, l, lookback=3, recent=3, window=DAILY_WINDOW)

    # 日线最后一根是否已收盘：盘中重建时它是未完成 bar，D 与止损都建立在「临时价」上。
    # 这个标记会一路带到 adjudication.provisional，让页面如实标注「盘中口径」，
    # 而不是把 10:49 的价格当成收盘价去说「日收盘跌破」。
    d_confirmed = _is_confirmed(bars[-1]["t"], "daily")

    if struct == "HH/HL" and I._valid(ma20[-1]) and c[-1] > ma20[-1]:
        D = 1
    elif struct == "LH/LL" and I._valid(ma20[-1]) and c[-1] < ma20[-1]:
        D = -1
    else:
        D = 0

    return {
        "D": D,
        "label": D_LABEL[D],
        "close": I.r2(c[-1]),
        "ma20": I.r2(ma20[-1]),
        "ma60": I.r2(ma60[-1]),
        "atr": I.r2(I.last(atr14)),
        "atr_pct": I.r2(I.last(atr14) / c[-1] * 100 if I.last(atr14) else None),
        "macd_dif": I.r2(dif[-1], 3),
        "macd_dea": I.r2(dea[-1], 3),
        "macd_hist": I.r2(hist[-1], 3),
        "rsi14": I.r2(I.last(rsi14)),
        "structure": struct,
        "structure_detail": sdet,
        "last_date": bars[-1]["t"],
        "confirmed": d_confirmed,
        "provisional": not d_confirmed,
        "bars": len(bars),
    }


# ---------- 30 分钟：展示层（不参与裁决） ----------

def analyze_m30(bars):
    """
    30 分钟只做「日内节奏参考」，**不进 adjudicate、不改仓位系数**。
    它的关键位单独放在返回值 levels 里，不写入 state["levels"]——
    否则会被止损锚点 / 最近支撑取到，污染三周期裁决。
    """
    # 兜底清洗：OHLC 无效的 bar（qfq 因子缺失的当日 bar 价格全 NaN）先剔掉，
    # 否则 NaN 会在指标里变成 None 空洞，进而让结构识别/区间统计全部失真。
    bars = [b for b in bars if all(I._valid(b.get(k)) for k in ("o", "h", "l", "c"))]
    if len(bars) < 20:
        raise ValueError(f"有效 30min bar 仅 {len(bars)} 根，不足以计算")

    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]

    ema20 = I.ema(c, 20)
    ema60 = I.ema(c, 60)
    atr14 = I.atr(h, l, c, 14)
    dif, dea, hist = I.macd(c)
    rsi14 = I.rsi(c, 14)
    struct, sdet = I.structure(h, l, lookback=3, recent=3, window=M30_WINDOW)

    e20, e60 = I.last(ema20), I.last(ema60)

    if struct == "HH/HL" and I._valid(e20) and c[-1] > e20:
        T = 1
    elif struct == "LH/LL" and I._valid(e20) and c[-1] < e20:
        T = -1
    else:
        T = 0

    if I._valid(e20) and I._valid(e60) and e60:
        ema_arr = "多头" if e20 > e60 else ("空头" if e20 < e60 else "粘合")
        spread = (e20 - e60) / e60 * 100
    else:
        ema_arr, spread = "—", None

    # 当日 / 前一日（按 t 前 10 位取日期）
    days = sorted({b["t"][:10] for b in bars})
    last_day = bars[-1]["t"][:10]
    today = [b for b in bars if b["t"][:10] == last_day]
    prev_close = None
    if len(days) >= 2:
        prev_day = days[-2]
        prev_close = [b for b in bars if b["t"][:10] == prev_day][-1]["c"]

    levels = []
    if today:
        levels.append({"p": round(max(b["h"] for b in today), 2), "note": "30分钟 当日最高"})
        levels.append({"p": round(min(b["l"] for b in today), 2), "note": "30分钟 当日最低"})
    if prev_close:
        levels.append({"p": round(prev_close, 2), "note": "30分钟 昨收"})
    for p in (sdet.get("lows") or [])[-2:]:
        levels.append({"p": p, "note": "30分钟 摆动低点"})
    for p in (sdet.get("highs") or [])[-2:]:
        levels.append({"p": p, "note": "30分钟 摆动高点"})
    uniq = []
    for x in levels:
        if not any(abs(x["p"] - y["p"]) / max(y["p"], 1e-9) < 0.002 for y in uniq):
            uniq.append(x)
    uniq.sort(key=lambda x: -x["p"])

    return {
        "T": T,
        "label": M30_LABEL[T],
        "close": I.r2(c[-1]),
        "ema20": I.r2(e20),
        "ema60": I.r2(e60),
        "ema_arr": ema_arr,
        "ema_spread_pct": I.r2(spread),
        "macd_dif": I.r2(dif[-1], 3),
        "macd_dea": I.r2(dea[-1], 3),
        "macd_hist": I.r2(hist[-1], 3),
        "rsi14": I.r2(I.last(rsi14)),
        "atr": I.r2(I.last(atr14)),
        "atr_pct": I.r2(I.last(atr14) / c[-1] * 100 if I.last(atr14) else None),
        "structure": struct,
        "structure_detail": sdet,
        "today_high": round(max(b["h"] for b in today), 2) if today else None,
        "today_low": round(min(b["l"] for b in today), 2) if today else None,
        "prev_close": I.r2(prev_close),
        "levels": uniq,
        "last_date": bars[-1]["t"],
        "confirmed": _is_confirmed(bars[-1]["t"], "m30"),
        "bar_progress": _bar_progress(None, "m30"),
        "bars": len(bars),
    }


# ---------- 关键价位（带周期标签） ----------

def collect_levels(monthly, weekly, daily, m_bars, w_bars, d_bars):
    levels = []

    def add(p, tf, kind, note):
        if p is None or not I._valid(p):
            return
        for x in levels:
            if x["tf"] == tf and abs(x["p"] - p) / p < 0.002:
                return
        levels.append({"p": round(float(p), 2), "tf": tf, "kind": kind, "note": note})

    if len(m_bars) >= 12:
        mh = [b["h"] for b in m_bars]
        ml = [b["l"] for b in m_bars]
        add(monthly.get("ma12"), "M", "均线", "月线 MA12（年线）")
        add(monthly.get("ma24"), "M", "均线", "月线 MA24（两年线）")
        add(max(mh[-12:]), "M", "压力", "月线 12 月最高")
        add(min(ml[-12:]), "M", "支撑", "月线 12 月最低")

    if len(w_bars) >= 30:
        wh = [b["h"] for b in w_bars]
        wl = [b["l"] for b in w_bars]
        add(weekly.get("ema20"), "W", "均线", "周线 EMA20")
        add(weekly.get("ema50"), "W", "均线", "周线 EMA50")
        add(max(wh[-30:]), "W", "压力", "周线 30 周最高")
        add(min(wl[-30:]), "W", "支撑", "周线 30 周最低")

    if len(d_bars) >= 60:
        dh = [b["h"] for b in d_bars]
        dl = [b["l"] for b in d_bars]
        add(daily.get("ma20"), "D", "均线", "日线 MA20")
        add(daily.get("ma60"), "D", "均线", "日线 MA60")
        add(max(dh[-60:]), "D", "压力", "日线 60 日最高")
        add(min(dl[-60:]), "D", "支撑", "日线 60 日最低")
        # 摆动结构位：止损锚点只能挂在这些位上
        sd = daily.get("structure_detail") or {}
        for p in (sd.get("lows") or []):
            add(p, "D", "结构", "日线摆动低点")
        for p in (sd.get("highs") or []):
            add(p, "D", "结构", "日线摆动高点")

    levels.sort(key=lambda x: x["p"])
    return levels


# ---------- 三步裁决 ----------

def adjudicate(M, W, D, monthly, weekly, daily, levels, price):
    """返回裁决全过程，每步都可追溯到具体规则"""
    steps = []

    # ---- Step 1 硬闸门 ----
    triple_bear = monthly.get("triple_bear")
    if triple_bear:
        gate = "TRIPLE_BEAR"
        gate_text = "月线三重熊（月收<MA24 且 MACD柱<0 且 LH/LL）"
        action = "新多全禁，只减不加"
        cap = 0.0
    elif M == -1 and W <= 0:
        gate = "BEAR_NO_LONG"
        gate_text = f"M=-1（{monthly['label']}）且 W={W}（{weekly['label']}）"
        action = "新多禁令，存量仓走处置矩阵"
        cap = 0.0
    elif M == -1 and W >= 1:
        gate = "COUNTER_TREND"
        gate_text = f"M=-1（{monthly['label']}）但 W={W}（{weekly['label']}）逆势转多"
        action = "仅限减仓 + 试探仓 ≤1/3 标准仓，且须 D=+1 放量"
        cap = 1.0 / 3
    else:
        gate = "PASS"
        gate_text = f"M={M}（{monthly['label']}）、W={W}（{weekly['label']}），无硬否决"
        action = "放行至 Step 2"
        cap = 1.0

    steps.append({
        "step": "Step 1 · 硬闸门",
        "result": gate,
        "detail": gate_text,
        "conclusion": action,
        "cap": round(cap, 2),
    })

    # ---- Step 2 方向由 W 定，D 只做时机开关 ----
    w_coef = W_COEF.get(W, {}).get(D, 0.0)
    if gate in ("TRIPLE_BEAR", "BEAR_NO_LONG"):
        w_coef = 0.0
    rr_min = 3.0 if W == 0 else 2.0
    steps.append({
        "step": "Step 2 · 方向与时机",
        "result": f"W={W} × D={D} → {w_coef}",
        "detail": f"方向由周线定（{weekly['label']}），日线只做时机开关（{daily['label']}）",
        "conclusion": ("方向被硬闸门否决" if w_coef == 0 and gate != "PASS"
                       else "允许入场" if w_coef > 0 else "方向或时机不成立，不开仓"),
        "coef": round(w_coef, 2),
        "rr_min": rr_min,
    })

    # ---- 透支度（独立乘数，只惩罚新开/加仓） ----
    donch_w = weekly.get("donchian20")
    dev = None
    if I._valid(weekly.get("ema20")) and I._valid(weekly.get("atr")) and weekly.get("ema20"):
        dev = (price - weekly["ema20"]) / weekly["atr"]
    overdraft = bool(
        donch_w is not None and donch_w > 0.85
        and dev is not None and dev > 1.5
    )
    overdraft_mult = 0.0 if overdraft else 1.0

    m_mult = M_MULT.get(M, 0.4)
    size_coef = w_coef * m_mult * overdraft_mult
    size_coef = min(size_coef, cap)

    steps.append({
        "step": "Step 3 · 乘数链",
        "result": f"{w_coef} × M乘数 {m_mult} × 透支 {overdraft_mult} = {round(size_coef, 3)}",
        "detail": (f"周线 Donchian20={donch_w}，偏离 EMA20 {I.r2(dev)}×周ATR"
                   + ("→ 触发透支，加仓系数归零" if overdraft else "→ 未触发透支")),
        "conclusion": f"仓位系数 {round(size_coef, 3)}（上限 {cap}）",
        "size_coef": round(size_coef, 3),
    })

    # ---- 止损 / 目标（日线定止损，周线定上限与目标） ----
    atr_d = daily.get("atr")
    below = [x for x in levels if x["p"] < price]
    above = [x for x in levels if x["p"] > price]

    # 止损锚点优先级：日线摆动结构低点 > 日线支撑/均线
    struct_sup = [x for x in below if x["tf"] == "D" and x["kind"] == "结构"]
    soft_sup = [x for x in below if x["kind"] in ("支撑", "均线")]
    anchor = None
    anchor_src = None
    if struct_sup:
        anchor = max(struct_sup, key=lambda x: x["p"])
        anchor_src = "日线摆动低点"
    elif soft_sup:
        anchor = max(soft_sup, key=lambda x: x["p"])
        anchor_src = anchor["note"]

    # 周线结构位若比日线更近，取更近的（更早被验证的失效点）
    w_struct_sup = [x for x in below if x["tf"] in ("W", "M") and x["kind"] in ("支撑", "结构")]
    if w_struct_sup:
        cand = max(w_struct_sup, key=lambda x: x["p"])
        if anchor is None or cand["p"] > anchor["p"]:
            anchor, anchor_src = cand, cand["note"]

    # 目标：日线下一压力/结构，T2 取周线/月线压力
    hard_res = [x for x in above if x["kind"] in ("压力", "结构")]
    soft_res = [x for x in above if x["kind"] == "均线"]
    t1_pick = min(hard_res, key=lambda x: x["p"]) if hard_res else (
        min(soft_res, key=lambda x: x["p"]) if soft_res else None)
    t2_pick = next((x for x in above if x["tf"] in ("W", "M") and x["kind"] in ("压力", "结构")), None)

    stop = t1 = t2 = rr = None
    dist_pct = None
    if atr_d and anchor:
        stop = round(anchor["p"] - atr_d, 2)
        dist_pct = (price - stop) / price * 100
    if t1_pick:
        t1 = t1_pick["p"]
    if t2_pick:
        t2 = t2_pick["p"]
    if stop and t1 and price > stop:
        rr = round((t1 - price) / (price - stop), 2)

    # 周线 ATR 距离上限过滤器
    atr_w = weekly.get("atr")
    too_far = bool(atr_w and dist_pct is not None and dist_pct / 100 * price > 1.5 * atr_w)

    # 盈亏比门槛：概率加权后仍需 ≥ rr_min
    rr_ok = bool(rr is not None and rr >= rr_min)
    if stop and t1:
        steps.append({
            "step": "Step 4 · 盈亏比门槛",
            "result": f"R/R = {rr}（门槛 {rr_min}）" if rr is not None else "无法计算 R/R",
            "detail": (f"入场 {I.r2(price)} / 止损 {stop}（{anchor_src} −1×ATR）"
                       f" / T1 {t1} / T2 {t2}"),
            "conclusion": "达标" if rr_ok else "不达标，放弃该信号",
            "rr": rr,
            "rr_ok": rr_ok,
        })

    return {
        "steps": steps,
        "gate": gate,
        "action": action,
        "cap": round(cap, 2),
        "w_coef": round(w_coef, 2),
        "m_mult": m_mult,
        "overdraft": overdraft,
        "overdraft_mult": overdraft_mult,
        "size_coef": round(size_coef, 3),
        "rr_min": rr_min,
        "rr_ok": rr_ok,
        "stop": stop,
        "stop_dist_pct": I.r2(dist_pct),
        "t1": t1,
        "t2": t2,
        "rr": rr,
        "too_far": too_far,
        "weekly_atr": atr_w,
        "stop_anchor": anchor,
        "stop_anchor_src": anchor_src,
        "nearest_support": anchor,
        "nearest_resistance": t1_pick,
    }


# ---------- 存量仓处置（独立于开仓矩阵） ----------

def holdings_advice(holdings, M, W, D, price, weekly, levels):
    if not holdings or not holdings.get("shares"):
        return None
    shares = holdings["shares"]
    cost = holdings.get("cost")
    if not cost:
        return None

    pnl = (price - cost) / cost
    pnl_pct = pnl * 100

    w_struct = weekly.get("structure")
    weekly_sup = [x for x in levels if x["tf"] in ("W", "M") and x["kind"] == "支撑" and x["p"] < price]
    nearest_w_sup = max(weekly_sup, key=lambda x: x["p"]) if weekly_sup else None
    broke_weekly = bool(nearest_w_sup and price < nearest_w_sup["p"])

    # 执行口径优先：config/执行口径.json 是全项目唯一决策来源，技术面只做记录，不覆盖决策。
    # 2026-11-02 前，这里会输出「减半」，在只剩 200 股时等于让人挂 400 股的废单；
    # 2026-11-06 又发现该保护只覆盖 SELL，HOLD_CONDITIONAL 仍落到纯技术分支，
    # 在浮亏 >10% + 周线空头时给出「减半」，与同一卡片的「目标 400 股」自相矛盾。
    # 现改为：只要执行口径已裁定（decision_action 非空），技术面一律不下仓位指令。
    decision = (holdings.get("decision_action") or "").upper()
    if decision == "SELL":
        target = holdings.get("target_shares")
        advice = "清仓"
        reason = (f"执行口径已裁定清仓（目标 {target} 股，源 config/执行口径.json）；"
                  f"本行不覆盖决策，只记录当前浮亏 {pnl_pct:+.1f}%")
    elif decision:
        advice = "条件持有" if "HOLD" in decision else "依执行口径"
        reason = (f"执行口径已裁定 {decision}（目标 {holdings.get('target_shares')} 股，"
                  f"源 config/执行口径.json）；技术面仅记录不下指令：浮亏 {pnl_pct:+.1f}%、"
                  f"周线 W={W}、{'已跌破' if broke_weekly else '未跌破'}周线结构支撑。"
                  f"减仓由预设条件单 C1–C6 与 T1/E1 触发，不按浮亏比例直接下单")
    elif pnl >= 0.10:
        advice, reason = "止盈", "浮盈 ≥10%，T1 减半，止损上移至保本"
    elif pnl >= 0:
        if W <= -1:
            advice, reason = "减半", "小幅浮盈但周线仍空头，落袋为安"
        else:
            advice, reason = "持有", "小幅浮盈且周线不空，让利润奔跑"
    elif pnl >= -0.10:
        if W <= -1:
            advice, reason = "减半", "浮亏 <10% 且周线空头，中期假设不成立"
        else:
            advice, reason = "持有", "浮亏 <10% 且周线不空，等 T1"
    else:
        if W >= 1 and not broke_weekly:
            advice, reason = "持有观察", "浮亏 >10% 但周线转多且未破周线结构，止损设周线结构位"
        elif broke_weekly:
            advice, reason = "清空", "浮亏 >10% 且已跌破周线结构位，中期假设失效"
        else:
            advice, reason = "减半", "浮亏 >10% 且周线仍空头，降低暴露"

    return {
        "shares": shares,
        "cost": round(float(cost), 3),
        "price": price,
        "pnl_pct": I.r2(pnl_pct, 1),
        "pnl_amount": round((price - cost) * shares, 2),
        "advice": advice,
        "reason": reason,
        "decision_action": decision or None,
        "target_shares": holdings.get("target_shares"),
        "exit_price_floor": holdings.get("exit_price_floor"),
        "position_status": holdings.get("status"),
        "weekly_support": nearest_w_sup,
        "broke_weekly_support": broke_weekly,
    }


# ---------- 汇总 ----------

def build_state(code, name, bars_by_tf, holdings=None, prev=None):
    d_bars = bars_by_tf["daily"]
    w_bars = bars_by_tf["weekly"]
    m_bars = bars_by_tf["monthly"]

    monthly = analyze_monthly(m_bars)
    weekly = analyze_weekly(w_bars, d_bars, prev=(prev or {}).get("weekly"))
    daily = analyze_daily(d_bars)

    # 30 分钟为展示层：拿不到就置 None，绝不影响下面的裁决
    # 注意：取数成功 ≠ 算得出来（数据里可能混着 NaN bar），所以分析这一步也要单独兜，
    # 否则一个展示层指标的异常会顺着 build_state 冒泡，把整页多周期状态一起打掉。
    m30_bars = bars_by_tf.get("m30") or []
    m30 = None
    m30_error = None
    if len(m30_bars) >= 20:
        try:
            m30 = analyze_m30(m30_bars)
        except Exception as e:                      # noqa: BLE001  展示层降级，不阻断裁决
            m30_error = f"{type(e).__name__}: {e}"
            print(f"  ⚠ 30min 分析失败，该图降级（不影响三周期裁决）：{m30_error}")

    price = d_bars[-1]["c"]
    levels = collect_levels(monthly, weekly, daily, m_bars, w_bars, d_bars)
    adj = adjudicate(monthly["M"], weekly["W"], daily["D"], monthly, weekly, daily, levels, price)
    adj["provisional"] = bool(daily.get("provisional"))
    adj["price_basis"] = "盘中价（当日未收盘）" if daily.get("provisional") else "收盘价"

    # 冲突与提示
    conflicts = []
    if weekly.get("adx") is not None and weekly["adx"] < 20:
        conflicts.append(f"周线 ADX {weekly['adx']} < 20，趋势强度不足")
    if weekly.get("ema_arr") == "空头" and weekly.get("structure") == "HH/HL":
        conflicts.append("周线 EMA 空头排列但摆动结构 HH/HL → 空头格局中的反弹，方向仍按排列计")
    if weekly.get("ema_arr") == "多头" and weekly.get("structure") == "LH/LL":
        conflicts.append("周线 EMA 多头排列但摆动结构 LH/LL → 多头格局中的回调，方向仍按排列计")
    if monthly.get("structure") == "LH/LL" and daily.get("structure") == "HH/HL":
        conflicts.append("月线空头结构与日线多头结构并存 → 日线级别反弹，非趋势反转")
    if weekly.get("hysteresis"):
        conflicts.append(weekly["hysteresis"])
    if weekly.get("latch"):
        conflicts.append(weekly["latch"])
    if weekly.get("downgrade"):
        conflicts.append(weekly["downgrade"])
    if monthly.get("frozen"):
        conflicts.append(f"月线为未完成 bar，M 冻结于 {monthly['last_date']} 收盘口径")
    if daily.get("provisional"):
        conflicts.append(f"日线当日未收盘（现价 {I.r2(price)}），D={daily['D']} 与止损/盈亏比均为盘中口径，"
                         f"15:00 后须重新判定")
    if adj["too_far"]:
        conflicts.append(f"日线止损距离 {adj['stop_dist_pct']}% > 1.5×周ATR，判定这笔不可做")
    if adj.get("rr") is not None and not adj.get("rr_ok"):
        conflicts.append(f"盈亏比 {adj['rr']}:1 低于门槛 {adj['rr_min']}:1，即使方向成立也不入场")

    # regime 转换候选：D 与 W 反向持续
    regime_watch = (prev or {}).get("regime_watch", 0) or 0
    if weekly["W"] <= -2 and daily["D"] == 1:
        regime_watch += 1
    else:
        regime_watch = 0
    if regime_watch >= 5:
        conflicts.append(f"D=+1 而 W={weekly['W']} 已持续 {regime_watch} 日 → regime 转换候选，进观察清单")

    return {
        "code": code,
        "name": name,
        "date": d_bars[-1]["t"],
        "price": I.r2(price),
        "monthly": monthly,
        "weekly": weekly,
        "daily": daily,
        "m30": m30,
        "m30_error": m30_error,
        "levels": levels,
        "adjudication": adj,
        "holdings": holdings_advice(holdings, monthly["M"], weekly["W"], daily["D"], price, weekly, levels),
        "conflicts": conflicts,
        "regime_watch": regime_watch,
        "provisional": bool(daily.get("provisional")),
        "price_basis": adj["price_basis"],
        "action": adj["action"],
        "size_coef": adj["size_coef"],
    }
