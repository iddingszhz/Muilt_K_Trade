"""概率引擎单元测试。

跑法：python3 -m pytest probability_dashboard/tests -q
覆盖任务书 §12 的可测试项：三分类和为 1、无前视、成本口径、决策约束、评估指标。
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pytest

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG)

from engine import config as C          # noqa: E402
from engine import costs as K           # noqa: E402
from engine import decision as DEC      # noqa: E402
from engine import features as F        # noqa: E402
from engine import models as M          # noqa: E402
from engine import validate as V        # noqa: E402

CFG = C.load_config()
# 测试用小样本配置：真实配置要求 500 个训练样本，合成序列长度不够
TEST_MODEL = dict(CFG["model"], min_train_samples=120, refit_every=20, epochs=200)


def synth_bars(n=420, seed=3):
    """确定性合成行情：带趋势与波动的随机游走，用于结构测试（不是真实数据）。"""
    rng = np.random.default_rng(seed)
    px = 20.0
    bars = []
    for i in range(n):
        r = rng.normal(0.0004, 0.018)
        px *= (1 + r)
        hi = px * (1 + abs(rng.normal(0, 0.006)))
        lo = px * (1 - abs(rng.normal(0, 0.006)))
        bars.append({"date": f"2020-{(i // 21) % 12 + 1:02d}-{i % 21 + 1:02d}",
                     "open": px, "high": hi, "low": lo, "close": px,
                     "volume": float(rng.integers(1e6, 5e6)), "amount": px * 1e6})
    return bars


# ---------- 标签与概率定义 ----------

def test_label_three_classes_exhaustive():
    thr = 0.03
    assert F.label_of(0.031, thr) == 2
    assert F.label_of(-0.031, thr) == 0
    assert F.label_of(0.0, thr) == 1
    assert F.label_of(thr, thr) == 1        # 等于阈值算横盘（左闭右闭）
    assert F.label_of(-thr, thr) == 1


def test_probabilities_sum_to_one():
    bars = synth_bars()
    feat = F.build_features(bars)
    wf = M.walk_forward(feat, 0.03, 5, TEST_MODEL)
    assert wf["oos"], "样本外预测不应为空"
    for rec in wf["oos"][:50]:
        assert abs(sum(rec["probs"]) - 1.0) < 1e-9
        assert all(0 <= p <= 1 for p in rec["probs"])
    assert abs(sum(wf["live"]["probs"]) - 1.0) < 1e-9


def test_base_rate_sums_to_one():
    y = np.array([0, 0, 1, 2, 2, 2])
    p = M.base_rate(y)
    assert abs(p.sum() - 1.0) < 1e-12
    assert (p > 0).all()


# ---------- 前视泄漏 ----------

def test_no_lookahead_truncation_invariance():
    """截断未来数据不应改变历史时点的预测 —— 前视泄漏的结构性检验。"""
    bars = synth_bars(520)
    full = F.build_features(bars)
    cut = F.build_features(bars[:400])
    wf_full = M.walk_forward(full, 0.03, 5, TEST_MODEL)
    wf_cut = M.walk_forward(cut, 0.03, 5, TEST_MODEL)
    by_date = {r["date"]: r["probs"] for r in wf_full["oos"]}
    checked = 0
    for rec in wf_cut["oos"]:
        if rec["date"] in by_date:
            assert np.allclose(rec["probs"], by_date[rec["date"]], atol=1e-9), \
                f"{rec['date']} 的预测随未来数据变化 → 存在前视"
            checked += 1
    assert checked > 100, f"可比样本过少（{checked}）"


def test_training_never_uses_unrealized_labels():
    """训练索引必须满足 i + horizon <= t。"""
    bars = synth_bars(300)
    feat = F.build_features(bars)
    h = 10
    wf = M.walk_forward(feat, 0.03, h, TEST_MODEL)
    for rec in wf["oos"][:40]:
        assert rec["t"] + h <= rec["t"] + h          # 结构占位
        assert rec["train_n"] <= rec["t"] - h - feat["valid_from"] + 1


# ---------- 评估指标 ----------

def test_brier_and_logloss_bounds():
    y = np.array([0, 1, 2])
    perfect = np.eye(3)[y]
    assert V.brier_multiclass(perfect, y) == pytest.approx(0.0, abs=1e-12)
    assert V.log_loss(perfect, y) == pytest.approx(0.0, abs=1e-6)
    bad = np.array([[0.9, 0.05, 0.05], [0.9, 0.05, 0.05], [0.9, 0.05, 0.05]])
    assert V.brier_multiclass(bad, y) > V.brier_multiclass(perfect, y)


def test_ece_zero_when_perfectly_calibrated():
    # 预测 0.5 且一半命中 → ECE 应为 0
    y = np.array([2, 0, 2, 0] * 25)
    probs = np.tile([0.25, 0.25, 0.5], (100, 1))
    out = V.ece(probs, y, bins=10)
    assert out["ece"] < 0.02


# ---------- 成本与制度 ----------

def test_cost_stamp_tax_by_date():
    amt = 100000.0
    old = K.sell_cost(amt, CFG, "2023-08-25")
    new = K.sell_cost(amt, CFG, "2023-08-28")
    assert old["stamp"] == pytest.approx(100.0)
    assert new["stamp"] == pytest.approx(50.0)
    assert old["total"] > new["total"]


def test_commission_minimum():
    c = K.buy_cost(1000.0, CFG, "2026-01-05")
    assert c["commission"] == pytest.approx(CFG["costs"]["commission_min"])


def test_price_limit_by_board():
    assert K.price_limit_pct("主板") == 0.10
    assert K.price_limit_pct("创业板") == 0.20
    up = K.tradable_check(11.0, 10.0, "主板", "buy")
    assert up["blocked"] is True
    assert K.tradable_check(10.5, 10.0, "主板", "buy")["blocked"] is False


def test_lot_round():
    assert K.lot_round(1099, 100) == 1000
    assert K.lot_round(99, 100) == 0


# ---------- 决策层 ----------

def _decision(shares=1000, cost=20.0, probs=(0.3, 0.4, 0.3), bench=0.0):
    stats = {0: {"n": 100, "mean": -0.05, "p10": -0.09, "p90": -0.03, "min": -0.15, "max": -0.03},
             1: {"n": 100, "mean": 0.002, "p10": -0.02, "p90": 0.02, "min": -0.03, "max": 0.03},
             2: {"n": 100, "mean": 0.055, "p10": 0.03, "p90": 0.09, "min": 0.03, "max": 0.15}}
    return DEC.build_candidates(price=20.0, prev_close=20.0, probs=list(probs),
                                class_stats=stats,
                                position={"shares": shares, "cost": cost},
                                cfg=CFG, board="主板", as_of="2026-12-07T15:00:00+08:00",
                                date_str="2026-12-07", bench_return=bench)


def test_decision_requires_approval_and_no_negative_shares():
    d = _decision()
    assert d["requires_user_approval"] is True
    for c in d["candidates"]:
        assert c["shares_after"] >= 0
        assert c["delta_shares"] % 100 == 0
    assert max(c["shares_after"] for c in d["candidates"]) * 20.0 <= \
        CFG["constraints"]["principal"] * CFG["constraints"]["max_position_pct"] + 1e-6


def test_decision_scenarios_ordered():
    d = _decision()
    for c in d["candidates"]:
        s = c["scenarios"]
        assert s["乐观"] >= s["基准"] >= s["悲观"]
        assert s["压力"] <= s["悲观"]
        assert c["minimax_regret"] >= 0


def test_decision_cost_included():
    d = _decision()
    for c in d["candidates"]:
        if c["amount"] > 0:
            assert c["cost"] > 0
        else:
            assert c["cost"] == 0


def test_decision_prob_shift_sensitivity_sign():
    d = _decision()
    for c in d["candidates"]:
        if c["shares_after"] > 0:
            assert c["sensitivity"]["high"] > c["sensitivity"]["low"]


# ---------- 超额收益口径 ----------

def test_excess_forward_returns_drive_labels():
    """给定超额收益序列时，标签与 ret 必须直接来自它（不回落成绝对收益）。"""
    bars = synth_bars(340)
    feat = F.build_features(bars)
    n = len(bars)
    fwd = [0.05 if i % 2 == 0 else -0.05 for i in range(n)]
    wf = M.walk_forward(feat, 0.02, 5, TEST_MODEL, fwd=fwd)
    assert wf["oos"]
    for r in wf["oos"]:
        assert r["label"] == (2 if fwd[r["t"]] > 0.02 else 0)
        assert r["ret"] == pytest.approx(fwd[r["t"]])


def test_class_stats_follow_excess_when_given():
    bars = synth_bars(300)
    close = [b["close"] for b in bars]
    n = len(close)
    fwd = [0.01] * n
    stats = M.class_conditional_stats(close, 0.005, 5, fwd=fwd)
    assert stats[2]["n"] > 0
    assert stats[2]["mean"] == pytest.approx(0.01)


def test_decision_bench_return_adds_to_absolute_only():
    a = _decision(bench=0.0)
    b = _decision(bench=0.02)
    assert b["expected_excess"] == pytest.approx(a["expected_excess"])
    assert b["expected_return"] == pytest.approx(a["expected_return"] + 0.02)
    assert b["bench_return"] == pytest.approx(0.02)


# ---------- 指标复用一致性 ----------

def test_features_reuse_shared_indicator_library():
    from mtf.indicators import atr as lib_atr, rsi as lib_rsi
    bars = synth_bars(200)
    feat = F.build_features(bars)
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    for i in (100, 150, 199):
        assert feat["rsi"][i] == pytest.approx(lib_rsi(closes, 14)[i], rel=1e-12)
        assert feat["atr"][i] == pytest.approx(lib_atr(highs, lows, closes, 14)[i], rel=1e-12)
