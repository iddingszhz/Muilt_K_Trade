#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
daily_check —— 每日确定性检查（WF-1，零 LLM）
用途：
  python3 system/scripts/daily_check.py                # 对持仓标的跑一次检查（读 data.json，不联网）
  python3 system/scripts/daily_check.py --code 002241  # 指定标的（MS1.5 多标的时启用）

职责（research/08 WF-1 / 09 实体 2.5 / 11 断言表）：
  1. 从看板缓存 data.json 取收盘价（唯一价源，不二次拉数）
  2. 重算 pnl 并回写口径（position.pnl + last_refreshed）
  3. 价格触发比对：decision.ladder[]（正则解析价位）+ exit.risk_red_line / structure_stop
  4. 时间档判定：decision.phases[]（T1/E1）复用 execution.phase_states
  5. 数据新鲜度矩阵（口径/自选/mtf_state/data.json/market.json）
  6. 产出 system/data/today/{code}/YYYY-MM-DD.json（Today 页数据源）
  7. 触发命中（HIT）追加 decision.alert_history[]（同日同触发幂等）

写入口声明（09 不变量 4）：本脚本只写
  - system/data/today/{code}/YYYY-MM-DD.json（own 目录）
  - 执行口径.json 的 position.pnl.* / decision.alert_history[]（算术与事件，不动裁决字段）
幂等：同日重跑覆盖同文件；alert_history 按 (date, trigger_id) 去重。
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
from mtf import execution as _exec

TZ_CN = timezone(timedelta(hours=8))
NOW = datetime.now(TZ_CN)

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG = os.path.join(VAULT, "trading", "config", "执行口径.json")

# 新鲜度阈值（research/11 A9）：秒
FRESH_RULES = {
    "执行口径.json": (7, "stale"),
    "data.json(看板行情)": (7, "stale"),
    "mtf_state.json": (3, "stale"),
    "market.json(大盘)": (7, "stale"),
    "自选清单.md": (30, "expired"),
}

# 触发方向语义：跌破=close<level 命中；触及=close<=level；站上=close>level
_DIR_RULES = {
    "跌破": ("below", "PASSED when close < level"),
    "触及": ("below_eq", "PASSED when close <= level"),
    "站上": ("above", "PASSED when close > level"),
}


def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _dump_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _mtime_days(path):
    if not os.path.exists(path):
        return None
    mt = datetime.fromtimestamp(os.path.getmtime(path), tz=TZ_CN)
    return round((NOW - mt).total_seconds() / 86400.0, 1)


def load_price(vault, code, name):  # noqa: D401
    """从看板缓存取唯一价源：snapshot.last_price → kline 末根收盘。"""
    data_path = os.path.join(vault, "dashboard", name, "_build", "data.json")
    if not os.path.exists(data_path):
        raise FileNotFoundError(f"看板缓存不存在：{data_path}（先运行 update.py 重建）")
    d = _load_json(data_path)
    price = (d.get("snapshot") or {}).get("last_price")
    if not price:
        kl = d.get("klines") or []
        price = kl[-1]["c"] if kl else None
    if not price:
        raise ValueError("data.json 中无可用现价")
    as_of = (d.get("bar_state") or {}).get("as_of") or ((d.get("klines") or [{}])[-1].get("t"))
    src = d.get("source", "")
    gen = d.get("generated", "")
    return float(price), as_of, gen, src, data_path


def parse_ladder_triggers(decision, close, atr):
    """正则解析 ladder 触发文本中的价位与方向；解析失败显式标注（不伪造）。"""
    out = []
    for item in decision.get("ladder") or []:
        trig = item.get("trigger", "")
        level, direction, band = None, None, None
        m_band = re.search(r"(\d+\.?\d*)\s*[-–~]\s*(\d+\.?\d*)", trig)
        m_up = re.search(r"站上\s*(\d+\.?\d*)", trig)
        m_dn = re.search(r"(?:跌破|触及)\s*(\d+\.?\d*)", trig)
        if m_band and ("压力带" in trig or "25.04" in trig):
            band = (float(m_band.group(1)), float(m_band.group(2)))
            direction = "band"
            level = band[1]  # 带上沿
        elif m_up:
            level, direction = float(m_up.group(1)), "above"
        elif m_dn:
            key = m_dn.group(0)[:2]
            direction = {"跌破": "below", "触及": "below_eq"}.get(key)
            level = float(m_dn.group(1))
        if direction == "band":
            lo, hi = band
            if lo <= close <= hi:
                state = "IN_BAND"
            elif close < lo:
                state = "WATCH"
            else:
                state = "WATCH"
            out.append({"id": item.get("id"), "kind": "price_band", "level_low": lo,
                        "level_high": hi, "state": state, "action": item.get("action"),
                        "trigger_text": trig})
            continue
        if level is None:
            out.append({"id": item.get("id"), "kind": "price", "level": None,
                        "state": "UNPARSED", "action": item.get("action"),
                        "trigger_text": trig})
            continue
        near_th = (atr or 0) * 1.5
        if direction == "below":
            state = "PASSED" if close < level else ("NEAR" if close - level <= near_th else "WATCH")
        elif direction == "below_eq":
            state = "PASSED" if close <= level else ("NEAR" if close - level <= near_th else "WATCH")
        else:  # above
            state = "PASSED" if close > level else ("NEAR" if level - close <= near_th else "WATCH")
        out.append({"id": item.get("id"), "kind": "price", "level": level,
                    "direction": direction, "state": state,
                    "distance_pct": round((level / close - 1) * 100, 2),
                    "action": item.get("action"), "trigger_text": trig})
    return out


