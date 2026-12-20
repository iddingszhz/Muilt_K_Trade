# -*- coding: utf-8 -*-
"""
s01 摆动结构策略 · 聚宽（JoinQuant）版（含 s06 RSI/MA200 过滤器）
============================================================
对应本地实现：strategies/s01_swing_structure.py、strategies/s06_s01_rsi_ma200.py
本地回测报告：analysis/回测报告/回测报告_002241_10配置_20261102.md

【怎么用】
1. 聚宽「策略研究 → 新建策略」，把本文件全文粘贴进去（整份替换默认模板）。
2. 回测设置：标的 002241.XSHE · 日线 · 初始资金 100000 · 区间 2017-01-01 ~ 2026-10-30
3. 换退出规则改 EXIT_MODE；开关过滤器改 RSI_BUY / MA_MODE / RSI_EXIT / HARD_ATR。

【三个退出变体（买入信号完全相同，只有卖法不同）—— 无过滤器时的本地基准】
  'z3'   Z3 下沿追踪止损（只上移不下移）—— 52 笔 / 胜率 26.9% / 累计 41.3% / 回撤 20.8%
  'r4'   收盘进入 R4 前高出清带         —— 29 笔 / 胜率 72.4% / 累计 23.7% / 回撤 13.0%
  'ma60' 收盘跌破 MA60                  —— 168 笔 / 胜率 41.1% / 累计 26.8% / 回撤 8.6%

【s06 过滤器 —— 默认值就是本地实测最优】
  买入再加两个条件（都可单独关掉）：
    · RSI_BUY = 45   要求 RSI < 45。用 RSI_SRC='anchor' 时看的是
                     「Z1 锚定的那个摆动低点当天」的 RSI，而不是入场当天。
                     本地：45 笔 / 累计 45.0% / 回撤 20.7%（基线是 52 笔 / 41.3% / 20.8%）
    · MA_MODE = 'none'  默认关闭。填 'ma200' 要求收盘站上 MA200。
                     本地实测是减分项：18 笔 / 28.1% / 回撤 19.4%
  卖出可选叠 RSI：
    · RSI_EXIT = 'off'  默认，卖出只看 EXIT_MODE
    · RSI_EXIT = 'add'  RSI>RSI_SELL 时额外主动止盈（阈值 65 比 70 好）
    · RSI_EXIT = 'gate' 字面口径：卖出信号只在 RSI>RSI_SELL 时才成交
                        ⚠ 会把止损锁死，必须同时设 HARD_ATR（如 3.0）兜底。
                        本地实测这一组 63.3% 全靠单笔，剔掉最大单笔即 −28.1%，不建议用。

【为什么阈值不是 30 / 70】
  照原话「买 RSI<30、卖 RSI>70、加 MA200」在本票上是 **0 笔成交**：
  Z1 买点 = 回踩摆动低点 ±0.5×ATR，这是浅回调不是暴跌。
  52 个买点里入场日 RSI 中位数 40.6（仅 10% 低于 30），仅 21% 站上 MA200，交集为 0。
  真跌到 RSI<30 时价格早已跌破该摆动低点，Z1 带作废并换成更低的锚 —— 两者物理互斥。
  诊断脚本：system/scripts/backtest/diag_rsi.py

【策略逻辑（只有这一套买入，卖法三选一）】
  买入：收盘价首次进入 Z1 摆动位买入带，且通过 RSI / MA200 过滤器
        Z1 = 现价下方最近的摆动低点 ± 0.5×ATR
        「首次进入」= 本根在带内，且上一根收盘还在带上沿之上
  卖出：见 EXIT_MODE，可选叠 RSI 门控

【为什么止损要「只上移」】
  Z3 = 摆动低点 −1.5×ATR，而摆动低点取「现价下方最近的一个」。
  如果每天重算，价格下跌时摆动低点跟着下移，止损永远追不上（本地实测卖出 0 次）；
  如果固定成入场价，趋势里又永不触发，退化成买入持有（本地实测 1 笔持 7 年、回撤 56%）。
  只上移才是止损该有的行为。

【和本地回测的口径差异（看结果时请留意）】
  1. 本地用的是原始前复权数据（价格带很多位小数），聚宽前复权价是 2 位小数，
     摆动点的「等于最高/最低」判定在理论上可能有个别不一致。已用 _verify_port.py 对账：
     当前数据下三种退出变体的买卖笔数完全一致（52/51、29/28、168/168），
     但聚宽官方前复权序列若与本地缓存有微小差异，最先受影响的就是这里。
  2. 本地 ATR 从回测第一天起算，聚宽能取到回测起点之前的历史，
     指标预热更充分。ATR 是递推平滑，理论上会有极小差异（预热 130 根后已收敛到 1e-3 量级）。
     RSI 同理：这里用 260 根窗口播种，本地用全历史，末值差异在 1e-3 量级。
  3. 印花税：本地按 2023-08-28 前后分段（0.1% → 0.05%），聚宽的 set_order_cost 是全区间静态的，
     这里填 0.05%。所以 2023-08-28 之前的年份成本被低估约 0.05%×卖出额。
  4. 本地不设滑点，这里同样设为 0，保证可比。实盘请自行加滑点。
"""

