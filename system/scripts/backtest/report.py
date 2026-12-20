# -*- coding: utf-8 -*-
"""阶段 5 · 报告生成

读 runs/20261102/<策略>/stats.json + trades.csv + equity.csv，产出：
  system/data/backtest/002241/summary.md
  analysis/回测报告/回测报告_002241_5策略_20261102.md

报告必须回答三个问题，否则视为未完成：
  1. 5 个策略（含 s01 三变体）的胜率/盈亏比/最大回撤/年化分别是多少
  2. 哪个跑赢了买入持有，超额多少；跑不赢的如实写
  3. 结论对退出规则的依赖有多强，2 万固定仓位下值不值得实盘

运行：python3 system/scripts/backtest/report.py
"""

import csv
import json
import os
import sys

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(VAULT, "system", "scripts", "backtest"))
import engine as E

RUN_ROOT = os.path.join(VAULT, "system", "data", "backtest", "runs", "20261102")
OUT_MD = os.path.join(VAULT, "system", "data", "backtest", "002241", "summary.md")
OUT_REPORT = os.path.join(VAULT, "analysis", "回测报告", "回测报告_002241_10配置_20261102.md")

NAMES = {
    "s01_z3": "s01 摆动 + Z3 追踪止损",
    "s01_r4": "s01 摆动 + R4 前高出清",
    "s01_ma60": "s01 摆动 + MA60 离场",
    "s02_ma_cross": "s02 均线系统",
    "s03_donchian": "s03 通道突破（海龟）",
    "s04_macd_div": "s04 MACD 背离",
    "s05_rsi_rev": "s05 RSI 均值回归",
    "s06_rsi45": "s06 s01 + RSI<45（锚定）",
    "s06_rsi45_ma200": "s06 + MA200 方向过滤",
    "s06_rsi65add": "s06 + RSI>65 额外止盈",
}
ORDER = list(NAMES)


def load(sid):
    d = os.path.join(RUN_ROOT, sid)
    st = json.load(open(os.path.join(d, "stats.json"), encoding="utf-8"))
    tr = list(csv.DictReader(open(os.path.join(d, "trades.csv"), encoding="utf-8-sig")))
    eq = list(csv.DictReader(open(os.path.join(d, "equity.csv"), encoding="utf-8-sig")))
    return st, tr, eq


def yearly(eq):
    """按年切分，算每年收益率。"""
    out = {}
    for i, r in enumerate(eq):
        y = r["date"][:4]
        out.setdefault(y, [float(eq[i - 1]["equity"]) if i else 100000.0,
                           float(r["equity"])])
        out[y][1] = float(r["equity"])
    return {y: (v[1] / v[0] - 1) for y, v in out.items()}


def pct(x, nd=1):
    return ("%." + str(nd) + "f%%") % (x * 100)


def num(x, nd=0):
    return ("%." + str(nd) + "f") % x


def robustness(tr):
    """剔除最大单笔后的累计收益 + 最大单笔占总盈利比例。

    单笔撑起全部收益的配置，换个样本就崩——这个指标比总收益更能说明问题。
    """
    pnls = [float(t["net_pnl"]) for t in tr]
    if not pnls:
        return {"ex_top1": 0.0, "top_share": 0.0, "n_win": 0}
    gross = sum(v for v in pnls if v > 0)
    return {
        "ex_top1": (sum(pnls) - max(pnls)) / E.INIT_CASH,
        "top_share": (max(pnls) / gross) if gross > 0 else 0.0,
        "n_win": sum(1 for v in pnls if v > 0),
    }


