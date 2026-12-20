"""特征工程（feat_v1）。

指标计算直接复用项目既有指标库 `system/scripts/mtf/indicators.py`（Pine 口径、
纯 stdlib、等长返回、None 对齐），不重复实现 RSI/ATR/MACD/均线。

硬约束：第 t 根 bar 的特征只允许使用 <= t 的收盘数据，任何前视都会污染样本外验证。
标签（未来收益）单独计算，训练时按 horizon 做时间隔离，见 models.py。
"""
from __future__ import annotations

import math
import os
import sys

_VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SCRIPTS = os.path.join(_VAULT, "system", "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from mtf.indicators import atr as _atr, macd as _macd  # noqa: E402
from mtf.indicators import rsi as _rsi, sma as _sma  # noqa: E402

FEATURE_SPEC = [
    # (name, cn, group, 定义)
    ("trend_ma20", "偏离20日均线", "trend", "close/MA20-1"),
    ("slope_ma20", "20日均线斜率", "trend", "MA20(t)/MA20(t-5)-1"),
    ("dist_ma60", "偏离60日均线", "trend", "close/MA60-1"),
    ("mom5", "5日动量", "momentum", "close(t)/close(t-5)-1"),
    ("mom20", "20日动量", "momentum", "close(t)/close(t-20)-1"),
    ("rsi_n", "RSI14(中心化)", "oscillator", "(RSI14-50)/50"),
    ("macd_atr", "MACD柱/ATR", "oscillator", "MACD_hist/ATR14"),
    ("vol_ratio", "量比(对数)", "volume", "ln(V/MA20(V))"),
    ("vol_z20", "成交量Z值", "volume", "(V-MA20(V))/STD20(V)"),
    ("atr_pct", "ATR占价比", "volatility", "ATR14/close"),
    ("rv_5_20", "短期波动扩张", "volatility", "RV5/RV20"),
    ("range_pos", "60日区间位置", "position", "(close-min60)/(max60-min60)"),
]
FEATURE_NAMES = [f[0] for f in FEATURE_SPEC]
FEATURE_VERSION = "feat_v1"


def _std(vals, n):
    """样本标准差（n-1 分母）。指标库未提供，此处补齐。"""
    out = [None] * len(vals)
    for i in range(n - 1, len(vals)):
        w = vals[i - n + 1:i + 1]
        m = sum(w) / n
        out[i] = math.sqrt(sum((x - m) ** 2 for x in w) / (n - 1)) if n > 1 else 0.0
    return out


def build_features(bars: list[dict]) -> dict:
    """返回 {dates, close, volume, X(含 None), feature_names, valid_from, ...}。"""
    n = len(bars)
    close = [b["close"] for b in bars]
    high = [b["high"] for b in bars]
    low = [b["low"] for b in bars]
    vol = [b["volume"] for b in bars]
    dates = [b["date"] for b in bars]

    ret1 = [0.0] + [close[i] / close[i - 1] - 1 if close[i - 1] else 0.0 for i in range(1, n)]
    ma20, ma60 = _sma(close, 20), _sma(close, 60)
    ma20v, std20v = _sma(vol, 20), _std(vol, 20)

    rsi = _rsi(close, 14)
    atr = _atr(high, low, close, 14)
    dif, dea, hist = _macd(close)
    rv5 = _std(ret1, 5)
    rv20 = _std(ret1, 20)

    min60, max60 = [None] * n, [None] * n
    for i in range(59, n):
        min60[i], max60[i] = min(low[i - 59:i + 1]), max(high[i - 59:i + 1])

    X = []
    for i in range(n):
        row = [None] * len(FEATURE_NAMES)
        try:
            if ma20[i] and ma60[i]:
                row[0] = close[i] / ma20[i] - 1
                row[2] = close[i] / ma60[i] - 1
            if i >= 5 and ma20[i] and ma20[i - 5]:
                row[1] = ma20[i] / ma20[i - 5] - 1
            if i >= 5 and close[i - 5]:
                row[3] = close[i] / close[i - 5] - 1
            if i >= 20 and close[i - 20]:
                row[4] = close[i] / close[i - 20] - 1
            if rsi[i] is not None:
                row[5] = (rsi[i] - 50) / 50
            if atr[i] and atr[i] > 0 and hist[i] is not None:
                row[6] = hist[i] / atr[i]
            if ma20v[i] and vol[i] > 0 and ma20v[i] > 0:
                row[7] = math.log(vol[i] / ma20v[i])
            if std20v[i] and std20v[i] > 0:
                row[8] = (vol[i] - ma20v[i]) / std20v[i]
            if atr[i] and close[i] > 0:
                row[9] = atr[i] / close[i]
            if rv5[i] and rv20[i] and rv20[i] > 0:
                row[10] = rv5[i] / rv20[i]
            if min60[i] is not None and max60[i] > min60[i]:
                row[11] = (close[i] - min60[i]) / (max60[i] - min60[i])
        except (TypeError, ZeroDivisionError):
            pass
        X.append(row)

    valid_from = next((i for i, r in enumerate(X) if all(v is not None for v in r)), n)
    return {"dates": dates, "close": close, "volume": vol, "X": X,
            "feature_names": FEATURE_NAMES, "feature_spec": FEATURE_SPEC,
            "valid_from": valid_from, "atr": atr, "rsi": rsi,
            "ma20": ma20, "ma60": ma60, "dif": dif, "dea": dea, "hist": hist}


def future_return(close: list[float], i: int, h: int):
    if i + h >= len(close):
        return None
    return close[i + h] / close[i] - 1


def label_of(r: float, threshold: float) -> int:
    """0=下跌 1=横盘 2=上涨（三分类互斥穷尽）。"""
    if r > threshold:
        return 2
    if r < -threshold:
        return 0
    return 1


CLASS_NAMES = ["下跌", "横盘", "上涨"]
CLASS_COLORS = ["down", "flat", "up"]


def describe_state(feat: dict, i: int) -> dict:
    """当前市场状态（趋势/波动/量能），用于展示，不参与概率计算。"""
    row = feat["X"][i]
    f = dict(zip(FEATURE_NAMES, row))
    trend = "上行" if f["trend_ma20"] > 0.01 else ("下行" if f["trend_ma20"] < -0.01 else "震荡")
    long_trend = "多头" if f["dist_ma60"] > 0.02 else ("空头" if f["dist_ma60"] < -0.02 else "纠缠")
    atr_pct = f["atr_pct"] or 0
    vol_state = "高波动" if atr_pct > 0.035 else ("低波动" if atr_pct < 0.02 else "中波动")
    return {"trend": trend, "long_trend": long_trend, "vol": vol_state,
            "atr_pct": atr_pct, "rsi": feat["rsi"][i],
            "range_pos": f["range_pos"], "vol_ratio": f["vol_ratio"]}
