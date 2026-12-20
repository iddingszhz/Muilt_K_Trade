#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
投资系统总入口：更新持仓口径 + 刷新看板

用法：
    python3 update.py                          # 仅刷新数据 + 重建看板（自动判定盘中/收盘口径）
    python3 update.py --持仓 600股@26.50       # 先更新持仓（history 留痕 + 自动备份）→ 再重建看板
    python3 update.py --持仓 600股@26.50 --live    # 强制盘中口径重建
    python3 update.py --持仓 600股@26.50 --close   # 强制收盘口径重建
    python3 update.py --no-fetch               # 离线重建（只用本地缓存）
    python3 update.py --持仓 600股@26.50 --dry-run # 只预览口径变更，不落盘、不重建

    python3 update.py --decision-from-agent [--yes]      # 采纳多 Agent 终裁（agent.json → decision）
    python3 update.py --decision-file 载荷.json [--yes]  # 按自定义载荷更新裁决
    （--yes：跳过交互确认；仅在用户已明确批准该裁决时使用——批准即留痕）

说明：
  - 持仓唯一口径文件：trading/config/执行口径.json（v1.3）
  - --持仓 会：写前自动备份到 archive/backups/ → 更新 position → history 追加留痕 →
    重算纯算术字段（risk_red_line、pnl）；decision / exit.structure_stop 等裁决性字段一律不动。
  - --decision 是裁决的唯一受控写入口（research/08 §4 权限矩阵）：
    校验（L1 结构 + L2 规则）→ diff 预览 → 备份 → 落盘 → 旧裁决转 SUPERSEDED
    （decision_history 留痕）→ 同步计划 md status。pnl / 触发事件由 daily_check.py 维护。
    不带 --yes 时只打印预览并退出（退出码 3），用户复核后加 --yes 重跑。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone, timedelta

TZ_CN = timezone(timedelta(hours=8))

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(ROOT, "trading", "config", "执行口径.json")
BACKUP_DIR = os.path.join(ROOT, "archive", "backups")
REBUILD = os.path.join(ROOT, "dashboard", "goertek", "_build", "rebuild.py")
PROB = os.path.join(ROOT, "probability_dashboard", "run.py")
DATA_JSON = os.path.join(ROOT, "dashboard", "goertek", "_build", "data.json")

POS_RE = re.compile(r"^(\d+)\s*股\s*@(\d+(?:\.\d+)?)$")


# ---------- 持仓解析与校验 ----------

def parse_position(s):
    m = POS_RE.match(s.strip())
    if not m:
        return None
    return int(m.group(1)), float(m.group(2))


def validate(shares, cost):
    errs = []
    if shares <= 0:
        errs.append(f"股数必须为正，当前 {shares}")
    if shares % 100 != 0:
        errs.append(f"股数须为 100 的整数倍（A 股整手），当前 {shares}")
    if cost <= 0:
        errs.append(f"成本价必须为正，当前 {cost}")
    if cost >= 10000:
        errs.append(f"成本价 {cost} 异常（≥10000），请确认格式：N股@价格")
    return errs


# ---------- 口径读写 ----------

def load_config():
    if not os.path.exists(CONFIG):
        sys.exit(f"✗ 找不到口径文件：{CONFIG}")
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        sys.exit(f"✗ 口径文件 JSON 解析失败：{e}\n  绝不伪造数据，请先人工修复该文件。")


def last_price_from_data_json():
    """从看板缓存 data.json 取最近现价，用于重算 pnl；取不到返回 None。"""
    try:
        with open(DATA_JSON, encoding="utf-8") as f:
            d = json.load(f)
        for key_path in (("snapshot", "last_price"), ("kline_page", "last_price")):
            cur = d
            for k in key_path:
                if not isinstance(cur, dict):
                    cur = None
                    break
                cur = cur.get(k)
            if isinstance(cur, (int, float)) and cur > 0:
                return float(cur)
        # 兜底：日线最后一根收盘价
        kl = d.get("klines") or d.get("daily") or []
        if kl and isinstance(kl[-1], dict) and kl[-1].get("c"):
            return float(kl[-1]["c"])
    except Exception:
        pass
    return None


