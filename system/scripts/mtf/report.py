# -*- coding: utf-8 -*-
"""多周期报告生成 — Markdown"""

import os

VAULT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
OUTPUT_DIR = os.path.join(VAULT_DIR, "system", "data", "stock_technical")


def _v(x, unit=""):
    return "—" if x is None else f"{x}{unit}"


def _tf_badge(confirmed):
    return "✓ 已确认" if confirmed else "◐ 未完成"


def generate(state):
    m, w, d = state["monthly"], state["weekly"], state["daily"]
    m30 = state.get("m30")
    adj = state["adjudication"]
    L = []

    L.append(f"# {state['name']}（{state['code']}）多周期技术分析 {state['date']}")
    L.append("")
    L.append("> 三周期职责：**月线定环境 / 周线定方向 / 日线定结构**")
    L.append(f"> 数据口径：同花顺前复权原生周期 — 日线 {d['bars']} 根、周线 {w['bars']} 根、月线 {m['bars']} 根")
    if m30:
        L.append(f"> 30 分钟（**展示层，不参与裁决**）：{m30['bars']} 根，akshare 新浪源前复权，至 {m30['last_date']}")
    L.append(f"> 现价 {state['price']} 元")
    L.append("")
    L.append("---")
    L.append("")

    # ---- 一、三周期状态 ----
    L.append("## 一、多周期状态（三周期裁决 + 30 分钟展示层）")
    L.append("")
    L.append("| 周期 | 角色 | 核心判据 | 结论 | bar 状态 |")
    L.append("|---|---|---|---|---|")
    L.append(
        f"| **月线** | 环境层 Regime | Donchian12={_v(m['donchian_pct'])}、"
        f"MA12 斜率 {_v(m['ma12_slope_pct'], '%')}、MACD 柱 {_v(m['macd_hist'])}、结构 {m['structure']} "
        f"| **{m['label']}（M={m['M']}）** | {_tf_badge(m['confirmed'])} |"
    )
    L.append(
        f"| **周线** | 方向层 Bias | EMA20 {_v(w['ema20'])} / EMA50 {_v(w['ema50'])}（{w['ema_arr']}）、"
        f"ADX {_v(w['adx'])}、结构 {w['structure']} "
        f"| **{w['label']}（W={w['W']}）** | {_tf_badge(w['confirmed'])}"
        + (f" {int((w['bar_progress'] or 0) * 100)}%" if not w["confirmed"] else "") + " |"
    )
    L.append(
        f"| **日线** | 结构层 Structure | 结构 {d['structure']}、"
        f"MA20 {_v(d['ma20'])} / MA60 {_v(d['ma60'])}、ATR {_v(d['atr'])}（{_v(d['atr_pct'], '%')}） "
        f"| **{d['label']}（D={d['D']}）** | {_tf_badge(d['confirmed'])} |"
    )
    if m30:
        L.append(
            f"| **30分钟** | 展示层 Display | 结构 {m30['structure']}、"
            f"EMA20 {_v(m30['ema20'])} / EMA60 {_v(m30['ema60'])}（{m30['ema_arr']}）、"
            f"MACD 柱 {_v(m30['macd_hist'])}、RSI14 {_v(m30['rsi14'])}、ATR {_v(m30['atr'])} "
            f"| **{m30['label']}（T={m30['T']}）** | {_tf_badge(m30['confirmed'])} |"
        )
    L.append("")

    if m30:
        L.append(f"> 30 分钟只用于日内节奏与入场参照，**不进三步裁决、不改仓位系数**。"
                 f"当日高/低 {_v(m30['today_high'])} / {_v(m30['today_low'])}，昨收 {_v(m30['prev_close'])}。")
        L.append("")

    if m.get("frozen"):
        L.append(f"> ⚠️ 月线未确认，M 冻结于 {m['last_date']} 收盘口径（月收 {m['close']}），"
                 f"避免未完成 bar 让制度判断反复翻转。")
        L.append("")

    L.append("**月线投票明细**：" + "、".join(m["votes"]) + f" → 合计 {m['score']}")
    L.append("")

    # ---- 二、三步裁决 ----
    L.append("## 二、三步裁决")
    L.append("")
    L.append("> 矩阵只管新开/加仓，不管存量仓——减仓是 exit 的事。")
    L.append("")
    L.append("| 步骤 | 判定 | 依据 | 结论 |")
    L.append("|---|---|---|---|")
    for st in adj["steps"]:
        L.append(f"| {st['step']} | {st['result']} | {st['detail']} | **{st['conclusion']}** |")
    L.append("")

    # ---- 三、仓位与关键价位 ----
    L.append("## 三、仓位系数与关键价位")
    L.append("")
    L.append("```")
    L.append("仓位 = 风险预算 / 止损距离 × W系数 × M乘数 × 透支惩罚")
    L.append(f"     = 风险预算 / {(adj['stop_dist_pct'] or 0):.2f}% × {adj['w_coef']} × {adj['m_mult']} × {adj['overdraft_mult']}")
    L.append(f"     → 仓位系数 {adj['size_coef']}（上限 {adj['cap']}）")
    L.append("```")
    L.append("")
    L.append("| 项目 | 数值 | 说明 |")
    L.append("|---|---|---|")
    L.append(f"| 现价 | {state['price']} | {state['date']} |")
    L.append(f"| 止损锚点 | {_v(adj['stop_anchor']['p'] if adj['stop_anchor'] else None)} | {_v(adj['stop_anchor_src'])} |")
    L.append(f"| **交易止损** | **{_v(adj['stop'])}** | 锚点 − 1×日ATR（{_v(d['atr'])}），距离 {_v(adj['stop_dist_pct'], '%')} |")
    L.append(f"| T1（日线阻力，减半） | {_v(adj['t1'])} | 盈亏比 {_v(adj['rr'])}:1（门槛 {adj['rr_min']}:1）|")
    L.append(f"| T2（周线阻力） | {_v(adj['t2'])} | 中期目标 |")
    L.append(f"| 周线 ATR 距离上限 | {_v(adj['weekly_atr'])} | 止损距离 >1.5× 则判定不可做：**{'是' if adj['too_far'] else '否'}** |")
    L.append(f"| 大周期透支 | {'触发' if adj['overdraft'] else '未触发'} | 周线 Donchian20={_v(w['donchian20'])}（>0.85 且偏离 EMA20 >1.5×周ATR 才触发）|")
    L.append("")

    # ---- 四、关键价位 ----
    L.append("## 四、关键价位（带周期标签）")
    L.append("")
    L.append("> 周期标签解决「日线阻力被周线突破」无法判断的问题：同一价位由多周期共同确认时，权重更高。")
    L.append("")
    L.append("| 价位 | 周期 | 类型 | 说明 |")
    L.append("|---|---|---|---|")
    for x in state["levels"]:
        mark = " ←**≈现价**" if abs(x["p"] - state["price"]) / state["price"] < 0.002 else ""
        L.append(f"| {x['p']}{mark} | {x['tf']} | {x['kind']} | {x['note']} |")
    L.append("")

    # ---- 五、存量仓 ----
    h = state.get("holdings")
    L.append("## 五、存量仓处置")
    L.append("")
    if h:
        L.append("> 存量仓走独立处置矩阵，不与开仓裁决混用——否则会推出「周线转多所以套牢仓继续拿」。")
        L.append("")
        L.append("| 项目 | 数值 |")
        L.append("|---|---|")
        L.append(f"| 持仓 | {h['shares']} 股 @ {h['cost']} |")
        L.append(f"| 现价 / 浮动盈亏 | {h['price']} / **{h['pnl_pct']}%**（{h['pnl_amount']} 元）|")
        L.append(f"| 建议 | **{h['advice']}** |")
        L.append(f"| 理由 | {h['reason']} |")
        if h.get("weekly_support"):
            L.append(f"| 周线/月线结构支撑 | {h['weekly_support']['p']}（{h['weekly_support']['note']}）"
                     f"{' — **已跌破**' if h['broke_weekly_support'] else ' — 未跌破'} |")
        L.append("")
    else:
        L.append("_无持仓记录_")
        L.append("")

    # ---- 六、冲突与提示 ----
    L.append("## 六、冲突与提示")
    L.append("")
    if state["conflicts"]:
        for c in state["conflicts"]:
            L.append(f"- {c}")
    else:
        L.append("- 无冲突")
    L.append("")

    # ---- 七、结论 ----
    L.append("## 七、结论")
    L.append("")
    L.append(f"**{state['action']}**")
    L.append("")
    if adj["size_coef"] <= 0:
        L.append("> 仓位系数为 0：按当前三周期状态，**不开新仓**。这不是看空，而是此刻不值得下注。")
    else:
        L.append(f"> 仓位系数 {adj['size_coef']}：可按标准仓的 {int(adj['size_coef'] * 100)}% 执行。")
    L.append("")
    L.append("---")
    L.append("")
    L.append("*本报告由 scripts/mtf 自动生成。周期职责与阈值定义见 `knowledge/trading_methodology/multi_timeframe/多周期框架.md`。*")

    return "\n".join(L)


def save(state):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, f"{state['date']}-{state['name']}-多周期分析.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(generate(state))
    return path
