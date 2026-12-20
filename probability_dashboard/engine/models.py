"""概率模型层（只负责概率估计，不做投资结论）。

三个模型：
  M0 base_rate   无条件历史基准率（先验的最简单形式）
  M1 regime_freq 按（趋势方向 × 波动分位）分组的条件历史频率
  M2 mlr_v1      多项逻辑回归（softmax + L2，确定性全批量梯度下降）

验证方式：扩展窗口 walk-forward。预测第 t 根 bar 时，训练集只含
label 已经实现的样本（即 index + horizon <= t），从结构上杜绝标签泄漏。
"""
from __future__ import annotations

import math

import numpy as np

from .features import CLASS_NAMES


# ---------------- 基础模型 ----------------

def base_rate(y: np.ndarray) -> np.ndarray:
    """M0：无条件类频率（加 1 平滑，避免零概率）。"""
    counts = np.bincount(y, minlength=3).astype(float) + 1.0
    return counts / counts.sum()


def regime_key(row: list[float]) -> str:
    """状态分桶：趋势方向(3) × 波动分位(2)。缺失值按中性处理。"""
    def v(x):
        return 0.0 if x is None or (isinstance(x, float) and math.isnan(x)) else x
    trend, atr = v(row[0]), v(row[9])
    t = "上" if trend > 0.01 else ("下" if trend < -0.01 else "震")
    vb = "高波" if atr > 0.03 else "低波"
    return f"{t}{vb}"


def regime_freq(X, y) -> tuple[dict, np.ndarray]:
    """M1：条件历史频率。返回 (分桶概率表, 全局兜底)。"""
    table: dict[str, np.ndarray] = {}
    buckets: dict[str, list[int]] = {}
    for row, yi in zip(X, y):
        buckets.setdefault(regime_key(row), []).append(int(yi))
    for k, ys in buckets.items():
        c = np.bincount(np.array(ys), minlength=3).astype(float) + 1.0
        table[k] = c / c.sum()
    return table, base_rate(y)


def regime_proba(table, fallback, row) -> tuple[np.ndarray, int]:
    k = regime_key(row)
    if k in table:
        return table[k], len(table)
    return fallback, len(table)


# ---------------- 多项逻辑回归 ----------------

class SoftmaxRegression:
    """标准化的多项逻辑回归。全批量梯度下降 + 动量，确定性可复现。"""

    def __init__(self, l2=0.02, lr=0.08, epochs=400):
        self.l2, self.lr, self.epochs = l2, lr, epochs
        self.mu = None
        self.sd = None
        self.W = None
        self.b = None
        self.n_train = 0
        self.classes = np.array([0, 1, 2])

    def _standardize(self, X):
        return (X - self.mu) / self.sd

    def fit(self, X: np.ndarray, y: np.ndarray):
        self.mu = X.mean(axis=0)
        sd = X.std(axis=0)
        self.sd = np.where(sd < 1e-9, 1.0, sd)
        Z = self._standardize(X)
        n, d = Z.shape
        k = 3
        Y = np.zeros((n, k))
        Y[np.arange(n), y] = 1.0
        W = np.zeros((d, k))
        b = np.zeros(k)
        vW, vb = np.zeros_like(W), np.zeros_like(b)
        mom = 0.9
        for _ in range(self.epochs):
            logits = Z @ W + b
            logits -= logits.max(axis=1, keepdims=True)
            P = np.exp(logits)
            P /= P.sum(axis=1, keepdims=True)
            G = (P - Y) / n
            gW = Z.T @ G + self.l2 * W
            gb = G.sum(axis=0)
            vW = mom * vW - self.lr * gW
            vb = mom * vb - self.lr * gb
            W += vW
            b += vb
        self.W, self.b, self.n_train = W, b, n
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        Z = self._standardize(X)
        logits = Z @ self.W + self.b
        logits -= logits.max(axis=1, keepdims=True)
        P = np.exp(logits)
        return P / P.sum(axis=1, keepdims=True)

    def explain(self, x: list[float], top: int = 6) -> list[dict]:
        """单样本边际效应（单位：百分点）。

        做法：把第 i 个特征置为训练均值（标准化后为 0），重算 softmax，
        得到该特征使上涨/下跌概率变化多少 pp。比 logit 分解更容易读，
        但同样是"模型内部归因"，不是因果效应。
        """
        z = (np.asarray(x, dtype=float) - self.mu) / self.sd
        base = self._softmax(z)
        out = []
        for i in range(len(z)):
            z2 = z.copy()
            z2[i] = 0.0
            p2 = self._softmax(z2)
            out.append({"idx": int(i),
                        "contribution": float((base[2] - p2[2]) * 100),
                        "contribution_down": float((base[0] - p2[0]) * 100),
                        "logit_contribution": float((self.W[i, 2] - self.W[i, 0]) * z[i]),
                        "logit_effect": "支持上涨" if base[2] - p2[2] > 0 else "支持下跌"})
        out.sort(key=lambda e: -abs(e["contribution"]))
        return out[:top]

    def _softmax(self, z: np.ndarray) -> np.ndarray:
        logits = z @ self.W + self.b
        logits = logits - logits.max()
        e = np.exp(logits)
        return e / e.sum()


# ---------------- Walk-forward ----------------