def compute_pnl(shares, cost, price, principal):
    """按现行口径公式重算 pnl（成本价仅用于损益计算，不作决策输入）。"""
    cost_amount = round(shares * cost, 2)
    market_value = round(shares * price, 2)
    unrealized = round(market_value - cost_amount, 2)
    unrealized_pct = round((price / cost - 1) * 100, 2) if cost else None
    breakeven = round((cost / price - 1) * 100, 2) if price else None
    return {
        "cost_amount": cost_amount,
        "market_value": market_value,
        "unrealized_pnl": unrealized,
        "unrealized_pnl_pct": unrealized_pct,
        "breakeven_gain_pct": breakeven,
        "position_pct_of_principal": round(market_value / principal * 100, 2) if principal else None,
        "note": "成本价仅用于损益计算，禁止作为目标价 / 赔率 / 止损 / 回补条件的决策输入（trading/config/持仓清单.md）",
        "price_source": f"看板缓存 data.json 现价 {price}（update.py 重算，随重建刷新）",
    }


def apply_position(shares, cost, dry_run):
    cfg = load_config()
    pos = cfg.get("position") or {}
    old_shares, old_cost = pos.get("shares"), pos.get("cost")
    now = datetime.now(TZ_CN)
    today = now.strftime("%Y-%m-%d")
    iso = now.isoformat(timespec="seconds")

    # 纯算术字段重算
    risk = cfg.get("risk") or {}
    budget = risk.get("loss_budget_total")
    new_red_line = round(cost - budget / shares, 3) if budget and shares else None

    price = last_price_from_data_json()
    new_pnl = compute_pnl(shares, cost, price, risk.get("account_principal")) if price else None

    changes = [
        ("position.shares", old_shares, shares),
        ("position.cost", old_cost, cost),
        ("position.as_of", pos.get("as_of"), iso),
        ("position.status", pos.get("status"), "USER_DECLARED"),
    ]
    if new_red_line is not None:
        changes.append(("exit.risk_red_line", (cfg.get("exit") or {}).get("risk_red_line"), new_red_line))
    if new_pnl:
        changes.append(("position.pnl.unrealized_pnl",
                        (pos.get("pnl") or {}).get("unrealized_pnl"), new_pnl["unrealized_pnl"]))

    print(f"── 口径变更预览（{today}）──")
    for k, old, new in changes:
        print(f"  {k:32s} {str(old):>12s} → {new}")

    if dry_run:
        print("（--dry-run：未落盘，未重建）")
        return

    # 写前自动备份
    os.makedirs(BACKUP_DIR, exist_ok=True)
    bak = os.path.join(BACKUP_DIR, f"执行口径.json.bak_{now.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(CONFIG, bak)
    print(f"  ✓ 已备份：archive/backups/{os.path.basename(bak)}")

    # 更新 position
    pos["shares"] = shares
    pos["cost"] = cost
    pos["as_of"] = iso
    pos["status"] = "USER_DECLARED"
    pos["status_note"] = (
        f"{today} 用户经 update.py --持仓 {shares}股@{cost:g} 命令行声明，"
        f"取代旧口径 {old_shares}股@{old_cost}（{(pos.get('as_of') or '')[:10]}）。"
        f"decision / structure_stop 等裁决性字段未随本次变更改动；如股数变化较大，"
        f"建议走多 Agent 分析流程刷新裁决。"
    )
    if new_pnl:
        pos["pnl"] = new_pnl
    hist = pos.setdefault("history", [])
    hist.append({
        "date": today,
        "shares": shares,
        "cost": cost,
        "note": f"update.py 命令行更新；旧口径 {old_shares}股@{old_cost}（{(pos.get('as_of') or '')[:10]}）superseded",
    })

    # 纯算术字段：风险红线
    if new_red_line is not None:
        ex = cfg.setdefault("exit", {})
        ex["risk_red_line"] = new_red_line
        ex["risk_red_line_rule"] = (
            f"本金 {risk.get('account_principal')} × 单笔亏损 {risk.get('single_trade_loss_cap'):.0%}"
            f" = {budget:,.0f} 元；{shares} 股 → 红线价 = {cost} − {budget:,.0f}/{shares} = {new_red_line}。"
            f"属组合层损益计算（合规），不是由成本价推导的技术止损位或目标价。（{today} update.py 重算）"
        )

    cfg["updated"] = iso
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"  ✓ 口径已更新：trading/config/执行口径.json（history +{len(hist)} 条留痕）")


