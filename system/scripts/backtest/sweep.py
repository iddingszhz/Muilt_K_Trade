# -*- coding: utf-8 -*-
"""过滤器扫描 · 给 s01 加 RSI / MA200 门控，量化每一步的边际贡献

⚠ 本脚本不自己实现信号机 —— 全部委托给 system/strategies/s06_s01_rsi_ma200.py。
  同一套规则写两遍必然漂移（本项目已有先例：交易架构.md 里 ADX 18.75 → 19.42）。
  这里只负责「换参数、跑引擎、摆表格」。

背景：用户要求「买入要 RSI<30、卖出要 RSI>70，并加 MA200 作开仓方向」。
诊断（diag_rsi.py）先证明了这个组合在本数据上是 0 笔：
  Z1 入场日 RSI 中位 40.6，仅 10% 低于 30；仅 21% 站上 MA200；交集 0。
  原因是 Z1 是「回踩摆动低点 ±0.5ATR」的浅回调，不是暴跌；
  真跌到 RSI<30 时价格早已跌破该摆动低点，Z1 带随之作废。

三个维度：
  ma_mode   开仓方向：none / ma60 / ma120 / ma200 / ma200_up
  rsi_buy   买入门控：None / 30 / 35 / 40 / 45 / 50 / 55
            rsi_src="entry"  用入场当天的 RSI
            rsi_src="anchor" 用 Z1 锚定摆动低点那天的 RSI
  rsi_exit  卖出门控：off / gate（RSI>70 才放行）/ add（RSI>70 额外止盈）

关键判据：剔除最大单笔后的收益。单笔撑起全部收益的配置是伪优势。

运行：python3 system/scripts/backtest/sweep.py
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))          # system/scripts/ → mtf

import engine
import signals as S
from mtf import indicators as I

S06 = S.load_strategy("s06_s01_rsi_ma200.py")

CACHE = os.path.join(S.VAULT, "system", "data", "backtest", "cache", "zones_002241.json")


def zones_cached(bars, rebuild=False):
    if not rebuild and os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    out = S06.build_zone_cache(bars)
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(out, f)
    return out


def backtest(bars, zones, params, stake=None):
    e, x, rs = S06.gen(bars, params, zones)
    sig = [{"enter": bool(e[i]), "exit": bool(x[i]), "reason": rs[i]}
           for i in range(len(bars))]
    old = engine.STAKE
    if stake is not None:
        engine.STAKE = stake
    try:
        res = engine.run("sweep", bars, sig)
    finally:
        engine.STAKE = old
    engine.fill_bars_held(res["trades"], bars)
    m = engine.metrics(res["trades"], res["equity"], bars, res["forced_close"])

    pnls = [t["net_pnl"] for t in res["trades"]]
    if pnls:
        m["ret_ex_top1"] = (sum(pnls) - max(pnls)) / engine.INIT_CASH
        gross = sum(v for v in pnls if v > 0)
        m["top_share"] = (max(pnls) / gross) if gross > 0 else 0.0
        m["n_win"] = sum(1 for v in pnls if v > 0)
    else:
        m["ret_ex_top1"] = m["top_share"] = 0.0
        m["n_win"] = 0
    return m


def row(tag, m):
    pf = "%.2f" % m["profit_factor"] if m["profit_factor"] else "—"
    edge = m["total_return"] / m["max_drawdown"] if m["max_drawdown"] else 0.0
    print("%-32s %4d %6.1f%% %6s %8.1f%% %6.1f%% %6.1f%% %5.1f%% %6.2f"
          % (tag, m["trades"], m["win_rate"] * 100, pf,
             m["total_return"] * 100, m["cagr"] * 100,
             m["max_drawdown"] * 100, m["time_in_market"] * 100, edge))
    _rec(tag, m)


REC = []
_SECTION = [""]


def _rec(tag, m):
    REC.append({
        "section": _SECTION[0], "tag": tag,
        "trades": m["trades"], "win_rate": m["win_rate"],
        "profit_factor": m["profit_factor"], "total_return": m["total_return"],
        "cagr": m["cagr"], "max_drawdown": m["max_drawdown"],
        "time_in_market": m["time_in_market"],
        "ret_ex_top1": m.get("ret_ex_top1", 0.0),
        "top_share": m.get("top_share", 0.0),
        "n_win": m.get("n_win", 0),
        "stake": m.get("_stake", None),
    })


def header():
    print("%-32s %4s %7s %6s %9s %7s %7s %6s %6s"
          % ("配置", "笔数", "胜率", "盈亏比", "累计", "年化", "回撤", "持仓%", "回撤收益"))


def main():
    rebuild = "--rebuild" in sys.argv
    bars = engine.load_bars()
    n = len(bars)
    zones = zones_cached(bars, rebuild)

    print("=" * 104)
    print("过滤器扫描 · s01 + RSI / MA200   （信号机来自 strategies/s06_s01_rsi_ma200.py）")
    print("=" * 104)
    print("数据 %d 根 · %s → %s · 本金 %.0f · 单笔 %.0f（20%%）"
          % (n, bars[0]["t"], bars[-1]["t"], engine.INIT_CASH, engine.STAKE))

    bh = engine.buy_and_hold(bars, engine.INIT_CASH)
    bh20 = engine.buy_and_hold(bars, engine.INIT_CASH, engine.STAKE)
    print("基准：满仓买入持有 %.1f%% / 回撤 %.1f%% · 2 万买入持有 %.1f%% / 回撤 %.1f%%\n"
          % (bh["total_return"] * 100, bh["max_drawdown"] * 100,
             bh20["total_return"] * 100, bh20["max_drawdown"] * 100))

    def cfg(**kw):
        d = {"exit": "z3", "ma_mode": "none", "rsi_buy": None, "rsi_src": "entry",
             "rsi_exit": "off", "rsi_sell": 70.0, "hard_atr": None, "rsi_n": 14}
        d.update(kw)
        return d

    bt = lambda p, stake=None: backtest(bars, zones, p, stake)

    # ---------- 一、逐个过滤器 ----------
    _SECTION[0] = "一、逐个过滤器"
    print("一、在 s01_z3 上逐个加过滤器")
    header()
    print("-" * 104)
    row("① 现状 s01_z3（无过滤）", bt(cfg()))
    row("② + MA200 开仓方向", bt(cfg(ma_mode="ma200")))
    row("③ + 买入 RSI<30（入场日）", bt(cfg(rsi_buy=30)))
    row("④ + 买入 RSI<30（锚定低点）", bt(cfg(rsi_buy=30, rsi_src="anchor")))
    row("⑤ + MA200 + RSI<30（用户原话）", bt(cfg(ma_mode="ma200", rsi_buy=30)))
    row("⑥ + MA200 + RSI<30（锚定低点）", bt(cfg(ma_mode="ma200", rsi_buy=30,
                                                rsi_src="anchor")))

    # ---------- 二、买入 RSI 阈值 ----------
    _SECTION[0] = "二、买入 RSI 阈值"
    print("\n二、买入 RSI 阈值敏感度（不加 MA200）")
    header()
    print("-" * 104)
    for th in (30, 35, 40, 45, 50, 55):
        row("RSI<%d 入场日" % th, bt(cfg(rsi_buy=th)))
    for th in (30, 35, 40, 45):
        row("RSI<%d 锚定低点" % th, bt(cfg(rsi_buy=th, rsi_src="anchor")))

    # ---------- 三、开仓方向过滤器 ----------
    _SECTION[0] = "三、开仓方向"
    print("\n三、开仓方向过滤器（不同均线口径）")
    header()
    print("-" * 104)
    for m in ("ma60", "ma120", "ma200", "ma200_up"):
        row("收盘 > %s" % m, bt(cfg(ma_mode=m)))
    row("MA200 之上 + RSI<50", bt(cfg(ma_mode="ma200", rsi_buy=50)))

    # ---------- 四、卖出门控 ----------
    _SECTION[0] = "四、卖出门控"
    print("\n四、卖出门控（配 3ATR 硬止损兜底，防止 RSI 卡死止损）")
    header()
    print("-" * 104)
    row("卖出不看 RSI", bt(cfg(hard_atr=3.0)))
    row("RSI>70 才放行（用户字面要求）", bt(cfg(rsi_exit="gate", hard_atr=3.0)))
    row("RSI>70 额外止盈", bt(cfg(rsi_exit="add", hard_atr=3.0)))
    row("RSI>70 额外止盈 · 阈值 75", bt(cfg(rsi_exit="add", rsi_sell=75, hard_atr=3.0)))
    row("RSI>70 额外止盈 · 阈值 65", bt(cfg(rsi_exit="add", rsi_sell=65, hard_atr=3.0)))

    # ---------- 五、仓位 ----------
    _SECTION[0] = "五、仓位阶梯"
    print("\n五、仓位阶梯（信号完全相同，只改单笔金额）—— 这才是收益差的真因")
    header()
    print("-" * 104)
    for stake in (20000, 40000, 60000, 80000, 100000):
        m = bt(cfg(), stake)
        m["_stake"] = stake
        row("s01_z3 · 单笔 %d 万" % (stake // 10000), m)
    print("-" * 104)
    print("%-32s %4s %7s %6s %9.1f%% %6.1f%% %6.1f%% %5s %6.2f"
          % ("满仓买入持有", "—", "—", "—",
             bh["total_return"] * 100, bh["cagr"] * 100,
             bh["max_drawdown"] * 100, "—", 0.82))

    # ---------- 六、稳健性 ----------
    _SECTION[0] = "六、稳健性"
    print("\n六、稳健性检验 —— 剔除最大单笔盈利后的累计收益")
    print("    单笔撑起全部收益的配置是伪优势，换个样本就崩。「最大单笔占比」越低越可靠。")
    print("%-32s %4s %7s %9s %9s %8s %6s"
          % ("配置", "笔数", "盈利笔", "累计", "剔除最大", "最大占比", "回撤收益"))
    print("-" * 104)
    cands = [
        ("A 基线 s01_z3", cfg()),
        ("B + MA200", cfg(ma_mode="ma200")),
        ("C + RSI<45 锚定", cfg(rsi_buy=45, rsi_src="anchor")),
        ("D + RSI<50 入场日", cfg(rsi_buy=50)),
        ("E + MA200 + RSI<45 锚定", cfg(ma_mode="ma200", rsi_buy=45, rsi_src="anchor")),
        ("F + RSI>70 门控 + 3ATR", cfg(rsi_exit="gate", hard_atr=3.0)),
        ("G + RSI>70 额外止盈 65", cfg(rsi_exit="add", rsi_sell=65, hard_atr=3.0)),
        ("H s01_r4 基线", cfg(exit="r4")),
        ("I s01_ma60 基线", cfg(exit="ma60")),
    ]
    for tag, cc in cands:
        m = bt(cc)
        edge = m["total_return"] / m["max_drawdown"] if m["max_drawdown"] else 0.0
        print("%-32s %4d %7d %8.1f%% %8.1f%% %7.0f%% %6.2f"
              % (tag, m["trades"], m["n_win"], m["total_return"] * 100,
                 m["ret_ex_top1"] * 100, m["top_share"] * 100, edge))
        _rec(tag, m)

    # ---------- 七、最终候选 × 仓位 ----------
    _SECTION[0] = "七、候选×仓位"
    print("\n七、最终候选 × 仓位（信号不动，只改单笔金额）")
    print("%-32s %4s %9s %7s %7s %8s %6s"
          % ("配置", "笔数", "累计", "年化", "回撤", "剔除最大", "回撤收益"))
    print("-" * 104)
    for tag, cc in (("A 基线 s01_z3", cfg()),
                    ("C + RSI<45 锚定", cfg(rsi_buy=45, rsi_src="anchor")),
                    ("F + RSI>70 门控 + 3ATR", cfg(rsi_exit="gate", hard_atr=3.0))):
        for stake in (20000, 60000, 100000):
            m = bt(cc, stake)
            m["_stake"] = stake
            edge = m["total_return"] / m["max_drawdown"] if m["max_drawdown"] else 0.0
            print("%-32s %4d %8.1f%% %6.1f%% %6.1f%% %7.1f%% %6.2f"
                  % ("%s · %d万" % (tag, stake // 10000), m["trades"],
                     m["total_return"] * 100, m["cagr"] * 100,
                     m["max_drawdown"] * 100, m["ret_ex_top1"] * 100, edge))
            _rec("%s · %d万" % (tag, stake // 10000), m)
    print("-" * 104)
    print("%-32s %4s %8.1f%% %6.1f%% %6.1f%% %7s %6.2f"
          % ("满仓买入持有", "—", bh["total_return"] * 100, bh["cagr"] * 100,
             bh["max_drawdown"] * 100, "—", 0.82))

    # 落盘给 report.py 引用，避免报告里手抄数字
    out = os.path.join(S.VAULT, "system", "data", "backtest", "runs", "20261102", "sweep.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"rows": REC, "bh_full": bh, "bh_20pct": bh20}, f,
                  ensure_ascii=False, indent=2)
    print("\n扫描明细：%s（%d 行）" % (out, len(REC)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