import datetime

# ==================== 参数区（只改这里） ====================

SECURITY = '002241.XSHE'      # 歌尔股份
EXIT_MODE = 'z3'              # 'z3' / 'r4' / 'ma60'

INIT_CASH = 100000            # 初始资金（聚宽回测设置里也要填一致）
STAKE = 20000                 # 单笔固定 2 万 = 本金 20%
TRADE_START = '2017-05-26'    # 与本地回测对齐的起跑线；设为 None 则从回测起点就开始交易
MAX_BUY_WAIT = 5              # 涨停买不到，最多再追 5 个交易日

# ---- s06 过滤器（对应本地 strategies/s06_s01_rsi_ma200.py）----
RSI_N = 14
RSI_BUY = 45                  # 买入要求 RSI < 45。填 30 = 原话口径，本地实测仅 5 笔且亏 4.7%
RSI_SRC = 'anchor'            # 'anchor' 用 Z1 锚定摆动低点当天的 RSI / 'entry' 用入场当天
MA_MODE = 'none'              # 'none' / 'ma200'。本地实测 MA200 在本票上是减分项
RSI_EXIT = 'off'              # 'off' / 'add'（RSI>阈值额外止盈）/ 'gate'（RSI>阈值才放行）
RSI_SELL = 70.0
HARD_ATR = None               # 硬止损（入场价 − N×入场日 ATR），不受 RSI 门控。门控模式必须设 3.0

# 策略参数（与本地 s01 的 META.params 一致，改之前先想清楚）
ZONE_BUF = 0.003              # 0.3% 缓冲：收盘贴线时不判翻转
ZONE_LB = 3                   # 摆动点需左右各 3 根确认
ZONE_WIN = 60                 # 摆动识别窗口
ZONE_ATR_N = 14               # ATR 周期
HISTORY_BARS = 260            # 每次取多少根历史算指标（MA200 要 200 根，留点余量）

# ==================== 聚宽生命周期 ====================


def initialize(context):
    set_benchmark('000300.XSHG')
    set_option('use_real_price', False)        # 全程用前复权价，与本地口径一致
    set_option('avoid_future_data', True)
    set_slippage(FixedSlippage(0))             # 本地不设滑点，这里也设 0
    # 佣金万2.6（含过户费万0.1）· 印花税卖出 0.05% · 最低 5 元
    set_order_cost(OrderCost(
        open_tax=0,
        close_tax=0.0005,
        open_commission=0.00026,
        close_commission=0.00026,
        close_today_commission=0,
        min_commission=5,
    ), type='stock')

    g.security = SECURITY
    g.exit_mode = EXIT_MODE

    # 状态机
    g.in_pos = False          # 上一交易日收盘时是否持仓
    g.stop = None             # Z3 追踪止损位（只上移）
    g.prev_z1_top = None      # 上一根 Z1 带上沿，用于判定「首次进入」
    g.pending_entry = False
    g.pending_exit = False
    g.entry_wait = 0
    g.exit_wait = 0
    g.entry_px = None         # 入场价，供硬止损用
    g.entry_atr = None        # 入场日 ATR，供硬止损用
    g.trades = 0

    run_daily(trade, time='open')


