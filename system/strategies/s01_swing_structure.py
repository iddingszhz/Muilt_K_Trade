# -*- coding: utf-8 -*-
"""
s01 摆动结构（基准策略）—— 吸收原 rebuild.py 的 build_plan_zones()

这是看板五层页「观察区域状态表」与第三层卡片的价位来源，也是策略体系的默认项。
行为与原实现逐行一致（含 0.3% 翻转缓冲、Z3 失效判定、带内叠加标注），
区别只是多返回了一份策略标准输出（points / bands）供策略切换器使用。

买卖点规则：
  买点 = 日线摆动低点（左右各 3 根确认），价格回到该位 ±0.5×ATR 即触发
  卖点 = 日线摆动高点，同理
  买入带 = Z1（现价下方最近摆动低点 ±0.5×ATR）
  卖出带 = R4（60 日最高 ±0.5×ATR）
  离场带 = Z3（Z1 下沿再下 1×ATR，破位预警）
依据：knowledge/trading_methodology/swing_trading/K线形态.md、knowledge/risk_rules/止损策略.md
"""

from mtf import indicators as I

META = {
    "id": "swing_structure",
    "name": "摆动结构（基准）",
    "desc": "摆动高低点 ± 0.5×ATR 构成买卖带；观察区 R1/R2/R3/Z1/Z2/Z3/R4 即此策略产物",
    "timeframe": "daily",
    "color": "#26a69a",
    "order": 1,
    "params": {"lookback": 3, "window": 60, "atr_mult": 0.5, "buf_pct": 0.3},
}

ZONE_BUF = 0.003        # 0.3% 缓冲：收盘贴线时不判翻转，避免角色逐日抖动
ZONE_LB = 3             # 摆动点需左右各 3 根确认
ZONE_WIN = 60           # 与第三页日线结构窗口一致
ZONE_ATR_N = 14


def _role_line(px, level, native):
    """单线位角色：突破缓冲后翻转。native ∈ 压力 / 支撑 / 均线"""
    if level is None:
        return "临界", False
    if px > level * (1 + ZONE_BUF):
        side = "支撑"
    elif px < level * (1 - ZONE_BUF):
        side = "压力"
    else:
        return "临界", False
    return side, (native in ("压力", "支撑") and side != native)


def _role_band(px, top, bot, native):
    """色带角色：站上上沿=支撑带，跌破下沿=压力带，带内=执行区"""
    if px > top * (1 + ZONE_BUF):
        side = "支撑"
    elif px < bot * (1 - ZONE_BUF):
        side = "压力"
    else:
        return "带内", False
    return side, (native in ("压力", "支撑") and side != native)


