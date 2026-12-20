# -*- coding: utf-8 -*-
"""阶段 5 · 自证校验（单引擎方案下唯一的质量保障）

没有第二个引擎可以对照，也没有真实成交明细（交易记录/transactions/ 为空），
所以只能用「内部一致性」把错误逼出来。五条里第 1/2/3 条必须 100% 通过，否则不出报告。

  ① 会计恒等式   期末现金 == 本金 − Σ买入含费 + Σ卖出净额；Σ净盈亏 == 权益变化
  ② 手算抽查     固定随机种子抽 10 笔，逐项复算价格/股数/费用/税/盈亏，要求 0 误差
  ③ 前缀不变性   只跑到 2020 年底 vs 跑到 2026 年，2020 年前的成交必须逐笔完全相同
                 —— 这是未来函数最硬的探针：若策略偷看未来，早年的成交会随区间变化
  ④ 成本对账     Σ费用/Σ成交额：买侧 ≈ 0.026%，卖侧 ≈ 0.026% + 印花税
  ⑤ 规则探针     涨跌停拦截次数、整手、T+1 持仓天数、现金不为负

运行：python3 system/scripts/backtest/verify.py
"""

import csv
import json
import os
import random
import sys

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(VAULT, "system", "scripts", "backtest"))
import engine as E

RUN_ROOT = os.path.join(VAULT, "system", "data", "backtest", "runs", "20261102")
CUTOFF = "2020-12-31"
TOL = 1e-6


def close(a, b, tol=TOL):
    return abs(a - b) <= tol


# ---------------------------------------------------------------- ① 会计恒等式

def check_accounting(sid, bars, sig):
    res = E.run(sid, bars, sig)
    tr = res["trades"]
    out = sum(t["entry_amount"] + t["fee_buy"] for t in tr)
    inn = sum(t["exit_amount"] - t["fee_sell"] - t["tax"] for t in tr)
    expect_cash = E.INIT_CASH - out + inn
    eq_end = res["equity"][-1]["equity"]
    sum_pnl = sum(t["net_pnl"] for t in tr)

    ok1 = close(res["final_cash"], expect_cash, TOL)
    ok2 = close(sum_pnl, eq_end - E.INIT_CASH, TOL)
    return ok1 and ok2, {
        "final_cash": round(res["final_cash"], 2),
        "expect_cash": round(expect_cash, 2),
        "cash_diff": round(res["final_cash"] - expect_cash, 4),
        "sum_pnl": round(sum_pnl, 2),
        "equity_delta": round(eq_end - E.INIT_CASH, 2),
        "pnl_diff": round(sum_pnl - (eq_end - E.INIT_CASH), 4),
    }


# ---------------------------------------------------------------- ② 手算抽查

