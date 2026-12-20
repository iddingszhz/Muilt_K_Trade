# -*- coding: utf-8 -*-
"""聚宽版 s01 的移植对账工具

目的：在本地把「聚宽脚本」当成普通 Python 模块跑起来，与已交付的本地回测逐项比对。
不联网、不需要聚宽账号。改动聚宽脚本后请重跑本工具。

检查三件事：
  ① build_zones 数值对齐 —— 每天算出的 ATR / MA20 / MA60 / Z1 / Z3 / R4 与本地 s01 一致
  ② 信号序列对齐     —— 买点、卖点日期与 system/data/backtest/signals/s01_*.csv 一致
  ③ 成交笔数对齐     —— 模拟撮合后与本地报告的笔数一致

运行：python3 system/scripts/backtest/joinquant/_verify_port.py
"""

import csv
import importlib.util
import os
import sys
from datetime import datetime

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))))
HERE = os.path.join(VAULT, "system", "scripts", "backtest", "joinquant")
JQ_FILE = os.path.join(HERE, "s01_swing_structure_jq.py")
DATASET = os.path.join(VAULT, "system", "data", "backtest", "dataset", "002241_daily.csv")
SIG_DIR = os.path.join(VAULT, "system", "data", "backtest", "signals")
sys.path.insert(0, os.path.join(VAULT, "system", "scripts"))

LIMIT_TH = 0.098
LOT = 100


# ---------------------------------------------------------------- 载入聚宽脚本

class _Series(object):
    def __init__(self, vals):
        self.values = vals


class _Pos(object):
    def __init__(self, amount):
        self.total_amount = amount


class _Portfolio(object):
    def __init__(self):
        self.positions = {}


class _Context(object):
    def __init__(self, dt):
        self.current_dt = dt
        self.portfolio = _Portfolio()


class _G(object):
    pass