def before_trading_start(context):
    """
    开盘前跑：用「截至昨日收盘」的数据算信号，当天开盘执行。
    这正好对应本地引擎的「收盘出信号 → 次日开盘成交」。
    """
    if TRADE_START and context.current_dt.strftime('%Y-%m-%d') < TRADE_START:
        return

    # 先按昨日收盘的真实持仓刷新状态——这是唯一可信的持仓来源，
    # 不能靠「下过单」推断：涨停买不到时下单了但没成交。
    holding = _holding(context)
    g.in_pos = holding
    if g.pending_exit and not holding:
        g.pending_exit = False
        g.exit_wait = 0
        g.stop = None
    if g.pending_entry and holding:
        g.pending_entry = False
        g.entry_wait = 0

    h, l, c = _history(g.security, HISTORY_BARS)
    if len(c) < ZONE_WIN + ZONE_LB + 2:
        return

    z = build_zones(h, l, c)
    if z is None or z['z1_top'] is None:
        return

    px = c[-1]
    r_now = _last(rsi(c, RSI_N))
    entered = False

    # ---- 买入：首次进入 Z1 带 + RSI / MA200 过滤器 ----
    if not g.in_pos and not g.pending_entry:
        in_band = z['z1_bot'] <= px <= z['z1_top']
        was_above = (g.prev_z1_top is not None and c[-2] > g.prev_z1_top)
        if in_band and was_above:
            ok, why = _buy_ok(l, c, z)
            if ok:
                entered = True
                g.pending_entry = True
                g.entry_wait = 0
                # 入场即锁定止损：Z3 下沿，若 Z3 失效则退到 Z1 下沿
                g.stop = z['z3_bot'] if z['z3_bot'] is not None else z['z1_bot']
                g.entry_px = px
                g.entry_atr = z['atr']
                log.info('[买入信号] %s 收盘 %.2f 进入 Z1 [%.2f, %.2f] %s，止损 %.2f'
                         % (context.current_dt.strftime('%Y-%m-%d'), px,
                            z['z1_bot'], z['z1_top'], why, g.stop))
            else:
                log.info('[买入跳过] %s 收盘 %.2f 进入 Z1 但 %s'
                         % (context.current_dt.strftime('%Y-%m-%d'), px, why))

    g.prev_z1_top = z['z1_top']

    # ---- Z3 追踪止损：只上移，不下移 ----
    if g.in_pos and g.exit_mode == 'z3' and z['z3_bot'] is not None:
        g.stop = max(g.stop, z['z3_bot']) if g.stop is not None else z['z3_bot']

    # ---- 卖出 ----
    if g.in_pos and not entered and not g.pending_exit:
        base_hit, base_why = False, ''
        if g.exit_mode == 'z3':
            if g.stop is not None and px < g.stop:
                base_hit, base_why = True, '收盘 %.2f 跌破追踪止损 %.2f' % (px, g.stop)
        elif g.exit_mode == 'r4':
            if z['r4_bot'] is not None and px >= z['r4_bot']:
                base_hit, base_why = True, '收盘 %.2f 进入 R4 出清带 [%.2f, %.2f]' % (
                    px, z['r4_bot'], z['r4_top'])
        elif g.exit_mode == 'ma60':
            if z['ma60'] is not None and px < z['ma60']:
                base_hit, base_why = True, '收盘 %.2f 跌破 MA60 %.2f' % (px, z['ma60'])

        # 硬止损优先，且不受 RSI 门控（兜底，防止 RSI 卡死止损）
        hard = (HARD_ATR and g.entry_atr and g.entry_px is not None
                and px < g.entry_px - HARD_ATR * g.entry_atr)

        hit, why = False, ''
        if hard:
            hit, why = True, '硬止损 -%.1fATR（入场 %.2f）' % (HARD_ATR, g.entry_px)
        elif RSI_EXIT == 'gate':
            if base_hit and r_now is not None and r_now > RSI_SELL:
                hit, why = True, base_why + '（RSI %.1f 放行）' % r_now
        elif RSI_EXIT == 'add':
            if base_hit:
                hit, why = True, base_why
            elif r_now is not None and r_now > RSI_SELL:
                hit, why = True, 'RSI %.1f 超买止盈' % r_now
        else:
            hit, why = base_hit, base_why

        if hit:
            g.pending_exit = True
            g.exit_wait = 0
            log.info('[卖出信号] %s %s' % (context.current_dt.strftime('%Y-%m-%d'), why))


