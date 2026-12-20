"""看板生成：把 payload 渲染成单文件 HTML（无 CDN、双击即开）。

信息架构对应任务书 §8：
  总览 / 个股概率 / 证据解释 / 决策工作台 / 模型实验室 / 复盘
"""
from __future__ import annotations

import html
import os
from datetime import datetime

from . import config as C

E = html.escape


# ---------------- 基础组件 ----------------

def pct(x, nd=1, sign=False):
    if x is None:
        return "—"
    return f"{x * 100:+.{nd}f}%" if sign else f"{x * 100:.{nd}f}%"


def num(x, nd=2):
    if x is None:
        return "—"
    return f"{x:,.{nd}f}"


def cls_dir(x):
    if x is None:
        return "flat"
    return "up" if x > 0 else ("down" if x < 0 else "flat")


def stacked_bar(probs, height=26, show_label=True):
    """三分类概率条：上涨(红) / 横盘(灰) / 下跌(绿)，A 股口径，顺序与图例一致。"""
    d, f, u = probs["down"], probs["flat"], probs["up"]
    segs = [("up", u, "涨"), ("flat", f, "横"), ("down", d, "跌")]
    out = [f'<div class="sbar" style="height:{height}px">']
    for key, v, lab in segs:
        w = max(v * 100, 0.0)
        if w <= 0:
            continue
        txt = f"{v * 100:.0f}%" if w >= 9 else ""
        out.append(f'<div class="sseg {key}" style="width:{w:.3f}%" title="{lab} {v:.3f}">'
                   f'<span>{txt}</span></div>')
    out.append("</div>")
    return "".join(out)


def legend_probs(probs):
    return (f'<div class="plg">'
            f'<span><i class="dotc up"></i>上涨 <b>{probs["up"] * 100:.1f}%</b></span>'
            f'<span><i class="dotc flat"></i>横盘 <b>{probs["flat"] * 100:.1f}%</b></span>'
            f'<span><i class="dotc down"></i>下跌 <b>{probs["down"] * 100:.1f}%</b></span>'
            f'</div>')


def sparkline(series, w=260, h=48, color=None):
    if not series or len(series) < 2:
        return '<div class="muted">无序列</div>'
    vals = [p["c"] for p in series]
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    n = len(vals)
    pts = " ".join(f"{i / (n - 1) * w:.1f},{h - (v - lo) / rng * (h - 4) - 2:.1f}"
                   for i, v in enumerate(vals))
    c = color or ("var(--up)" if vals[-1] >= vals[0] else "var(--down)")
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" preserveAspectRatio="none">'
            f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="1.6" '
            f'stroke-linejoin="round" stroke-linecap="round"/></svg>')


