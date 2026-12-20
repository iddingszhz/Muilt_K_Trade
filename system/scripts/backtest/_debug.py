# -*- coding: utf-8 -*-
"""引擎对账调试：查清「信号很多但成交很少」和「回撤超出口径上限」两件事。"""
import csv
import os
import sys

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(VAULT, "system", "scripts", "backtest"))
import engine as E


def main():
    sid = sys.argv[1] if len(sys.argv) > 1 else "s05_rsi_rev"
    bars = E.load_bars()
    sig = E.load_signals(sid)

    nb = sum(1 for s in sig if s["enter"])
    ns = sum(1 for s in sig if s["exit"])
    print("信号：买 %d / 卖 %d" % (nb, ns))

    res = E.run(sid, bars, sig)
    E.fill_bars_held(res["trades"], bars)
    tr = res["trades"]
    print("成交：%d 笔" % len(tr))

    eq = [e["equity"] for e in res["equity"]]
    print("权益：首 %.2f 末 %.2f 最高 %.2f 最低 %.2f"
          % (eq[0], eq[-1], max(eq), min(eq)))
    print("现金最低：%.2f" % min(e["cash"] for e in res["equity"]))
    print("持股最大：%d" % max(e["shares"] for e in res["equity"]))

    # 回撤发生位置
    peak, mdd, at = eq[0], 0.0, 0
    for i, v in enumerate(eq):
        peak = max(peak, v)
        d = (peak - v) / peak
        if d > mdd:
            mdd, at = d, i
    print("最大回撤 %.2f%% 发生在 %s（峰值 %.2f → 谷值 %.2f）"
          % (mdd * 100, res["equity"][at]["date"], peak, eq[at]))

    print("\n前 12 笔：")
    for t in tr[:12]:
        print("  %s→%s %5d 股 @%.2f→%.2f 净 %8.2f (%+6.2f%%) 持 %3d 根  %s"
              % (t["entry_date"], t["exit_date"], t["shares"], t["entry_price"],
                 t["exit_price"], t["net_pnl"], t["pct"] * 100, t["bars_held"],
                 t["exit_reason"][:28]))

    # 买卖信号的时间分布（看是否被「持仓中忽略」吞掉）
    print("\n信号前后 6 个样例：")
    idx = [i for i, s in enumerate(sig) if s["enter"] or s["exit"]][:6]
    for i in idx:
        print("  %s enter=%d exit=%d  %s"
              % (bars[i]["t"], sig[i]["enter"], sig[i]["exit"], sig[i]["reason"][:40]))


if __name__ == "__main__":
    main()
