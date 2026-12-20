# -*- coding: utf-8 -*-
"""配置读取 — 持仓清单 / 上次状态（锁存与死区需要）"""

import os
import json

from . import fetch
from . import execution

VAULT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CONFIG_DIR = os.path.join(VAULT_DIR, "trading", "config")


def load_holdings(code):
    """
    持仓来源优先级（2026-11-02 起）：
      1. config/执行口径.json  ← 唯一口径，带决策与退出价
      2. config/持仓清单.md    ← 降级（该文件曾长期停在卖出前的股数，只作兜底）

    返回的 dict 额外带 decision_action / exit_threshold，供 state.holdings_advice
    判断「已裁定清仓」时不要再给「减半」这种与决策冲突的建议。
    """
    h = execution.position(code)
    if h:
        return h

    p = os.path.join(CONFIG_DIR, "持仓清单.md")
    if not os.path.exists(p):
        return None
    pure = str(code).split(".")[0]
    for line in open(p, encoding="utf-8"):
        if "|" not in line or pure not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        try:
            shares = int(float(cells[2]))
            cost = float(cells[3])
        except (ValueError, IndexError):
            continue
        if shares > 0 and cost > 0:
            return {"shares": shares, "cost": cost,
                    "stop_rule": cells[4] if len(cells) > 4 else ""}
    return None


def state_path(code):
    return os.path.join(fetch.CACHE_DIR, str(code).split(".")[0], "mtf_state.json")


def load_prev(code):
    p = state_path(code)
    if not os.path.exists(p):
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def slim(prev):
    """只保留锁存/死区需要的最小历史，避免 prev 无限膨胀"""
    if not prev:
        return None
    wk = prev.get("weekly") or {}
    return {
        "weekly": {
            "W": wk.get("W"),
            "latch_week": wk.get("latch_week"),
            "latch_changes": wk.get("latch_changes"),
        },
        "regime_watch": prev.get("regime_watch", 0),
    }


def lookup_built_name(code):
    """F21c：扫描已构建看板目录，返回 thscode 匹配的目录名（防目录分裂）。
    dashboard/{name}/_build/data.json 的 code 与之匹配 → name；无匹配返回 None。"""
    board = os.path.join(VAULT_DIR, "dashboard")
    try:
        for d in sorted(os.listdir(board)):
            dj = os.path.join(board, d, "_build", "data.json")
            if not os.path.exists(dj):
                continue
            try:
                with open(dj, encoding="utf-8") as f:
                    if str((json.load(f).get("thscode") or "").split(".")[0]) == str(code).split(".")[0]:
                        return d
            except (json.JSONDecodeError, OSError):
                continue
    except OSError:
        pass
    return None