def walk_forward(feat: dict, threshold: float, horizon: int, mcfg: dict,
                 labels: np.ndarray | None = None, fwd: list | None = None) -> dict:
    """扩展窗口样本外预测。

    返回 {oos: [{t, date, probs, m0, m1}], live: {...}, meta}
    labels[i] 为该 bar 的 h 日后类别（末尾 horizon 根为 -1）。
    """
    X_all = feat["X"]
    close = feat["close"]
    dates = feat["dates"]
    n = len(close)
    if fwd is not None:
        # fwd[i] = 第 i 根的 h 日（超额）收益；None 表示不可用
        labels = np.array([-1 if (i + horizon >= n or fwd[i] is None)
                           else (2 if fwd[i] > threshold else
                                 (0 if fwd[i] < -threshold else 1))
                           for i in range(n)])
    elif labels is None:
        labels = np.array([-1] * n)
        for i in range(n - horizon):
            r = close[i + horizon] / close[i] - 1
            labels[i] = 2 if r > threshold else (0 if r < -threshold else 1)

    valid = feat["valid_from"]
    # 缺失特征保留 NaN：训练索引显式剔除，预测时用训练均值填补（并在结果中标记）
    Xv = np.array([[np.nan if v is None else v for v in row] for row in X_all], dtype=float)
    ok = ~np.isnan(Xv).any(axis=1)
    t0 = valid + mcfg["min_train_samples"]
    if t0 >= n - horizon:
        return {"oos": [], "live": None,
                "meta": {"error": f"样本不足：valid_from={valid}, n={n}, horizon={horizon}"}}

    oos = []
    model = None
    last_fit = -10 ** 9
    fit_n = 0
    imputed = 0
    for t in range(t0, n - horizon):
        if labels[t] < 0:                    # 基准缺失导致超额收益不可用，与训练集口径一致跳过
            continue
        train_end = t - horizon + 1          # 只用 label 已实现的样本
        idx = np.array([i for i in range(valid, train_end) if ok[i] and labels[i] >= 0])
        if len(idx) < 200:
            continue
        if t - last_fit >= mcfg["refit_every"] or model is None:
            model = SoftmaxRegression(l2=mcfg["l2"], lr=mcfg["learning_rate"],
                                      epochs=mcfg["epochs"]).fit(Xv[idx], labels[idx])
            table, fallback = regime_freq([X_all[i] for i in idx], labels[idx])
            model.regime_table, model.regime_fallback = table, fallback
            last_fit = t
            fit_n = len(idx)
        if not ok[t]:
            imputed += 1
            continue
        p = model.predict_proba(Xv[t:t + 1])[0]
        p1, _ = regime_proba(model.regime_table, model.regime_fallback, X_all[t])
        m0 = base_rate(labels[idx])
        oos.append({"t": t, "date": dates[t], "probs": p.tolist(),
                    "m0": m0.tolist(), "m1": p1.tolist(),
                    "train_n": fit_n, "label": int(labels[t]),
                    "regime": regime_key(X_all[t]),
                    "ret": float(fwd[t] if fwd is not None
                                 else close[t + horizon] / close[t] - 1)})

    # 最新一根 bar 的实盘预测：训练集含所有已实现标签（i + horizon <= n-1）
    idx = np.array([i for i in range(valid, n - horizon) if ok[i] and labels[i] >= 0])
    live_model = SoftmaxRegression(l2=mcfg["l2"], lr=mcfg["learning_rate"],
                                   epochs=mcfg["epochs"]).fit(Xv[idx], labels[idx])
    table, fallback = regime_freq([X_all[i] for i in idx], labels[idx])
    live_model.regime_table, live_model.regime_fallback = table, fallback
    t_last = n - 1
    x_last = np.where(np.isnan(Xv[t_last]), live_model.mu, Xv[t_last])
    feature_imputed = bool(np.isnan(Xv[t_last]).any())
    p_live = live_model.predict_proba(x_last[None, :])[0]
    row_last = [None if np.isnan(v) else float(v) for v in Xv[t_last]]
    p1_live, _ = regime_proba(table, fallback, row_last)
    live = {"t": t_last, "date": dates[t_last], "probs": p_live.tolist(),
            "m0": base_rate(labels[idx]).tolist(), "m1": p1_live.tolist(),
            "train_n": len(idx), "explain": live_model.explain(x_last.tolist(), top=99),
            "model": live_model, "regime_key": regime_key(row_last),
            "feature_imputed": feature_imputed}

    meta = {"valid_from": valid, "t0": t0, "oos_n": len(oos),
            "refit_every": mcfg["refit_every"], "horizon": horizon,
            "threshold": threshold, "train_n_live": len(idx),
            "skipped_missing_features": imputed,
            "last_fit_train_n": fit_n if oos else None}
    return {"oos": oos, "live": live, "meta": meta, "labels": labels}


def class_conditional_stats(close: list[float], threshold: float, horizon: int,
                            fwd: list | None = None) -> dict:
    """各历史类别的平均收益与分位（决策层计算期望收益用，来自真实样本）。

    fwd 不为空时按超额收益分类并统计超额收益（与事件定义一致）。
    """
    n = len(close)
    buckets = {0: [], 1: [], 2: []}
    for i in range(n - horizon):
        r = fwd[i] if fwd is not None else close[i + horizon] / close[i] - 1
        if r is None:
            continue
        buckets[2 if r > threshold else (0 if r < -threshold else 1)].append(r)
    out = {}
    for k, rs in buckets.items():
        if not rs:
            out[k] = {"n": 0, "mean": 0.0, "p10": 0.0, "p90": 0.0, "min": 0.0, "max": 0.0}
            continue
        rs_sorted = sorted(rs)
        q = lambda p: rs_sorted[min(len(rs_sorted) - 1, int(p * len(rs_sorted)))]
        out[k] = {"n": len(rs), "mean": sum(rs) / len(rs), "p10": q(0.10),
                  "p90": q(0.90), "min": rs_sorted[0], "max": rs_sorted[-1]}
    return out