def check_manual(sid, bars, sig, k=10):
    res = E.run(sid, bars, sig)
    E.fill_bars_held(res["trades"], bars)
    tr = res["trades"]
    if not tr:
        return True, {"note": "无成交"}

    idx = {b["t"]: i for i, b in enumerate(bars)}
    rnd = random.Random(20261102)
    sample = rnd.sample(tr, min(k, len(tr)))

    errs = []
    for t in sample:
        i, j = idx[t["entry_date"]], idx[t["exit_date"]]
        eb, xb = bars[i], bars[j]
        forced = "强制平仓" in (t["exit_reason"] or "")

        exp_entry_px = eb["o"]
        exp_exit_px = xb["c"] if forced else xb["o"]
        if not close(t["entry_price"], exp_entry_px, 1e-3):
            errs.append("%s 入场价 %s != 开盘 %s" % (t["entry_date"], t["entry_price"], exp_entry_px))
        if not close(t["exit_price"], exp_exit_px, 1e-3):
            errs.append("%s 出场价 %s != %s %s" % (t["exit_date"], t["exit_price"],
                                                 "收盘" if forced else "开盘", exp_exit_px))
        if t["shares"] % E.LOT != 0:
            errs.append("%s 股数 %d 非 100 整数倍" % (t["entry_date"], t["shares"]))

        amt_e = t["shares"] * t["entry_price"]
        if not close(amt_e, t["entry_amount"], 0.02):
            errs.append("%s 买入金额 %s != %s" % (t["entry_date"], t["entry_amount"], amt_e))

        fee_e = max(amt_e * E.COMM_RATE, E.COMM_MIN) + amt_e * E.XFER_RATE
        if not close(fee_e, t["fee_buy"], 0.02):
            errs.append("%s 买入费用 %s != %s" % (t["entry_date"], t["fee_buy"], fee_e))

        amt_x = t["shares"] * t["exit_price"]
        fee_x = max(amt_x * E.COMM_RATE, E.COMM_MIN) + amt_x * E.XFER_RATE
        if not close(fee_x, t["fee_sell"], 0.02):
            errs.append("%s 卖出费用 %s != %s" % (t["exit_date"], t["fee_sell"], fee_x))

        tax = amt_x * E.stamp_rate(t["exit_date"])
        if not close(tax, t["tax"], 0.02):
            errs.append("%s 印花税 %s != %s" % (t["exit_date"], t["tax"], tax))

        pnl = amt_x - fee_x - tax - amt_e - fee_e
        if not close(pnl, t["net_pnl"], 0.05):
            errs.append("%s 净盈亏 %s != %s" % (t["exit_date"], t["net_pnl"], pnl))

        if j <= i:
            errs.append("%s T+1 违规：出场不晚于入场" % t["exit_date"])
        if t["bars_held"] is not None and t["bars_held"] < 1:
            errs.append("%s 持仓不足 1 个交易日" % t["entry_date"])

        # 入场日开盘不能是涨停（否则根本买不到）
        if eb["prev_close"] and eb["o"] / eb["prev_close"] - 1 >= E.LIMIT_TH - 1e-9:
            errs.append("%s 涨停日仍成交买入" % t["entry_date"])
        # 出场日开盘不能是跌停（除非强制平仓）
        if (not forced) and xb["prev_close"] and xb["o"] / xb["prev_close"] - 1 <= -E.LIMIT_TH + 1e-9:
            errs.append("%s 跌停日仍成交卖出" % t["exit_date"])

    return not errs, {"sample": len(sample), "errors": errs[:8]}


# ---------------------------------------------------------------- ③ 前缀不变性

def check_prefix(sid, bars, sig):
    cut = max(i for i, b in enumerate(bars) if b["t"] <= CUTOFF)
    short = E.run(sid, bars, sig, end=cut)
    full = E.run(sid, bars, sig)

    def key(t):
        return (t["entry_date"], round(t["entry_price"], 4), t["shares"],
                t["exit_date"], round(t["exit_price"], 4), round(t["net_pnl"], 2))

    a = [t for t in short["trades"] if t["exit_date"] <= CUTOFF]
    # 短区间末尾若被迫平仓，这笔在长区间里还没平——不是差异，是区间边界，剔除
    if short["forced_close"] and a:
        a = a[:-1]
    a = [key(t) for t in a]
    b = [key(t) for t in full["trades"] if t["exit_date"] <= CUTOFF]
    same = a == b
    return same, {"early_trades": len(a), "full_early": len(b),
                  "mismatch": 0 if same else abs(len(a) - len(b))}


# ---------------------------------------------------------------- ④ 成本对账

def check_cost(sid, bars, sig):
    res = E.run(sid, bars, sig)
    tr = res["trades"]
    if not tr:
        return True, {"note": "无成交"}
    buy_amt = sum(t["entry_amount"] for t in tr)
    sell_amt = sum(t["exit_amount"] for t in tr)
    buy_fee = sum(t["fee_buy"] for t in tr)
    sell_fee = sum(t["fee_sell"] for t in tr)
    tax = sum(t["tax"] for t in tr)

    br = buy_fee / buy_amt
    sr = (sell_fee + tax) / sell_amt
    # 最低佣金 5 元会让小额成交的实际费率高于万2.6，故上限放宽
    ok_b = 0.00025 <= br <= 0.00060
    ok_s = 0.00025 <= (sell_fee / sell_amt) <= 0.00060
    return ok_b and ok_s, {
        "buy_fee_rate": round(br, 6), "sell_fee_rate": round(sr, 6),
        "stamp_rate": round(tax / sell_amt, 6),
        "buy_fee_yuan": round(buy_fee, 2), "sell_fee_yuan": round(sell_fee, 2),
        "tax_yuan": round(tax, 2),
    }


