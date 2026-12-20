# -*- coding: utf-8 -*-
"""
执行口径 — 全项目唯一的持仓 / 止损 / 决策来源

背景（2026-11-02 审查）：
  同一账户在四个地方有四个数字 —— 持仓 800（第一页硬编码）/ 800（持仓清单，第三页）/
  200（agent.json，第二页）；止损 20.35 / 20.22 / 22.03 / 21.85。
  结果是第三页会给出「减半 400 股」这种实际持仓只有 200 股时无法执行的指令。

本模块把「持仓多少、退出价哪个、什么时候必须清」收敛到 trading/config/执行口径.json，
rebuild / state / template 全部只读，不再各自硬编码或各自解析 md。

设计约束：
  1. 只读、无网络、无副作用；文件缺失时返回 available=False 并给出原因，绝不猜数字
  2. 时间状态（窗口内 / 已过期）在这里算一次，其他模块不要自己比时间
  3. 风控合规性（单票仓位、单笔亏损）在这里算，页面直接展示，不再靠人脑记
"""

import os
import json
from datetime import datetime, timezone, timedelta

TZ_CN = timezone(timedelta(hours=8))

VAULT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CONFIG_PATH = os.path.join(VAULT_DIR, "trading", "config", "执行口径.json")


def config_path(code=None):
    """F21b：按 code 解析口径文件。
    - code 与主口径 code 一致（或未指定）→ 主口径 执行口径.json（歌尔兼容入口）
    - 其他 code → trading/config/执行口径_{code}.json（不存在时仍返回主路径，由调用方按
      cfg['code'] 不匹配判定为「该股无口径」，不伪造）"""
    if code:
        c = str(code).split(".")[0]
        if c != "002241":     # 主口径为歌尔；其他标的查独立文件
            p = os.path.join(VAULT_DIR, "trading", "config", f"执行口径_{c}.json")
            if os.path.exists(p):
                return p
    return CONFIG_PATH

DEFAULTS = {
    "exit_threshold": None,
    "new_entry_stop": None,
    "target1": None,
    "lifeline": None,
}


# ---------- 读取 ----------

def load(code=None):
    """读原始 JSON（按 code 解析口径文件）。缺失 / 解析失败返回 None（调用方据此降级，不伪造）。"""
    path = config_path(code)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        # code 匹配守卫：主口径被查询单独标的时视为无口径
        if code and cfg.get("code") and str(cfg["code"]).split(".")[0] != str(code).split(".")[0]:
            return None
        return cfg
    except (json.JSONDecodeError, OSError):
        return None


def _dt(s):
    """解析 ISO8601；失败返回 None"""
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=TZ_CN)


def _hours(a, b):
    if not a or not b:
        return None
    return round((a - b).total_seconds() / 3600.0, 1)


# ---------- 时间状态 ----------

def window_state(cfg, now=None):
    """
    决策执行窗口的状态。四种，互斥：
      NOT_STARTED  窗口未开始
      IN_WINDOW    窗口内（可执行）
      OVERDUE      已过硬截止，但仍在绝对底线内（只剩兜底）
      EXPIRED      全部过期（原计划作废，必须重新决策）
    没有绝对底线时，过 window_end 即 EXPIRED。
    """
    now = now or datetime.now(TZ_CN)
    d = (cfg or {}).get("decision") or {}
    ws, we, ae = _dt(d.get("window_start")), _dt(d.get("window_end")), _dt(d.get("absolute_end"))

    if ws and now < ws:
        return {
            "state": "NOT_STARTED",
            "state_text": f"执行窗口未开始（{ws.strftime('%m-%d %H:%M')} 起）",
            "hours_left": _hours(ws, now),
        }
    if we and now <= we:
        return {
            "state": "IN_WINDOW",
            "state_text": f"执行窗口内，距硬截止 {_hours(we, now)} 小时",
            "hours_left": _hours(we, now),
        }
    if ae and now <= ae:
        return {
            "state": "OVERDUE",
            "state_text": f"已过硬截止（{we.strftime('%m-%d %H:%M') if we else '—'}），"
                          f"仅剩绝对底线至 {ae.strftime('%m-%d %H:%M')}",
            "hours_left": _hours(ae, now),
        }
    return {
        "state": "EXPIRED",
        "state_text": f"执行窗口已全部过期（最后期限 {ae.strftime('%m-%d %H:%M') if ae else (we.strftime('%m-%d %H:%M') if we else '—')}），"
                      f"原计划作废，须重新决策",
        "hours_left": None,
    }


