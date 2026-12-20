"""A 股交易成本与制度约束。

参数与 system/scripts/backtest/engine.py 保持一致（佣金万 2.5 最低 5 元、过户费万 0.1、
印花税按 2023-08-28 分段），滑点为新增假设（默认 5bp/边，可配置）。
制度约束只做提示与撮合可行性判断，不做任何自动下单。
"""
from __future__ import annotations


def stamp_rate(cfg: dict, date_str: str) -> float:
    c = cfg["costs"]
    return c["stamp_rate_old"] if date_str < c["stamp_switch_date"] else c["stamp_rate_now"]


def buy_cost(amount: float, cfg: dict, date_str: str = "2099-01-01") -> dict:
    c = cfg["costs"]
    comm = max(amount * c["commission_rate"], c["commission_min"]) if amount > 0 else 0.0
    xfer = amount * c["transfer_rate"]
    slip = amount * c["slippage_rate"]
    return {"commission": comm, "transfer": xfer, "stamp": 0.0, "slippage": slip,
            "total": comm + xfer + slip}


def sell_cost(amount: float, cfg: dict, date_str: str = "2099-01-01") -> dict:
    c = cfg["costs"]
    comm = max(amount * c["commission_rate"], c["commission_min"]) if amount > 0 else 0.0
    xfer = amount * c["transfer_rate"]
    stamp = amount * stamp_rate(cfg, date_str)
    slip = amount * c["slippage_rate"]
    return {"commission": comm, "transfer": xfer, "stamp": stamp, "slippage": slip,
            "total": comm + xfer + stamp + slip}


def trade_cost(amount: float, side: str, cfg: dict, date_str: str) -> dict:
    return buy_cost(amount, cfg, date_str) if side == "buy" else sell_cost(amount, cfg, date_str)


def round_trip_pct(cfg: dict, date_str: str = "2099-01-01") -> float:
    """一次买入+卖出的成本占成交额比例（不含滑点影响价格的部分另计）。"""
    a = 100000.0
    b = buy_cost(a, cfg, date_str)["total"]
    s = sell_cost(a, cfg, date_str)["total"]
    return (b + s) / a


def price_limit_pct(board: str) -> float:
    """涨跌幅限制（按板块）。ST 与新股规则需另行标注，此处不覆盖。"""
    return {"主板": 0.10, "创业板": 0.20, "科创板": 0.20, "北交所": 0.30}.get(board, 0.10)


def tradable_check(price: float, prev_close: float, board: str, side: str) -> dict:
    """撮合可行性：涨停不能买入、跌停不能卖出（保守假设）。"""
    lim = price_limit_pct(board)
    up_lim, down_lim = prev_close * (1 + lim), prev_close * (1 - lim)
    blocked = (side == "buy" and price >= up_lim - 1e-9) or \
              (side == "sell" and price <= down_lim + 1e-9)
    return {"limit_pct": lim, "up_limit": round(up_lim, 2),
            "down_limit": round(down_lim, 2), "blocked": blocked,
            "reason": "涨停/跌停无法成交（保守假设）" if blocked else ""}


def lot_round(shares: float, lot: int = 100) -> int:
    return int(shares // lot) * lot