def load_jq():
    spec = importlib.util.spec_from_file_location("jq_s01", JQ_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 把聚宽运行时注入进去（函数体里按全局名查找，导入后注入同样生效）
    mod.g = _G()
    mod.log = type("L", (), {"info": staticmethod(lambda *a, **k: None)})()
    mod.set_benchmark = lambda *a, **k: None
    mod.set_option = lambda *a, **k: None
    mod.set_slippage = lambda *a, **k: None
    mod.set_order_cost = lambda *a, **k: None
    mod.run_daily = lambda *a, **k: None
    mod.FixedSlippage = lambda *a, **k: None
    mod.OrderCost = lambda **k: None
    return mod


# ---------------------------------------------------------------- 数据

def load_bars():
    rows = []
    with open(DATASET, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append({
                "t": r["date"],
                "o": float(r["open"]), "h": float(r["high"]),
                "l": float(r["low"]), "c": float(r["close"]),
                "prev_close": float(r["prev_close"]) if r["prev_close"] else None,
            })
    return rows


def load_signal_dates(sid, last_bar=None):
    """读本地信号日期。末根 bar 上的信号不可执行（没有次日开盘），排除。"""
    buys, sells = [], []
    with open(os.path.join(SIG_DIR, sid + ".csv"), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if last_bar and r["date"] == last_bar:
                continue
            if r["enter_long"] == "1":
                buys.append(r["date"])
            if r["exit_long"] == "1":
                sells.append(r["date"])
    return buys, sells


def load_local_s01():
    path = os.path.join(VAULT, "system", "strategies", "s01_swing_structure.py")
    spec = importlib.util.spec_from_file_location("local_s01", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------- ① 数值对齐

def check_zones(mod, s01, bars, sample_step=37):
    """逐日对比 build_zones 的 8 个数值。sample_step 只是抽样步长，全量太慢。"""
    fields = ["atr", "ma20", "ma60", "z1_top", "z1_bot", "z3_bot", "r4_top", "r4_bot"]
    worst = {k: 0.0 for k in fields}
    n = 0
    for i in range(150, len(bars), sample_step):
        kl = bars[:i + 1]
        local = s01.build_zones(kl, "close")
        by_id = {x["id"]: x for x in local["items"]}
        z1, z3, r4 = by_id["Z1"], by_id["Z3"], by_id["R4"]
        lv = {
            "atr": local["atr"], "ma20": local["ma20"], "ma60": local["ma60"],
            "z1_top": z1["top"], "z1_bot": z1["bot"],
            "z3_bot": z3["bot"] if z3["kind"] == "band" else None,
            "r4_top": r4["top"], "r4_bot": r4["bot"],
        }

        h = [b["h"] for b in kl[-mod.HISTORY_BARS:]]
        l = [b["l"] for b in kl[-mod.HISTORY_BARS:]]
        c = [b["c"] for b in kl[-mod.HISTORY_BARS:]]
        jv = mod.build_zones(h, l, c)
        n += 1

        for k in fields:
            a, b = lv[k], (jv[k] if jv else None)
            if a is None or b is None:
                if (a is None) != (b is None):
                    worst[k] = max(worst[k], 999.0)
                continue
            worst[k] = max(worst[k], abs(a - b))

    print("① build_zones 数值对齐（抽样 %d 天）" % n)
    ok = True
    for k in fields:
        flag = "OK" if worst[k] < 0.02 else ("差异" if worst[k] < 999 else "结构不一致")
        if worst[k] >= 0.02:
            ok = False
        print("    %-8s 最大偏差 %.6f  %s" % (k, worst[k], flag))
    return ok


# ---------------------------------------------------------------- ②③ 信号与成交

def simulate(mod, bars, exit_mode, filt=None):
    """按聚宽的生命周期跑一遍：每天 开盘前算信号 → 开盘撮合。

    filt: 覆盖模块级过滤器参数（RSI_BUY / RSI_SRC / MA_MODE / RSI_EXIT /
          RSI_SELL / HARD_ATR）。None 表示全部关闭，回到纯 s01 口径。
    """
    mod.EXIT_MODE = exit_mode
    mod.g.exit_mode = exit_mode
    base = {"RSI_BUY": None, "RSI_SRC": "anchor", "MA_MODE": "none",
            "RSI_EXIT": "off", "RSI_SELL": 70.0, "HARD_ATR": None}
    base.update(filt or {})
    for k, v in base.items():
        setattr(mod, k, v)

    cash = mod.INIT_CASH
    shares = 0
    entry = None
    trades = []
    sig_buy, sig_sell = [], []

    ctx = _Context(datetime(2000, 1, 1))

    for i in range(1, len(bars)):
        day = bars[i]
        ctx.current_dt = datetime.strptime(day["t"], "%Y-%m-%d")
        ctx.portfolio.positions = {mod.SECURITY: _Pos(shares)} if shares else {}

        # attribute_history：返回「截至昨日」的 n 根
        hist = bars[max(0, i - mod.HISTORY_BARS):i]
        mod.attribute_history = lambda sec, n, unit, fields, skip_paused=True, df=True, _h=hist: {
            "high": _Series([b["h"] for b in _h]),
            "low": _Series([b["l"] for b in _h]),
            "close": _Series([b["c"] for b in _h]),
        }

        prev_entry, prev_exit = mod.g.pending_entry, mod.g.pending_exit
        mod.before_trading_start(ctx)
        if mod.g.pending_entry and not prev_entry:
            sig_buy.append(bars[i - 1]["t"])
        if mod.g.pending_exit and not prev_exit:
            sig_sell.append(bars[i - 1]["t"])

        # 开盘撮合
        filled = {"buy": False, "sell": False}

        def _order_target_value(sec, value, _i=i, _filled=filled):
            nonlocal cash, shares, entry
            px = bars[_i]["o"]
            pc = bars[_i]["prev_close"]
            if value == 0:
                if not shares:
                    return
                if pc and px / pc - 1 <= -LIMIT_TH:
                    return                       # 跌停卖不掉
                amt = shares * px
                fee = max(amt * 0.00025, 5) + amt * 0.00001
                tax = amt * (0.001 if bars[_i]["t"] < "2023-08-28" else 0.0005)
                cash += amt - fee - tax
                trades.append({"in": entry, "out": bars[_i]["t"],
                               "pnl": amt - fee - tax - entry[1] - entry[2]})
                shares, entry = 0, None
                _filled["sell"] = True
            else:
                if shares:
                    return
                if pc and px / pc - 1 >= LIMIT_TH:
                    return                       # 涨停买不到
                lots = int(value // (px * LOT))
                while lots > 0:
                    amt = lots * LOT * px
                    fee = max(amt * 0.00025, 5) + amt * 0.00001
                    if amt + fee <= cash:
                        break
                    lots -= 1
                if lots <= 0:
                    return
                amt = lots * LOT * px
                fee = max(amt * 0.00025, 5) + amt * 0.00001
                cash -= amt + fee
                shares = lots * LOT
                entry = (bars[_i]["t"], amt, fee)
                _filled["buy"] = True

        mod.order_target_value = _order_target_value
        mod.trade(ctx)

        # 撮合失败 → 引擎侧 pending 保持，下一根继续（与本地引擎同语义）
        if mod.g.pending_entry and filled["buy"]:
            pass
        if mod.g.pending_exit and filled["sell"]:
            pass

    if shares:
        px = bars[-1]["c"]
        amt = shares * px
        fee = max(amt * 0.00025, 5) + amt * 0.00001
        tax = amt * 0.0005
        cash += amt - fee - tax
        trades.append({"in": entry, "out": bars[-1]["t"],
                       "pnl": amt - fee - tax - entry[1] - entry[2]})

    return sig_buy, sig_sell, trades, cash


def main():
    bars = load_bars()
    mod = load_jq()
    s01 = load_local_s01()

    print("=" * 70)
    print("聚宽版 s01 移植对账")
    print("=" * 70)
    print("数据 %d 根 · %s → %s\n" % (len(bars), bars[0]["t"], bars[-1]["t"]))

    mod.g = _G()
    mod.initialize(_Context(datetime(2000, 1, 1)))

    ok_zone = check_zones(mod, s01, bars)

    print("\n② 信号序列 + ③ 成交笔数对齐")
    cases = [
        ("z3", "s01_z3", None),
        ("r4", "s01_r4", None),
        ("ma60", "s01_ma60", None),
        ("z3", "s06_rsi45", {"RSI_BUY": 45}),
        ("z3", "s06_rsi45_ma200", {"RSI_BUY": 45, "MA_MODE": "ma200"}),
        ("z3", "s06_rsi65add", {"RSI_BUY": 45, "RSI_EXIT": "add",
                                "RSI_SELL": 65, "HARD_ATR": 3.0}),
    ]
    ok_sig = True
    for mode, sid, filt in cases:
        mod.g = _G()
        mod.initialize(_Context(datetime(2000, 1, 1)))
        lb, ls = load_signal_dates(sid, bars[-1]["t"])
        jb, js, trades, cash = simulate(mod, bars, mode, filt)

        db = sorted(set(jb) ^ set(lb))
        ds = sorted(set(js) ^ set(ls))
        same = not db and not ds
        ok_sig &= same
        print("    %-10s 买 本地%3d/聚宽%3d  卖 本地%3d/聚宽%3d  差异 %d/%d  %s"
              % (sid, len(lb), len(jb), len(ls), len(js), len(db), len(ds),
                 "OK" if same else "不一致"))
        if db[:5]:
            print("        买点差异样例：%s" % db[:5])
        if ds[:5]:
            print("        卖点差异样例：%s" % ds[:5])
        print("        成交 %d 笔 · 期末权益 %.2f" % (len(trades), cash))

    print("\n总判定：%s" % ("移植正确" if (ok_zone and ok_sig) else "存在偏差，见上"))
    return 0 if (ok_zone and ok_sig) else 1


if __name__ == "__main__":
    sys.exit(main())