def _buy_ok(l, c, z):
    """买入过滤器。返回 (是否放行, 日志说明)。口径与本地 s06._dir_ok + gen() 一致。"""
    note = []
    if MA_MODE == 'ma200':
        m200 = _last(sma(c, 200))
        if m200 is None or c[-1] <= m200:
            return False, 'MA200 方向不符（收盘 %.2f ≤ MA200 %s）' % (c[-1], m200)
        note.append('站上 MA200 %.2f' % m200)

    if RSI_BUY is not None:
        r = rsi(c, RSI_N)
        val, src = _last(r), '入场日'
        if RSI_SRC == 'anchor' and z.get('s1') is not None:
            # 往前 60 根找低点等于 Z1 锚定位的 bar，取它当天的 RSI。
            # 起点必须是 len(l)-2（= 昨日），不能是 len(l)-1（= 当天）——
            # 当天自己的最低价可能正好落在锚定位上，那不是「砸出这个支撑的摆动低点」。
            # 对应本地 s06 的 range(i-1, i-61, -1)：共 60 根，从昨日往前数。
            for j in range(len(l) - 2, max(-1, len(l) - 62), -1):
                if abs(l[j] - z['s1']) <= 0.02 and r[j] is not None:
                    val, src = r[j], '锚定低点'
                    break
        if val is None or val >= RSI_BUY:
            return False, 'RSI(%s) %s ≥ %.0f' % (
                src, '%.1f' % val if val is not None else '无效', RSI_BUY)
        note.append('RSI(%s) %.1f' % (src, val))

    return True, '· ' + ' · '.join(note) if note else ''


def trade(context):
    """开盘执行挂单。聚宽自带 T+1、涨跌停限制、100 股整手，无需自己实现。"""
    holding = _holding(context)

    if g.pending_exit and holding:
        order_target_value(g.security, 0)
        g.exit_wait += 1
        if g.exit_wait > 20:                 # 兜底：极端情况不要永久挂着
            g.pending_exit = False
            g.exit_wait = 0
            g.stop = None
        return

    if g.pending_entry and not holding:
        order_target_value(g.security, STAKE)
        g.entry_wait += 1
        if g.entry_wait > MAX_BUY_WAIT:      # 涨停一直买不到就放弃
            g.pending_entry = False
            g.entry_wait = 0
        return


def _holding(context):
    p = context.portfolio.positions
    return SECURITY in p and p[SECURITY].total_amount > 0


def _history(security, n):
    """取 n 根前复权日线（不含当天）。attribute_history 返回的最后一根是昨日。"""
    df = attribute_history(security, n, '1d', ['high', 'low', 'close'], skip_paused=True, df=True)
    h = [float(x) for x in df['high'].values]
    l = [float(x) for x in df['low'].values]
    c = [float(x) for x in df['close'].values]
    return h, l, c


# ==================== 指标（与 scripts/mtf/indicators.py 逐行对齐） ====================

def _r2(x, nd=2):
    return round(float(x), nd)


def sma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    run = 0
    for i, v in enumerate(vals):
        s += v
        run += 1
        if run > n:
            s -= vals[i - n]
        if run >= n:
            out[i] = s / n
    return out


def true_range(h, l, c):
    tr = [None] * len(c)
    tr[0] = h[0] - l[0]
    for i in range(1, len(c)):
        pc = c[i - 1]
        tr[i] = max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc))
    return tr