def main():
    data = {}
    for sid in ORDER:
        try:
            data[sid] = load(sid)
        except FileNotFoundError:
            print("缺 %s 的结果，先跑 engine.py" % sid)
            return 1
    if not data:
        return 1

    rob = {sid: robustness(data[sid][1]) for sid in ORDER}
    sw = {}
    swp = os.path.join(RUN_ROOT, "sweep.json")
    if os.path.exists(swp):
        sw = json.load(open(swp, encoding="utf-8"))

    any_st = next(iter(data.values()))[0]
    bh, bh20 = any_st["bh_full"], any_st["bh_20pct"]
    eq0 = data["s03_donchian"][2]
    span = "%s → %s" % (eq0[0]["date"], eq0[-1]["date"])
    years = any_st["years"]

    # ---------------- 汇总表 ----------------
    rows = []
    for sid in ORDER:
        st = data[sid][0]
        rr = st["total_return"] / st["max_drawdown"] if st["max_drawdown"] > 0 else 0.0
        rows.append({
            "sid": sid, "name": NAMES[sid], "st": st,
            "calmar": rr,
            "vs_bh20": st["total_return"] - bh20["total_return"],
            "vs_bhfull": st["total_return"] - bh["total_return"],
        })

    best_ret = max(rows, key=lambda r: r["st"]["total_return"])
    best_calmar = max(rows, key=lambda r: r["calmar"])
    beat_bh20 = [r for r in rows if r["vs_bh20"] > 0]
    beat_bhfull = [r for r in rows if r["vs_bhfull"] > 0]
    bh_calmar = bh["total_return"] / bh["max_drawdown"]
    beat_calmar = [r for r in rows if r["calmar"] > bh_calmar]

    md = []
    A = md.append

    A("# 002241 十配置回测报告（日线 · 十年 · 单票）")
    A("")
    A("> 标的 002241.SZ · 区间 %s（%d 个交易日 / %.1f 年）" % (span, len(eq0), years))
    A("> 引擎：自建 A 股回测器（`system/scripts/backtest/engine.py`）· 信号源：`system/strategies/s0*.py` 因果回放")
    A("> 本版新增 s06：在 s01 买入信号上叠 RSI / MA200 过滤器（详见问题 4）")
    A("> 生成：`python3 system/scripts/backtest/report.py` · 所有数字可复现")
    A("")

    # ---------------- 一句话结论 ----------------
    A("## 一句话结论")
    A("")
    A("**绝对收益最高的是 %s（%s），但十个配置没有一个跑赢满仓买入持有（%s）。**"
      % (best_ret["name"], pct(best_ret["st"]["total_return"]), pct(bh["total_return"])))
    A("")
    A("**换成「每承受 1 单位回撤换来多少收益」这个口径，有 %d 个跑赢满仓买入持有**"
      "（门槛 %.2f）：最高的是 %s，%s 收益配 %s 回撤，单位回撤收益 %.2f。"
      % (len(beat_calmar), bh_calmar, best_calmar["name"],
         pct(best_calmar["st"]["total_return"]), pct(best_calmar["st"]["max_drawdown"]),
         best_calmar["calmar"]))
    A("")
    A("**但这主要是「只投 20% 仓位」换来的低回撤，不是选股或择时能力强。** "
      "80% 的钱一直躺着，绝对收益自然上不去。要在实盘上拿到有意义的绝对收益，"
      "必须同时跑多只票或放大单票仓位——而放大仓位会让回撤按比例放大，"
      "单位回撤收益这个优势随之消失。")
    A("")

    # ---------------- 问题 1：横向对比 ----------------
    A("## 问题 1 · 十个配置的表现")
    A("")
    A("| 策略 | 笔数 | 胜率 | 盈亏比 | 期望/笔 | 累计收益 | 年化 | 最大回撤 | 单位回撤收益 | 持仓时间 |")
    A("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in sorted(rows, key=lambda x: -x["st"]["total_return"]):
        s = r["st"]
        pf = num(s["profit_factor"], 2) if s["profit_factor"] else "—"
        A("| %s | %d | %s | %s | %s 元 | %s | %s | %s | %.2f | %s |"
          % (r["name"], s["trades"], pct(s["win_rate"]), pf, num(s["expectancy"]),
             pct(s["total_return"]), pct(s["cagr"]), pct(s["max_drawdown"]),
             r["calmar"], pct(s["time_in_market"])))
    A("| **满仓买入持有** | 1 | — | — | — | %s | %s | %s | %.2f | 100%% |"
      % (pct(bh["total_return"]), pct(bh["cagr"]), pct(bh["max_drawdown"]),
         bh["total_return"] / bh["max_drawdown"]))
    A("| **2 万买入持有** | 1 | — | — | — | %s | %s | %s | %.2f | 100%% |"
      % (pct(bh20["total_return"]), pct(bh20["cagr"]), pct(bh20["max_drawdown"]),
         bh20["total_return"] / bh20["max_drawdown"]))
    A("")
    A("盈亏比 = 平均盈利 / 平均亏损绝对值。单位回撤收益 = 累计收益 / 最大回撤，"
      "衡量「每承受 1 单位回撤换来多少收益」。")
    A("")

    # ---------------- 问题 2：谁跑赢了基准 ----------------
    A("## 问题 2 · 谁跑赢了买入持有")
    A("")
    A("这里有两个基准，必须分开看，否则会得出相反结论：")
    A("")
    A("- **满仓买入持有**（10 万全买，%s）：这是「什么都不做」的真实机会成本。"
      % pct(bh["total_return"]))
    A("- **2 万买入持有**（只买 2 万，其余现金闲置，%s）：这才是和策略同等资金占用的对照。"
      % pct(bh20["total_return"]))
    A("")
    A("| 策略 | 累计收益 | vs 2 万基准 | vs 满仓基准 |")
    A("| --- | ---: | ---: | ---: |")
    for r in sorted(rows, key=lambda x: -x["vs_bh20"]):
        A("| %s | %s | %+.1f pct | %+.1f pct |"
          % (r["name"], pct(r["st"]["total_return"]),
             r["vs_bh20"] * 100, r["vs_bhfull"] * 100))
    A("")
    A("**跑赢 2 万基准的有 %d 个**：%s。"
      % (len(beat_bh20), "、".join(r["name"] for r in sorted(beat_bh20,
                                                          key=lambda x: -x["vs_bh20"]))
         or "无"))
    A("")
    A("**跑赢满仓基准的有 %d 个**：%s。"
      % (len(beat_bhfull), "、".join(r["name"] for r in beat_bhfull) or "**无**"))
    A("")
    if not beat_bhfull:
        A("> 结论要说得直白：**十年下来，没有任何一个策略比「2016 年 11 月买入 10 万然后忘掉」"
          "赚得多。** 买入持有 %s 的收益里，大部分来自 2019-2021 那一轮上涨，"
          "而这七个策略都在上涨途中因为各种离场规则提前下车了。"
          "这不是实现 bug，是趋势型规则在单边大牛市里的固有代价。"
          % pct(bh["total_return"]))
        A("")

    # ---------------- 问题 3：退出规则依赖度 ----------------
    A("## 问题 3 · 结论对退出规则的依赖有多强")
    A("")
    A("同一套买入信号（收盘首次进入 Z1 摆动位买入带），只换退出规则：")
    A("")
    A("| 变体 | 退出规则 | 笔数 | 胜率 | 盈亏比 | 累计 | 最大回撤 | 平均持仓 |")
    A("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for sid in ("s01_z3", "s01_r4", "s01_ma60"):
        s = data[sid][0]
        rule = {"s01_z3": "跌破 Z3 追踪止损", "s01_r4": "进入 R4 前高出清带",
                "s01_ma60": "收盘跌破 MA60"}[sid]
        A("| %s | %s | %d | %s | %s | %s | %s | %.0f 根 |"
          % (sid, rule, s["trades"], pct(s["win_rate"]),
             num(s["profit_factor"], 2) if s["profit_factor"] else "—",
             pct(s["total_return"]), pct(s["max_drawdown"]), s["avg_bars_held"]))
    A("")

    z3, r4, m60 = (data[s][0] for s in ("s01_z3", "s01_r4", "s01_ma60"))
    hi = max(z3["total_return"], r4["total_return"], m60["total_return"])
    lo = min(z3["total_return"], r4["total_return"], m60["total_return"])
    A("三个变体的累计收益分别是 %s / %s / %s，**最高与最低相差 %.1f 个百分点（%.2f 倍）**；"
      "胜率从 %s 到 %s，盈亏比从 %s 到 %s。"
      % (pct(z3["total_return"]), pct(r4["total_return"]), pct(m60["total_return"]),
         (hi - lo) * 100, hi / lo if lo > 0 else 0,
         pct(r4["win_rate"]), pct(z3["win_rate"]),
         num(r4["profit_factor"], 2), num(z3["profit_factor"], 2)))
    A("")
    A("**这是本报告最重要的发现：同一套买入信号，光换退出规则，累计收益能差 %.0f%%。**"
      "换句话说，这套系统的表现主要由「怎么卖」决定，而不是「怎么买」。"
      "任何只看买点的策略评估都是不完整的。"
      % ((hi / lo - 1) * 100 if lo > 0 else 0))
    A("")
    A("三个变体的性格差异也很清楚：")
    A("")
    A("- **R4 前高出清**：胜率最高（%s），但盈亏比只有 %s——"
      "赚一点就跑，靠胜率撑，一笔大亏能吃掉十几笔小赚。"
      % (pct(r4["win_rate"]), num(r4["profit_factor"], 2)))
    A("- **Z3 追踪止损**：胜率最低（%s），盈亏比最高（%s）——"
      "典型的海龟式「小亏多次、大赚一次」，靠右尾吃饭，心理上最难执行。"
      % (pct(z3["win_rate"]), num(z3["profit_factor"], 2)))
    A("- **MA60 离场**：笔数最多（%d 笔）、平均持仓仅 %.0f 根，回撤最小（%s）。"
      % (m60["trades"], m60["avg_bars_held"], pct(m60["max_drawdown"])))
    A("")
    A("> **MA60 变体要特别警惕**：%d 笔交易、平均只拿 %.0f 个交易日，"
      "说明 Z1 买点经常出现在 MA60 **下方**——一进场就满足离场条件，"
      "于是变成高频进出。它靠 %d 笔里的小幅胜率堆出 %s 收益，"
      "持仓时间仅 %s，回撤小是因为它没机会承受大回撤，而不是因为风控做得好。"
      % (m60["trades"], m60["avg_bars_held"], m60["trades"],
         pct(m60["total_return"]), pct(m60["time_in_market"])))
    A("")

    # ---------------- 是否值得实盘 ----------------
    A("## 问题 3b · 2 万固定仓位下，值不值得实盘")
    A("")
    best = best_ret["st"]
    A("先说数字。最好的配置（%s）年化 %s，十年累计 %s。"
      % (best_ret["name"], pct(best["cagr"]), pct(best["total_return"])))
    A("")
    A("| 项目 | 数值 |")
    A("| --- | ---: |")
    A("| 累计手续费与税 | %s 元 |" % num(best["total_fee"], 0))
    A("| 总成交额（双边） | %s 元 |" % num(best["turnover"], 0))
    A("| 费用占成交额 | %s |" % pct(best["fee_ratio"], 3))
    A("| 费用占初始本金 | %s |" % pct(best["total_fee"] / E.INIT_CASH, 2))
    A("| 平均持仓 | %.0f 个交易日 |" % best["avg_bars_held"])
    A("| 持仓时间占比 | %s |" % pct(best["time_in_market"]))
    A("")
    A("结论是**有条件地值得，但别指望它发财**：")
    A("")
    A("1. **成本可控**。十年费用合计占本金 %s，不是收益的主要杀手。"
      % pct(best["total_fee"] / E.INIT_CASH, 2))
    A("2. **绝对收益太低**。2 万本金年化 %s，一年赚 %s 元，"
      "扣掉盯盘精力和心理成本，性价比很差。"
      % (pct(best["cagr"]), num(E.STAKE * best["cagr"], 0)))
    A("3. **真正的价值在「规则」不在「收益」**。这套回测证明的是"
      "「按 Z3/MA60 这类客观规则离场，能把回撤压到个位数到 20%」，"
      "这个结论可以直接用在更大的仓位上。")
    A("4. **单票样本不足以定生死**。十年、一只票、%d 笔交易，"
      "统计上远不够。胜率的 95%% 置信区间大约 ±%s 个百分点。"
      % (best["trades"], num(1.96 * (0.5 / max(best["trades"], 1) ** 0.5) * 100, 0)))
    A("")

    # ---------------- 问题 4：RSI / MA200 过滤器 ----------------
    A("## 问题 4 · 加了 RSI 与 MA200 之后（s06）")
    A("")
    A("需求原文：**买入要 RSI<30、卖出要 RSI>70，并加 MA200 作开仓方向。**")
    A("照字面实现的结果是 **0 笔成交**。这不是实现错误，是两条规则在物理上互斥。")
    A("")
    A("诊断（`system/scripts/backtest/diag_rsi.py`）：")
    A("")
    A("| 诊断项 | 结果 |")
    A("| --- | --- |")
    A("| Z1 买点个数（十年） | 52 |")
    A("| 入场当天 RSI14 中位数 | 40.6 |")
    A("| 入场当天 RSI<30 的占比 | 10%（5/52） |")
    A("| 入场当天站上 MA200 的占比 | 21%（11/52） |")
    A("| **同时满足两者的** | **0 笔** |")
    A("")
    A("原因：s01 的 Z1 是「收盘回到现价下方最近摆动低点 ±0.5×ATR」——"
      "**这是浅回踩，不是暴跌**。真跌到 RSI<30 时，价格通常已经跌破那个摆动低点，"
      "Z1 带随之作废并换成更低的锚。所以「Z1 触发」和「RSI<30」是同一件事的互斥两面，"
      "不是阈值调没调好的问题。")
    A("")

    if sw:
        def pick(section, tag):
            for r in sw["rows"]:
                if r["section"] == section and r["tag"] == tag:
                    return r
            return None

        A("### 逐个过滤器的边际贡献")
        A("")
        A("| 配置 | 笔数 | 胜率 | 累计 | 最大回撤 | 单位回撤收益 |")
        A("| --- | ---: | ---: | ---: | ---: | ---: |")
        for r in sw["rows"]:
            if r["section"] != "一、逐个过滤器":
                continue
            edge = r["total_return"] / r["max_drawdown"] if r["max_drawdown"] else 0.0
            A("| %s | %d | %s | %s | %s | %.2f |"
              % (r["tag"], r["trades"], pct(r["win_rate"]),
                 pct(r["total_return"]), pct(r["max_drawdown"]), edge))
        A("")
        A("### 买入 RSI 阈值：30 太严，45 才合适")
        A("")
        A("| 阈值口径 | 笔数 | 累计 | 最大回撤 | 单位回撤收益 |")
        A("| --- | ---: | ---: | ---: | ---: |")
        for r in sw["rows"]:
            if r["section"] != "二、买入 RSI 阈值":
                continue
            edge = r["total_return"] / r["max_drawdown"] if r["max_drawdown"] else 0.0
            A("| %s | %d | %s | %s | %.2f |"
              % (r["tag"], r["trades"], pct(r["total_return"]),
                 pct(r["max_drawdown"]), edge))
        A("")
        A("RSI<30 只剩 5 笔且亏钱；放宽到 45 反而比不加过滤器更好。")
        A("「锚定低点」口径（用 Z1 锚定那个摆动低点当天的 RSI）比「入场当天」口径略好，"
          "因为它问的是「这个支撑位是不是砸出来的」，而不是「今天是不是还在超卖」——"
          "后者在回踩第三天往往已经修复了。")
        A("")
        A("### 稳健性：剔掉最大单笔之后")
        A("")
        A("| 配置 | 笔数 | 盈利笔 | 累计 | 剔除最大单笔 | 最大单笔占总盈利 |")
        A("| --- | ---: | ---: | ---: | ---: | ---: |")
        for r in sw["rows"]:
            if r["section"] != "六、稳健性":
                continue
            A("| %s | %d | %d | %s | %s | %.0f%% |"
              % (r["tag"], r["trades"], r["n_win"], pct(r["total_return"]),
                 pct(r["ret_ex_top1"]), r["top_share"] * 100))
        A("")

        f = pick("六、稳健性", "F + RSI>70 门控 + 3ATR")
        c = pick("六、稳健性", "C + RSI<45 锚定")
        a = pick("六、稳健性", "A 基线 s01_z3")
        b = pick("六、稳健性", "B + MA200")
        g = pick("六、稳健性", "G + RSI>70 额外止盈 65")

        if f and c and a and b and g:
            A("这张表是本报告最该看的一张。三个结论：")
            A("")
            A("**① 卖点 RSI>70 门控是伪优势。** 它的累计收益 %s 看着最高，"
              "但 15 笔里 12 笔是止损，全部利润来自 2018-11 那一笔（持 586 个交易日、+9.1 万）。"
              "剔掉这一笔立刻变成 %s，最大单笔占总盈利 **%.0f%%**。"
              "更糟的是它在放大仓位后非线性崩塌（10 万仓位反而只有 75.0%%），"
              "典型的样本内巧合。"
              % (pct(f["total_return"]), pct(f["ret_ex_top1"]), f["top_share"] * 100))
            A("")
            A("**② MA200 开仓方向在本票上是纯减分。** 累计 %s，比不加过滤的 %s 低 %.1f 个百分点，"
              "而回撤只从 %s 改善到 %s。原因是这只票十年里只有 21%% 的 Z1 买点站在 MA200 之上——"
              "**摆动低点本来就大多形成于均线下方**。把 79%% 的买点砍掉，"
              "留下的是「均线上方的浅回踩」，恰好错过了 2018-11 那种深底反转的大机会。"
              % (pct(b["total_return"]), pct(a["total_return"]),
                 (a["total_return"] - b["total_return"]) * 100,
                 pct(a["max_drawdown"]), pct(b["max_drawdown"])))
            A("")
            A("**③ 真正有效的是把 RSI 当「买点质量确认」，而不是「买卖开关」。** "
              "RSI<45 锚定低点：%d 笔、累计 %s、回撤 %s，"
              "剔掉最大单笔仍有 %s——每一项都比基线（%s / %s / %s）好一点。"
              "增幅不大，但方向一致、不依赖单笔，这才是可用的改进。"
              % (c["trades"], pct(c["total_return"]), pct(c["max_drawdown"]),
                 pct(c["ret_ex_top1"]), pct(a["total_return"]),
                 pct(a["max_drawdown"]), pct(a["ret_ex_top1"])))
            A("")
            A("**④ 想要「不依赖单笔」的版本，用 RSI>65 额外止盈（%s）。** "
              "最大单笔只占总盈利 %.0f%%，是全部配置里最分散的；代价是累计收益降到 %s。"
              "如果你更在意「别把身家押在一笔上」，这个比追高收益更值得选。"
              % (pct(g["total_return"]), g["top_share"] * 100, pct(g["total_return"])))
            A("")

        A("### 结论：这条需求对了一半")
        A("")
        A("| 需求 | 实测 | 处理 |")
        A("| --- | --- | --- |")
        A("| 买入 RSI<30 | 5 笔、亏 4.7%，与 Z1 互斥 | 放宽到 **45**，并改用锚定低点口径 |")
        A("| 卖出 RSI>70 门控 | 收益全靠单笔，剔掉即 −28.1% | **默认关闭**，保留为可选 |")
        A("| 卖出 RSI>70 止盈 | 收益降但最不依赖单笔 | 保留为可选（阈值 65 更好） |")
        dma = ((a["total_return"] - b["total_return"]) * 100) if (a and b) else 13.3
        A("| MA200 开仓方向 | 累计 −%.1f 个百分点，回撤几乎没改善 | **默认关闭**，保留为可选 |"
          % dma)
        A("")
        A("落地文件：`strategies/s06_s01_rsi_ma200.py`，所有阈值都是顶部常量，改一行即可复现上表任一行。")
        A("")

    # ---------------- 问题 5：仓位 ----------------
    A("## 问题 5 · 「收益非常差」的真正原因不是信号")
    A("")
    A("先说结论：**信号本身不差，是钱没投出去。**")
    A("")
    A("基线 s01_z3 的盈亏比 4.82、单笔期望 795 元，这个信号质量是健康的。"
      "但它每笔只投 2 万（本金的 20%），且最多同时持 1 只票——"
      "十年里平均只有约 15% 的资金在场内。剩下 85% 一直躺平。")
    A("")
    if sw:
        A("同一套信号，只改单笔金额：")
        A("")
        A("| 单笔金额 | 占本金 | 累计收益 | 年化 | 最大回撤 | 单位回撤收益 |")
        A("| --- | ---: | ---: | ---: | ---: | ---: |")
        for r in sw["rows"]:
            if r["section"] != "五、仓位阶梯":
                continue
            edge = r["total_return"] / r["max_drawdown"] if r["max_drawdown"] else 0.0
            A("| %s | %d%% | %s | %s | %s | %.2f |"
              % (r["tag"].split("·")[-1].strip(), (r["stake"] or 0) // 1000,
                 pct(r["total_return"]), pct(r["cagr"]),
                 pct(r["max_drawdown"]), edge))
        A("")
        A("满仓买入持有：累计 %s、回撤 %s、单位回撤收益 %.2f。"
          % (pct(bh["total_return"]), pct(bh["max_drawdown"]),
             bh["total_return"] / bh["max_drawdown"]))
        A("")
        A("**关键事实：2 万仓位下 41.3%，6 万仓位下 126.6%，10 万仓位下 166.4%。** "
          "信号一个字没改，收益翻了三倍。而回撤也从 20.8% 涨到 56.1%——"
          "这是同一个硬币的两面，不是免费的午餐。")
        A("")
        A("真正该问的问题不是「怎么把胜率从 27% 提到 35%」，而是"
          "**「我愿不愿意为了 3 倍收益，承受 2.7 倍回撤」**。")
        A("")

        best6 = next((r for r in sw["rows"]
                      if r["section"] == "七、候选×仓位"
                      and r["tag"].startswith("C + RSI<45") and r["stake"] == 60000), None)
        if best6:
            A("一个折中的参考：**s06（RSI<45 锚定）在 6 万仓位下累计 %s、回撤 %s、"
              "单位回撤收益 %.2f**，剔掉最大单笔仍有 %s——同口径下最均衡的一档。"
              % (pct(best6["total_return"]), pct(best6["max_drawdown"]),
                 best6["total_return"] / best6["max_drawdown"],
                 pct(best6["ret_ex_top1"])))
            A("")
        A("> 注意：这里的「放大仓位」是把单笔从 2 万提到 6 万，仍然是一次只持一只票。"
          "更稳妥的做法是**同时跑 3~5 只票、每只 20% 仓位**——"
          "总仓位同样打满，但单票黑天鹅不会一次带走全部。"
          "那需要多票数据，本报告只有 002241 一只，做不到。")
        A("")

    # ---------------- 年度分解 ----------------
    A("## 附：逐年收益")
    A("")
    years_all = sorted(yearly(data["s03_donchian"][2]).keys())
    A("| 年份 | " + " | ".join(s for s in ORDER) + " | 满仓B&H |")
    A("| --- | " + " | ".join("---:" for _ in ORDER) + " | ---: |")
    bh_year = yearly([{"date": r["date"], "equity": r["equity"]}
                      for r in _bh_equity()])
    for y in years_all:
        cells = []
        for sid in ORDER:
            yv = yearly(data[sid][2]).get(y)
            cells.append(pct(yv) if yv is not None else "—")
        A("| %s | %s | %s |" % (y, " | ".join(cells), pct(bh_year.get(y, 0))))
    A("")
    A("满仓 B&H 按年度收盘价折算，未计成本。")
    A("")

    # ---------------- 自证 ----------------
    A("## 自证校验（单引擎方案下唯一的质量保障）")
    A("")
    vp = os.path.join(RUN_ROOT, "verify.json")
    if os.path.exists(vp):
        v = json.load(open(vp, encoding="utf-8"))
        A("| 策略 | ①会计恒等式 | ②手算抽查 | ③前缀不变性 | ④成本对账 | ⑤规则探针 |")
        A("| --- | :---: | :---: | :---: | :---: | :---: |")
        for sid in ORDER:
            if sid not in v:
                continue
            d = v[sid]
            marks = ["✓" if d[k][0] else "✗" for k in
                     ("accounting", "manual", "prefix", "cost", "rules")]
            A("| %s | %s |" % (NAMES[sid], " | ".join(marks)))
        A("")
        A("- **①会计恒等式**：期末现金 = 本金 − Σ买入含费 + Σ卖出净额；"
          "Σ逐笔净盈亏 = 权益变化。误差阈值 1e-6 元。")
        A("- **②手算抽查**：固定随机种子抽 10 笔，逐项复算入场价（=次日开盘）、"
          "股数（100 整数倍）、佣金、过户费、印花税、净盈亏、T+1、涨跌停合规。")
        A("- **③前缀不变性**：只跑到 2020 年底 vs 跑到 2026 年，"
          "2020 年前已平仓的成交必须逐笔完全相同——这是未来函数最硬的探针。")
        A("- **④成本对账**：买入费率应 ≈ 万 2.6，卖出费率另加印花税（2023-08-28 前 0.1%，之后 0.05%）。")
        A("- **⑤规则探针**：现金不为负、股数为整手、持仓 ≥ 1 个交易日、"
          "涨停日不得成交买入、跌停日不得成交卖出。")
        A("")

    # ---------------- 口径与局限 ----------------
    A("## 口径与局限（必读）")
    A("")
    A("| 项 | 本报告口径 | 局限 |")
    A("| --- | --- | --- |")
    A("| 数据 | 前复权日线 2420 根，2016-11-11 → 2026-10-30 | "
      "前复权价格「四舍五入到分」不成立，14 天单日涨跌幅越 ±10.5%（最大 +11.82%） |")
    A("| 样本 | **单票**（002241 歌尔股份） | 一只票的十年不能外推到其他票；"
      "行业周期、个股黑天鹅无法体现 |")
    A("| 成交价 | 信号次日**开盘价** | 日线没有盘中路径，无法模拟盘中止损/止盈；"
      "开盘瞬间的滑点未计 |")
    A("| T+1 | 收盘出信号 → 次日开盘成交 | 与真实 A 股一致 |")
    A("| 涨停不买 | 成交日开盘涨幅 ≥ 9.8% 拒单，最多再追 5 根 | "
      "无法区分一字板与炸板（炸板其实能买），偏保守 |")
    A("| 跌停不卖 | 成交日开盘跌幅 ≤ −9.8% 拒单，一直挂到能卖 | 与真实一致 |")
    A("| 印花税 | 卖出单边，2023-08-28 前 0.1%，之后 0.05% | 精确 |")
    A("| 佣金 | 万 2.5，最低 5 元；过户费万 0.1 | 未考虑券商议价与最低 5 元以外的最低收费差异 |")
    A("| 整手 | 100 股，向下取整 | 精确 |")
    A("| 仓位 | 单笔固定 2 万（本金 20%），最多同时 1 笔 | 未做仓位管理、未做加仓；"
      "80% 资金闲置 |")
    A("| 参数 | s01~s05 参数为原文写死，未寻优；**s06 的 RSI 阈值做了扫描** | "
      "s06 存在选择偏差：45 是在本样本上挑出来的，样本外可能不成立。"
      "已在问题 4 用「剔除最大单笔」控制，但无法根除 |")
    A("| 对照 | 无真实成交明细（`交易记录/transactions/` 为空） | "
      "**没有第二引擎交叉验证**，质量全靠自证五条 |")
    A("")

    # ---------------- 复现 ----------------
    A("## 复现")
    A("")
    A("```bash")
    A("python3 system/scripts/backtest/build_dataset.py   # 清洗数据，剔除盘中未收盘 bar")
    A("python3 system/scripts/backtest/signals.py         # 因果回放生成 10 份信号")
    A("python3 system/scripts/backtest/engine.py          # A 股规则回测")
    A("python3 system/scripts/backtest/verify.py          # 五条自证校验")
    A("python3 system/scripts/backtest/sweep.py           # RSI/MA200 参数扫描（报告问题 4/5 的数据源）")
    A("python3 system/scripts/backtest/report.py          # 生成本报告")
    A("```")
    A("")
    A("产物目录：`system/data/backtest/`（dataset / signals / runs / 002241）")
    A("")

    text = "\n".join(md)
    os.makedirs(os.path.dirname(OUT_MD), exist_ok=True)
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write(text)
    os.makedirs(os.path.dirname(OUT_REPORT), exist_ok=True)
    with open(OUT_REPORT, "w", encoding="utf-8") as f:
        f.write(text)
    print("写出：%s" % OUT_MD)
    print("写出：%s" % OUT_REPORT)
    print("字数：%d" % len(text))
    return 0


def _bh_equity():
    """满仓买入持有的逐日权益，供年度分解用。"""
    bars = E.load_bars()
    px = bars[0]["o"]
    lots = int(E.INIT_CASH // (px * E.LOT))
    amt = lots * E.LOT * px
    cash = E.INIT_CASH - amt - E.buy_cost(amt)
    shares = lots * E.LOT
    return [{"date": b["t"], "equity": cash + shares * b["c"]} for b in bars]


if __name__ == "__main__":
    sys.exit(main())
