"""决策层：候选行动 → 期望效用 → 情景分析 → 鲁棒性检查。

边界：
- 只输出候选方案与约束检查结果，requires_user_approval 恒为 True，绝不自动下单。
- 期望收益来自真实历史分类条件均值 × 模型概率，不是主观判断。
- 效用是"风险调整后的期望损益 / 本金"，λ 为显式风险厌恶系数。
"""
from __future__ import annotations

from . import costs as K

LAMBDA_RISK = 0.1   # 默认风险厌恶系数，可被 config.decision.lambda_risk 覆盖


def _perturb(probs: list[float], delta: float) -> list[float]:
    """敏感性扰动：上涨与横盘之间搬移 delta（下跌不动），再归一化。"""
    up, flat, down = probs[2] + delta, probs[1] - delta, probs[0]
    up, flat, down = max(up, 0.001), max(flat, 0.001), max(down, 0.001)
    s = up + flat + down
    return [down / s, flat / s, up / s]


def expected_return(probs: list[float], class_stats: dict) -> float:
    return sum(probs[k] * class_stats[k]["mean"] for k in range(3))


def _shift(probs: list[float], delta: float) -> list[float]:
    """悲观/乐观情景：在上涨与下跌之间搬移概率质量，横盘不变。"""
    up, flat, down = probs[2] + delta, probs[1], probs[0] - delta
    up, down = max(up, 0.001), max(down, 0.001)
    s = up + flat + down
    return [down / s, flat / s, up / s]


def _utility(shares_after: float, price: float, er: float, cost: float,
             sigma: float, principal: float, lam: float = LAMBDA_RISK) -> float:
    """风险调整效用（占本金比例）：持有头寸的期望损益 − 成本 − λ·风险敞口。"""
    exposure = shares_after * price
    return (exposure * er - cost - lam * exposure * sigma) / principal


