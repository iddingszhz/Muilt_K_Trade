"""概率模型评估：Brier / LogLoss / 可靠性曲线 / ECE / 分年度 / 分状态 / 基准对比。

只用样本外（walk-forward）预测评估。准确率仅作参考，不作为主要指标。
"""
from __future__ import annotations

import math

import numpy as np


def brier_multiclass(probs: np.ndarray, y: np.ndarray) -> float:
    Y = np.zeros_like(probs)
    Y[np.arange(len(y)), y] = 1.0
    return float(((probs - Y) ** 2).sum(axis=1).mean())


def log_loss(probs: np.ndarray, y: np.ndarray, eps: float = 1e-12) -> float:
    p = np.clip(probs[np.arange(len(y)), y], eps, 1 - eps)
    return float(-np.log(p).mean())


def accuracy(probs: np.ndarray, y: np.ndarray) -> float:
    return float((probs.argmax(axis=1) == y).mean())


def ece(probs: np.ndarray, y: np.ndarray, bins: int = 10) -> dict:
    """Top-label 校准误差 + 可靠性表。"""
    conf = probs.max(axis=1)
    pred = probs.argmax(axis=1)
    hit = (pred == y).astype(float)
    edges = [i / bins for i in range(bins + 1)]
    rows, total = [], 0.0
    for b in range(bins):
        lo, hi = edges[b], edges[b + 1]
        m = (conf > lo) & (conf <= hi) if b else (conf >= lo) & (conf <= hi)
        n = int(m.sum())
        if n == 0:
            rows.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": 0, "conf": None, "acc": None})
            continue
        c, a = float(conf[m].mean()), float(hit[m].mean())
        total += n * abs(a - c)
        rows.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": n,
                     "conf": round(c, 4), "acc": round(a, 4)})
    return {"ece": total / len(y), "bins": rows}


def reliability_up(probs: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict]:
    """二分类（上涨 vs 非上涨）可靠性曲线，用于概率校准图。"""
    p = probs[:, 2]
    hit = (y == 2).astype(float)
    edges = [i / bins for i in range(bins + 1)]
    rows = []
    for b in range(bins):
        lo, hi = edges[b], edges[b + 1]
        m = (p > lo) & (p <= hi) if b else (p >= lo) & (p <= hi)
        n = int(m.sum())
        rows.append({"bin": f"{lo:.1f}-{hi:.1f}", "mid": (lo + hi) / 2, "n": n,
                     "pred": round(float(p[m].mean()), 4) if n else None,
                     "actual": round(float(hit[m].mean()), 4) if n else None})
    return rows


def bootstrap_brier_diff(probs_a, probs_b, y, rounds: int = 4000, seed: int = 7,
                         block: int = 1) -> dict:
    """模型 vs 基准的 Brier 差值置信区间（正值=模型更好）。

    block>1 时使用 circular block bootstrap。标签按 horizon 前视生成，相邻样本
    的标签区间互相重叠，独立样本量约为 n/horizon；若仍按 iid 重抽样会低估方差，
    把噪声判成显著（或把弱信号判死）。块长应取 horizon。
    """
    n = len(y)
    Y = np.zeros_like(probs_a)
    Y[np.arange(n), y] = 1.0
    da = ((probs_a - Y) ** 2).sum(axis=1)
    db = ((probs_b - Y) ** 2).sum(axis=1)
    de = db - da                                  # 逐样本 Brier 差，正值=模型更好
    rng = np.random.default_rng(seed)
    if block <= 1:
        idx = rng.integers(0, n, size=(rounds, n))
    else:
        nblocks = int(math.ceil(n / block))
        starts = rng.integers(0, n, size=(rounds, nblocks))
        offs = np.arange(block)
        idx = (starts[:, :, None] + offs[None, None, :]) % n
        idx = idx.reshape(rounds, -1)[:, :n]
    diffs = np.sort(de[idx].mean(axis=1))
    return {"mean": float(diffs.mean()), "p05": float(diffs[int(0.05 * rounds)]),
            "p95": float(diffs[int(0.95 * rounds)]),
            "positive_share": float((diffs > 0).mean()),
            "block": block, "rounds": rounds}


def _bucket_by_year(dates: list[str], probs, y) -> dict:
    out = {}
    for yr in sorted({d[:4] for d in dates}):
        idx = [i for i, d in enumerate(dates) if d[:4] == yr]
        if len(idx) < 20:
            continue
        out[yr] = {"n": len(idx),
                   "brier": round(brier_multiclass(probs[idx], y[idx]), 4),
                   "acc": round(accuracy(probs[idx], y[idx]), 4),
                   "up_rate": round(float((y[idx] == 2).mean()), 4)}
    return out


def _bucket_by_regime(feat, oos, probs, y) -> dict:
    out = {}
    groups: dict[str, list[int]] = {}
    for k, rec in enumerate(oos):
        groups.setdefault(rec.get("regime", "NA"), []).append(k)
    for g, idx in groups.items():
        if len(idx) < 30:
            continue
        out[g] = {"n": len(idx),
                  "brier": round(brier_multiclass(probs[idx], y[idx]), 4),
                  "acc": round(accuracy(probs[idx], y[idx]), 4)}
    return out


