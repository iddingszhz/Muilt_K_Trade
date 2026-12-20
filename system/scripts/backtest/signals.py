# -*- coding: utf-8 -*-
"""阶段 2 · 信号生成（因果回放）

为什么不用「把指标翻译成回测框架的策略」：那样等于同一套规则写两遍，
两边一定会漂移（本项目已有先例：交易架构.md 里 ADX 18.75 → 19.42 的口径修正）。
这里直接复用 system/strategies/s0*.py 的 build()，只喂 bars[:i+1]，物理上拿不到未来数据。

回放语义：
  第 i 根「新出现」的点 = build(bars[:i+1]) 的点集 减去 build(bars[:i]) 的点集。
  新点出现的日期 i 才是可交易信号日；点的 t 字段可能是更早的摆动日（s04 背离就是这样）。
  基线用 build(bars[:WARMUP]) 预置，否则第一次迭代会把全部历史点当成「今天新出」。

信号只发一次（离散），不做锁存：
  涨跌停导致的「想买买不到 / 想卖卖不掉」由引擎的 pending 重试负责，
  这比在信号层锁存更准确——信号层不知道引擎到底有没有成交。

s01 三个退出变体（用户要求全跑）：
  买入统一：收盘首次进入 Z1 带（本根在带内，上一根在带上沿之上），且当前空仓
  s01_z3   Z3 下沿作**追踪止损**：只上移不下移
           —— 照字面「每日重算 Z3 下沿」时，Z1 取「现价下方最近摆动低点」，
              止损会跟着价格一起下移，价格永远追不上（实测卖出 0 次）；
              固定成入场价则趋势中永不触发、退化成买入持有（实测 1 笔持 7 年、回撤 56%）。
              只上移才是止损该有的行为。
  s01_r4   收盘进入 R4 前高出清带
  s01_ma60 收盘跌破 MA60

产物：system/data/backtest/signals/<id>.csv
  列：date,enter_long,exit_long,strength,point_date,delay_bars,reason

运行：python3 system/scripts/backtest/signals.py
"""

import csv
import importlib.util
import os
import sys
import time

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
STRAT_DIR = os.path.join(VAULT, "system", "strategies")
DATASET = os.path.join(VAULT, "system", "data", "backtest", "dataset", "002241_daily.csv")
OUT_DIR = os.path.join(VAULT, "system", "data", "backtest", "signals")
sys.path.insert(0, os.path.join(VAULT, "system", "scripts"))

WARMUP = 130          # 最长指标（MA60 / MACD26+9 / 60 日窗口）留足预热
S04_DELAY = 3         # s04 摆动点需右侧 3 根确认，延迟必须恰好为 3


# ---------------------------------------------------------------- 数据与加载