# ---------- 裁决受控更新（--decision，research/08 M3） ----------

AGENT_JSON = os.path.join(ROOT, "dashboard", "goertek", "_build", "agent.json")
PLAN_DIR = os.path.join(ROOT, "trading", "trade_plans")
VALID_ACTIONS = {"BUY", "SELL", "REDUCE", "HOLD", "ADD"}


def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build_decision_from_agent(now):
    """agent.json（多 Agent 终裁快照）→ decision 载荷草稿。确定性映射，不引入 LLM。"""
    a = _load_json(AGENT_JSON)
    v = a.get("verdict") or {}
    rd = a.get("risk_director") or {}
    dr = a.get("director") or {}
    tr = a.get("trader") or {}
    if v.get("action") not in VALID_ACTIONS:
        sys.exit(f"✗ agent.json verdict.action 非法：{v.get('action')!r}")
    if v["action"] not in {"SELL", "REDUCE"}:
        sys.exit("✗ 当前 --from-agent 映射仅支持 SELL/REDUCE 终裁（BUY/ADD/HOLD 请用 --decision-file 手工载荷）")

    # 目标股数解析：兼容两种口径——百分比（"0%" / "30%"）与绝对股数（"300 股" / 300）
    target = 0
    raw_shares = str(rd.get("shares", "")).strip()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*%", raw_shares)
    if m:
        shares_now = _load_json(CONFIG)["position"]["shares"]
        target = int(round(float(m.group(1)) / 100.0 * shares_now / 100.0)) * 100
    else:
        m2 = re.match(r"^(\d+)\s*股?$", raw_shares)
        if m2:
            target = int(round(int(m2.group(1)) / 100.0)) * 100
        else:
            sys.exit(f"✗ 无法从 risk_director.shares 解析目标股数：{raw_shares!r}"
                     f"（支持「30%」或「300 股」两种口径）")

    pos_now = _load_json(CONFIG)["position"]
    pos_then = (a.get("position_at_analysis") or {})
    mismatch = (pos_then.get("shares") != pos_now.get("shares"))

    basis = (f"{v.get('text','')}\n\n【detail】{v.get('detail','')}\n\n"
             f"【采纳说明】本裁决产生于 {a.get('as_of')}（分析时点持仓 "
             f"{pos_then.get('shares')} 股 @{pos_then.get('cost')}），经用户于 {now} 明确采纳"
             f"（Q1 方案A：多 Agent 裁决仅为决策建议，采纳与否由用户决定）。"
             f"现行持仓 {pos_now.get('shares')} 股 @{pos_now.get('cost')}"
             f"{'，与分析时点不同——股数/比例按现持仓等比调整（agent.json notes.caveat）' if mismatch else ''}。"
             f"裁决窗口自采纳日起 T+3 平移。")

    ladder = []
    for o in (tr.get("orders") or []):
        ladder.append({"id": f"L{len(ladder)+1}", "kind": "execution",
                       "trigger": f"{o.get('time','')}｜{o.get('trigger','')}",
                       "action": f"{o.get('action','')}（{o.get('shares','')}@{o.get('price','')}）"})
    if rd.get("stop"):
        stop_note = (rd.get("stop_note") or "").strip()
        ladder.append({"id": "notice", "kind": "price_notice",
                       "trigger": f"跌破 {rd['stop']}｜{stop_note}" if stop_note else f"跌破 {rd['stop']}",
                       "action": f"{rd['stop']} 为风险主管终裁止损位；触发后的动作与口径以 stop_note 及 H 系列硬约束为准"})
    for rp in (rd.get("remaining_plan") or []):
        ladder.append({"id": f"E{len([x for x in ladder if x['id'].startswith('E')])+1}",
                       "kind": "event", "trigger": rp.get("item", ""), "action": rp.get("detail", "")})

    payload = {
        "action": v["action"],
        "action_cn": f"{v.get('headline','')} —— {v.get('text','')[:120]}",
        "target_shares": target,
        "confidence": v.get("confidence"),
        "decided_at": now,
        "adopted_from": {"analysis_as_of": a.get("as_of"),
                         "source_dir": a.get("source_dir"),
                         "position_at_analysis": pos_then,
                         "position_mismatch": mismatch},
        "source": f"dashboard/goertek/_build/agent.json（{a.get('as_of')} 终裁）· update.py --decision-from-agent 采纳",
        "basis": basis,
        "hard_constraints": [f"{h.get('id')} {h.get('text')}" for h in (dr.get("hard_constraints") or [])],
        "ladder": ladder,
        "event_nodes": [rp.get("item", "") for rp in (rd.get("remaining_plan") or [])],
        "fundamental_falsification": [rp.get("detail", "") for rp in (rd.get("remaining_plan") or [{}])[1:2]],
        "exit_patch": {
            # 止损口径一律以 risk_director.stop + stop_note 为唯一来源，不再硬编码价位
            "notice_line": rd.get("stop"),
            "notice_line_rule": (rd.get("stop_note")
                                 or f"{rd.get('stop')} 为风险主管终裁止损位。"),
            "structure_stop": rd.get("stop"),
            "structure_stop_rule": (rd.get("stop_note")
                                    or f"{rd.get('stop')} 为风险主管终裁结构止损位。"),
        },
        "window": {"end_days": 3, "absolute_days": 7},
        "worst_case_ref": "agent.json worst_case（路径/概率/出口价），不在此复制金额",
    }
    return payload