def rma(vals, n):
    """Wilder 平滑：前 n 个有效值用 SMA 播种，之后 v = x/n + (n-1)/n * prev"""
    out = [None] * len(vals)
    seed_sum = 0.0
    seed_cnt = 0
    prev = None
    for i, v in enumerate(vals):
        if prev is None:
            seed_sum += v
            seed_cnt += 1
            if seed_cnt >= n:
                prev = seed_sum / n
                out[i] = prev
            continue
        prev = v / n + (n - 1) / n * prev
        out[i] = prev
    return out


def atr(h, l, c, n=14):
    return rma(true_range(h, l, c), n)


def rsi(closes, n=14):
    """Wilder RSI。口径与 scripts/mtf/indicators.py:rsi() 一致（rma 播种 + 递推）。"""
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
        if ag[j] is not None and al[j] is not None:
            if al[j] == 0:
                out[j + 1] = 100.0
            else:
                out[j + 1] = 100.0 - 100.0 / (1 + ag[j] / al[j])
    return out


def _last(seq):
    for v in reversed(seq):
        if v is not None:
            return v
    return None


def swings(h, l, lookback):
    """摆动高低点：左右各 lookback 根确认，返回 [(idx, price, 'H'|'L')]"""
    pts = []
    n = len(h)
    for i in range(lookback, n - lookback):
        if h[i] == max(h[i - lookback:i + lookback + 1]):
            pts.append((i, h[i], 'H'))
        elif l[i] == min(l[i - lookback:i + lookback + 1]):
            pts.append((i, l[i], 'L'))
    return pts


def _swing_prices(h, l, lookback, recent, window):
    """取窗口内最近 recent 个摆动高点/低点的价格（四舍五入到分，与本地一致）"""
    if len(h) > window:
        h = h[-window:]
        l = l[-window:]
    pts = swings(h, l, lookback)
    hs = [p for p in pts if p[2] == 'H'][-recent:]
    ls = [p for p in pts if p[2] == 'L'][-recent:]
    return [_r2(p[1]) for p in hs], [_r2(p[1]) for p in ls]


def build_zones(h, l, c):
    """R1/R2/R3/Z1/Z2/Z3/R4 中策略用得到的部分。口径与本地 s01.build_zones 一致。"""
    if len(c) < ZONE_WIN + ZONE_LB + 2:
        return None

    px = c[-1]
    atr_v = _last(atr(h, l, c, ZONE_ATR_N)) or 0.0
    if atr_v <= 0:
        return None
    ma20 = _last(sma(c, 20))
    ma60 = _last(sma(c, 60))
    hi60 = max(h[-ZONE_WIN:])
    lo60_ex = min(l[-(ZONE_WIN + 3):-3]) if len(l) >= ZONE_WIN + 3 else min(l[-ZONE_WIN:])

    _, sw_lo = _swing_prices(h, l, ZONE_LB, 6, ZONE_WIN)

    sup_lo = [p for p in sw_lo if p < px * (1 - ZONE_BUF)]
    s1 = max(sup_lo) if sup_lo else px - atr_v

    z1_top, z1_bot = s1 + 0.5 * atr_v, s1 - 0.5 * atr_v
    z3_top, z3_bot = s1 - 0.5 * atr_v, s1 - 1.5 * atr_v
    r4_top, r4_bot = hi60 + 0.5 * atr_v, hi60 - 0.5 * atr_v
    z3_valid = z3_bot > lo60_ex * (1 - ZONE_BUF) and z3_bot < z3_top - 0.01

    return {
        'atr': atr_v,
        'ma20': ma20,
        'ma60': ma60,
        'hi60': hi60,
        's1': _r2(s1),          # Z1 锚定的摆动低点，供 RSI 锚定口径回查
        'z1_top': _r2(z1_top),
        'z1_bot': _r2(z1_bot),
        'z3_bot': _r2(z3_bot) if z3_valid else None,
        'r4_top': _r2(r4_top),
        'r4_bot': _r2(r4_bot),
    }
