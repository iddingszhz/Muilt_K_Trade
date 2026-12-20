# -*- coding: utf-8 -*-
"""阶段 3-4 · A 股回测引擎（自建，精确模拟交易规则）

为什么自建而不用 freqtrade：
  1. freqtrade 是加密框架，T+1 / 涨跌停 / 印花税非对称 / 100 股整手 全部无原生支持；
  2. 本机安全策略禁止一切文件删除 → Python 标准库 tempfile 不可用，
     freqtrade 连配置校验都走不完（实测两次静默终止）；
  3. freqtrade 的 ccxt 交易所名白名单里没有 A 股，自定义名直接被拒。

交易规则（逐条精确，不留近似）：
  T+1        收盘出信号 → 次日开盘成交，持仓至少跨 1 个完整交易日
  涨停不买   成交日开盘价 / 前收 − 1 ≥ +9.8% → 拒绝买入，最多重试 5 根
  跌停不卖   成交日开盘价 / 前收 − 1 ≤ −9.8% → 拒绝卖出，一直挂着直到能卖
  印花税     仅卖出；2023-08-28 前 0.1%，之后 0.05%（按成交日分段）
  佣金       万 2.5，最低 5 元
  过户费     万 0.1（双边）
  整手       100 股，向下取整；买不起 1 手就放弃
  不做空     can_short = False

为什么 9.8% 而不是 10%：前复权价格"四舍五入到分"不成立，真实 10% 落在 9.8%~10.2%，
用 10% 会漏掉一批真涨停（本数据 14 天单日涨跌幅越 ±10.5%）。

运行：python3 system/scripts/backtest/engine.py [--only s03_donchian]
"""

import csv
import json
import math
import os
import sys
from datetime import date

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
DATASET = os.path.join(VAULT, "system", "data", "backtest", "dataset", "002241_daily.csv")
SIG_DIR = os.path.join(VAULT, "system", "data", "backtest", "signals")
RUN_DIR = os.path.join(VAULT, "system", "data", "backtest", "runs")

# ---- 账户与成本参数 ----
INIT_CASH = 100000.0
STAKE = 20000.0            # 单笔固定 2 万 = 本金 20%
COMM_RATE = 0.00025        # 佣金 万 2.5
COMM_MIN = 5.0             # 最低佣金
XFER_RATE = 0.00001        # 过户费 万 0.1
STAMP_NEW = 0.0005         # 2023-08-28 起 0.05%
STAMP_OLD = 0.001          # 之前 0.1%
STAMP_SWITCH = "2023-08-28"
LIMIT_TH = 0.098
LOT = 100
MAX_BUY_WAIT = 5           # 涨停买不到，最多再追 5 根

STRATEGIES = ["s01_z3", "s01_r4", "s01_ma60", "s02_ma_cross",
              "s03_donchian", "s04_macd_div", "s05_rsi_rev",
              "s06_rsi45", "s06_rsi45_ma200", "s06_rsi65add"]


# ---------------------------------------------------------------- 读数据