def validate_decision_payload(p, cfg):
    """L1 结构 + L2 规则校验。返回错误列表（空=通过）。"""
    errs = []
    if p.get("action") not in VALID_ACTIONS:
        errs.append(f"action 非法：{p.get('action')!r}")
    ts = p.get("target_shares")
    if not isinstance(ts, int) or ts < 0:
        errs.append(f"target_shares 非法：{ts!r}")
    elif ts % 100 != 0:
        errs.append(f"target_shares 须为整百：{ts}")
    if p["action"] in {"SELL", "REDUCE"}:
        cur = cfg["position"]["shares"]
        if ts > cur:
            errs.append(f"SELL/REDUCE 目标股数 {ts} 大于现持仓 {cur}")
    if p["action"] == "BUY" and ts <= cur:
        errs.append("BUY 目标股数必须大于现持仓")
    for k in ("decided_at", "basis", "action_cn"):
        if not p.get(k):
            errs.append(f"缺 {k}")
    if not p.get("hard_constraints"):
        errs.append("缺 hard_constraints（硬约束不允许为空）")
    if not p.get("ladder"):
        errs.append("缺 ladder（执行阶梯不允许为空）")
    w = p.get("window") or {}
    if not isinstance(w.get("end_days"), int) or w["end_days"] <= 0:
        errs.append("window.end_days 缺失或非法")
    return errs