def load_bars():
    rows = []
    with open(DATASET, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append({
                "t": r["date"],
                "o": float(r["open"]), "h": float(r["high"]),
                "l": float(r["low"]), "c": float(r["close"]),
                "v": float(r["volume"]),
            })
    return rows


def load_strategy(fn):
    name = "bt_" + fn[:-3]
    path = os.path.join(STRAT_DIR, fn)
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _key(p):
    return (p["t"], p["side"], p.get("kind") or "")


# s06 的实现是唯一来源，本文件只调用，不重写（见 replay_s06）
S06 = load_strategy("s06_s01_rsi_ma200.py")


def _call(mod, bars, i):
    return mod.build(bars[:i + 1], {"mode": "close", "last_date": bars[i]["t"],
                                    "confirmed": True}) or {}


# ---------------------------------------------------------------- 通用回放

def replay(mod, bars, label):
    """返回 (added, retro)。

    added = {bar_index: [新点]}；retro = 已发出的点被追溯改价的次数。

    探针口径：一个点的日期可能早于本根（s04 背离的摆动日在 3 根前），
    这属于正常「迟到的新信息」，不算未来函数。
    真正的未来函数是「同一个点，后来被算成了不同的价格」——
    说明策略用后面的数据重写了历史结论，这种必须为 0。
    """
    idx_of = {b["t"]: i for i, b in enumerate(bars)}
    base = _call(mod, bars, WARMUP - 1)
    prev = {_key(p) for p in (base.get("points") or [])}
    seen = {_key(p): p["price"] for p in (base.get("points") or [])}
    added, retro = {}, 0
    t0 = time.time()

    for i in range(WARMUP, len(bars)):
        r = _call(mod, bars, i)
        cur, fresh = set(), []
        for p in (r.get("points") or []):
            k = _key(p)
            cur.add(k)
            old = seen.get(k)
            if old is not None and abs(old - p["price"]) > 1e-6:
                retro += 1
            seen[k] = p["price"]
            if k not in prev:
                fresh.append(dict(p, delay_bars=i - idx_of.get(p["t"], i)))
        prev = cur
        if fresh:
            added[i] = fresh

    print("    %-20s 回放 %d 根 · 新点 %3d · 追溯改价 %d · %.1fs"
          % (label, len(bars) - WARMUP, sum(len(v) for v in added.values()),
             retro, time.time() - t0))
    return added, retro


# ---------------------------------------------------------------- s01 变体

def replay_s01(bars, variant):
    """s01 不走走 build()，直接调 build_zones —— 三个变体只差退出规则。"""
    s01 = load_strategy("s01_swing_structure.py")
    added = {}
    prev_z1_top = None
    in_pos = False
    stop = None
    t0 = time.time()

    for i in range(WARMUP, len(bars)):
        z = s01.build_zones(bars[:i + 1], "close")
        by_id = {x["id"]: x for x in z["items"]}
        z1, r4, z3 = by_id.get("Z1"), by_id.get("R4"), by_id.get("Z3")
        c = bars[i]["c"]
        fresh = []
        entered = False

        # 买入：首次进入 Z1 带（只在空仓时发，避免持仓期间刷出上百个买点）
        if z1 and z1.get("top") is not None:
            if (not in_pos and z1["bot"] <= c <= z1["top"] and prev_z1_top is not None
                    and bars[i - 1]["c"] > prev_z1_top):
                entered = True
                fresh.append({"t": bars[i]["t"], "side": "buy", "kind": "z1_entry",
                              "strength": 2, "delay_bars": 0,
                              "reason": "收盘 %.2f 首次进入 Z1 带 [%.2f, %.2f]"
                                        % (c, z1["bot"], z1["top"])})
                in_pos = True
                stop = (z3["bot"] if z3 and z3.get("bot") is not None else z1["bot"])
            prev_z1_top = z1["top"]

        # Z3 追踪止损：只上移，不下移。
        # 若按「每日重算 Z3 下沿」而不追踪，支撑会跟着价格一起下移，止损永远打不到
        # （实测卖出 0 次）；若固定成入场价，则趋势里永不触发、退化成买入持有
        # （实测 1 笔持仓 7 年、回撤 56%）。只上移才是止损该有的行为。
        if in_pos and variant == "s01_z3" and z3 and z3.get("bot") is not None:
            stop = max(stop, z3["bot"]) if stop is not None else z3["bot"]

        # 卖出：只在持仓中判定，判完即离场（离散信号）
        if in_pos and not entered:
            hit, why = False, ""
            if variant == "s01_z3":
                if stop is not None and c < stop:
                    hit, why = True, "收盘 %.2f 跌破追踪止损 %.2f" % (c, stop)
            elif variant == "s01_r4":
                if r4 and r4.get("bot") is not None and c >= r4["bot"]:
                    hit, why = True, "收盘 %.2f 进入 R4 出清带 [%.2f, %.2f]" % (
                        c, r4["bot"], r4["top"])
            elif variant == "s01_ma60":
                ma60 = z.get("ma60")
                if ma60 and c < ma60:
                    hit, why = True, "收盘 %.2f 跌破 MA60 %.2f" % (c, ma60)
            if hit:
                fresh.append({"t": bars[i]["t"], "side": "sell", "kind": variant + "_exit",
                              "strength": 2, "delay_bars": 0, "reason": why})
                in_pos, stop = False, None

        if fresh:
            added[i] = fresh

    print("    %-20s 回放 %d 根 · 新点 %3d · %.1fs"
          % (variant, len(bars) - WARMUP, sum(len(v) for v in added.values()),
             time.time() - t0))
    return added


# ---------------------------------------------------------------- s06 变体

# s06 = s01 买入信号 + RSI / MA200 过滤器，实现全在 strategies/s06_s01_rsi_ma200.py。
# 这里只声明要跑哪几组参数，不再复制状态机（复制必然漂移）。
S06_VARIANTS = {
    # 默认：RSI<45（锚定低点）+ z3 追踪止损 —— 实测最稳的一组
    "s06_rsi45": {},
    # 再加 MA200 开仓方向 —— 本票上减分，留作对照
    "s06_rsi45_ma200": {"ma_mode": "ma200"},
    # 叠加 RSI>65 额外止盈 —— 收益低但最不依赖单笔，留作对照
    "s06_rsi65add": {"rsi_exit": "add", "rsi_sell": 65, "hard_atr": 3.0},
}


def replay_s06(bars, params, zones=None, label=""):
    """s06 的信号机返回等长数组，这里转成与其他策略一致的 added 字典。"""
    if zones is None:
        zones = S06.build_zone_cache(bars)
    enter, exitl, reasons = S06.gen(bars, params, zones)
    added = {}
    for i in range(len(bars)):
        pts = []
        if enter[i]:
            pts.append({"t": bars[i]["t"], "side": "buy", "kind": "z1_entry",
                        "strength": 2, "delay_bars": 0, "reason": reasons[i]})
        if exitl[i]:
            pts.append({"t": bars[i]["t"], "side": "sell", "kind": "s06_exit",
                        "strength": 2, "delay_bars": 0, "reason": reasons[i]})
        if pts:
            added[i] = pts
    print("    %-20s 买 %3d / 卖 %3d" % (label or "s06", sum(enter), sum(exitl)))
    return added


# ---------------------------------------------------------------- 落盘

def to_rows(bars, added):
    n = len(bars)
    enter = [0] * n
    exitl = [0] * n
    strength = [0] * n
    pdate = [""] * n
    delay = [""] * n
    reason = [""] * n
    for i, pts in added.items():
        for p in pts:
            col = enter if p["side"] == "buy" else exitl
            col[i] = 1
            strength[i] = max(strength[i], int(p.get("strength") or 1))
            pdate[i], delay[i] = p["t"], p.get("delay_bars", 0)
            reason[i] = p.get("reason", "")
    return enter, exitl, strength, pdate, delay, reason


def write_csv(sid, bars, added):
    os.makedirs(OUT_DIR, exist_ok=True)
    enter, exitl, strength, pdate, delay, reason = to_rows(bars, added)
    path = os.path.join(OUT_DIR, sid + ".csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "enter_long", "exit_long", "strength",
                    "point_date", "delay_bars", "reason"])
        for i, b in enumerate(bars):
            w.writerow([b["t"], enter[i], exitl[i], strength[i],
                        pdate[i], delay[i], reason[i]])
    nb, ns = sum(enter), sum(exitl)
    print("    → %-20s 买 %3d / 卖 %3d" % (sid, nb, ns))
    return path, enter, exitl