def build_zones(klines, mode="close"):
    """
    R1/R2/R3/Z1/Z2/Z3/R4 —— 全部按当日 K 线重算，不写死。
    口径：
      R1 近 10 日最高（不含当日）
      R2 SMA20（= BOLL 中轨）      R3 SMA60
      Z1 现价下方最近的摆动低点 ± 0.5×ATR
      Z2 60 日最低（剔除最近 3 根）
      Z3 破位预警带：S1 −1.5ATR ~ S1 −0.5ATR（与 Z1 下沿相接）
      R4 反弹出清带：60 日最高 ± 0.5×ATR
    角色翻转：收盘越过 0.3% 缓冲后，原压力转支撑、原支撑转压力（均线天然跟随，不算翻转）。

    mode：
      "close" 收盘口径 —— 角色用当日收盘判定（15:00 后）
      "live"  盘中口径 —— 角色改用「上一根已收盘 bar」的收盘价判定，现价只决定位置。
    """
    h = [b["h"] for b in klines]
    l = [b["l"] for b in klines]
    c = [b["c"] for b in klines]
    px = c[-1]

    import time as _t
    last_is_today = klines[-1]["t"] == _t.strftime("%Y-%m-%d")
    live = (mode == "live") and last_is_today and len(klines) >= 2
    ref_px = klines[-2]["c"] if live else px          # 角色判定基准
    ref_date = klines[-2]["t"] if live else klines[-1]["t"]
    atr = I.last(I.atr(h, l, c, ZONE_ATR_N)) or 0.0
    ma20 = I.last(I.sma(c, 20))
    ma60 = I.last(I.sma(c, 60))
    hi60, lo60 = max(h[-ZONE_WIN:]), min(l[-ZONE_WIN:])
    lo60_ex = min(l[-(ZONE_WIN + 3):-3]) if len(l) >= ZONE_WIN + 3 else lo60
    hi10 = max(h[-11:-1]) if len(h) >= 11 else hi60

    _, sd = I.structure(h, l, lookback=ZONE_LB, recent=6, window=ZONE_WIN)
    sw_hi = [p for p in (sd.get("highs") or []) if I._valid(p)]
    sw_lo = [p for p in (sd.get("lows") or []) if I._valid(p)]

    r1 = hi10
    r1_hi = [p for p in sw_hi if p > r1]          # 上一档摆动高点，仅作说明
    r1_src = f"近 10 日最高（不含当日）{I.r2(hi10)}"
    if r1_hi:
        r1_src += f"；上方摆动高点 {I.r2(min(r1_hi))} 为下一档"

    sup_lo = [p for p in sw_lo if p < px * (1 - ZONE_BUF)]
    if sup_lo:
        s1, s1_src = max(sup_lo), f"现价下方最近摆动低点 {I.r2(max(sup_lo))}"
    else:
        s1, s1_src = px - atr, f"下方无摆动低点 → ATR 外推 {I.r2(px - atr)}"

    z1_top, z1_bot = s1 + 0.5 * atr, s1 - 0.5 * atr
    z3_top, z3_bot = s1 - 0.5 * atr, s1 - 1.5 * atr
    r4_top, r4_bot = hi60 + 0.5 * atr, hi60 - 0.5 * atr

    z3_valid = z3_bot > lo60_ex * (1 - ZONE_BUF) and z3_bot < z3_top - 0.01

    items = [
        {"id": "R4", "name": "R4 前高出清带", "kind": "band", "native": "压力",
         "top": I.r2(r4_top), "bot": I.r2(r4_bot),
         "basis": f"60 日最高 {I.r2(hi60)} ± 0.5×ATR（{I.r2(atr)}）",
         "invalid": f"站上 {I.r2(r4_top)} → 转支撑；进入带内即执行减仓批次"},
        {"id": "R1", "name": "R1 近期高点", "kind": "line", "native": "压力",
         "price": I.r2(r1), "basis": r1_src,
         "invalid": f"日收盘站上 {I.r2(r1)}（+0.3% 缓冲）→ 转支撑，上方看 R4 带"},
        {"id": "R3", "name": "R3 趋势分水岭", "kind": "line", "native": "均线",
         "price": I.r2(ma60), "basis": f"日线 SMA60（{I.r2(ma60)}），中期格局线",
         "invalid": f"日收盘跌破 {I.r2(ma60)} → 转压力"},
        {"id": "R2", "name": "R2 均线位（SMA20）", "kind": "line", "native": "均线",
         "price": I.r2(ma20), "basis": f"日线 SMA20（{I.r2(ma20)}）= BOLL 中轨",
         "invalid": f"日收盘跌破 {I.r2(ma20)} → 转压力"},
        {"id": "Z1", "name": "Z1 摆动位带", "kind": "band", "native": "支撑",
         "top": I.r2(z1_top), "bot": I.r2(z1_bot),
         "basis": f"{s1_src} ± 0.5×ATR",
         "invalid": f"日收盘跌破 {I.r2(z1_bot)} → 支撑带作废，进入 Z3 预警"},
        {"id": "Z3", "name": "Z3 破位预警带",
         "kind": "band" if z3_valid else "none", "native": "支撑",
         "top": I.r2(z3_top) if z3_valid else None,
         "bot": I.r2(z3_bot) if z3_valid else None,
         "basis": (f"Z1 下沿再下 1×ATR（S1 −1.5ATR ~ S1 −0.5ATR）" if z3_valid
                   else f"现价贴近 60 日低 {I.r2(lo60_ex)}，Z1 下方已无 1×ATR 缓冲 → 预警带失效"),
         "invalid": (f"站稳 {I.r2(z3_top)} 之上 → 预警解除" if z3_valid
                     else f"下一道防线即 Z2 {I.r2(lo60_ex)}")},
        {"id": "Z2", "name": "Z2 生命线", "kind": "line", "native": "支撑",
         "price": I.r2(lo60_ex), "basis": f"60 日最低（剔除最近 3 根）{I.r2(lo60_ex)}",
         "invalid": "盘中跌破且不收回 → 看 18.92（第二目标参考）"},
    ]

    for z in items:
        if z["kind"] == "none":
            z.update({"role": "中性", "flipped": False, "px": I.r2(px),
                      "role_text": "预警带失效", "sort_price": I.r2(z3_top),
                      "group": "现价下方", "color": "rgba(140,143,154,.55)"})
            continue
        if z["kind"] == "band":
            if z["bot"] is not None and z["top"] is not None and z["bot"] > z["top"]:
                z["bot"], z["top"] = z["top"], z["bot"]
            role, flipped = _role_band(ref_px, z["top"], z["bot"], z["native"])
            if z["id"] == "Z3" and role == "支撑":
                role, flipped = "中性", False
        else:
            role, flipped = _role_line(ref_px, z["price"], z["native"])

        z["role"] = role
        z["flipped"] = flipped
        z["px"] = I.r2(px)

        lo = z["bot"] if z["kind"] == "band" else z["price"]
        hi = z["top"] if z["kind"] == "band" else z["price"]
        z["sort_price"] = (z["bot"] + z["top"]) / 2 if z["kind"] == "band" else z["price"]
        z["group"] = "现价上方" if px < lo * (1 - ZONE_BUF) else (
            "现价下方" if px > hi * (1 + ZONE_BUF) else "现价所在")

        if role == "临界":
            z["role_text"] = f"临界（±{ZONE_BUF * 100:.1f}% 缓冲内）"
        elif role == "带内":
            z["role_text"] = "带内（执行区）"
        elif role == "中性":
            z["role_text"] = "预警未触发"
        elif flipped:
            z["role_text"] = f"{role}（原{z['native']}·已翻转）"
        elif z["kind"] == "band":
            z["role_text"] = f"{role}带（{'已站上' if role == '支撑' else '未突破'}）"
        else:
            z["role_text"] = role

        if role == "压力":
            z["color"] = "rgba(239,83,80,0.16)" if z["kind"] == "band" else "rgba(239,83,80,.85)"
        elif role == "支撑":
            z["color"] = "rgba(38,166,154,0.15)" if z["kind"] == "band" else "rgba(38,166,154,.85)"
        elif role == "带内":
            z["color"] = "rgba(255,167,38,0.18)" if z["kind"] == "band" else "rgba(255,167,38,.9)"
        else:
            z["color"] = "rgba(140,143,154,0.14)" if z["kind"] == "band" else "rgba(178,181,190,.7)"

    bands = [z for z in items if z["kind"] == "band"]
    for z in items:
        if z["kind"] != "line":
            continue
        for b in bands:
            if b["bot"] <= z["price"] <= b["top"]:
                z["in_band"] = b["id"]
                z["basis"] += f"（落在 {b['id']} 带内 → {b['id']}+{z['id']} 叠加）"
                break

    items.sort(key=lambda z: z["sort_price"], reverse=True)

    return {
        "available": True,
        "as_of": klines[-1]["t"],
        "px": I.r2(px),
        "mode": "live" if live else "close",
        "ref_px": I.r2(ref_px),
        "ref_date": ref_date,
        "atr": I.r2(atr),
        "ma20": I.r2(ma20),
        "ma60": I.r2(ma60),
        "hi60": I.r2(hi60),
        "lo60": I.r2(lo60),
        "buf_pct": ZONE_BUF * 100,
        "items": items,
    }