def apply_decision(payload, yes, dry_run=False):
    now = datetime.now(TZ_CN)
    iso = now.isoformat(timespec="seconds")
    cfg = _load_json(CONFIG)
    old = cfg.get("decision") or {}
    errs = validate_decision_payload(payload, cfg)
    if errs:
        for e in errs:
            print(f"✗ 校验失败：{e}")
        sys.exit(2)

    wd = payload.get("window") or {}
    window_end = now + timedelta(days=wd.get("end_days", 3))
    absolute_end = now + timedelta(days=wd.get("absolute_days", 7))
    window_end = window_end.replace(hour=15, minute=0, second=0, microsecond=0)
    absolute_end = absolute_end.replace(hour=15, minute=0, second=0, microsecond=0)

    new_decision = {
        "action": payload["action"],
        "action_cn": payload["action_cn"],
        "target_shares": payload["target_shares"],
        "confidence": payload.get("confidence"),
        "decided_at": payload["decided_at"],
        "adopted_at": iso,
        "source": payload.get("source", ""),
        "source_run": payload.get("source_run") or (payload.get("adopted_from") or {}).get("source_dir"),
        "basis": payload["basis"],
        "window_start": iso,
        "window_end": window_end.isoformat(timespec="seconds"),
        "absolute_end": absolute_end.isoformat(timespec="seconds"),
        "window_note": f"窗口自采纳日 {iso[:10]} 起 T+{wd.get('end_days',3)} 平移；硬截止 {window_end:%m-%d %H:%M}，绝对底线 {absolute_end:%m-%d %H:%M}。",
        "quantity_basis": "AGENT_VERDICT_ADOPTED",
        "quantity_note": payload.get("adopted_from", {}).get("source_dir", ""),
        "note": payload.get("action_cn", ""),
        "hard_constraints": payload["hard_constraints"],
        "ladder": payload["ladder"],
        "event_nodes": payload.get("event_nodes") or [],
        "fundamental_falsification": payload.get("fundamental_falsification") or [],
        "user_override": {"at": None, "reason": None},
    }

    changes = [
        ("decision.action", old.get("action"), new_decision["action"]),
        ("decision.target_shares", old.get("target_shares"), new_decision["target_shares"]),
        ("decision.decided_at", old.get("decided_at"), new_decision["decided_at"]),
        ("decision.window_end", old.get("window_end"), new_decision["window_end"]),
        ("decision.confidence", old.get("confidence"), new_decision["confidence"]),
    ]
    print("── 裁决变更预览（--decision）──")
    for k, o, n in changes:
        print(f"  {k:26s} {str(o):>16s} → {str(n)[:60]}")
    print(f"  旧裁决（{old.get('decided_at','?')[:10]} {old.get('action')}）→ SUPERSEDED，快照入 decision_history")
    print(f"  计划 md 同步：现行 Active 计划转 Superseded；新建 {now:%Y-%m-%d} 计划（Active）")

    if dry_run:
        print("（--dry-run：未落盘）")
        return

    if not yes:
        print("\n请复核上方预览；确认执行请追加 --yes 重跑（批准即留痕）。")
        sys.exit(3)

    bak = os.path.join(BACKUP_DIR, f"执行口径.json.bak_{now.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(BACKUP_DIR, exist_ok=True)
    shutil.copy2(CONFIG, bak)
    print(f"  ✓ 已备份：archive/backups/{os.path.basename(bak)}")

    # 旧裁决 → SUPERSEDED，快照入 decision_history
    old_snapshot = dict(old)
    old_snapshot["status"] = "SUPERSEDED"
    old_snapshot["superseded_at"] = iso
    old_snapshot["superseded_reason"] = (f"用户经 update.py --decision 采纳新裁决 "
                                         f"（{new_decision['action']} → {new_decision['target_shares']} 股，"
                                         f"decided_at {new_decision['decided_at'][:10]}）")
    hist = cfg.setdefault("decision_history", [])
    hist.append(old_snapshot)
    old_sh = old.get("status_history") or []
    old_sh.append({"at": iso, "from": old.get("status", "ACTIVE"), "to": "SUPERSEDED",
                   "by": "USER_DECISION_ADOPTED",
                   "note": old_snapshot["superseded_reason"]})
    old_snapshot["status_history"] = old_sh

    # 新裁决落盘
    new_decision["status"] = "ACTIVE"
    new_decision["status_history"] = [{
        "at": iso, "from": "PENDING_APPROVAL", "to": "ACTIVE", "by": "USER_APPROVED",
        "note": "update.py --decision 校验通过 + 用户批准（--yes 即批准留痕）",
    }]
    cfg["decision"] = new_decision

    # exit 增量补丁（只增改白名单字段）
    ex = cfg.setdefault("exit", {})
    ep = payload.get("exit_patch") or {}
    for k in ("notice_line", "notice_line_rule", "structure_stop", "structure_stop_rule"):
        if ep.get(k) is not None:
            ex[k] = ep[k]
    ex["risk_red_line_note"] = ("风险红线为组合层损益计算口径；现行裁决目标仓位 "
                                f"{new_decision['target_shares']} 股，SELL 执行即为风控落地。")

    cfg["updated"] = iso
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"  ✓ 新裁决已落盘：{new_decision['action']} → {new_decision['target_shares']} 股（status ACTIVE）")

    # 计划 md 同步：现行 Active 计划 → Superseded
    for fn in os.listdir(PLAN_DIR):
        if not fn.endswith("交易计划.md"):
            continue
        path = os.path.join(PLAN_DIR, fn)
        text = open(path, encoding="utf-8").read()
        new_text, n = re.subn(r"^status: Active$", "status: Superseded", text, count=1, flags=re.M)
        if n:
            new_text = new_text.replace(
                "migration_note:", "superseded_note: \"2026-11-23 被 --decision 新裁决取代\"\nmigration_note:", 1)
            open(path, "w", encoding="utf-8").write(new_text)
            print(f"  ✓ 计划转 Superseded：{fn}")

    # 新建当日计划（Active，同源留档 S5）
    plan_fn = os.path.join(PLAN_DIR, f"{now:%Y-%m-%d}-{_load_json(CONFIG)['name']}-交易计划.md")
    plan = f"""---
status: Active
version: 1
linked_decision: "{new_decision['decided_at']}"
frozen_section: 正文即计划原貌（执行差异比对基准，事后禁改）
---

# {now:%Y-%m-%d} {_load_json(CONFIG)['name']}（{_load_json(CONFIG)['code']}.SZ）交易计划

**as_of**：{iso}（update.py --decision 受控采纳，非盘前分析流程）
**裁决来源**：{new_decision['source']}
**结论已同步**：执行口径.json decision（ACTIVE）→ 本次重建后看板各页同源读取

## 裁决摘要

| 项 | 值 |
|---|---|
| action | **{new_decision['action']}**（{new_decision['action_cn'][:60]}…） |
| 目标仓位 | **{new_decision['target_shares']} 股**（现持仓 {_load_json(CONFIG)['position']['shares']} 股） |
| 置信度 | {new_decision['confidence']} |
| 执行窗口 | {new_decision['window_start'][:10]} → {new_decision['window_end'][:10]}（{new_decision['window_note']}） |

## 硬约束

""" + "\n".join(f"{i+1}. {h}" for i, h in enumerate(new_decision['hard_constraints'])) + f"""

## 执行阶梯（触发/事件）

""" + "\n".join(f"- **{it['id']}**：{it['trigger']} → {it['action']}" for it in new_decision['ladder']) + f"""

## 采纳与留痕

- 采纳方式：Q1 方案A——多 Agent 终裁仅为决策建议，用户明确采纳；批准即留痕（status_history）
- 旧裁决（{old.get('decided_at','')[:10]} {old.get('action')}）已转 SUPERSEDED，快照见 执行口径.json decision_history[-1]
- 触发命中事件：decision.alert_history（daily_check 维护，同日幂等）
- 复盘：本计划到期/失效/执行完 → 结算流 WF-3 → decision_ledger.md（append-only）
"""
    with open(plan_fn, "w", encoding="utf-8") as f:
        f.write(plan)
    print(f"  ✓ 计划同源留档：{os.path.relpath(plan_fn, ROOT)}")
    print("\n后续：python3 update.py（重建看板，各页读取新裁决）→ python3 system/scripts/daily_check.py（刷新触发比对）")