def discrimination(probs: np.ndarray) -> dict:
    """区分度诊断：模型是否真的给出方向性差异（与准确度互补，不能单独当目标）。

    spread = p(up) − p(down)，entropy 为三分类预测熵（ln 底，均匀=1.0986）。
    熵接近上限且 |spread| 接近 0，说明输出等价于常数先验。
    """
    p = np.clip(probs, 1e-12, 1.0)
    spread = p[:, 2] - p[:, 0]
    ent = -(p * np.log(p)).sum(axis=1)
    return {"spread_mean": round(float(spread.mean()), 4),
            "spread_abs_mean": round(float(np.abs(spread).mean()), 4),
            "spread_abs_median": round(float(np.median(np.abs(spread))), 4),
            "spread_std": round(float(spread.std()), 4),
            "entropy_mean": round(float(ent.mean()), 4),
            "entropy_max": round(float(np.log(3)), 4)}


def evaluate_oos(oos: list[dict], cal_cfg: dict, horizon: int = 1) -> dict:
    """对一组 walk-forward 样本外预测做完整评估，并给出校准状态判定。

    horizon 用于块 bootstrap 的块长：标签区间重叠 horizon 根 bar，
    必须按块重抽样才能得到可信的置信区间。
    """
    if not oos:
        return {"available": False, "reason": "无样本外预测"}
    y = np.array([r["label"] for r in oos], dtype=int)
    P = np.array([r["probs"] for r in oos], dtype=float)
    P0 = np.array([r["m0"] for r in oos], dtype=float)
    P1 = np.array([r["m1"] for r in oos], dtype=float)
    dates = [r["date"] for r in oos]

    e = ece(P, y, cal_cfg["bins"])
    b_m, b_0, b_1 = (brier_multiclass(P, y), brier_multiclass(P0, y),
                     brier_multiclass(P1, y))
    boot = bootstrap_brier_diff(P, P0, y, block=max(1, horizon))
    boot_iid = bootstrap_brier_diff(P, P0, y, rounds=400, block=1)
    boot_regime = bootstrap_brier_diff(P1, P0, y, block=max(1, horizon))
    base_up = float((y == 2).mean())

    n = len(y)
    cal_status = "verified"
    reasons = []
    if n < cal_cfg["min_samples_for_pass"]:
        cal_status = "insufficient_samples"
        reasons.append(f"样本 {n} < {cal_cfg['min_samples_for_pass']}")
    elif e["ece"] > cal_cfg["ece_pass_threshold"]:
        cal_status = "needs_recalibration"
        reasons.append(f"ECE {e['ece']:.3f} > {cal_cfg['ece_pass_threshold']}")

    gain = b_0 - b_m
    if gain > 0 and boot["p05"] > 0:
        edge_status = "stable_gain"
    elif gain > 0 and boot_iid["p05"] > 0:
        # 仅 iid 重抽样显著、块重抽样不显著：标签重叠导致方差被低估，不可据此升级
        edge_status = "iid_only_gain"
    elif gain <= 0.002:
        edge_status = "no_significant_gain"
    else:
        edge_status = "marginal"

    return {
        "available": True, "n": n, "first": dates[0], "last": dates[-1],
        "brier": round(b_m, 4), "brier_base": round(b_0, 4), "brier_regime": round(b_1, 4),
        "logloss": round(log_loss(P, y), 4), "logloss_base": round(log_loss(P0, y), 4),
        "acc": round(accuracy(P, y), 4), "acc_base": round(accuracy(P0, y), 4),
        "ece": round(e["ece"], 4), "reliability": e["bins"],
        "reliability_up": reliability_up(P, y, cal_cfg["bins"]),
        "brier_gain_vs_base": round(gain, 4),
        "bootstrap": {k: round(v, 4) for k, v in boot.items()},
        "bootstrap_iid": {k: round(v, 4) for k, v in boot_iid.items()},
        "bootstrap_regime": {k: round(v, 4) for k, v in boot_regime.items()},
        "effective_n": int(round(n / max(1, horizon))),
        "discrimination": discrimination(P),
        "edge_status": edge_status,
        "base_rate": {"up": round(base_up, 4),
                      "flat": round(float((y == 1).mean()), 4),
                      "down": round(float((y == 0).mean()), 4)},
        "calibration_status": cal_status, "calibration_reasons": reasons,
        "by_year": _bucket_by_year(dates, P, y),
        "by_regime": _bucket_by_regime(None, oos, P, y),
        "class_names": ["下跌", "横盘", "上涨"],
    }


def drift_check(oos: list[dict], recent: int = 120) -> dict:
    """预测分布漂移：最近窗口 vs 全样本的上涨概率均值差。"""
    if len(oos) < recent + 40:
        return {"available": False}
    p_all = float(np.mean([r["probs"][2] for r in oos]))
    p_rec = float(np.mean([r["probs"][2] for r in oos[-recent:]]))
    acc_all = float(np.mean([np.argmax(r["probs"]) == r["label"] for r in oos]))
    acc_rec = float(np.mean([np.argmax(r["probs"]) == r["label"] for r in oos[-recent:]]))
    return {"available": True, "window": recent,
            "p_up_all": round(p_all, 4), "p_up_recent": round(p_rec, 4),
            "shift": round(p_rec - p_all, 4),
            "acc_all": round(acc_all, 4), "acc_recent": round(acc_rec, 4),
            "flag": abs(p_rec - p_all) > 0.05 or (acc_all - acc_rec) > 0.08}