def hard_level_triggers(cfg, close, atr):
    """exit.risk_red_line / structure_stop 两个硬位（结构化字段，优先级最高）。"""
    ex = cfg.get("exit") or {}
    out = []
    near_th = (atr or 0) * 1.5
    for key, direction, label in (("risk_red_line", "below_eq", "风险红线（2% 预算上限）"),
                                  ("structure_stop", "below", "结构止损")):
        lv = ex.get(key)
        if not lv:
            continue
        lv = float(lv)
        if direction == "below_eq":
            state = "PASSED" if close <= lv else ("NEAR" if close - lv <= near_th else "WATCH")
        else:
            state = "PASSED" if close < lv else ("NEAR" if close - lv <= near_th else "WATCH")
        out.append({"id": key, "kind": "price", "level": lv, "direction": direction,
                    "state": state, "distance_pct": round((lv / close - 1) * 100, 2),
                    "action": "清仓或减至亏损可控" if key == "risk_red_line" else "清仓",
                    "trigger_text": label, "priority": "highest"})
    return out


def time_triggers(cfg):
    """T1/E1 时间档：复用 execution.phase_states。"""
    sys.path.insert(0, os.path.join(VAULT, "system", "scripts"))
    from mtf import execution
    out = []
    for ph in execution.phase_states(cfg):
        days = None
        if ph["state"] == "PENDING" and ph.get("hours_left") is not None:
            days = round(ph["hours_left"] / 24.0, 1)
        out.append({"id": ph["id"], "kind": "time", "at": ph["at"],
                    "state": "PASSED" if ph["state"] == "PASSED" else "PENDING",
                    "days_left": days, "action": ph.get("label")})
    return out


def freshness_matrix(vault, code="002241", name="歌尔股份", cfg_path=None):
    paths = {
        "执行口径.json": cfg_path or CONFIG,
        "data.json(看板行情)": os.path.join(vault, "dashboard", name, "_build", "data.json"),
        "mtf_state.json": os.path.join(vault, "system", "data", "kline_cache", code, "mtf_state.json"),
        "market.json(大盘)": os.path.join(vault, "dashboard", "goertek", "_build", "market.json"),
        "自选清单.md": os.path.join(vault, "trading", "config", "自选清单.md"),
    }
    out = {}
    for label, p in paths.items():
        age = _mtime_days(p)
        limit, worst = FRESH_RULES.get(label, (7, "stale"))
        if age is None:
            state = "missing"
        elif age <= limit:
            state = "fresh"
        elif label == "自选清单.md" and age > 30:
            state = "expired"
        else:
            state = "stale" if age <= limit * 3 else "expired"
        out[label] = {"age_days": age, "state": state, "threshold_days": limit}
    return out


def recompute_pnl(cfg, close):
    p = cfg["position"]
    shares, cost = p["shares"], p["cost"]
    principal = (cfg.get("risk") or {}).get("account_principal")
    pnl = {
        "cost_amount": round(shares * cost, 2),
        "market_value": round(shares * close, 2),
        "unrealized_pnl": round(shares * (close - cost), 2),
        "unrealized_pnl_pct": round((close / cost - 1) * 100, 2) if cost else None,
        "breakeven_gain_pct": round((cost / close - 1) * 100, 2) if close else None,
        "position_pct_of_principal": round(shares * close / principal * 100, 2) if principal else None,
        "last_refreshed": NOW.isoformat(timespec="seconds"),
        "price_source": f"data.json 收盘 {close}（daily_check 重算）",
        "note": "成本价仅用于损益计算，禁止作为目标价 / 赔率 / 止损 / 回补条件的决策输入",
    }
    return pnl


def append_alert_history(cfg, today, hit_triggers):
    """PRICE_TRIGGER_HIT 事件追加（同日同触发幂等）。"""
    hist = cfg["decision"].setdefault("alert_history", [])
    seen = {(a.get("date"), a.get("trigger_id")) for a in hist}
    for t in hit_triggers:
        key = (today, t["id"])
        if key in seen:
            continue
        hist.append({"date": today, "at": NOW.isoformat(timespec="seconds"),
                     "trigger_id": t["id"], "event": "PRICE_TRIGGER_HIT",
                     "level": t.get("level"), "close": t.get("close"),
                     "action_text": t.get("action"), "note": "命中待用户确认执行，系统不自动交易"})
        seen.add(key)


