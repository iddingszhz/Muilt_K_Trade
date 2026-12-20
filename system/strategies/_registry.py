# -*- coding: utf-8 -*-
"""
策略注册表 —— 自动发现同目录 s*.py，统一调度，统一输出。

设计要点（勿随意改）：
  1. 单个策略抛异常只降级该策略，绝不阻断看板构建（与 market.py / m30 同一纪律）
  2. 输出 schema 是前后端唯一契约：points（点）+ bands（带），见 README.md
  3. 策略只回答「在哪买 / 在哪卖」，不回答「能不能做 / 做多大」——
     后者属于五层卡片与 mtf 三步裁决，两者冲突时由前端并列展示，不在此处合并
  4. 未完成 bar 纪律：日线盘中（confirmed=False）最新点只能是 pending，不能是 triggered

新增策略：在 system/strategies/ 下建 sNN_xxx.py，写 META + build(bars, ctx) 即可，无需改本文件。
"""

import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VAULT = os.path.dirname(HERE)          # = system/
# 复用 system/scripts/mtf/indicators.py（sma/ema/atr/dmi/macd/rsi/donchian_pct/swings/structure）
if os.path.join(VAULT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(VAULT, "scripts"))

DEFAULT_ID = "swing_structure"
MAX_POINTS = 30          # 单策略最多回传的点数（图上 markers 太密会糊）
SCHEMA_VERSION = 1


def discover():
    """扫 s*.py，按 META.order 排序。加载失败只打印，不影响其他策略。"""
    mods = []
    for fn in sorted(os.listdir(HERE)):
        if not fn.endswith(".py") or not fn.startswith("s"):
            continue
        if fn.startswith("_"):
            continue
        path = os.path.join(HERE, fn)
        name = "strat_" + fn[:-3]
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
        except Exception as e:                       # noqa: BLE001
            print(f"  ⚠ 策略 {fn} 加载失败，已跳过：{type(e).__name__}: {e}")
            continue
        if not hasattr(m, "META") or not hasattr(m, "build"):
            print(f"  ⚠ 策略 {fn} 缺 META 或 build()，已跳过")
            continue
        mods.append(m)
    mods.sort(key=lambda m: (m.META.get("order", 99), m.META.get("id", "")))
    return mods


def _norm_point(p, confirmed, last_date):
    """点归一化：字段缺省填齐，state 只允许 triggered/pending/invalid。"""
    t = str(p.get("t") or last_date)
    state = p.get("state") or "triggered"
    if not confirmed and t == last_date and state == "triggered":
        state = "pending"                            # 未完成 bar 不得标已触发
    return {
        "t": t,
        "price": round(float(p["price"]), 2),
        "side": p.get("side") if p.get("side") in ("buy", "sell") else "buy",
        "kind": p.get("kind") or "signal",
        "state": state if state in ("triggered", "pending", "invalid") else "triggered",
        "reason": p.get("reason") or "",
        "strength": int(p.get("strength") or 1),
    }


def _norm_band(b, i):
    top = b.get("top")
    bot = b.get("bot")
    if top is None or bot is None:
        return None
    top, bot = round(float(top), 2), round(float(bot), 2)
    if bot > top:
        top, bot = bot, top
    return {
        "id": b.get("id") or f"B{i + 1}",
        "side": b.get("side") if b.get("side") in ("buy", "sell", "exit") else "buy",
        "label": b.get("label") or "策略带",
        "top": top,
        "bot": bot,
        "state": b.get("state") or "armed",          # armed / in / broken
        "reason": b.get("reason") or "",
    }


def _norm(r, meta, ctx):
    confirmed = bool(ctx.get("confirmed"))
    last_date = (ctx.get("last_date") or "")
    pts = [_norm_point(p, confirmed, last_date) for p in (r.get("points") or [])]
    pts.sort(key=lambda x: x["t"])
    pts = pts[-MAX_POINTS:]
    bands = [b for b in (_norm_band(x, i) for i, x in enumerate(r.get("bands") or [])) if b]
    return {
        "id": meta["id"],
        "name": meta.get("name") or meta["id"],
        "desc": meta.get("desc") or "",
        "color": meta.get("color") or "#8b8d97",
        "timeframe": meta.get("timeframe") or "daily",
        "params": meta.get("params") or {},
        "available": True,
        "points": pts,
        "bands": bands,
        "summary": {
            "buy": sum(1 for p in pts if p["side"] == "buy"),
            "sell": sum(1 for p in pts if p["side"] == "sell"),
            "last": pts[-1] if pts else None,
        },
        "conflict": r.get("conflict") or [],
        "zones": r.get("zones"),                     # 仅 s01 提供，供 data.zones 兼容
    }


def _empty(meta, err):
    return {
        "id": meta.get("id", "unknown"), "name": meta.get("name", "未知策略"),
        "desc": meta.get("desc", ""), "color": meta.get("color", "#8b8d97"),
        "timeframe": meta.get("timeframe", "daily"), "params": meta.get("params") or {},
        "available": False, "error": err, "points": [], "bands": [],
        "summary": {"buy": 0, "sell": 0, "last": None}, "conflict": [], "zones": None,
    }


def run_all(bars_by_tf, ctx):
    """
    bars_by_tf: {"daily":[...], "weekly":[...], "monthly":[...]}
    ctx: {code, name, price, atr, ma20, ma60, confirmed, last_date, mode, state}
    返回 {available, schema, default, as_of, confirmed, items:[...]}
    """
    items = []
    for m in discover():
        meta = dict(m.META)
        tf = meta.get("timeframe") or "daily"
        bars = bars_by_tf.get(tf) or []
        if len(bars) < 30:
            items.append(_empty(meta, f"{tf} bar 仅 {len(bars)} 根，不足 30 根"))
            continue
        try:
            r = m.build(bars, ctx) or {}
            items.append(_norm(r, meta, ctx))
        except Exception as e:                       # noqa: BLE001  单策略降级
            print(f"  ⚠ 策略 {meta.get('name', meta.get('id'))} 计算失败，已降级："
                  f"{type(e).__name__}: {e}")
            items.append(_empty(meta, f"{type(e).__name__}: {e}"))

    ok = [x for x in items if x.get("available")]
    default = DEFAULT_ID if any(x["id"] == DEFAULT_ID for x in ok) else (ok[0]["id"] if ok else None)
    return {
        "available": bool(ok),
        "schema": SCHEMA_VERSION,
        "default": default,
        "as_of": ctx.get("last_date"),
        "confirmed": bool(ctx.get("confirmed")),
        "items": items,
    }