# ---------------------------------------------------------------- ⑤ 规则探针

def check_rules(sid, bars, sig):
    res = E.run(sid, bars, sig)
    eq = res["equity"]
    neg_cash = [e["date"] for e in eq if e["cash"] < -0.01]
    bad_lot = [t["entry_date"] for t in res["trades"] if t["shares"] % E.LOT]
    t1 = [t["exit_date"] for t in res["trades"] if t["bars_held"] is not None and t["bars_held"] < 1]
    ok = not neg_cash and not bad_lot and not t1
    return ok, {
        "blocked_sell_days": sum(t["blocked_days"] for t in res["trades"]),
        "blocked_buy_days": res["blocked_buy"],
        "neg_cash": len(neg_cash), "bad_lot": len(bad_lot), "t1_violation": len(t1),
        "forced_close": res["forced_close"],
    }


# ---------------------------------------------------------------- 主流程

def main():
    print("=" * 78)
    print("阶段 5 · 自证校验")
    print("=" * 78)
    bars = E.load_bars()
    out = {}
    all_ok = True
    hard_fail = []

    for sid in E.STRATEGIES:
        sig = E.load_signals(sid)
        r1, d1 = check_accounting(sid, bars, sig)
        r2, d2 = check_manual(sid, bars, sig)
        r3, d3 = check_prefix(sid, bars, sig)
        r4, d4 = check_cost(sid, bars, sig)
        r5, d5 = check_rules(sid, bars, sig)
        out[sid] = {"accounting": [r1, d1], "manual": [r2, d2], "prefix": [r3, d3],
                    "cost": [r4, d4], "rules": [r5, d5]}
        marks = "".join("✓" if x else "✗" for x in (r1, r2, r3, r4, r5))
        print("%-14s ①会计 ②手算 ③前缀 ④成本 ⑤规则 → %s" % (sid, marks))
        if not (r1 and r2 and r3):
            hard_fail.append(sid)
        if not (r4 and r5):
            all_ok = False
        for name, ok, det in (("会计", r1, d1), ("手算", r2, d2), ("前缀", r3, d3),
                              ("成本", r4, d4), ("规则", r5, d5)):
            if not ok:
                print("    ✗ %s：%s" % (name, json.dumps(det, ensure_ascii=False)))

    print("-" * 78)
    print("③ 前缀不变性（未来函数探针）明细：")
    for sid in E.STRATEGIES:
        d = out[sid]["prefix"][1]
        print("    %-14s 2020 年前成交 %3d 笔，差异 %d" %
              (sid, d.get("early_trades", 0), d.get("mismatch", 0)))

    print("-" * 78)
    print("⑤ 规则探针明细：")
    for sid in E.STRATEGIES:
        d = out[sid]["rules"][1]
        print("    %-14s 跌停拒单 %2d 天 · 涨停弃单 %2d 天 · 负现金 %d · 非整手 %d · T+1 违规 %d"
              % (sid, d["blocked_sell_days"], d["blocked_buy_days"],
                 d["neg_cash"], d["bad_lot"], d["t1_violation"]))

    blocked = sum(out[s]["rules"][1]["blocked_sell_days"] +
                  out[s]["rules"][1]["blocked_buy_days"] for s in E.STRATEGIES)
    print("\n涨跌停拦截合计 %d 次 —— 必须 > 0，否则说明规则没跑起来" % blocked)
    if blocked == 0:
        all_ok = False

    path = os.path.join(RUN_ROOT, "verify.json")
    os.makedirs(RUN_ROOT, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print("\n校验明细：%s" % path)
    if hard_fail:
        print("结论：①②③ 硬性校验未通过（%s）→ 不得出报告" % ", ".join(hard_fail))
        return 1
    print("结论：%s" % ("全部通过" if all_ok else "① ② ③ 通过，④ ⑤ 有偏差需在报告标注"))
    return 0 if all_ok else 0


if __name__ == "__main__":
    sys.exit(main())