# ---------- 重建看板 ----------

def rebuild(flags):
    print("\n── 重建看板（旧入口：cd dashboard/goertek && python3 _build/rebuild.py）──")
    r = subprocess.run([sys.executable, REBUILD, *flags], cwd=ROOT)
    return r.returncode


def rebuild_probability(offline: bool = False) -> int:
    """重建概率决策看板。失败只告警，不影响五层看板的退出码与产物。"""
    print("\n── 重建概率决策看板（probability_dashboard/run.py）──")
    if not os.path.exists(PROB):
        print("⚠ 未找到 probability_dashboard/run.py，跳过概率看板")
        return 0
    cmd = [sys.executable, PROB]
    if offline:
        cmd.append("--offline")
    try:
        r = subprocess.run(cmd, cwd=ROOT)
    except Exception as e:                              # noqa: BLE001
        print(f"⚠ 概率看板重建异常（不影响五层看板）：{e}")
        return 1
    if r.returncode != 0:
        print("⚠ 概率看板重建失败（不影响五层看板），详见上方日志")
    return r.returncode


def main():
    ap = argparse.ArgumentParser(description="投资系统总入口：更新持仓 + 更新裁决 + 重建看板")
    g2 = ap.add_mutually_exclusive_group()
    g2.add_argument("--持仓", dest="position", metavar="N股@价格",
                    help="更新持仓，如 600股@26.50")
    g2.add_argument("--decision-from-agent", action="store_true",
                    help="采纳多 Agent 终裁：agent.json → decision 载荷 → 校验 → 预览 → (--yes) 落盘")
    g2.add_argument("--decision-file", dest="decision_file", metavar="载荷.json",
                    help="按自定义载荷更新裁决（结构同 --decision-from-agent 产物）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--live", action="store_true", help="强制盘中口径重建")
    g.add_argument("--close", action="store_true", help="强制收盘口径重建")
    g.add_argument("--no-fetch", action="store_true", help="离线重建（只用本地缓存）")
    ap.add_argument("--yes", action="store_true",
                    help="跳过交互确认（仅在用户已明确批准该裁决时使用，批准即留痕）")
    ap.add_argument("--dry-run", action="store_true", help="只预览口径变更，不落盘、不重建")
    ap.add_argument("--no-prob", action="store_true", help="跳过概率决策看板重建（只重建五层看板）")
    args = ap.parse_args()

    flags = []
    if args.live:
        flags.append("--live")
    elif args.close:
        flags.append("--close")
    elif args.no_fetch:
        flags.append("--no-fetch")

    now = datetime.now(TZ_CN).isoformat(timespec="seconds")

    if args.decision_from_agent or args.decision_file:
        if args.decision_from_agent:
            payload = build_decision_from_agent(now)
            payload["source_run"] = "phase-" + (payload.get("adopted_from") or {}).get("source_dir", "unknown").replace("phase-", "") \
                if (payload.get("adopted_from") or {}).get("source_dir") else payload.get("source_run")
        else:
            payload = _load_json(args.decision_file)
        apply_decision(payload, yes=args.yes, dry_run=args.dry_run)
        return

    if args.position:
        parsed = parse_position(args.position)
        if not parsed:
            sys.exit(f"✗ 持仓格式无法解析：{args.position!r}\n  正确示例：--持仓 600股@26.50")
        shares, cost = parsed
        errs = validate(shares, cost)
        if errs:
            for e in errs:
                print(f"✗ {e}")
            sys.exit(2)
        apply_position(shares, cost, dry_run=args.dry_run)
        if args.dry_run:
            return

    if args.dry_run and not args.position:
        print("（--dry-run 需配合 --持仓 使用；单独 --no-fetch 可直接重建）")
        return

    rc = rebuild(flags)
    if not args.no_prob:
        rebuild_probability(offline=args.no_fetch)
    sys.exit(rc)


if __name__ == "__main__":
    main()