def load_bars():
    rows = []
    with open(DATASET, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append({
                "t": r["date"],
                "o": float(r["open"]), "h": float(r["high"]),
                "l": float(r["low"]), "c": float(r["close"]),
                "v": float(r["volume"]),
                "prev_close": float(r["prev_close"]) if r["prev_close"] else None,
            })
    return rows


def load_signals(sid):
    p = os.path.join(SIG_DIR, sid + ".csv")
    if not os.path.exists(p):
        raise SystemExit("缺信号文件：%s，先跑 signals.py" % p)
    out = []
    with open(p, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            out.append({
                "enter": r["enter_long"] == "1",
                "exit": r["exit_long"] == "1",
                "reason": r.get("reason") or "",
            })
    return out


# ---------------------------------------------------------------- 成本

def buy_cost(amount):
    """买入：佣金（最低 5）+ 过户费。"""
    return max(amount * COMM_RATE, COMM_MIN) + amount * XFER_RATE


def sell_cost(amount, d):
    """卖出：佣金（最低 5）+ 过户费 + 印花税（按日期分段）。"""
    stamp = STAMP_OLD if d < STAMP_SWITCH else STAMP_NEW
    return max(amount * COMM_RATE, COMM_MIN) + amount * XFER_RATE + amount * stamp


def stamp_rate(d):
    return STAMP_OLD if d < STAMP_SWITCH else STAMP_NEW


# ---------------------------------------------------------------- 引擎

def run(sid, bars, sig, verbose=False, end=None):
    """end: 只回测到第 end 根（含），用于阶段 5 的前缀不变性检验。"""
    n = len(bars) if end is None else end + 1
    cash = INIT_CASH
    shares = 0
    entry = None                # dict: date, price, shares, fee, bar
    pending = None              # dict: side, since_bar, wait, reason
    trades = []
    equity = []
    blocked_buy = blocked_sell = 0

    for i in range(n):
        b = bars[i]
        pc = b["prev_close"]

        # ---- 1. 先处理挂单：用本根开盘价成交 ----
        if pending:
            if pending["side"] == "buy":
                px = b["o"]
                at_limit_up = pc and (px / pc - 1) >= LIMIT_TH
                if at_limit_up:
                    blocked_buy += 1
                    pending["wait"] += 1
                    if pending["wait"] > MAX_BUY_WAIT:
                        pending = None                     # 追不上就放弃
                else:
                    lots = int(STAKE // (px * LOT))
                    while lots > 0:
                        amt = lots * LOT * px
                        fee = buy_cost(amt)
                        if amt + fee <= cash:
                            break
                        lots -= 1
                    if lots <= 0:
                        pending = None
                    else:
                        amt = lots * LOT * px
                        fee = buy_cost(amt)
                        cash -= amt + fee
                        shares = lots * LOT
                        entry = {"date": b["t"], "price": px, "shares": shares,
                                 "amount": amt, "fee": fee, "bar": i}
                        pending = None
            else:                                          # sell
                px = b["o"]
                at_limit_down = pc and (px / pc - 1) <= -LIMIT_TH
                if at_limit_down:
                    blocked_sell += 1
                    pending["wait"] += 1
                    # 跌停卖不掉就一直挂着，不设上限（真实情况就是连续跌停）
                else:
                    trades.append(_close_position(b, px, cash, shares, entry,
                                                  pending, blocked_sell))
                    cash = trades[-1]["_cash_after"]
                    shares, entry, pending = 0, None, None
                    blocked_sell = 0

        # ---- 2. 收盘出信号 → 变成次日挂单 ----
        s = sig[i]
        if s["exit"] and shares > 0 and (not pending or pending["side"] == "buy"):
            pending = {"side": "sell", "since_bar": i, "wait": 0,
                       "reason": s["reason"]}
            blocked_sell = 0
        elif s["enter"] and shares == 0 and pending is None:
            pending = {"side": "buy", "since_bar": i, "wait": 0,
                       "reason": s["reason"]}

        # ---- 3. 逐日盯市 ----
        equity.append({"date": b["t"], "equity": cash + shares * b["c"],
                       "cash": cash, "shares": shares,
                       "close": b["c"], "position": 1 if shares else 0})

    # ---- 4. 收尾：未平仓按最后收盘价强制平仓 ----
    forced = False
    if shares > 0:
        last = bars[n - 1]
        px = last["c"]
        trades.append(_close_position(last, px, cash, shares, entry,
                                      {"reason": "回测结束强制平仓", "wait": 0},
                                      0))
        cash = trades[-1]["_cash_after"]
        equity[-1].update({"equity": cash, "cash": cash, "shares": 0, "position": 0})
        forced = True

    for t in trades:
        t.pop("_cash_after", None)
    return {"trades": trades, "equity": equity, "final_cash": cash,
            "forced_close": forced, "blocked_buy": blocked_buy}


def _close_position(bar, px, cash, shares, entry, pending, blocked):
    """按开盘价 px 平仓，返回成交记录（含 _cash_after 供调用方更新现金）。

    这里**不做四舍五入**：会计恒等式要求内部全精度自洽，
    取整只在 write_out 写 CSV 时做。否则 168 笔各差半分，累计能差 1 块多。
    """
    amt = shares * px
    fee = max(amt * COMM_RATE, COMM_MIN) + amt * XFER_RATE
    tax = amt * stamp_rate(bar["t"])
    net = amt - fee - tax
    gross = amt - entry["amount"]
    net_pnl = net - (entry["amount"] + entry["fee"])
    return {
        "entry_date": entry["date"], "entry_price": entry["price"],
        "shares": shares, "entry_amount": entry["amount"],
        "exit_date": bar["t"], "exit_price": px,
        "exit_amount": amt,
        "fee_buy": entry["fee"], "fee_sell": fee,
        "tax": tax,
        "gross_pnl": gross, "net_pnl": net_pnl,
        "pct": net_pnl / (entry["amount"] + entry["fee"]),
        "bars_held": None, "exit_reason": pending.get("reason", ""),
        "blocked_days": blocked,
        "_cash_after": cash + net,
    }


def fill_bars_held(trades, bars):
    idx = {b["t"]: i for i, b in enumerate(bars)}
    for t in trades:
        t["bars_held"] = idx[t["exit_date"]] - idx[t["entry_date"]]


# ---------------------------------------------------------------- 指标

def metrics(trades, equity, bars, forced):
    eq = [e["equity"] for e in equity]
    n = len(eq)
    rets = [(eq[i] / eq[i - 1] - 1) for i in range(1, n) if eq[i - 1] > 0]
    peak, mdd = eq[0], 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)

    wins = [t["net_pnl"] for t in trades if t["net_pnl"] > 0]
    losses = [t["net_pnl"] for t in trades if t["net_pnl"] <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    pf = (avg_win / abs(avg_loss)) if avg_loss else (float("inf") if avg_win else 0.0)
    gross_win, gross_loss = sum(wins), abs(sum(losses))

    years = (date.fromisoformat(bars[-1]["t"]) - date.fromisoformat(bars[0]["t"])).days / 365.25
    total_ret = eq[-1] / eq[0] - 1
    cagr = (eq[-1] / eq[0]) ** (1 / years) - 1 if years > 0 and eq[-1] > 0 else -1.0
    mean_r = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((x - mean_r) ** 2 for x in rets) / (len(rets) - 1)) if len(rets) > 1 else 0.0
    sharpe = (mean_r / sd * math.sqrt(252)) if sd > 0 else 0.0

    days_in = sum(1 for e in equity if e["position"])
    turnover = sum(t["entry_amount"] + t["exit_amount"] for t in trades)
    fees = sum(t["fee_buy"] + t["fee_sell"] + t["tax"] for t in trades)

    return {
        "trades": len(trades),
        "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / len(trades), 4) if trades else 0.0,
        "avg_win": round(avg_win, 2), "avg_loss": round(avg_loss, 2),
        "profit_factor": round(pf, 4) if pf != float("inf") else None,
        "expectancy": round(sum(t["net_pnl"] for t in trades) / len(trades), 2) if trades else 0.0,
        "gross_win": round(gross_win, 2), "gross_loss": round(gross_loss, 2),
        "net_pnl": round(eq[-1] - eq[0], 2),
        "total_return": round(total_ret, 6),
        "cagr": round(cagr, 6),
        "max_drawdown": round(mdd, 6),
        "sharpe": round(sharpe, 3),
        "avg_bars_held": round(sum(t["bars_held"] for t in trades) / len(trades), 1) if trades else 0.0,
        "days_in_market": days_in,
        "time_in_market": round(days_in / n, 4),
        "total_fee": round(fees, 2),
        "turnover": round(turnover, 2),
        "fee_ratio": round(fees / turnover, 6) if turnover else 0.0,
        "final_equity": round(eq[-1], 2),
        "years": round(years, 2),
        "forced_close": forced,
    }


def buy_and_hold(bars, cash0, stake=None):
    """买入持有基准。stake=None 表示满仓；给定 stake 则只用该金额（剩余现金闲置）。"""
    px = bars[0]["o"]
    budget = cash0 if stake is None else min(stake, cash0)
    lots = int(budget // (px * LOT))
    if lots <= 0:
        return {"final_equity": cash0, "total_return": 0.0, "cagr": 0.0,
                "max_drawdown": 0.0, "shares": 0, "entry_price": px}
    amt = lots * LOT * px
    fee = buy_cost(amt)
    cash = cash0 - amt - fee
    shares = lots * LOT
    eq = [cash + shares * b["c"] for b in bars]
    peak, mdd = eq[0], 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
    years = (date.fromisoformat(bars[-1]["t"]) - date.fromisoformat(bars[0]["t"])).days / 365.25
    return {
        "shares": shares, "entry_price": round(px, 4),
        "final_equity": round(eq[-1], 2),
        "total_return": round(eq[-1] / cash0 - 1, 6),
        "cagr": round((eq[-1] / cash0) ** (1 / years) - 1, 6) if years > 0 else 0.0,
        "max_drawdown": round(mdd, 6),
    }


# ---------------------------------------------------------------- 落盘

def write_out(run_root, sid, res, bars):
    d = os.path.join(run_root, sid)
    os.makedirs(d, exist_ok=True)

    cols = ["entry_date", "entry_price", "shares", "entry_amount",
            "exit_date", "exit_price", "exit_amount",
            "fee_buy", "fee_sell", "tax", "gross_pnl", "net_pnl", "pct",
            "bars_held", "exit_reason", "blocked_days"]
    dec = {"entry_price": 4, "exit_price": 4, "entry_amount": 2, "exit_amount": 2,
           "fee_buy": 2, "fee_sell": 2, "tax": 2, "gross_pnl": 2,
           "net_pnl": 2, "pct": 6}
    with open(os.path.join(d, "trades.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for t in res["trades"]:
            row = {}
            for k in cols:
                v = t.get(k)
                if k in dec and isinstance(v, float):
                    v = round(v, dec[k])
                row[k] = v
            w.writerow(row)

    with open(os.path.join(d, "equity.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "equity", "cash", "shares", "close", "position"])
        for e in res["equity"]:
            w.writerow([e["date"], round(e["equity"], 2), round(e["cash"], 2),
                        e["shares"], e["close"], e["position"]])

    m = metrics(res["trades"], res["equity"], bars, res["forced_close"])
    m["blocked_buy_days"] = res["blocked_buy"]
    m["bh_full"] = buy_and_hold(bars, INIT_CASH)
    m["bh_20pct"] = buy_and_hold(bars, INIT_CASH, STAKE)
    with open(os.path.join(d, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    return m


def main():
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]

    print("=" * 74)
    print("阶段 3-4 · A 股回测引擎")
    print("=" * 74)
    bars = load_bars()
    run_root = os.path.join(RUN_DIR, "20261102")
    print("数据 %d 根 · %s → %s" % (len(bars), bars[0]["t"], bars[-1]["t"]))
    print("本金 %.0f · 单笔 %.0f（20%%）· 佣金万2.5(最低5元) · 过户费万0.1 · 印花税分段\n"
          % (INIT_CASH, STAKE))

    hdr = "%-14s %5s %7s %7s %7s %8s %8s %8s %6s" % (
        "策略", "笔数", "胜率", "盈亏比", "期望", "累计", "年化", "最大回撤", "持仓%")
    print(hdr)
    print("-" * 74)

    allm = {}
    for sid in STRATEGIES:
        if only and sid != only:
            continue
        res = run(sid, bars, load_signals(sid))
        fill_bars_held(res["trades"], bars)
        m = write_out(run_root, sid, res, bars)
        allm[sid] = m
        print("%-14s %5d %6.1f%% %7s %7.0f %7.1f%% %7.1f%% %7.1f%% %5.1f%%"
              % (sid, m["trades"], m["win_rate"] * 100,
                 ("%.2f" % m["profit_factor"]) if m["profit_factor"] else "—",
                 m["expectancy"], m["total_return"] * 100, m["cagr"] * 100,
                 m["max_drawdown"] * 100, m["time_in_market"] * 100))

    bh = buy_and_hold(bars, INIT_CASH)
    bh20 = buy_and_hold(bars, INIT_CASH, STAKE)
    print("-" * 74)
    print("%-14s %5s %6s %7s %7s %7.1f%% %7.1f%% %7.1f%%"
          % ("买入持有(满仓)", "—", "—", "—", "—", bh["total_return"] * 100,
             bh["cagr"] * 100, bh["max_drawdown"] * 100))
    print("%-14s %5s %6s %7s %7s %7.1f%% %7.1f%% %7.1f%%"
          % ("买入持有(2万)", "—", "—", "—", "—", bh20["total_return"] * 100,
             bh20["cagr"] * 100, bh20["max_drawdown"] * 100))

    print("\n输出：%s" % run_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