# ---------------------------------------------------------------- 校验

def main():
    print("=" * 66)
    print("阶段 2 · 信号生成（因果回放）")
    print("=" * 66)
    bars = load_bars()
    dates = {b["t"] for b in bars}
    print("数据：%d 根 · %s → %s\n" % (len(bars), bars[0]["t"], bars[-1]["t"]))

    mods = {
        "s02_ma_cross": load_strategy("s02_ma_cross.py"),
        "s03_donchian": load_strategy("s03_donchian_break.py"),
        "s04_macd_div": load_strategy("s04_macd_divergence.py"),
        "s05_rsi_rev": load_strategy("s05_rsi_reversion.py"),
    }

    results, retro_total = {}, 0
    print("[s01 三变体]")
    for v in ("s01_z3", "s01_r4", "s01_ma60"):
        results[v] = write_csv(v, bars, replay_s01(bars, v))

    print("\n[s06 RSI/MA200 变体]")
    zc = S06.build_zone_cache(bars)          # 最贵的一步，三个变体共用
    for sid, params in S06_VARIANTS.items():
        results[sid] = write_csv(sid, bars, replay_s06(bars, params, zc, sid))

    print("\n[其余策略]")
    added_map = {}
    for sid, m in mods.items():
        added, retro = replay(m, bars, m.META["name"])
        added_map[sid] = added
        retro_total += retro
        results[sid] = write_csv(sid, bars, added)

    print("\n[校验]")
    ok = True

    print("    ① 未来函数探针    追溯改写合计 %d  %s"
          % (retro_total, "PASS" if retro_total == 0 else "FAIL"))
    ok &= (retro_total == 0)

    bad = [p for pts in added_map["s04_macd_div"].values()
           for p in pts if p.get("delay_bars") != S04_DELAY]
    print("    ② s04 延迟恒为 3  异常 %d 条  %s"
          % (len(bad), "PASS" if not bad else "FAIL"))
    ok &= (not bad)

    n03 = sum(results["s03_donchian"][1])
    s03_ok = 15 <= n03 <= 40
    print("    ③ s03 频次        买点 %d 次，区间 [15,40]  %s"
          % (n03, "PASS" if s03_ok else "FAIL(需排查)"))
    ok &= s03_ok

    miss = 0
    for sid in results:
        for d in _all_dates(OUT_DIR, sid):
            if d not in dates:
                miss += 1
    print("    ④ 日期均属日线序列 越界 %d 条  %s"
          % (miss, "PASS" if miss == 0 else "FAIL"))
    ok &= (miss == 0)

    print("\n信号目录：%s" % OUT_DIR)
    print("总判定：%s" % ("全部 PASS" if ok else "存在 FAIL，先排查再进阶段 3"))
    return 0 if ok else 1


def _all_dates(out_dir, sid):
    p = os.path.join(out_dir, sid + ".csv")
    with open(p, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["enter_long"] == "1" or r["exit_long"] == "1":
                yield r["date"]


if __name__ == "__main__":
    sys.exit(main())