def main():
    ap = argparse.ArgumentParser(description="每日确定性检查（触发比对/pnl/新鲜度）")
    ap.add_argument("--code", default=None, help="标的代码，如 002475")
    ap.add_argument("--name", default=None, help="标的名称（缺省从口径/代码解析）")
    ap.add_argument("--dry-run", action="store_true", help="只计算输出，不写 any 文件")
    ap.add_argument("--notify", action="store_true", help="命中/逼近时推送企业微信（需 config/推送配置.json）")
    args = ap.parse_args()

    code = args.code or "002241"
    cfg = _exec.load(code) or {}
    if cfg.get("code") and str(cfg["code"]).split(".")[0] != code:
        cfg = {}
    name = cfg.get("name") or args.name
    if not name:
        from mtf import config as _cfg
        name = _cfg.lookup_built_name(code) or code
    cfg_path = _exec.config_path(code)

    close, as_of, gen, src, data_path = load_price(VAULT, code, name)
    atr = None
    try:
        d = _load_json(data_path)
        atr = ((d.get("zones") or {}).get("atr"))
        atr = float(atr) if atr else None
    except Exception:
        pass

    today = NOW.strftime("%Y-%m-%d")

    triggers = hard_level_triggers(cfg, close, atr) + parse_ladder_triggers(cfg.get("decision") or {}, close, atr)
    for t in triggers:
        t["close"] = close
    triggers += time_triggers(cfg)

    hits = [t for t in triggers if t["kind"] == "price" and t["state"] == "PASSED"]

    pos = (cfg.get("position") or {})
    pnl = recompute_pnl(cfg, close) if pos.get("shares") and pos.get("cost") else {
        "unrealized_pnl": None, "unrealized_pnl_pct": None,
        "note": "该股无持仓口径（trading/config/执行口径_{code}.json 不存在），跳过 pnl",
        "last_refreshed": NOW.isoformat(timespec="seconds")}
    fresh = freshness_matrix(VAULT, code, name, cfg_path)

    # 数据包生成时间距今（页面"是否需要先重建"提示）
    rebuild_age = _mtime_days(data_path)

    result = {
        "date": today, "generated": NOW.isoformat(timespec="seconds"),
        "code": code, "name": name,
        "close": close, "price_as_of": as_of,
        "data_source": src, "data_generated": gen,
        "rebuild_age_days": rebuild_age,
        "atr": atr,
        "triggers": triggers,
        "hit_count": len(hits),
        "alerts": [f"{t['id']} 命中（close {close} vs {t.get('level')}）→ {t.get('action')}" for t in hits],
        "pnl": pnl,
        "freshness": fresh,
        "generator": "daily_check.py（确定性，无 LLM）",
    }

    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    # 写 today json（own 目录）
    out_dir = os.path.join(VAULT, "system", "data", "today", code)
    os.makedirs(out_dir, exist_ok=True)
    _dump_json(os.path.join(out_dir, f"{today}.json"), result)

    # 回写口径：pnl 重算 + alert_history（不动裁决字段）
    if cfg and pos.get("shares") and pos.get("cost"):
        cfg["position"]["pnl"] = pnl
        append_alert_history(cfg, today, hits)
        cfg["updated"] = NOW.isoformat(timespec="seconds")
        _dump_json(cfg_path, cfg)

    # 控制台摘要（成功判据风格，与 rebuild 一致）
    print(f"✓ daily_check {today}：close {close}（{as_of}）")
    for t in triggers:
        mark = {"PASSED": "🔴", "NEAR": "🟡", "PENDING": "⏳", "WATCH": "⚪",
                "IN_BAND": "🟠", "UNPARSED": "⚠"}.get(t["state"], "·")
        if t.get("kind") == "price_band":
            lv = f"{t['level_low']}-{t['level_high']}"
        else:
            lv = t.get("level") if t.get("kind") == "price" else str(t.get("at"))[:10]
        print(f"  {mark} {str(t['id']):<12} {str(lv):<12} {t['state']}")
    if hits:
        print(f"  ⚠ {len(hits)} 个触发位命中，待用户确认执行（已记 alert_history）")
    if args.notify:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from notify import send_summary
        ok, detail = send_summary(result, dry=args.dry_run)
        print(f"  {'✓' if ok else '·'} 推送：{detail}")
    print(f"✓ today → system/data/today/{code}/{today}.json ｜ pnl 已刷新（last_refreshed {pnl['last_refreshed']}）")


if __name__ == "__main__":
    main()
