# -*- coding: utf-8 -*-
"""
多周期指标库 — 纯 stdlib 实现，不依赖 pandas/numpy

设计约束：
1. 所有函数返回与输入等长的 list，数据不足的位置为 None（绝不返回 nan）
2. 输入序列**任意位置**（不止头部）出现 None / nan 都不得抛异常：
   sma/ema/rma 遇无效值输出 None 并保持内部状态，恢复有效后继续递推
3. EMA / RMA 的种子与 Pine Script 的 ta.ema / ta.rma 一致（前 n 个有效值用 SMA 播种）
4. ADX 按 Pine ta.dmi 口径实现，与 TradingView 对齐
"""

import math


# ---------- 基础工具 ----------

def _valid(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def r2(x, nd=2):
    """安全四舍五入：None / nan → None"""
    if not _valid(x):
        return None
    return round(float(x), nd)


def last(seq, default=None):
    for v in reversed(seq):
        if _valid(v):
            return v
    return default


# ---------- 均线 ----------
# 输入侧统一容错：序列**中间**也可能出现 None / nan（例：qfq 因子缺失的当日 bar 价格全 NaN），
# 绝不能假设「无效值只出现在头部」——旧实现用 out[i-1] 递推，一旦中间有洞就 a * None 直接抛
# TypeError: unsupported operand type(s) for *: 'float' and 'NoneType'，把整个多周期状态带走。
# 现约定：无效值位置输出 None 且**不推进**内部状态，恢复有效后从上次状态继续。

def sma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    run = 0                      # 连续有效值计数，遇无效值归零
    for i, v in enumerate(vals):
        if not _valid(v):
            s = 0.0
            run = 0
            continue
        s += v
        run += 1
        if run > n:
            s -= vals[i - n]
        if run >= n:
            out[i] = s / n
    return out


def _smooth(vals, n, alpha):
    """EMA / RMA 共用实现：seed = 前 n 个有效值的 SMA，之后 v = alpha*x + (1-alpha)*prev"""
    out = [None] * len(vals)
    seed_sum = 0.0
    seed_cnt = 0
    prev = None
    for i, v in enumerate(vals):
        if not _valid(v):
            continue                 # 无效值：输出保持 None，内部状态不变
        if prev is None:
            seed_sum += v
            seed_cnt += 1
            if seed_cnt >= n:
                prev = seed_sum / n
                out[i] = prev
            continue
        prev = alpha * v + (1 - alpha) * prev
        out[i] = prev
    return out


def ema(vals, n):
    """Pine ta.ema：前 n 个有效值用 SMA 播种，之后 alpha = 2/(n+1)"""
    return _smooth(vals, n, 2.0 / (n + 1))


def rma(vals, n):
    """Pine ta.rma（Wilder 平滑）：前 n 个有效值用 SMA 播种，之后 alpha = 1/n"""
    return _smooth(vals, n, 1.0 / n)


# ---------- 波动率 ----------

def true_range(highs, lows, closes):
    tr = [None] * len(closes)
    for i in range(len(closes)):
        if i == 0:
            tr[i] = highs[0] - lows[0]
        else:
            pc = closes[i - 1]
            tr[i] = max(highs[i] - lows[i], abs(highs[i] - pc), abs(lows[i] - pc))
    return tr


def atr(highs, lows, closes, n=14):
    return rma(true_range(highs, lows, closes), n)


# ---------- DMI / ADX ----------

def dmi(highs, lows, closes, n=14):
    """返回 (+DI, -DI, ADX)，按 Pine ta.dmi 口径"""
    m = len(closes)
    tr = true_range(highs, lows, closes)
    plus_dm = [0.0] * m
    minus_dm = [0.0] * m
    for i in range(1, m):
        up = highs[i] - highs[i - 1]
        dn = lows[i - 1] - lows[i]
        plus_dm[i] = up if (up > dn and up > 0) else 0.0
        minus_dm[i] = dn if (dn > up and dn > 0) else 0.0

    atr_s = rma(tr, n)
    pdm_s = rma(plus_dm, n)
    mdm_s = rma(minus_dm, n)

    pdi = [None] * m
    mdi = [None] * m
    dx = [None] * m
    for i in range(m):
        if _valid(atr_s[i]) and atr_s[i] > 0 and _valid(pdm_s[i]) and _valid(mdm_s[i]):
            pdi[i] = 100.0 * pdm_s[i] / atr_s[i]
            mdi[i] = 100.0 * mdm_s[i] / atr_s[i]
            denom = pdi[i] + mdi[i]
            dx[i] = 100.0 * abs(pdi[i] - mdi[i]) / denom if denom > 0 else 0.0

    # ADX = rma(dx, n)，跳过前导 None
    first = next((i for i, v in enumerate(dx) if _valid(v)), None)
    adx = [None] * m
    if first is not None:
        sub = dx[first:]
        r = rma(sub, n)
        for j, v in enumerate(r):
            adx[first + j] = v
    return pdi, mdi, adx


# ---------- MACD / RSI ----------

def macd(closes, fast=12, slow=26, sig=9):
    ef = ema(closes, fast)
    es = ema(closes, slow)
    dif = [None] * len(closes)
    for i in range(len(closes)):
        if _valid(ef[i]) and _valid(es[i]):
            dif[i] = ef[i] - es[i]
    # 直接喂整条 dif（含中间空洞），由 _smooth 自行跳过无效值——
    # 旧实现切 dif[first:] 再回填，一旦 first 之后还有洞，索引与 None 都会错。
    dea = ema(dif, sig)
    hist = [None] * len(closes)
    for i in range(len(closes)):
        if _valid(dif[i]) and _valid(dea[i]):
            hist[i] = 2 * (dif[i] - dea[i])
    return dif, dea, hist


def rsi(closes, n=14):
    m = len(closes)
    out = [None] * m
    if m < 2:
        return out
    gain = [0.0] * m
    loss = [0.0] * m
    for i in range(1, m):
        d = closes[i] - closes[i - 1]
        gain[i] = d if d > 0 else 0.0
        loss[i] = -d if d < 0 else 0.0
    ag = rma(gain[1:], n)
    al = rma(loss[1:], n)
    for j in range(len(ag)):
        if _valid(ag[j]) and _valid(al[j]):
            if al[j] == 0:
                out[j + 1] = 100.0
            else:
                rs = ag[j] / al[j]
                out[j + 1] = 100.0 - 100.0 / (1 + rs)
    return out


# ---------- 区间位置 ----------

def donchian_pct(highs, lows, closes, n):
    """收盘价在过去 n 根区间的百分位（0=最低，1=最高）；nan/None 一律剔除"""
    if len(closes) < n or not _valid(closes[-1]):
        return None
    hs = [x for x in highs[-n:] if _valid(x)]
    ls = [x for x in lows[-n:] if _valid(x)]
    if not hs or not ls:
        return None
    hh = max(hs)
    ll = min(ls)
    if hh == ll:
        return 0.5
    return (closes[-1] - ll) / (hh - ll)


# ---------- 摆动结构识别 ----------

def swings(highs, lows, lookback=5):
    """识别摆动高低点，返回 [(idx, price, 'H'|'L')]，要求左右各 lookback 根确认"""
    pts = []
    n = len(highs)
    for i in range(lookback, n - lookback):
        win_h = highs[i - lookback:i + lookback + 1]
        win_l = lows[i - lookback:i + lookback + 1]
        if highs[i] == max(win_h):
            pts.append((i, highs[i], "H"))
        elif lows[i] == min(win_l):
            pts.append((i, lows[i], "L"))
    return pts


def structure(highs, lows, lookback=5, recent=4, window=None):
    """
    用摆动高低点判断结构。
    window: 只取最后 N 根参与识别（月线 24、周线 30、日线 60），
            否则 10 年全序列的摆动点会把「近期结构」淹没。

    主判据取**最近一段**摆动（最后 2 个高点 + 最后 2 个低点），
    而不是要求 recent 个点全部单调——后者会漏掉「先涨后跌」的圆顶结构。
    consistent 表示最近 recent 个点是否全部同向，仅供报告参考。

    返回 (label, detail)：
      "HH/HL" 高低点同步抬升 → 多头结构
      "LH/LL" 高低点同步下移 → 空头结构
      "混浊"   方向不一致
    """
    if window and len(highs) > window:
        highs = highs[-window:]
        lows = lows[-window:]

    pts = swings(highs, lows, lookback)
    hs = [p for p in pts if p[2] == "H"][-recent:]
    ls = [p for p in pts if p[2] == "L"][-recent:]
    detail = {
        "highs": [r2(p[1]) for p in hs],
        "lows": [r2(p[1]) for p in ls],
        "consistent": False,
    }
    if len(hs) < 2 or len(ls) < 2:
        return "混浊", detail

    # 主判据：最近一段
    hi_up = hs[-1][1] > hs[-2][1]
    lo_up = ls[-1][1] > ls[-2][1]
    if hi_up and lo_up:
        label = "HH/HL"
    elif (not hi_up) and (not lo_up):
        label = "LH/LL"
    else:
        label = "混浊"

    # 参考：全部 recent 个点是否同向
    hi_all_up = all(hs[i][1] > hs[i - 1][1] for i in range(1, len(hs)))
    hi_all_dn = all(hs[i][1] < hs[i - 1][1] for i in range(1, len(hs)))
    lo_all_up = all(ls[i][1] > ls[i - 1][1] for i in range(1, len(ls)))
    lo_all_dn = all(ls[i][1] < ls[i - 1][1] for i in range(1, len(ls)))
    detail["consistent"] = bool((hi_all_up and lo_all_up) or (hi_all_dn and lo_all_dn))
    return label, detail