def line_chart(series, w=980, h=220, baseline=None, label=""):
    """概率时间线：series=[{x:date, y:0..1}]。"""
    if not series or len(series) < 2:
        return '<div class="muted">样本不足，暂不绘制</div>'
    ys = [s["y"] for s in series]
    lo, hi = min(ys), max(ys)
    if hi - lo < 0.10:                       # 区间太窄时强制撑开，避免折线贴边
        mid = (hi + lo) / 2
        lo, hi = mid - 0.05, mid + 0.05
    lo = max(0.0, lo - (hi - lo) * 0.15)
    hi = min(1.0, hi + (hi - lo) * 0.15)
    pad_l, pad_b, pad_t = 34, 22, 10
    iw, ih = w - pad_l - 8, h - pad_b - pad_t

    def X(i):
        return pad_l + i / (len(series) - 1) * iw

    def Y(v):
        return pad_t + (1 - (v - lo) / (hi - lo)) * ih

    grid = []
    span = hi - lo
    n_ticks = 4
    for k in range(n_ticks + 1):
        g = lo + span * k / n_ticks
        yy = Y(g)
        grid.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - 8}" y2="{yy:.1f}" '
                    f'stroke="#242424" stroke-width="1"/>')
        grid.append(f'<text x="{pad_l - 6}" y="{yy + 3:.1f}" class="ax" text-anchor="end">'
                    f'{g * 100:.1f}%</text>')
    pts = " ".join(f"{X(i):.1f},{Y(s['y']):.1f}" for i, s in enumerate(series))
    bl = ""
    if baseline is not None and lo <= baseline <= hi:
        yy = Y(baseline)
        bl = (f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - 8}" y2="{yy:.1f}" '
              f'stroke="var(--tx2)" stroke-width="1" stroke-dasharray="4 4"/>')
    ticks = []
    step = max(1, (len(series) - 1) // 5)
    for i in range(0, len(series), step):
        anchor = "start" if i == 0 else ("end" if i >= len(series) - step else "middle")
        ticks.append(f'<text x="{X(i):.1f}" y="{h - 5}" class="ax" text-anchor="{anchor}">'
                     f'{series[i]["x"][5:]}</text>')
    return (f'<svg class="chart" viewBox="0 0 {w} {h}">'
            + "".join(grid) + bl +
            f'<polyline points="{pts}" fill="none" stroke="var(--blue)" stroke-width="1.8"/>'
            + "".join(ticks) +
            f'<text x="{pad_l + 6}" y="{pad_t + 12}" class="ax">{E(label)}</text></svg>')


def reliability_chart(rows, w=460, h=260):
    """校准曲线：预测概率 vs 实际频率，45° 为完美校准。"""
    pad_l, pad_b, pad_t = 40, 44, 14
    iw, ih = w - pad_l - 14, h - pad_b - pad_t

    def X(v):
        return pad_l + v * iw

    def Y(v):
        return pad_t + (1 - v) * ih

    parts = [f'<rect x="{pad_l}" y="{pad_t}" width="{iw}" height="{ih}" '
             f'fill="none" stroke="var(--border)"/>']
    for g in (0, 0.25, 0.5, 0.75, 1.0):
        parts.append(f'<text x="{pad_l - 6}" y="{Y(g) + 3:.1f}" class="ax" '
                     f'text-anchor="end">{g * 100:.0f}%</text>')
        parts.append(f'<text x="{X(g):.1f}" y="{h - 24}" class="ax" '
                     f'text-anchor="middle">{g * 100:.0f}%</text>')
    parts.append(f'<line x1="{X(0)}" y1="{Y(0)}" x2="{X(1)}" y2="{Y(1)}" '
                 f'stroke="var(--tx2)" stroke-dasharray="4 4" stroke-width="1"/>')
    pts = [(r["pred"], r["actual"], r["n"]) for r in rows if r["n"] and r["pred"] is not None]
    if len(pts) > 1:
        poly = " ".join(f"{X(p):.1f},{Y(a):.1f}" for p, a, _ in pts)
        parts.append(f'<polyline points="{poly}" fill="none" stroke="var(--blue)" '
                     f'stroke-width="1.6"/>')
    placed: list[tuple[float, float]] = []
    for p, a, n in pts:
        r = min(6.0, 2.2 + (n / 120) ** 0.5 * 1.4)
        parts.append(f'<circle cx="{X(p):.1f}" cy="{Y(a):.1f}" r="{r:.1f}" '
                     f'fill="var(--purple)" fill-opacity=".55" stroke="var(--purple)"/>')
        lx, ly = X(p), Y(a) - r - 3
        # 相邻点样本数标签互相压盖时跳过，避免叠字（点本身仍可 hover 看 title）
        if any(abs(lx - px) < 26 and abs(ly - py) < 12 for px, py in placed):
            continue
        placed.append((lx, ly))
        parts.append(f'<text x="{lx:.1f}" y="{ly:.1f}" class="ax" '
                     f'text-anchor="middle">{n}</text>')
    parts.append(f'<text x="{pad_l + iw / 2}" y="{h - 4}" class="ax" text-anchor="middle">'
                 f'预测概率 →</text>')
    return f'<svg class="chart" viewBox="0 0 {w} {h}">' + "".join(parts) + "</svg>"


def scen_chart(rows, w=520, h=210):
    """情景效用对比：每个候选行动一组柱（占本金比例）。"""
    if not rows:
        return ""
    keys = ["基准", "悲观", "乐观"]
    pad_l, pad_b, pad_t = 46, 30, 14
    iw, ih = w - pad_l - 10, h - pad_b - pad_t
    vals = [r["scenarios"][k] for r in rows for k in keys]
    lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
    if hi - lo < 1e-9:
        hi = 0.001
    rng = hi - lo
    lo -= rng * 0.08
    hi += rng * 0.08

    def Y(v):
        return pad_t + (1 - (v - lo) / (hi - lo)) * ih

    gw = iw / len(rows)
    bw = gw / (len(keys) + 1.2)
    parts = [f'<line x1="{pad_l}" y1="{Y(0):.1f}" x2="{w - 10}" y2="{Y(0):.1f}" '
             f'stroke="var(--tx2)" stroke-width="1"/>']
    colors = {"基准": "var(--blue)", "悲观": "var(--down)", "乐观": "var(--up)",
              "压力": "var(--warn)"}
    for i, r in enumerate(rows):
        for j, k in enumerate(keys):
            v = r["scenarios"][k]
            x = pad_l + i * gw + bw * (j + 0.35)
            y0, y1 = Y(0), Y(v)
            top, hh = min(y0, y1), max(abs(y1 - y0), 1.2)
            parts.append(
                f'<rect x="{x:.1f}" y="{top:.1f}" width="{bw * 0.82:.1f}" '
                f'height="{hh:.1f}" fill="{colors[k]}" fill-opacity=".85" rx="1.5">'
                f'<title>{E(r["action"])} {k}：{v * 100:+.3f}% 本金</title></rect>')
        parts.append(f'<text x="{pad_l + i * gw + gw / 2:.1f}" y="{h - 10}" class="ax" '
                     f'text-anchor="middle">{E(r["action"])}</text>')
    ticks = [lo, hi]
    if abs(Y(0) - Y(lo)) > 16 and abs(Y(hi) - Y(0)) > 16:
        ticks.insert(1, 0.0)
    for g in ticks:
        parts.append(f'<text x="{pad_l - 6}" y="{Y(g) + 3:.1f}" class="ax" '
                     f'text-anchor="end">{g * 100:.2f}%</text>')
    legend = ('<div class="plg" style="margin:0 0 6px">' + "".join(
        f'<span><i class="dotc" style="background:{colors[k]}"></i>{k}</span>'
        for k in keys) + '<span class="muted">单位：占本金比例，越高越好</span></div>')
    return legend + f'<svg class="chart" viewBox="0 0 {w} {h}">' + "".join(parts) + "</svg>"


def tag(text, kind="flat"):
    return f'<span class="tag {kind}">{E(str(text))}</span>'


# ---------------- 页面片段 ----------------

def page_overview(p):
    syms = [s for s in p["symbols"] if s.get("available")]
    m = p.get("market", {})
    rows = []
    for s in syms:
        h5 = s["horizons"].get("5") or {}
        pr = h5.get("probs") or {}
        base = (h5.get("baseline_m0") or {})
        m2 = (h5.get("probs_by_model") or {}).get("M2") or pr
        delta = (m2.get("up", 0) - base.get("up", 0)) if pr else None
        rows.append(f"""
        <tr>
          <td><b>{E(s['name'])}</b><span class="code">{E(s['code'])}</span></td>
          <td class="num">{num(s['price'])}</td>
          <td class="num {cls_dir(s['chg'])}">{pct(s['chg'], 2, True)}</td>
          <td>{tag(s['state']['trend'], 'blue')} {tag(s['state']['vol'], 'flat')}</td>
          <td class="num up">{pr.get('up', 0) * 100:.1f}%</td>
          <td class="num flat">{pr.get('flat', 0) * 100:.1f}%</td>
          <td class="num down">{pr.get('down', 0) * 100:.1f}%</td>
          <td class="num {cls_dir(delta)}">{pct(delta, 1, True)}</td>
          <td>{tag(h5.get('active_model', '—'), 'blue' if h5.get('active_model') == 'M2' else 'flat')}</td>
          <td class="num">{h5.get('validation', {}).get('n', '—')}</td>
        </tr>""")

    pos_rows = []
    for s in syms:
        pos = s.get("position") or {}
        sh = pos.get("shares") or 0
        if not sh:
            continue
        cost = pos.get("cost") or 0
        mv = sh * s["price"]
        pnl = (s["price"] / cost - 1) * 100 if cost else None
        principal = p["config"]["constraints"]["principal"]
        pos_rows.append(f"""
        <tr><td class="nowrap"><b>{E(s['name'])}</b></td><td class="num">{sh:,}</td>
        <td class="num">{num(cost, 3)}</td><td class="num">{num(s['price'])}</td>
        <td class="num">{num(mv)}</td>
        <td class="num {cls_dir(pnl)}">{pct(pnl / 100 if pnl is not None else None, 2, True)}</td>
        <td class="num">{mv / principal * 100:.1f}%</td>
        <td class="muted small nowrap">{E((pos.get('source') or '').replace('trading/config/', ''))}</td></tr>""")

    q_rows = []
    for code, q in p["quality"].items():
        nm = next((s["name"] for s in p["symbols"] if s["code"] == code), code)
        lvl = {"valid": "pass", "valid_with_warnings": "warn",
               "invalid": "fail"}.get(q.get("status"), "flat")
        issues = "；".join(i["detail"] for i in q.get("issues", [])[:3]) or "无异常"
        q_rows.append(f"""<tr><td>{E(nm)}<span class="code">{E(code)}</span></td>
        <td>{tag(q.get('status', '—'), lvl)}</td>
        <td class="num">{q.get('bars', '—')}</td><td class="num nowrap">{E(str(q.get('first')))}</td>
        <td class="num nowrap">{E(str(q.get('last')))}</td>
        <td class="num">{q.get('lag_days', '—')}</td>
        <td class="muted small">{E(issues)}</td></tr>""")

    mkt = ""
    if m.get("available"):
        mkt = f"""
        <div class="kpi grid5">
          <div class="kv"><span>收盘</span><b class="num">{num(m['close'])}</b></div>
          <div class="kv"><span>1日</span><b class="num {cls_dir(m['chg_1d'])}">{pct(m['chg_1d'], 2, True)}</b></div>
          <div class="kv"><span>5日</span><b class="num {cls_dir(m['chg_5d'])}">{pct(m['chg_5d'], 2, True)}</b></div>
          <div class="kv"><span>20日</span><b class="num {cls_dir(m['chg_20d'])}">{pct(m['chg_20d'], 2, True)}</b></div>
          <div class="kv"><span>60日</span><b class="num {cls_dir(m['chg_60d'])}">{pct(m['chg_60d'], 2, True)}</b></div>
        </div>
        <div class="chartbox">{sparkline(m['series'], 420, 70)}</div>
        <div class="muted small">{E(m['name'])} {E(m['date'])}｜{E(m['meta'].get('source', ''))}｜
        {m.get('bars', '—')} 根日线（{E(str(m.get('first_date', '')))} 起），
        <b>同时作为超额事件定义的基准</b>（按日期精确对齐，缺失不插值）</div>"""
    else:
        mkt = ('<div class="warnbox">大盘指数数据当前不可用（上游接口 5003 / 网络失败）。'
               '按协议不填充虚构数值，个股概率不受影响。</div>')

    deg = sum(1 for s in syms for h in ("1", "5", "10", "20")
              if (s["horizons"].get(h) or {}).get("active_model") == "M0")
    tot = sum(1 for s in syms for h in ("1", "5", "10", "20")
              if (s["horizons"].get(h) or {}).get("available"))
    if deg == 0:
        banner = ('<div class="okbox"><b>模型状态：通过样本外增益门槛</b>'
                  '全部期限口径使用 M2 逻辑回归概率。</div>')
    else:
        banner = (f'<div class="warnbox"><b>模型状态：{deg}/{tot} 个期限口径退回基准率</b>'
                  f'　逻辑回归（M2）在这些期限上没有跑赢无条件历史频率，'
                  f'按预注册规则不进入主口径。这是审计结论，不是故障 —— '
                  f'下方「个股概率」仍完整展示 M0/M1/M2 三套估计与它们的样本外指标。</div>')
    return f"""
    <section>
      <h2>总览 · Market &amp; Portfolio</h2>
      {banner}
      <div class="grid2">
        <div class="card">
          <div class="card-h">大盘状态<span class="muted small">仅环境参考</span></div>
          {mkt}
        </div>
        <div class="card">
          <div class="card-h">持仓风险概览</div>
          <table class="tbl"><thead><tr><th>标的</th><th>股数</th><th>成本</th><th>现价</th>
          <th>市值</th><th>浮动盈亏</th><th>仓位</th><th>来源</th></tr></thead>
          <tbody>{''.join(pos_rows) or '<tr><td colspan="8" class="muted">当前无持仓记录</td></tr>'}</tbody></table>
          <div class="muted small">仓位 = 市值 / 本金 {num(p['config']['constraints']['principal'], 0)}；
          成本价仅用于损益计算，不参与决策。</div>
        </div>
      </div>

      <div class="card">
        <div class="card-h">自选股 5 日概率变化
          <span class="muted small">口径：5 交易日相对上证超额 ±{p['config']['event']['thresholds']['5'] * 100:.1f}% 三分类</span></div>
        <table class="tbl"><thead><tr><th>标的</th><th>价格</th><th>涨跌</th><th>状态</th>
        <th class="up">上涨</th><th class="flat">横盘</th><th class="down">下跌</th>
        <th>M2 vs 基准</th><th>主用模型</th><th>样本</th></tr></thead>
        <tbody>{''.join(rows)}</tbody></table>
      </div>

      <div class="card">
        <div class="card-h">数据质量状态</div>
        <table class="tbl"><thead><tr><th>标的</th><th>状态</th><th>bar 数</th><th>起始</th>
        <th>最新</th><th>滞后(天)</th><th>异常明细</th></tr></thead>
        <tbody>{''.join(q_rows)}</tbody></table>
        <div class="muted small">状态判定：有 error 级异常 → invalid；有 warn → valid_with_warnings。
        缺失数据只标注，不填补。</div>
      </div>
    </section>"""


def page_probability(p):
    syms = [s for s in p["symbols"] if s.get("available")]
    if not syms:
        return "<section><h2>个股概率</h2><div class='warnbox'>无可用标的</div></section>"
    blocks = []
    for idx, s in enumerate(syms):
        cards = []
        for h in ("1", "5", "10", "20"):
            hz = s["horizons"].get(h) or {}
            if not hz.get("available"):
                cards.append(f'<div class="hcard"><div class="hc-h">{h} 日</div>'
                             f'<div class="muted">样本不足</div></div>')
                continue
            pr = hz["probs"]
            base = hz["baseline_m0"]
            v = hz["validation"]
            m2up = (hz.get("probs_by_model") or {}).get("M2", pr)["up"]
            dlt = (m2up - base["up"]) * 100
            unc = hz.get("uncertainty") or {}
            up_iv = (unc.get("interval") or {}).get("up")
            dn_iv = (unc.get("interval") or {}).get("down")
            iv_txt = (f"<span>上涨 95% 区间 {up_iv[0] * 100:.1f}–{up_iv[1] * 100:.1f}%</span>"
                      if up_iv else "")
            low_html = ""
            if unc.get("low_discrimination") and up_iv and dn_iv:
                low_html = (
                    f'<div class="hcwarn">方向区分度不足：上涨 {up_iv[0] * 100:.1f}–'
                    f'{up_iv[1] * 100:.1f}% 与下跌 {dn_iv[0] * 100:.1f}–{dn_iv[1] * 100:.1f}% '
                    f'的 95% 区间重叠，差 {unc.get("spread_pp", 0):+.1f}pp 落在抽样误差内</div>')
            cards.append(f"""
            <div class="hcard">
              <div class="hc-h">{h} 日<span class="muted">超额 ±{hz['threshold'] * 100:.1f}%</span></div>
              {stacked_bar(pr)}
              {legend_probs(pr)}
              <div class="hc-f">
                <span>基准率 {base['up'] * 100:.1f}%</span>
                <span class="{cls_dir(dlt)}" title="M2 逻辑回归概率减去 M0 基准率">M2 {dlt:+.1f}pp</span>
                <span>{tag(hz['active_model'], 'blue' if hz['active_model'] == 'M2' else 'flat')}</span>
              </div>
              <div class="hc-f small muted">
                <span>样本 {v['n']}</span><span>Brier {v['brier']:.4f}</span>
                <span>ECE {v['ece']:.3f}</span>{iv_txt}
              </div>{low_html}
            </div>""")

        # 概率时间线：用最近 OOS 预测近似（来自 model lab 数据不可得，改由 store 提供）
        tl = (s["horizons"].get("5") or {}).get("timeline") or []
        series = [{"x": t["d"], "y": t["p"]} for t in tl]
        base5 = (s["horizons"].get("5") or {}).get("baseline_m0", {}).get("up")
        ev_rows = []
        for e in s["evidence"][:8]:
            ev_rows.append(f"""<tr><td>{E(e['cn'])}<span class="code">{E(e['name'])}</span></td>
            <td class="num">{num(e['value'], 3) if e['value'] is not None else '—'}</td>
            <td class="num">{pct(e['percentile'], 0) if e['percentile'] is not None else '—'}</td>
            <td class="num {cls_dir(e['contribution'])}">{e['contribution']:+.2f}pp</td>
            <td>{tag(e['direction'], 'up' if e['contribution'] > 0 else 'down')}</td></tr>""")
        st = s["state"]
        blocks.append(f"""
        <div class="symblock" data-sym="{E(s['code'])}" {'style="display:none"' if idx else ''}>
          <div class="symhead">
            <div class="symname">{E(s['name'])}<span class="code">{E(s['code'])}</span>
              {tag(s['board'], 'flat')}{tag(s.get('price_basis', '前复权'), 'flat')}</div>
            <div class="sympx">
              <b class="num">{num(s['price'])}</b>
              <span class="num {cls_dir(s['chg'])}">{pct(s['chg'], 2, True)}</span>
              <span class="muted small">成交额 {num(s['amount'] / 1e8, 2)} 亿</span>
            </div>
            <div class="symstate">
              {tag('趋势 ' + st['trend'], 'blue')}{tag('中期 ' + st['long_trend'], 'flat')}
              {tag(st['vol'], 'warn')}{tag(f"RSI {st['rsi']:.0f}" if st['rsi'] else 'RSI —', 'flat')}
              <span class="muted small">数据截止 {E(s['date'])}</span>
            </div>
          </div>
          <div class="hgrid">{''.join(cards)}</div>
          <div class="grid2">
            <div class="card">
              <div class="card-h">概率变化趋势<span class="muted small">最近 {len(series)} 个样本外预测的 5 日上涨概率</span></div>
              {line_chart(series, 700, 200, base5, 'P(上涨)')}
              <div class="muted small">蓝线为 walk-forward 样本外预测，虚线为同期基准率。
              这是回测口径的时间线，不是实盘预测流水。</div>
            </div>
            <div class="card">
              <div class="card-h">先验 → 后验<span class="muted small">同一时点三种估计口径</span></div>
              {prior_posterior(s)}
            </div>
          </div>
          <div class="card">
            <div class="card-h">主要证据（{E(str(s.get('evidence_horizon', '—')))} 日口径，按贡献绝对值排序，M2 线性分解）</div>
            <table class="tbl"><thead><tr><th>证据</th><th>观测值</th><th>历史分位</th>
            <th>对上涨概率的边际效应</th><th>方向</th></tr></thead>
            <tbody>{''.join(ev_rows)}</tbody></table>
            <div class="muted small">边际效应 = 把该特征置为历史均值后，上涨概率变化多少个百分点（pp）。
            这是模型内部归因，不是因果效应；相关性高的特征见「证据解释」页。</div>
          </div>
        </div>""")

    tabs = "".join(
        f'<button class="symtab{" on" if i == 0 else ""}" data-sym="{E(s["code"])}">'
        f'{E(s["name"])}</button>' for i, s in enumerate(syms))
    return f"""
    <section>
      <h2>个股概率 · Probability Dashboard</h2>
      <div class="symtabs">{tabs}</div>
      {''.join(blocks)}
    </section>"""


def prior_posterior(s):
    hz = s["horizons"].get("5") or {}
    if not hz.get("available"):
        return '<div class="muted">无数据</div>'
    pm = hz["probs_by_model"]
    rows = [
        ("M0 无条件基准率", pm["M0"], "全样本历史频率，不含当前状态信息"),
        ("M1 条件历史频率", pm["M1"], f"按趋势×波动分桶（当前桶 {E(str(hz.get('regime', '—')))}）"),
        ("M2 逻辑回归后验", pm["M2"], "12 个特征线性组合 + softmax"),
    ]
    out = []
    for name, pr, note in rows:
        out.append(f"""<div class="pprow">
          <div class="ppname">{E(name)}<span class="muted small">{E(note)}</span></div>
          {stacked_bar(pr, 20)}
          {legend_probs(pr)}
        </div>""")
    unc = hz.get("uncertainty") or {}
    iv = unc.get("interval") or {}
    iv_html = "".join(
        f'<div class="kv"><span>{nm} 95% 区间</span>'
        f'<b>{iv[k][0] * 100:.1f}–{iv[k][1] * 100:.1f}%</b></div>'
        for k, nm in (("up", "上涨"), ("flat", "横盘"), ("down", "下跌")) if k in iv)
    low_html = ""
    if unc.get("low_discrimination") and "up" in iv and "down" in iv:
        edge = (hz.get("validation") or {}).get("edge_status")
        edge_note = ("该组合模型整体有样本外增益（stable_gain），"
                     "但单次方向判断仍落在抽样误差内。"
                     if edge == "stable_gain" else
                     "该组合模型整体亦无显著样本外增益。")
        low_html = (
            f'<div class="warnbox">方向区分度不足：上涨 {iv["up"][0] * 100:.1f}–'
            f'{iv["up"][1] * 100:.1f}% 与下跌 {iv["down"][0] * 100:.1f}–'
            f'{iv["down"][1] * 100:.1f}% 的 95% 区间重叠，差 '
            f'{unc.get("spread_pp", 0):+.1f}pp 落在抽样误差内'
            f'（训练有效样本 n_eff = {unc.get("n_eff_train")}）。{edge_note}</div>')
    out.append(f'<div class="muted small">主用口径：{tag(hz["active_model"], "blue")} '
               f'{E(hz["selection"]["reason"])}</div>')
    if low_html:
        out.append(low_html)
    if iv_html:
        out.append(f'<div class="kpi" style="margin-top:10px">{iv_html}</div>')
        out.append('<div class="muted small">区间由 Dirichlet(κ=100) 后验给出，'
                   '有效样本已按 horizon 折算（标签重叠修正）。区间重叠时不构成方向判断。</div>')
    return "".join(out)


def page_evidence(p):
    syms = [s for s in p["symbols"] if s.get("available")]
    if not syms:
        return "<section><h2>证据解释</h2><div class='warnbox'>无可用标的</div></section>"
    blocks = []
    for i, s in enumerate(syms):
        rows = []
        for e in s["evidence"]:
            rows.append(f"""<tr>
              <td>{E(e['cn'])}<span class="code">{E(e['name'])}</span></td>
              <td class="muted small">{E(e['definition'])}</td>
              <td class="num">{num(e['value'], 4) if e['value'] is not None else '—'}</td>
              <td class="num">{pct(e['percentile'], 0) if e['percentile'] is not None else '—'}</td>
              <td class="num {cls_dir(e['contribution'])}">{e['contribution']:+.2f}pp</td>
              <td>{tag(e['group'], 'flat')}</td>
              <td>{tag(e['direction'], 'up' if e['contribution'] > 0 else 'down')}</td>
              <td class="muted small">{E(e['source'])}</td>
              <td class="num small">{E(e['observed_at'])}</td>
            </tr>""")
        corr = s.get("correlations") or []
        corr_html = "".join(
            f'<li>{E(c["a"])} ↔ {E(c["b"])}：r = {c["r"]:+.3f}（同组特征，'
            f'线性模型下系数会相互抵消，不应重复计权）</li>' for c in corr[:8])
        neg = sum(1 for e in s["evidence"] if e["contribution"] < 0)
        pos = len(s["evidence"]) - neg
        src_note = "" if s.get("evidence_applies_to_active") else (
            f'<div class="warnbox">当前 {E(str(s.get("evidence_horizon")))} 日主用口径为 '
            f'<b>M0 无条件基准率</b>（模型未通过样本外增益门槛）。下方归因来自参考模型 '
            f'<b>M2 逻辑回归</b>，<b>不参与当前概率的计算</b>，仅用于观察各特征的方向与量级；'
            f'不要把这些 pp 数值与上方的概率数值对应起来读。</div>')
        blocks.append(f"""
        <div class="symblock" data-sym="{E(s['code'])}" {'style="display:none"' if i else ''}>
          <div class="card">
            <div class="card-h">{E(s['name'])} · 证据明细
              <span class="muted small">{pos} 条支持上涨 / {neg} 条支持下跌</span></div>
            {src_note}
            <table class="tbl compact"><thead><tr><th>证据</th><th>定义</th><th>观测值</th>
            <th>历史分位</th><th>边际效应</th><th>相关组</th><th>方向</th><th>来源</th>
            <th>数据时间</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
          </div>
          <div class="card">
            <div class="card-h">证据相关性检查<span class="muted small">|r| ≥ 0.8 的特征对</span></div>
            {('<ul class="list">' + corr_html + '</ul>') if corr_html else
             '<div class="muted">未发现 |r| ≥ 0.8 的高度相关特征对</div>'}
            <div class="muted small">这是任务书 §2.1 的强制检查项：高度相关的 RSI/MACD/均线斜率
            若直接塞进朴素贝叶斯会被重复计权。本系统用线性模型（系数联合估计）而非朴素贝叶斯，
            但仍在此披露相关性，供解读时参考。</div>
          </div>
        </div>""")
    tabs = "".join(
        f'<button class="symtab{" on" if i == 0 else ""}" data-sym="{E(s["code"])}">'
        f'{E(s["name"])}</button>' for i, s in enumerate(syms))
    return f"""
    <section>
      <h2>证据解释 · Evidence Explorer</h2>
      <div class="symtabs">{tabs}</div>
      {''.join(blocks)}
    </section>"""


def page_decision(p):
    syms = [s for s in p["symbols"] if s.get("available") and s.get("decision")]
    if not syms:
        return "<section><h2>决策工作台</h2><div class='warnbox'>无可用决策数据</div></section>"
    blocks = []
    for i, s in enumerate(syms):
        d = s["decision"]
        cand_rows = []
        for c in d["candidates"]:
            best = " best" if c["key"] == d["best"] else ""
            cand_rows.append(f"""<tr class="{best.strip()}">
              <td><b>{E(c['action'])}</b>{' <span class="tag blue">最优</span>' if best else ''}</td>
              <td class="num">{c['delta_shares']:+,}</td>
              <td class="num">{num(c['amount'], 0)}</td>
              <td class="num">{num(c['cost'])}</td>
              <td class="num {cls_dir(c['expected_pnl'])}">{num(c['expected_pnl'])}</td>
              <td class="num">{c['utility'] * 100:+.3f}%</td>
              <td class="num {cls_dir(c['scenarios']['悲观'])}">{c['scenarios']['悲观'] * 100:+.3f}%</td>
              <td class="num {cls_dir(c['scenarios']['压力'])}">{c['scenarios']['压力'] * 100:+.2f}%</td>
              <td class="num">{c['minimax_regret'] * 100:.3f}%</td>
              <td class="num">{c['sensitivity']['range'] * 100:+.3f}%</td>
            </tr>""")
        checks = "".join(
            f'<li><span class="tag {"pass" if c["pass"] else "fail"}">'
            f'{"通过" if c["pass"] else "复核"}</span> {E(c["name"])}'
            f'<span class="muted small"> — {E(c["detail"])}</span></li>'
            for c in d["checks"])
        blocks.append(f"""
        <div class="symblock" data-sym="{E(s['code'])}" {'style="display:none"' if i else ''}>
          <div class="grid3">
            <div class="card"><div class="card-h">当前状态</div>
              <div class="kpi col">
                <div class="kv"><span>现价</span><b class="num">{num(d['price'])}</b></div>
                <div class="kv"><span>持仓</span><b class="num">{d['position']['shares']:,} 股</b></div>
                <div class="kv"><span>成本</span><b class="num">{num(d['position']['cost'], 3)}</b></div>
                <div class="kv"><span>浮动盈亏</span><b class="num {cls_dir(d['position']['pnl_pct'])}">
                  {pct(d['position']['pnl_pct'] / 100 if d['position']['pnl_pct'] is not None else None, 2, True)}</b></div>
                <div class="kv"><span>决策期限</span><b class="num">{d['horizon']} 日</b></div>
                <div class="kv"><span>超额期望</span><b class="num {cls_dir(d.get('expected_excess'))}">
                  {pct(d.get('expected_excess'), 2, True)}</b></div>
                <div class="kv"><span>基准期望</span><b class="num {cls_dir(d.get('bench_return'))}">
                  {pct(d.get('bench_return'), 2, True)}</b></div>
                <div class="kv"><span>合计期望</span><b class="num {cls_dir(d['expected_return'])}">
                  {pct(d['expected_return'], 2, True)}</b></div>
              </div>
            </div>
            <div class="card"><div class="card-h">鲁棒性检查</div>
              <ul class="list checks">{checks}</ul>
              <div class="muted small">综合：{tag('通过' if d['robustness_status'] == 'pass' else '需复核',
                'pass' if d['robustness_status'] == 'pass' else 'warn')}</div>
              <div class="lsweep">
                <span class="muted small">风险厌恶 λ 扫描：</span>
                {''.join(f'<span class="lsitem"><b class="num">λ={x["lambda"]}</b>'
                         f' → {E(x["best_cn"])}</span>' for x in d.get('lambda_sweep', []))}
              </div>
            </div>
            <div class="card"><div class="card-h">成本与制度</div>
              <div class="kpi col">
                <div class="kv"><span>往返成本率</span><b class="num">{pct(d['round_trip_cost_pct'], 3)}</b></div>
                <div class="kv"><span>涨跌停</span><b class="num">±{d['constraints']['price_limit'] * 100:.0f}%</b></div>
                <div class="kv"><span>单标的上限</span><b class="num">{d['max_shares']} 股</b></div>
                <div class="kv"><span>T+1</span><b class="num small">当日买入不可卖</b></div>
              </div>
              <div class="muted small">成本 = 佣金万2.5(最低5元) + 过户费万0.1 + 印花税0.05%(卖出) + 滑点5bp/边</div>
            </div>
          </div>
          <div class="card">
            <div class="card-h">候选行动<span class="muted small">效用 = (头寸×期望收益 − 成本 − λ×头寸×σ) / 本金</span></div>
            <table class="tbl"><thead><tr><th>行动</th><th>股数变动</th><th>成交额</th>
            <th>交易成本</th><th>期望损益</th><th>效用(λ={d['lambda_risk']})</th><th>悲观</th><th>压力</th>
            <th>minimax regret</th><th>±5pp 敏感性</th></tr></thead>
            <tbody>{''.join(cand_rows)}</tbody></table>
          </div>
          <div class="grid2">
            <div class="card"><div class="card-h">情景效用对比<span class="muted small">占本金比例</span></div>
              {scen_chart(d['candidates'])}
              <div class="muted small">悲观/乐观 = 上涨概率 ∓15pp 重分配（横盘吸收）。</div>
              <div class="stressline">压力情景（跳空 −9.5%）：
                {''.join(f'<span><b>{E(c["action"])}</b> '
                         f'<span class="num {cls_dir(c["scenarios"]["压力"])}">'
                         f'{c["scenarios"]["压力"] * 100:+.2f}%</span></span>'
                         for c in d['candidates'])}</div>
            </div>
            <div class="card"><div class="card-h">使用到的证据</div>
              <table class="tbl compact"><thead><tr><th>证据</th><th>观测值</th><th>边际效应</th></tr></thead>
              <tbody>{''.join(f'<tr><td>{E(e["name"])}</td><td class="num">{num(e["value"], 3)}</td>'
                              f'<td class="num {cls_dir(e["contribution"])}">{e["contribution"]:+.2f}pp</td></tr>'
                              for e in d.get('evidence_used', []))}</tbody></table>
            </div>
          </div>
          <div class="approve">
            <b>需要用户确认</b>
            <span>系统只提供候选方案与风险边界，<b>不会自动下单</b>。
            概率为统计估计，不是保证；效用比较依赖模型概率与情景设定，
            模型未通过样本外门槛时决策基于基准率。</span>
          </div>
        </div>""")
    tabs = "".join(
        f'<button class="symtab{" on" if i == 0 else ""}" data-sym="{E(s["code"])}">'
        f'{E(s["name"])}</button>' for i, s in enumerate(syms))
    return f"""
    <section>
      <h2>决策工作台 · Decision Workspace</h2>
      <div class="symtabs">{tabs}</div>
      {''.join(blocks)}
    </section>"""


def page_lab(p):
    card = p["model_card"]
    syms = [s for s in p["symbols"] if s.get("available")]
    if not syms:
        return "<section><h2>模型实验室</h2><div class='warnbox'>无可用标的</div></section>"

    feat_rows = "".join(
        f'<tr><td>{E(f["cn"])}<span class="code">{E(f["name"])}</span></td>'
        f'<td>{tag(f["group"], "flat")}</td><td class="muted small">{E(f["definition"])}</td></tr>'
        for f in card["features"])

    metric_rows = []
    for s in syms:
        for h in ("1", "5", "10", "20"):
            hz = s["horizons"].get(h) or {}
            if not hz.get("available"):
                continue
            v = hz["validation"]
            metric_rows.append(f"""<tr>
              <td>{E(s['name'])}</td><td class="num">{h}d</td>
              <td class="num">{v['brier']:.4f}</td>
              <td class="num">{v['brier_base']:.4f}</td>
              <td class="num">{v['brier_regime']:.4f}</td>
              <td class="num {cls_dir(v['brier_base'] - v['brier'])}">
                {(v['brier_base'] - v['brier']) * 1000:+.2f}‰</td>
              <td class="num">{v['logloss']:.4f}</td>
              <td class="num">{v['acc'] * 100:.1f}%</td>
              <td class="num">{v['ece']:.3f}</td>
              <td class="num">{v['n']}</td>
              <td>{tag(v['calibration_status'], 'pass' if v['calibration_status'] == 'verified' else 'warn')}</td>
              <td>{tag(v['edge_status'], 'pass' if v['edge_status'] == 'stable_gain' else 'warn')}</td>
              <td class="num">{v.get('bootstrap_iid', {}).get('p05', 0):+.4f}</td>
              <td class="num">{v.get('bootstrap', {}).get('p05', 0):+.4f}</td>
              <td class="num">{v.get('discrimination', {}).get('spread_abs_mean', 0):.4f}</td>
              <td class="num">{v.get('effective_n', v['n'])}</td>
              <td>{tag(hz['active_model'], 'blue' if hz['active_model'] == 'M2' else 'flat')}</td>
            </tr>""")

    # 校准曲线 + 分年度：用第一个标的的 5 日
    s0 = syms[0]
    hz5 = s0["horizons"].get("5") or {}
    cal = reliability_chart(hz5.get("validation", {}).get("reliability_up", [])) \
        if hz5.get("available") else '<div class="muted">无数据</div>'

    year_rows = []
    for s in syms:
        hz = s["horizons"].get("5") or {}
        for yr, v in (hz.get("validation", {}).get("by_year") or {}).items():
            year_rows.append(f"""<tr><td>{E(s['name'])}</td><td class="num">{yr}</td>
              <td class="num">{v['n']}</td><td class="num">{v['brier']:.4f}</td>
              <td class="num">{v['acc'] * 100:.1f}%</td>
              <td class="num">{v['up_rate'] * 100:.1f}%</td></tr>""")

    regime_rows = []
    for s in syms:
        hz = s["horizons"].get("5") or {}
        for g, v in (hz.get("validation", {}).get("by_regime") or {}).items():
            regime_rows.append(f"""<tr><td>{E(s['name'])}</td><td>{tag(g, 'flat')}</td>
              <td class="num">{v['n']}</td><td class="num">{v['brier']:.4f}</td>
              <td class="num">{v['acc'] * 100:.1f}%</td></tr>""")

    l2_rows = []
    for s in syms:
        hz = s["horizons"].get("5") or {}
        for r in (hz.get("l2_sensitivity") or []):
            cur = bool(r.get("note"))
            l2_cell = f"{r['l2']}" + (' <span class="dimtxt">当前</span>' if cur else "")
            tr_cls = ' class="hl"' if cur else ''
            l2_rows.append(f"""<tr{tr_cls}><td>{E(s['name'])}</td><td class="num">{l2_cell}</td>
              <td class="num">{'%.4f' % r['brier'] if r['brier'] is not None else '—'}</td>
              <td class="num">{'%.3f' % r['ece'] if r['ece'] is not None else '—'}</td>
              <td class="num">{'%.1f%%' % (r['acc'] * 100) if r['acc'] is not None else '—'}</td>
              <td class="num">{r['n'] if r['n'] is not None else '—'}</td></tr>""")

    drift_rows = []
    for s in syms:
        hz = s["horizons"].get("5") or {}
        dr = hz.get("drift") or {}
        if not dr.get("available"):
            continue
        drift_rows.append(f"""<tr><td>{E(s['name'])}</td>
          <td class="num">{dr['p_up_all'] * 100:.1f}%</td>
          <td class="num">{dr['p_up_recent'] * 100:.1f}%</td>
          <td class="num {cls_dir(dr['shift'])}">{dr['shift'] * 100:+.1f}pp</td>
          <td class="num">{dr['acc_all'] * 100:.1f}%</td>
          <td class="num">{dr['acc_recent'] * 100:.1f}%</td>
          <td>{tag('漂移告警' if dr['flag'] else '稳定', 'warn' if dr['flag'] else 'pass')}</td></tr>""")

    return f"""
    <section>
      <h2>模型实验室 · Model Lab</h2>
      <div class="grid2">
        <div class="card"><div class="card-h">模型卡</div>
          <div class="kpi col">
            <div class="kv"><span>模型</span><b class="num">{E(card['model_id'])} v{E(card['version'])}</b></div>
            <div class="kv"><span>类型</span><b class="num small">{E(card['type'])}</b></div>
            <div class="kv"><span>特征版本</span><b class="num">{E(card['feature_version'])}</b></div>
            <div class="kv"><span>代码版本</span><b class="num">{E(card['code_commit'])}</b></div>
            <div class="kv"><span>L2 / lr / epochs</span><b class="num">
              {card['params']['l2']} / {card['params']['learning_rate']} / {card['params']['epochs']}</b></div>
            <div class="kv"><span>最小训练样本</span><b class="num">{card['params']['min_train_samples']}</b></div>
            <div class="kv"><span>重训频率</span><b class="num">每 {card['params']['refit_every']} 根 bar</b></div>
            <div class="kv"><span>随机种子</span><b class="num">{card['params']['seed']}</b></div>
          </div>
          <div class="muted small">{'；'.join(card['notes'])}</div>
        </div>
        <div class="card"><div class="card-h">校准曲线（{E(s0['name'])} · 5 日 · 上涨概率）</div>
          {cal}
          <div class="muted small">横轴预测概率、纵轴实际频率、点大小=样本数。虚线为完美校准。
          ECE = {hz5.get('validation', {}).get('ece', '—')}，
          状态 {tag(hz5.get('validation', {}).get('calibration_status', '—'), 'warn')}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-h">三模型样本外对比<span class="muted small">全部为 walk-forward 样本外，样本数一致</span></div>
        <table class="tbl"><thead><tr><th>标的</th><th>期限</th><th>Brier M2</th>
        <th>Brier M0</th><th>Brier M1</th><th>M2 增益</th><th>LogLoss</th><th>准确率</th>
        <th>ECE</th><th>样本</th><th>校准</th><th>增益判定</th>
        <th title="独立同分布重抽样，低估方差">iid p05</th>
        <th title="circular block bootstrap，块长=horizon，标签重叠修正">块 p05</th>
        <th title="|上涨−下跌| 的均值，衡量区分度而非准确度">区分度</th>
        <th title="n/horizon，标签重叠下的有效独立样本">n_eff</th>
        <th>主用</th></tr></thead>
        <tbody>{''.join(metric_rows)}</tbody></table>
        <div class="muted small">Brier 越低越好。M2 增益为负表示逻辑回归不如基准率 —— 
        这种情况下系统按预注册规则退回 M0，不把"看起来更专业"的模型放进主口径。<br>
        <b>iid p05 vs 块 p05</b>：标签按 horizon 前视生成，相邻样本的预测区间互相重叠，
        有效独立样本只有 n/horizon。iid 重抽样会低估方差、把噪声判成显著；
        块重抽样（块长 = horizon）才是可信口径，系统以「块 p05 &gt; 0」作为升级条件。<br>
        <b>区分度</b>不是越高越好：区分度大而 Brier 差，说明模型在自信地犯错。</div>
      </div>

      <div class="grid2">
        <div class="card"><div class="card-h">L2 正则化敏感性（5 日）</div>
          <table class="tbl compact"><thead><tr><th>标的</th><th>L2</th><th>Brier</th>
          <th>ECE</th><th>准确率</th><th>样本</th></tr></thead><tbody>{''.join(l2_rows)}</tbody></table>
          <div class="muted small">若 Brier 随 L2 增大单调下降并趋近基准率，说明特征几乎没有样本外增量信息，
          而不是"参数没调好"。当前配置 L2 = {card['params']['l2']} 为预先设定值，未按样本外表现挑选。</div>
        </div>
        <div class="card"><div class="card-h">漂移监控（5 日）</div>
          <table class="tbl compact"><thead><tr><th>标的</th><th>全样本 P(涨)</th>
          <th>近 120 日 P(涨)</th><th>位移</th><th>全样本准确率</th><th>近期准确率</th>
          <th>状态</th></tr></thead><tbody>{''.join(drift_rows) or '<tr><td colspan="7" class="muted">样本不足</td></tr>'}</tbody></table>
          <div class="muted small">位移 &gt; 5pp 或准确率下滑 &gt; 8pp 触发告警 → 应降级复核，
          而不是提高仓位。</div>
        </div>
      </div>

      <div class="grid2">
        <div class="card"><div class="card-h">分年度表现（5 日）</div>
          <table class="tbl compact"><thead><tr><th>标的</th><th>年份</th><th>样本</th>
          <th>Brier</th><th>准确率</th><th>实际上涨率</th></tr></thead>
          <tbody>{''.join(year_rows)}</tbody></table>
        </div>
        <div class="card"><div class="card-h">分市场状态表现（5 日）</div>
          <table class="tbl compact"><thead><tr><th>标的</th><th>状态桶</th><th>样本</th>
          <th>Brier</th><th>准确率</th></tr></thead><tbody>{''.join(regime_rows)}</tbody></table>
        </div>
      </div>

      <div class="card"><div class="card-h">特征清单（feat_v1）</div>
        <table class="tbl compact"><thead><tr><th>特征</th><th>相关组</th><th>定义</th></tr></thead>
        <tbody>{feat_rows}</tbody></table>
      </div>
    </section>"""


def page_review(p):
    syms = [s for s in p["symbols"] if s.get("available")]
    live_rows = []
    for s in syms:
        for h in ("1", "5", "10", "20"):
            hz = s["horizons"].get(h) or {}
            if not hz.get("available"):
                continue
            pr = hz["probs"]
            live_rows.append(f"""<tr><td>{E(s['name'])}</td><td class="num">{h}d</td>
              <td class="num">{pr['up'] * 100:.1f}% / {pr['flat'] * 100:.1f}% / {pr['down'] * 100:.1f}%</td>
              <td class="num">{E(hz['prediction_id'])}</td>
              <td class="num small">{E(s['date'])}</td>
              <td>{tag('待到期', 'warn')}</td></tr>""")

    agg = []
    for s in syms:
        for h in ("1", "5", "10", "20"):
            hz = s["horizons"].get(h) or {}
            if not hz.get("available"):
                continue
            v = hz["validation"]
            agg.append(f"""<tr><td>{E(s['name'])}</td><td class="num">{h}d</td>
              <td class="num">{v['n']}</td>
              <td class="num">{v['base_rate']['up'] * 100:.1f}%</td>
              <td class="num">{v['base_rate']['flat'] * 100:.1f}%</td>
              <td class="num">{v['base_rate']['down'] * 100:.1f}%</td>
              <td class="num">{v['brier']:.4f}</td>
              <td class="num">{v['ece']:.3f}</td></tr>""")

    return f"""
    <section>
      <h2>复盘 · Review &amp; Learning</h2>
      <div class="card">
        <div class="card-h">本轮实盘预测（append-only）
          <span class="muted small">共 {p['store']['predictions']} 条预测 / {p['store']['outcomes']} 条结果</span></div>
        <table class="tbl"><thead><tr><th>标的</th><th>期限</th><th>概率（涨/横/跌）</th>
        <th>prediction_id</th><th>数据截止</th><th>状态</th></tr></thead>
        <tbody>{''.join(live_rows)}</tbody></table>
        <div class="muted small">这些预测已写入 data/predictions.jsonl，到期后由 evaluate 追加
        outcome 记录，<b>不覆盖原始预测</b>。当前尚无到期样本，所以状态都是"待到期"。</div>
      </div>

      <div class="card">
        <div class="card-h">样本外实际结果分布<span class="muted small">walk-forward 全样本口径</span></div>
        <table class="tbl"><thead><tr><th>标的</th><th>期限</th><th>样本</th>
        <th>实际上涨率</th><th>实际横盘率</th><th>实际下跌率</th><th>Brier</th><th>ECE</th></tr></thead>
        <tbody>{''.join(agg)}</tbody></table>
        <div class="muted small">「实际上涨率」就是基准率本身 —— 这是判断模型有没有增量的起点：
        若模型给出的概率长期偏离这一列，就说明概率没有意义。</div>
      </div>

      <div class="card">
        <div class="card-h">复盘纪律</div>
        <ul class="list">
          <li>原始预测不可事后覆盖；复盘只能追加 outcome 记录。</li>
          <li>盈利不等于决策正确，亏损也不必然等于决策错误 —— 结果与过程分开记录。</li>
          <li>模型失效时降级或停用，不用"再等几天"合理化。</li>
        </ul>
      </div>
    </section>"""


# ---------------- 样式与外壳 ----------------

CSS = """
:root{
  --bg:#000;--panel:#0A0A0A;--panel2:#111;--border:#1F1F1F;
  --tx:#EDEDED;--tx2:#888;--dim:#6B6B6B;
  --up:#ef5350;--down:#26a69a;--flat:#8a8a8a;
  --warn:#ffb74d;--blue:#42a5f5;--purple:#b39ddb;
  --font:"Geist","PingFang SC","Hiragino Sans GB","Microsoft YaHei",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  --mono:"Geist Mono","SF Mono","JetBrains Mono",Menlo,Consolas,monospace;
}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--tx);font-family:var(--font);font-size:14px;line-height:1.6;
  -webkit-font-smoothing:antialiased}
.wrap{max-width:1280px;margin:0 auto;padding:22px 22px 70px}
header{position:relative;isolation:isolate;padding-bottom:14px}
header::before{content:"";position:absolute;z-index:-1;pointer-events:none;top:-22px;
  left:calc(50% - 50vw);width:100vw;height:190px;
  background:radial-gradient(58% 140% at 10% 0%,rgba(0,112,243,.26),transparent 70%),
    radial-gradient(48% 120% at 52% 6%,rgba(255,0,128,.16),transparent 72%),
    radial-gradient(44% 110% at 88% 0%,rgba(245,166,35,.14),transparent 74%);
  filter:blur(26px)}
h1{font-size:19px;font-weight:600;letter-spacing:-.02em}
h1 small{font-size:12.5px;color:var(--dim);font-weight:400;margin-left:8px}
h2{font-size:15px;font-weight:600;margin:26px 0 12px;letter-spacing:-.01em}
h2:first-child{margin-top:8px}
.hrow{display:flex;justify-content:space-between;align-items:flex-start;gap:14px;flex-wrap:wrap}
.tbar{display:flex;gap:8px;flex:none}
.tbtn{font-family:var(--font);font-size:12px;color:var(--tx2);background:var(--panel);
  border:1px solid var(--border);border-radius:7px;padding:5px 11px;cursor:pointer;
  text-decoration:none;line-height:1.6}
.tbtn:hover{color:var(--tx);border-color:#3a3a3a}
.tbtn:disabled{opacity:.55;cursor:default}
.logbox{display:none;position:fixed;left:16px;right:16px;bottom:16px;max-height:34vh;
  overflow:auto;background:rgba(10,10,10,.96);border:1px solid var(--border);border-radius:10px;
  padding:10px 12px;font-family:var(--mono);font-size:11.5px;color:var(--tx2);
  white-space:pre-wrap;z-index:99;box-shadow:0 8px 30px rgba(0,0,0,.6)}
.subtick{display:flex;gap:14px;flex-wrap:wrap;margin-top:7px;font-size:12.5px;color:var(--dim)}
.subtick b{color:var(--tx);font-family:var(--mono)}
nav{display:flex;gap:4px;flex-wrap:wrap;margin-top:16px;border-bottom:1px solid var(--border);
  padding-bottom:0}
nav button{background:none;border:none;border-bottom:2px solid transparent;color:var(--tx2);
  padding:8px 12px;font-size:13px;cursor:pointer;font-family:var(--font);transition:.16s}
nav button:hover{color:var(--tx)}
nav button.on{color:var(--tx);border-bottom-color:var(--tx)}
.page{display:none}.page.on{display:block;animation:fade .22s ease}
@keyframes fade{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}
.card{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:14px 16px;
  margin-bottom:12px}
.card-h{font-size:13px;font-weight:600;margin-bottom:10px;display:flex;justify-content:space-between;
  align-items:baseline;gap:10px;flex-wrap:wrap}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.grid3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px}
@media(max-width:900px){.grid2,.grid3{grid-template-columns:1fr}}
.muted{color:var(--dim)}
.small{font-size:11.5px}
.mono,.num{font-family:var(--mono);font-variant-numeric:tabular-nums}
.up{color:var(--up)}.down{color:var(--down)}.flat{color:var(--flat)}
.tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.tbl th{text-align:left;color:var(--dim);font-weight:500;padding:6px 8px;
  border-bottom:1px solid var(--border);white-space:nowrap;font-size:11.5px}
.tbl td{padding:7px 8px;border-bottom:1px solid rgba(255,255,255,.045);vertical-align:middle}
.tbl tr:hover td{background:rgba(255,255,255,.022)}
.tbl tr.best td{background:rgba(66,165,245,.07)}
.tbl tr.hl td{background:rgba(66,165,245,.05)}
.dimtxt{color:var(--dim);font-size:10.5px;margin-left:3px}
.tbl.compact td,.tbl.compact th{padding:5px 7px;font-size:12px}
.code{font-family:var(--mono);font-size:10.5px;color:var(--dim);margin-left:6px}
.nowrap{white-space:nowrap}
.tbl td.num{white-space:nowrap}
.tag{display:inline-block;font-family:var(--mono);font-size:10.5px;padding:1px 6px;border-radius:4px;
  border:1px solid transparent;white-space:nowrap}
.tag.flat{color:var(--tx2);background:rgba(255,255,255,.045);border-color:rgba(255,255,255,.09)}
.tag.up{color:var(--up);background:rgba(239,83,80,.10);border-color:rgba(239,83,80,.28)}
.tag.down{color:var(--down);background:rgba(38,166,154,.10);border-color:rgba(38,166,154,.28)}
.tag.blue{color:var(--blue);background:rgba(66,165,245,.10);border-color:rgba(66,165,245,.28)}
.tag.warn{color:var(--warn);background:rgba(255,183,77,.10);border-color:rgba(255,183,77,.28)}
.tag.pass{color:var(--down);background:rgba(38,166,154,.10);border-color:rgba(38,166,154,.28)}
.tag.fail{color:var(--up);background:rgba(239,83,80,.10);border-color:rgba(239,83,80,.28)}
.sbar{display:flex;width:100%;border-radius:5px;overflow:hidden;background:var(--panel2);
  border:1px solid var(--border)}
.sseg{display:flex;align-items:center;justify-content:center;font-family:var(--mono);
  font-size:11px;color:#000;transition:width .5s cubic-bezier(.16,1,.3,1);overflow:hidden}
.sseg.up{background:var(--up)}.sseg.down{background:var(--down)}.sseg.flat{background:#6f6f6f}
.sseg span{color:rgba(0,0,0,.85);font-weight:600;text-shadow:0 1px 0 rgba(255,255,255,.12)}
.plg{display:flex;gap:12px;flex-wrap:wrap;font-size:11.5px;color:var(--tx2);margin-top:6px}
.plg b{font-family:var(--mono);color:var(--tx);margin-left:2px}
.dotc{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:4px}
.dotc.up{background:var(--up)}.dotc.down{background:var(--down)}.dotc.flat{background:#6f6f6f}
.hgrid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:12px}
@media(max-width:900px){.hgrid{grid-template-columns:1fr 1fr}}
.hcard{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:12px}
.hc-h{display:flex;justify-content:space-between;align-items:baseline;font-size:12.5px;
  font-weight:600;margin-bottom:9px}
.hc-h .muted{font-weight:400;font-size:11px}
.hc-f{display:flex;justify-content:space-between;gap:8px;margin-top:7px;font-size:11.5px;
  color:var(--tx2);flex-wrap:wrap}
.hcwarn{margin-top:8px;padding:6px 8px;border-radius:6px;font-size:11px;line-height:1.5;
  border:1px solid rgba(255,183,77,.3);background:rgba(255,183,77,.07);color:var(--warn)}
.symtabs{display:flex;gap:6px;margin-bottom:12px;flex-wrap:wrap}
.symtab{background:var(--panel);border:1px solid var(--border);color:var(--tx2);border-radius:7px;
  padding:5px 12px;font-size:12.5px;cursor:pointer;font-family:var(--font)}
.symtab.on{color:var(--tx);border-color:#3a3a3a;background:var(--panel2)}
.symhead{display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap;
  padding:12px 14px;border:1px solid var(--border);border-radius:10px;background:var(--panel);
  margin-bottom:12px}
.symname{font-size:16px;font-weight:600}
.sympx{display:flex;align-items:baseline;gap:10px}
.sympx b{font-size:22px}
.symstate{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.kpi{display:flex;gap:18px;flex-wrap:wrap}
.kpi.col{flex-direction:column;gap:7px}
.kpi.grid5{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}
.kpi.grid5 .kv{flex-direction:column;gap:1px;min-width:0}
.kpi.grid5 .kv span{font-size:11px}
.kpi.grid5 .kv b{font-size:15px}
.kv{display:flex;justify-content:space-between;gap:14px;font-size:12.5px;min-width:150px}
.kv span{color:var(--dim)}
.kv b{font-family:var(--mono)}
.chartbox{margin:10px 0}
.spark{width:100%;height:70px;display:block}
.chart{width:100%;height:auto;display:block}
.ax{font-family:var(--mono);font-size:9.5px;fill:var(--dim)}
.pprow{margin-bottom:12px}
.ppname{font-size:12.5px;display:flex;justify-content:space-between;gap:10px;margin-bottom:5px}
.list{list-style:none;font-size:12.5px;color:var(--tx2)}
.list li{padding:5px 0;border-bottom:1px solid rgba(255,255,255,.04);line-height:1.5}
.list.checks li{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.warnbox{border:1px solid rgba(255,183,77,.3);background:rgba(255,183,77,.07);color:var(--warn);
  border-radius:9px;padding:11px 14px;font-size:12.5px;margin-bottom:12px}
.okbox{border:1px solid rgba(38,166,154,.3);background:rgba(38,166,154,.07);color:var(--down);
  border-radius:9px;padding:11px 14px;font-size:12.5px;margin-bottom:12px}
.stressline{margin-top:8px;padding-top:8px;border-top:1px solid rgba(255,255,255,.06);
  display:flex;gap:14px;flex-wrap:wrap;font-size:11.5px;color:var(--dim)}
.stressline b{color:var(--tx2);font-weight:500;margin-right:4px}
.lsweep{margin-top:9px;padding-top:9px;border-top:1px solid rgba(255,255,255,.06);
  display:flex;gap:10px;flex-wrap:wrap;align-items:baseline}
.lsitem{font-size:11.5px;color:var(--tx2);background:rgba(255,255,255,.04);
  border:1px solid rgba(255,255,255,.07);border-radius:5px;padding:1px 7px}
.lsitem b{color:var(--tx);margin-right:2px}
.approve{border:1px solid rgba(66,165,245,.3);background:rgba(66,165,245,.06);border-radius:9px;
  padding:11px 14px;font-size:12.5px;display:flex;gap:12px;flex-wrap:wrap}
.approve b{color:var(--blue);white-space:nowrap}
footer{margin-top:34px;padding-top:14px;border-top:1px solid var(--border);color:var(--dim);
  font-size:11.5px;line-height:1.8}
"""

JS = r"""
const BACK_FILE = "../../dashboard/goertek/歌尔股份_5layer.html";
(function(){
  const a = document.getElementById('backLink');
  if (location.protocol === 'file:') { a.href = BACK_FILE; a.textContent = '← 五层看板'; }
  else { a.href = '/'; a.textContent = '← 工作台首页'; }
})();
const logBox = document.getElementById('logBox');
function plog(t){ logBox.style.display='block'; logBox.textContent += t + '\n';
  logBox.scrollTop = logBox.scrollHeight; }
document.getElementById('refreshBtn').onclick = async () => {
  const btn = document.getElementById('refreshBtn');
  const base = location.protocol === 'file:' ? 'http://127.0.0.1:8790' : '';
  btn.disabled = true; btn.textContent = '刷新中…'; logBox.textContent = '';
  plog('请求 ' + (base || '') + '/api/rebuild_prob …');
  if (location.protocol === 'file:')
    plog('（静态页需本机 8790 服务在运行：python3 system/services/dashboard_server.py）');
  try {
    const r = await fetch(base + '/api/rebuild_prob');
    const rd = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
    while (true) {
      const {value, done} = await rd.read();
      if (done) break;
      buf += dec.decode(value, {stream:true});
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const line = buf.slice(0, i).replace(/^data: ?/, ''); buf = buf.slice(i + 2);
        if (line) plog(line);
      }
    }
    plog('── 完成，2 秒后刷新页面');
    setTimeout(() => location.reload(), 2000);
  } catch (e) { plog('✗ 刷新失败：' + e); }
  finally { btn.disabled = false; btn.textContent = '🔄 刷新数据'; }
};
function show(id,push){if(!document.getElementById(id))id='overview';
  document.querySelectorAll('.page').forEach(p=>p.classList.toggle('on',p.id===id));
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('on',b.dataset.page===id));
  if(push!==false){try{history.replaceState(null,'','#'+id);}catch(e){}}
  window.scrollTo({top:0,behavior:'smooth'});}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.page));
if(location.hash)show(location.hash.slice(1),false);
document.querySelectorAll('.symtabs').forEach(box=>{
  box.querySelectorAll('.symtab').forEach(btn=>btn.onclick=()=>{
    const scope=box.parentElement;
    box.querySelectorAll('.symtab').forEach(b=>b.classList.toggle('on',b===btn));
    scope.querySelectorAll('.symblock').forEach(b=>{
      b.style.display=(b.dataset.sym===btn.dataset.sym)?'':'none';});
  });
});
"""

PAGES = [("overview", "总览"), ("probability", "个股概率"), ("evidence", "证据解释"),
         ("decision", "决策工作台"), ("lab", "模型实验室"), ("review", "复盘")]


def build(payload: dict) -> str:
    p = payload
    nav = "".join(f'<button data-page="{k}" class="{"on" if i == 0 else ""}">{v}</button>'
                  for i, (k, v) in enumerate(PAGES))
    body = {
        "overview": page_overview(p),
        "probability": page_probability(p),
        "evidence": page_evidence(p),
        "decision": page_decision(p),
        "lab": page_lab(p),
        "review": page_review(p),
    }
    pages = "".join(
        f'<div class="page{" on" if i == 0 else ""}" id="{k}">{body[k]}</div>'
        for i, (k, _) in enumerate(PAGES))

    syms = [s for s in p["symbols"] if s.get("available")]
    last = syms[0]["date"] if syms else "—"
    degraded = sum(1 for s in syms for h in ("1", "5", "10", "20")
                   if (s["horizons"].get(h) or {}).get("active_model") == "M0")
    total = sum(1 for s in syms for h in ("1", "5", "10", "20")
                if (s["horizons"].get(h) or {}).get("available"))

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股概率决策看板</title>
<style>{CSS}</style></head>
<body><div class="wrap">
<header>
  <div class="hrow">
    <h1>A股概率决策看板<small>v{p['config_version']} · 概率 / 决策 / 鲁棒性</small></h1>
    <div class="tbar">
      <a class="tbtn" id="backLink" href="/">← 工作台首页</a>
      <button class="tbtn" id="refreshBtn" type="button">🔄 刷新数据</button>
    </div>
  </div>
  <div class="subtick">
    <span>生成 <b>{E(p['generated_at'][:19].replace('T', ' '))}</b></span>
    <span>数据截止 <b>{E(str(last))}</b></span>
    <span>标的 <b>{len(syms)}</b> 只</span>
    <span>预测记录 <b>{p['store']['predictions']}</b> 条</span>
    <span>复盘结果 <b>{p['store']['outcomes']}</b> 条</span>
    <span>主用基准率 <b>{degraded}/{total}</b> 口径</span>
  </div>
  <nav>{nav}</nav>
</header>
{pages}
<footer>
  <div><b>边界声明：</b>{E(p['disclaimer'])}</div>
  <div>事件定义：r = 个股 {E(p['config']['event']['price_basis'])}收盘 h 日收益 −
  {E(p['market'].get('name', '上证指数'))}同期收益；
  r &gt; +阈值 记跑赢，r &lt; −阈值 记跑输，其余记持平。阈值按期限：
  {E('、'.join(f"{k}日 ±{v * 100:.1f}%" for k, v in sorted(p['config']['event']['thresholds'].items(), key=lambda x: int(x[0]))))}。
  三分类概率之和恒为 100%。前复权早期出现非正价格的标的改用后复权（收益率等价）。</div>
  <div>数据源：同花顺 hithink-finance REST（与五层看板同源）｜
  模型：{E(p['model_card']['model_id'])} v{p['model_card']['version']}（{E(p['model_card']['code_commit'])}）｜
  参数版本 {E(p['config_version'])}</div>
  <div>本看板不构成投资建议，不自动下单，所有交易决策需用户确认。</div>
</footer>
</div>
<div id="logBox" class="logbox"></div>
<script>{JS}</script></body></html>"""
    out = os.path.join(C.OUTPUT_DIR, "概率决策看板.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc)
    return out