def _swing_points(klines, atr):
    """把摆动高低点转成买卖点。状态按现价与该位的相对关系判定。"""
    h = [b["h"] for b in klines]
    l = [b["l"] for b in klines]
    c = [b["c"] for b in klines]
    px = c[-1]
    buf = ZONE_BUF

    pts = []
    n = len(klines)
    lb = ZONE_LB
    # 只取最近 ZONE_WIN 根内的摆动点，且右侧已确认（索引 ≤ n-1-lb）
    for i in range(max(lb, n - ZONE_WIN), n - lb):
        win_h = h[i - lb:i + lb + 1]
        win_l = l[i - lb:i + lb + 1]
        if h[i] == max(win_h):
            p = h[i]
            if px > p * (1 + buf):
                state = "invalid"                     # 已站上 → 压力失效
            elif abs(px - p) <= 0.5 * atr:
                state = "triggered"
            else:
                state = "pending"
            pts.append({"t": klines[i]["t"], "price": I.r2(p), "side": "sell",
                        "kind": "swing_high", "state": state, "strength": 2,
                        "reason": f"日线摆动高点 {I.r2(p)}（左右各 {lb} 根确认）"})
        elif l[i] == min(win_l):
            p = l[i]
            if px < p * (1 - buf):
                state = "invalid"                     # 已跌破 → 支撑失效
            elif abs(px - p) <= 0.5 * atr:
                state = "triggered"
            else:
                state = "pending"
            pts.append({"t": klines[i]["t"], "price": I.r2(p), "side": "buy",
                        "kind": "swing_low", "state": state, "strength": 2,
                        "reason": f"日线摆动低点 {I.r2(p)}（左右各 {lb} 根确认）"})
    return pts


def build(bars, ctx):
    mode = ctx.get("mode") or "close"
    zones = build_zones(bars, mode)
    atr = zones["atr"] or 0.0

    pts = _swing_points(bars, atr)

    bands = []
    for z in zones["items"]:
        if z["kind"] != "band":
            continue
        side = {"Z1": "buy", "R4": "sell", "Z3": "exit"}.get(z["id"], "buy")
        label = {"Z1": "Z1 摆动位买入带", "R4": "R4 前高出清带",
                 "Z3": "Z3 破位预警带"}.get(z["id"], z["name"])
        st = "in" if z["role"] == "带内" else ("broken" if z["role"] == "压力" else "armed")
        bands.append({"id": z["id"], "side": side, "label": label,
                      "top": z["top"], "bot": z["bot"], "state": st,
                      "reason": z["basis"]})

    return {"points": pts, "bands": bands, "zones": zones}