# ---------- 风控合规 ----------

def risk_check(cfg, price=None):
    """
    用本金 / 单票上限 / 单笔亏损上限校验当前口径。

    注意 exit 的语义：`exit.price_floor` 是「卖限价的最低可接受价」，不是止损线。
    所以这里的亏损是「按最差可接受价成交」的亏损，不是「跌到该价才卖」。
    price 给定时额外算按现价清仓的实现亏损。
    """
    cfg = cfg or {}
    p = cfg.get("position") or {}
    r = cfg.get("risk") or {}
    shares = p.get("shares")
    cost = p.get("cost")
    principal = r.get("account_principal")
    cap = r.get("single_stock_cap")
    loss_cap = r.get("single_trade_loss_cap")
    exit_px = ((cfg.get("exit") or {}).get("price_floor")
               if cfg.get("exit") else cfg.get("exit_price_floor"))
    out = {"checks": []}

    if not (shares and cost and principal):
        return out

    pos_value = shares * cost
    pos_pct = pos_value / principal
    out["position_value"] = round(pos_value, 2)
    out["position_pct"] = round(pos_pct * 100, 2)
    out["exit_price_floor"] = exit_px

    if cap:
        ok = pos_pct <= cap + 1e-9
        detail = f"{pos_pct * 100:.2f}% vs 上限 {cap * 100:.0f}%"
        if not ok:
            max_sh = int((cap * principal) / cost // 100 * 100)
            detail += (f" → 超出 {(pos_pct - cap) * 100:.2f}pct；"
                       f"按上限的合规股数约 {max_sh} 股（整百）")
        out["checks"].append({"item": "单票仓位上限", "ok": ok, "detail": detail})
        out["max_shares_by_stock_cap"] = int((cap * principal) / cost // 100 * 100) if not ok else shares

    if exit_px and loss_cap and cost > exit_px:
        loss = (cost - exit_px) * shares
        loss_pct = loss / principal
        ok = loss_pct <= loss_cap + 1e-9
        max_sh = int((loss_cap * principal) / (cost - exit_px) // 100 * 100)
        detail = (f"按下限 {exit_px} 成交亏 {loss:,.2f} 元 = 本金 {loss_pct * 100:.2f}% "
                  f"vs 上限 {loss_cap * 100:.0f}%")
        if ok:
            detail += f"；该预算可承受最多约 {max_sh} 股"
        else:
            detail += (f" → 超出 {(loss_pct - loss_cap) * 100:.2f}pct；"
                       f"2% 预算的合规上限约 {max_sh} 股（整百），或按决策清仓归零")
        out["checks"].append({"item": "单笔亏损预算（按价格下限清仓）", "ok": ok, "detail": detail})
        out["max_shares_by_loss_budget"] = max_sh
        out["loss_at_floor"] = round(-loss, 2)

    if price:
        out["pnl_pct_at_price"] = round((price / cost - 1) * 100, 2)
        out["pnl_amount_at_price"] = round((price - cost) * shares, 2)
        out["loss_at_price"] = round((price - cost) * shares, 2)
        if exit_px:
            out["floor_satisfied"] = bool(price >= exit_px)

    return out


# ---------- 对外摘要（写进 data.json 的那一份） ----------

def phase_states(cfg, now=None):
    """
    逐档判定执行计划的每一档是否已过期。

    为什么需要：整页只用一个「窗口」状态会掩盖分档失效 ——
    11-02 11:28 时窗口仍开（硬截止在 11-03），但「集合竞价 09:25」「09:30–09:45 市价」
    这两档早已过去。只看窗口状态会让人以为还能按竞价价卖。
    """
    now = now or datetime.now(TZ_CN)
    out = []
    for ph in ((cfg or {}).get("decision") or {}).get("phases") or []:
        at = _dt(ph.get("at"))
        if not at:
            continue
        passed = now > at
        out.append({
            "id": ph.get("id"),
            "label": ph.get("label"),
            "at": ph.get("at"),
            "at_text": at.strftime("%m-%d %H:%M"),
            "passed": passed,
            "state": "PASSED" if passed else "PENDING",
            "hours_ago": _hours(now, at) if passed else None,
            "hours_left": None if passed else _hours(at, now),
        })
    return out


def summary(code="002241", now=None, price=None):
    cfg = load(code)
    if not cfg:
        return {
            "available": False,
            "error": f"未找到 {CONFIG_PATH}",
            "hint": "持仓 / 止损 / 决策一律以该文件为准；缺失时看板会拒绝使用任何默认数字。",
        }

    now = now or datetime.now(TZ_CN)
    p = cfg.get("position") or {}
    d = cfg.get("decision") or {}
    r = cfg.get("risk") or {}
    ws = window_state(cfg, now)
    rc = risk_check(cfg, price)
    phs = phase_states(cfg, now)
    next_ph = next((p for p in phs if not p["passed"]), None)

    return {
        "available": True,
        "source": "trading/config/执行口径.json",
        "version": cfg.get("version"),
        "updated": cfg.get("updated"),
        "position": {
            "shares": p.get("shares"),
            "cost": p.get("cost"),
            "status": p.get("status") or "UNKNOWN",
            "status_note": p.get("status_note"),
            "as_of": p.get("as_of"),
            "history": p.get("history") or [],
        },
        "decision": {
            "action": d.get("action"),
            "target_shares": d.get("target_shares"),
            "confidence": d.get("confidence"),
            "decided_at": d.get("decided_at"),
            "status": d.get("status") or "ACTIVE",          # v1.3 生命周期（M3）
            "adopted_at": d.get("adopted_at"),
            "source": d.get("source"),
            "source_run": d.get("source_run"),              # 指向 agent_runs / phase-*（可追溯）
            "window_start": d.get("window_start"),
            "window_end": d.get("window_end"),
            "absolute_end": d.get("absolute_end"),
            "note": d.get("note"),
            "quantity_basis": d.get("quantity_basis"),
            "quantity_note": d.get("quantity_note"),
            "phases": phs,
            "next_phase": next_ph,
            "passed_count": sum(1 for p in phs if p["passed"]),
            "phase_total": len(phs),
            **ws,
        },
        "exit_price_floor": cfg.get("exit_price_floor"),
        "exit": cfg.get("exit") or {},
        "new_entry_stop": cfg.get("new_entry_stop"),
        "new_entry_stop_rule": cfg.get("new_entry_stop_rule"),
        "target1": cfg.get("target1"),
        "lifeline": cfg.get("lifeline"),
        "risk": r,
        "risk_check": rc,
        "superseded": cfg.get("superseded") or [],
        "conflict_note": cfg.get("conflict_note"),
    }


def position(code="002241"):
    """给 state.build_state 用的持仓 dict；额外带决策信息，供存量仓建议判断。"""
    cfg = load(code)
    if not cfg:
        return None
    p = cfg.get("position") or {}
    d = cfg.get("decision") or {}
    shares, cost = p.get("shares"), p.get("cost")
    if not shares or not cost:
        return None
    return {
        "shares": int(shares),
        "cost": float(cost),
        "status": p.get("status"),
        "decision_action": d.get("action"),
        "target_shares": d.get("target_shares"),
        # 兼容两种落位：旧版顶层 exit_price_floor / 现行 exit.price_floor（条件单模式下为 null）
        "exit_price_floor": (cfg.get("exit") or {}).get("price_floor", cfg.get("exit_price_floor")),
        # 仅取规则字段；不要把 price_floor_note（含已作废 21.85 历史数值）带进状态快照
        "stop_rule": ((cfg.get("exit") or {}).get("price_floor_rule")
                      or cfg.get("exit_price_floor_rule") or "")[:80],
    }


if __name__ == "__main__":
    import pprint
    pprint.pprint(summary())
