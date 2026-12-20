# -*- coding: utf-8 -*-
"""诊断 · s01 的买点到底有多「超卖」？

现象：给 s01 的 Z1 买点加 RSI<30 过滤后几乎无交易，再加 MA200 直接归零。
本脚本回答两个问题：
  1. Z1 首次入场那天，RSI14 的实际分布是什么？30 这个阈值切掉了多少？
  2. Z1 锚定的那个摆动低点（买入带的价格来源），它形成时的 RSI 是多少？
     —— 如果「摆动低点当天超卖」才是真正想表达的「买点超卖」，
        那这个口径应该比「入场当天超卖」保留更多交易。

运行：python3 system/scripts/backtest/diag_rsi.py
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import engine
import signals as S
from mtf import indicators as I


def pct(sorted_vals, q):
    if not sorted_vals:
        return float("nan")
    k = (len(sorted_vals) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def main():
    bars = engine.load_bars()
    C = [b["c"] for b in bars]
    H = [b["h"] for b in bars]
    L = [b["l"] for b in bars]
    rsi = I.rsi(C, 14)
    ma200 = I.sma(C, 200)
    ma60 = I.sma(C, 60)
    idx = {b["t"]: i for i, b in enumerate(bars)}

    s01 = S.load_strategy("s01_swing_structure.py")

    entries = []          # 入场日
    prev_top = None
    in_pos = False
    stop = None
    for i in range(S.WARMUP, len(bars)):
        z = s01.build_zones(bars[: i + 1], "close")
        by = {x["id"]: x for x in z["items"]}
        z1, z3 = by.get("Z1") or {}, by.get("Z3") or {}
        c = C[i]
        if z1.get("top") is not None:
            if (not in_pos and z1.get("bot") is not None
                    and z1["bot"] <= c <= z1["top"]
                    and prev_top is not None and C[i - 1] > prev_top):
                entries.append(i)
                in_pos = True
                stop = z3.get("bot") if z3.get("bot") is not None else z1["bot"]
            prev_top = z1["top"]
        if in_pos and stop is not None and z3.get("bot") is not None:
            stop = max(stop, z3["bot"])
        if in_pos and stop is not None and c < stop:
            in_pos, stop = False, None

    print("=" * 78)
    print("诊断 · Z1 买点的 RSI 分布")
    print("=" * 78)
    print("Z1 首次入场 %d 次\n" % len(entries))

    r_entry = sorted(rsi[i] for i in entries if rsi[i] is not None)
    print("【口径 A】入场当天的 RSI14")
    print("  最小 %.1f · P10 %.1f · 中位 %.1f · P90 %.1f · 最大 %.1f"
          % (r_entry[0], pct(r_entry, .1), pct(r_entry, .5),
             pct(r_entry, .9), r_entry[-1]))
    print("  均值 %.1f" % (sum(r_entry) / len(r_entry)))
    for th in (30, 35, 40, 45, 50, 55, 60):
        k = sum(1 for v in r_entry if v < th)
        print("    RSI<%2d 命中 %2d / %d 笔（%.0f%%）" % (th, k, len(r_entry), k / len(r_entry) * 100))

    # 口径 B：Z1 锚定的摆动低点
    print("\n【口径 B】Z1 锚定的摆动低点那天的 RSI14（买入带的价格来源）")
    r_anchor = []
    for i in entries:
        z = s01.build_zones(bars[: i + 1], "close")
        by = {x["id"]: x for x in z["items"]}
        z1 = by.get("Z1") or {}
        atr = z.get("atr") or 0.0
        if not z1.get("bot"):
            continue
        s1 = (z1["top"] + z1["bot"]) / 2.0          # 带中点 = 摆动低点
        # 在该日之前的 60 根内找最近的、低点等于 s1 的 bar
        hit = None
        for j in range(max(0, i - 60), i):
            if abs(L[j] - s1) <= 0.02:
                hit = j
        if hit is not None and rsi[hit] is not None:
            r_anchor.append(rsi[hit])
    if r_anchor:
        r_anchor.sort()
        print("  最小 %.1f · P25 %.1f · 中位 %.1f · P75 %.1f · 最大 %.1f"
              % (r_anchor[0], pct(r_anchor, .25), pct(r_anchor, .5),
                 pct(r_anchor, .75), r_anchor[-1]))
        for th in (30, 40, 50, 60):
            k = sum(1 for v in r_anchor if v < th)
            print("    RSI<%2d 命中 %2d / %d（%.0f%%）"
                  % (th, k, len(r_anchor), k / len(r_anchor) * 100))

    # 口径 C：入场时相对 MA200 的位置
    print("\n【口径 C】入场当天收盘 vs MA200")
    above = sum(1 for i in entries if ma200[i] is not None and C[i] > ma200[i])
    print("  站上 MA200 %d / %d 笔（%.0f%%）· 跌破 %d 笔"
          % (above, len(entries), above / len(entries) * 100, len(entries) - above))

    print("\n【口径 D】三者交集（MA200 之上 + 入场日 RSI<30）")
    both = [i for i in entries
            if ma200[i] is not None and C[i] > ma200[i]
            and rsi[i] is not None and rsi[i] < 30]
    print("  %d 笔 —— 这就是组合过滤归零的原因" % len(both))

    print("\n【结论提示】")
    print("  Z1 是「回到摆动低点 ±0.5ATR」的浅回踩，不是暴跌。")
    print("  RSI<30 要求深度超卖，两者几乎互斥：真跌到 RSI<30 时，")
    print("  价格通常已经跌破该摆动低点，Z1 带随之作废（换成更低的锚）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
