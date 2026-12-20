"""预测与结果的 append-only 存储。

规则（对应任务书 §8.6 / §9）：
- 预测一经写入不得覆盖；同一 prediction_id 重复写入直接跳过。
- 复盘只能追加 outcome 记录，不得回写修改原预测。
- 看板只是展示层，数据以这里的 JSONL 为准。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

from . import config as C

TZ_CN = timezone(timedelta(hours=8))
PRED_PATH = os.path.join(C.DATA_DIR, "predictions.jsonl")
OUT_PATH = os.path.join(C.DATA_DIR, "outcomes.jsonl")


def now_iso() -> str:
    return datetime.now(TZ_CN).isoformat(timespec="seconds")


def make_id(*parts) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _append(path: str, rec: dict) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _load(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_predictions() -> list[dict]:
    return _load(PRED_PATH)


def load_outcomes() -> list[dict]:
    return _load(OUT_PATH)


def append_prediction(rec: dict) -> bool:
    """返回 True 表示新写入，False 表示已存在（幂等）。"""
    existing = {p["prediction_id"] for p in load_predictions()}
    if rec["prediction_id"] in existing:
        return False
    _append(PRED_PATH, rec)
    return True


def append_outcome(rec: dict) -> bool:
    existing = {o["prediction_id"] for o in load_outcomes()}
    if rec["prediction_id"] in existing:
        return False
    _append(OUT_PATH, rec)
    return True


def build_prediction(symbol: str, name: str, market: str, as_of: str,
                     data_cutoff: str, horizon: int, event_def: dict,
                     probs: list[float], m0: list[float], m1: list[float],
                     model: dict, validation: dict, data_quality: dict,
                     uncertainty: dict, mode: str, extra: dict | None = None) -> dict:
    thr = event_def.get("up_excess_gt", event_def.get("up_return_gt"))
    pid = make_id(symbol, as_of, horizon, thr, model["version"], mode,
                  event_def.get("benchmark", ""))
    rec = {
        "prediction_id": pid,
        "symbol": symbol, "name": name, "market": market,
        "as_of": as_of, "data_cutoff": data_cutoff,
        "horizon_trading_days": horizon,
        "event_definition": event_def,
        "probabilities": {"up": round(probs[2], 6), "flat": round(probs[1], 6),
                          "down": round(probs[0], 6)},
        "baselines": {"m0_base_rate": {"up": round(m0[2], 6), "flat": round(m0[1], 6),
                                       "down": round(m0[0], 6)},
                      "m1_regime_freq": {"up": round(m1[2], 6), "flat": round(m1[1], 6),
                                         "down": round(m1[0], 6)}},
        "uncertainty": uncertainty,
        "model": model,
        "validation": validation,
        "data_quality": data_quality,
        "mode": mode,                      # live | walk_forward_oos
        "created_at": now_iso(),
    }
    if extra:
        rec.update(extra)
    return rec


def build_outcome(pred: dict, eval_time: str, realized_return: float,
                  realized_class: int, note: str = "") -> dict:
    p = pred["probabilities"]
    vec = {"down": p["down"], "flat": p["flat"], "up": p["up"]}
    cls = ["down", "flat", "up"][realized_class]
    brier = sum((vec[k] - (1.0 if k == cls else 0.0)) ** 2 for k in vec)
    ll = -__import__("math").log(max(vec[cls], 1e-12))
    return {
        "prediction_id": pred["prediction_id"],
        "symbol": pred["symbol"], "horizon_trading_days": pred["horizon_trading_days"],
        "as_of": pred["as_of"], "evaluation_time": eval_time,
        "realized_return": round(realized_return, 6),
        "realized_class": cls,
        "brier_score_contribution": round(brier, 6),
        "log_loss_contribution": round(ll, 6),
        "evaluation_status": "evaluated",
        "mode": pred.get("mode"),
        "note": note,
    }


def pending_predictions() -> list[dict]:
    done = {o["prediction_id"] for o in load_outcomes()}
    return [p for p in load_predictions()
            if p["prediction_id"] not in done and p.get("mode") == "live"]