def build_candidates(price: float, prev_close: float, probs: list[float],
                     class_stats: dict, position: dict, cfg: dict,
                     board: str, as_of: str, date_str: str,
                     bench_return: float = 0.0) -> dict:
    """bench_return：同期上证指数期望收益。事件按超额定义，
    组合损益需要加上基准收益才是个股的绝对期望收益。"""
    lam = float(cfg["decision"].get("lambda_risk", LAMBDA_RISK))
    principal = cfg["constraints"]["principal"]
    max_pct = cfg["constraints"]["max_position_pct"]
    lot = cfg["costs"]["lot"]
    shares0 = int(position.get("shares", 0))
    cost0 = float(position.get("cost", 0) or 0)

    er_ex = expected_return(probs, class_stats)      # 超额期望
    er = er_ex + bench_return                        # 绝对期望（用于损益）
    sigma = 0.0
    for k in range(3):
        sigma += probs[k] * (class_stats[k]["mean"] - er_ex) ** 2
    sigma = sigma ** 0.5

    max_shares = K.lot_round(principal * max_pct / price, lot)
    target_build = max(0, max_shares - shares0)

    # 候选行动按当前持仓动态生成，避免「持有」与「观察」重复计入
    actions = [{"key": "hold", "cn": "持有" if shares0 > 0 else "观察", "delta": 0}]
    if target_build >= lot:
        actions.append({"key": "build", "cn": "建仓/加仓", "delta": target_build})
    if shares0 >= 2 * lot:
        actions.append({"key": "trim", "cn": "减仓一半", "delta": -K.lot_round(shares0 * 0.5, lot)})
    if shares0 > 0:
        actions.append({"key": "exit", "cn": "清仓", "delta": -shares0})

    scen_def = cfg["decision"]["scenario_shifts"]
    scenarios = {
        "基准": probs,
        "悲观": _shift(probs, scen_def["pessimistic"]),
        "乐观": _shift(probs, scen_def["optimistic"]),
    }

    rows = []
    for act in actions:
        delta = act["delta"]
        shares_after = max(0, shares0 + delta)
        amount = abs(delta) * price
        side = "buy" if delta > 0 else ("sell" if delta < 0 else None)
        tc = K.trade_cost(amount, side, cfg, date_str) if side else \
            {"commission": 0, "transfer": 0, "stamp": 0, "slippage": 0, "total": 0.0}
        scen_u = {}
        for name, p in scenarios.items():
            e_s = expected_return(p, class_stats) + bench_return
            scen_u[name] = _utility(shares_after, price, e_s, tc["total"], sigma, principal, lam)
        # 压力情景：跳空跌停，按最坏成交价估算
        stress_pnl = shares_after * price * cfg["decision"]["stress_jump"] - tc["total"]
        scen_u["压力"] = stress_pnl / principal

        gross_gain = shares_after * price * er
        rows.append({
            "action": act["cn"], "key": act["key"], "delta_shares": delta,
            "shares_after": shares_after, "amount": round(amount, 2),
            "cost": round(tc["total"], 2), "cost_detail": {k: round(v, 2) for k, v in tc.items()},
            "expected_return": round(er, 5),
            "expected_excess": round(er_ex, 5),
            "expected_pnl": round(gross_gain - tc["total"], 2),
            "expected_pnl_pct_principal": round((gross_gain - tc["total"]) / principal, 5),
            "utility": round(scen_u["基准"], 5),
            "scenarios": {k: round(v, 5) for k, v in scen_u.items()},
            "worst_case": round(min(scen_u.values()), 5),
            "cost_ratio_of_gain": round(tc["total"] / gross_gain, 4) if gross_gain > 0 else None,
            "tradable": K.tradable_check(price, prev_close, board, side) if side else None,
        })

    # minimax regret（对每个情景，比较各行动的最优效用）
    for r in rows:
        worst_regret = 0.0
        for name in scenarios.keys() | {"压力"}:
            best = max(x["scenarios"][name] for x in rows)
            worst_regret = max(worst_regret, best - r["scenarios"][name])
        r["minimax_regret"] = round(worst_regret, 5)

    # 概率扰动敏感性：上涨概率 ±5pp（与横盘互换，保持和为 1）
    pert = cfg["decision"]["prob_perturbation"]
    for r in rows:
        us = []
        for sign in (-1, 1):
            e_s = expected_return(_perturb(probs, sign * pert), class_stats) + bench_return
            us.append(_utility(r["shares_after"], price, e_s, r["cost"], sigma, principal, lam))
        r["sensitivity"] = {"low": round(us[0], 5), "high": round(us[1], 5),
                            "range": round(us[1] - us[0], 5)}

    ranked = sorted(rows, key=lambda r: (-r["utility"], r["minimax_regret"]))
    best = ranked[0]

    # 鲁棒性检查
    checks = []
    checks.append({"name": "仓位上限", "pass": best["shares_after"] * price <= principal * max_pct + 1,
                   "detail": f"上限 {max_pct:.0%} 本金 = {max_shares} 股；"
                             f"当前持仓 {position.get('shares', 0)} 股，"
                             f"该方案成交后 {best['shares_after']} 股"})
    checks.append({"name": "最差情景非负", "pass": best["worst_case"] >= -0.02,
                   "detail": f"含压力情景最差 {best['worst_case']:.2%} 本金"})
    flip = None
    for sign in (-1, 1):
        e_s = expected_return(_perturb(probs, sign * pert), class_stats) + bench_return
        alt = max(rows, key=lambda r: _utility(r["shares_after"], price, e_s,
                                               r["cost"], sigma, principal, lam))
        if alt["key"] != best["key"]:
            flip = {"prob_shift": sign * pert, "alternative": alt["action"]}
            break
    checks.append({"name": "概率扰动下不翻转", "pass": flip is None,
                   "detail": "±5pp 上涨概率扰动后最优行动不变" if flip is None
                   else f"{flip['prob_shift']:+.0%} 扰动后最优变为「{flip['alternative']}」"})
    cr = best["cost_ratio_of_gain"]
    if best["shares_after"] == 0:
        detail, ok_cost = "清空头寸，无后续风险敞口", True
    elif best["amount"] == 0:
        detail, ok_cost = "无交易", True
    else:
        detail, ok_cost = (f"成本占毛收益 {cr:.1%}" if cr is not None else "成本占比不可比"), \
                          (cr is None or cr < 0.2)
    checks.append({"name": "成本占比可接受", "pass": ok_cost, "detail": detail})
    checks.append({"name": "撮合可行", "pass": not (best.get("tradable") or {}).get("blocked"),
                   "detail": (best.get("tradable") or {}).get("reason") or "未触及涨跌停"})

    # λ（风险厌恶）扫描：最优行动是否依赖风险偏好
    sweep = []
    for l in cfg["decision"].get("lambda_grid", [lam]):
        def u_at(r, l=l):
            return (r["shares_after"] * price * er - r["cost"]
                    - l * r["shares_after"] * price * sigma) / principal
        top = max(rows, key=u_at)
        sweep.append({"lambda": l, "best": top["key"], "best_cn": top["action"],
                      "utility": round(u_at(top), 5)})
    same = len({x["best"] for x in sweep}) == 1
    checks.append({"name": "风险偏好不敏感", "pass": same,
                   "detail": ("λ ∈ " + "/".join(f"{x['lambda']}" for x in sweep)
                              + " 下最优行动一致：" + sweep[0]["best_cn"]) if same else
                             ("λ 变化会改变最优行动：" +
                              "，".join(f"λ={x['lambda']}→{x['best_cn']}" for x in sweep))})

    robust = all(c["pass"] for c in checks)
    return {
        "price": price, "prev_close": prev_close, "board": board,
        "position": {"shares": shares0, "cost": cost0,
                     "market_value": round(shares0 * price, 2),
                     "pnl_pct": round((price / cost0 - 1) * 100, 2) if cost0 else None},
        "expected_return": round(er, 5), "expected_excess": round(er_ex, 5),
        "bench_return": round(bench_return, 5), "sigma": round(sigma, 5),
        "round_trip_cost_pct": round(K.round_trip_pct(cfg, date_str), 5),
        "candidates": rows, "ranking": [r["key"] for r in ranked],
        "best": best["key"], "best_cn": best["action"],
        "checks": checks, "robustness_status": "pass" if robust else "review",
        "lambda_risk": lam, "lambda_sweep": sweep,
        "max_shares": max_shares,
        "constraints": {"max_position_pct": max_pct, "principal": principal,
                        "t_plus_1": "当日买入不可当日卖出（A 股 T+1）",
                        "price_limit": K.price_limit_pct(board)},
        "requires_user_approval": True,
        "as_of": as_of,
    }
