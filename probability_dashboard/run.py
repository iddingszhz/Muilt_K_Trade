"""概率决策看板 · 一键流水线

    python3 probability_dashboard/run.py               # 联网取数 + 全流程 + 重建看板
    python3 probability_dashboard/run.py --offline     # 只用本地缓存
    python3 probability_dashboard/run.py --no-build    # 只算数据，不出 HTML

输出：
    probability_dashboard/data/*.json            机器可读结果（看板唯一数据源）
    probability_dashboard/output/概率决策看板.html  单文件看板
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engine import config as C
from engine import data as D
from engine import features as F
from engine import models as M
from engine import validate as V
from engine import store as S
from engine import decision as DEC
from engine.features import CLASS_NAMES

TZ_CN = timezone(timedelta(hours=8))


def log(msg):
    print(f"[概率看板] {msg}", flush=True)


# ---------------- 持仓口径（只读） ----------------

def load_positions() -> dict:
    """读 trading/config/执行口径.json（只读，不写回）。"""
    p = os.path.join(C.VAULT, "trading", "config", "执行口径.json")
    out = {}
    if os.path.exists(p):
        try:
            cfg = C.read_json(p, {}) or {}
            pos = cfg.get("position") or {}
            if cfg.get("code") and pos.get("shares"):
                out[cfg["code"]] = {"shares": int(pos["shares"]),
                                    "cost": float(pos.get("cost") or 0),
                                    "source": "trading/config/执行口径.json",
                                    "as_of": pos.get("as_of")}
        except Exception as e:                       # noqa: BLE001
            log(f"⚠ 读取执行口径失败：{e}")
    return out


def git_commit() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=C.VAULT,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "unknown"
    except Exception:                                # noqa: BLE001
        return "unknown"


# ---------------- 相关性检查 ----------------

def correlation_pairs(feat: dict, threshold: float = 0.8) -> list[dict]:
    names = feat["feature_names"]
    idx = range(feat["valid_from"], len(feat["X"]))
    X = np.array([[feat["X"][i][j] for j in range(len(names))] for i in idx], dtype=float)
    if len(X) < 30:
        return []
    cm = np.corrcoef(X.T)
    out = []
    for a in range(len(names)):
        for b in range(a + 1, len(names)):
            if abs(cm[a, b]) >= threshold:
                out.append({"a": names[a], "b": names[b],
                            "r": round(float(cm[a, b]), 3)})
    out.sort(key=lambda x: -abs(x["r"]))
    return out


def evidence_list(feat: dict, i: int, explain: list[dict]) -> list[dict]:
    names = feat["feature_names"]
    spec = {f[0]: f for f in feat["feature_spec"]}
    contrib = {e["idx"]: e["contribution"] for e in explain}
    hist = [[feat["X"][k][j] for k in range(feat["valid_from"], len(feat["X"]))]
            for j in range(len(names))]
    out = []
    for j, nm in enumerate(names):
        v = feat["X"][i][j]
        col = [x for x in hist[j] if x is not None]
        pct = (sum(1 for x in col if x <= v) / len(col)) if (col and v is not None) else None
        out.append({
            "name": nm, "cn": spec[nm][1], "group": spec[nm][2],
            "definition": spec[nm][3],
            "value": round(v, 5) if v is not None else None,
            "percentile": round(pct, 3) if pct is not None else None,
            "contribution": round(contrib.get(j, 0.0), 5),
            "direction": "支持上涨" if contrib.get(j, 0.0) > 0 else "支持下跌",
            "source": "hithink 前复权日线（本地缓存）",
            "observed_at": feat["dates"][i],
            "quality_status": "ok" if v is not None else "missing",
        })
    out.sort(key=lambda e: -abs(e["contribution"]))
    return out


def probability_interval(probs: list[float], train_n: int, horizon: int,
                         kappa: float = 100.0) -> dict:
    """贝叶斯区间：Dirichlet(κ·π0) 先验 + 有效样本量下的后验标准差。

    标签按 horizon 前视生成、相邻样本重叠，有效独立样本约为 train_n/horizon；
    用全量 train_n 会把区间算得过窄。区间只表达"这个概率有多不确定"，
    不改变点估计，也不用于推翻主用模型的选择。
    """
    n_eff = max(1, int(train_n) // max(1, horizon))
    post_n = kappa + n_eff
    interval = {}
    for k, name in ((2, "up"), (1, "flat"), (0, "down")):
        p = float(probs[k])
        sd = math.sqrt(max(p * (1.0 - p), 1e-12) / (post_n + 1.0))
        interval[name] = [round(max(0.0, p - 1.96 * sd), 4),
                          round(min(1.0, p + 1.96 * sd), 4)]
    spread = float(probs[2]) - float(probs[0])
    ent = -sum(p * math.log(p) for p in probs if p > 0)
    up_iv, down_iv = interval["up"], interval["down"]
    # 方向可区分 = 上涨与下跌的 95% 区间不重叠（保守口径，等价于差值超出抽样误差）
    separable = bool(up_iv[1] < down_iv[0] or down_iv[1] < up_iv[0])
    return {"method": "dirichlet_posterior_interval", "kappa": kappa,
            "n_eff_train": n_eff, "interval": interval,
            "spread_pp": round(spread * 100, 2),
            "entropy": round(ent, 4),
            "entropy_max": round(math.log(3), 4),
            "direction_separable": separable,
            "low_discrimination": not separable,
            "note": ("区间 = 后验均值 ±1.96σ，σ 由 Dirichlet(κ=100) 后验给出，"
                     "n_eff_train = 训练样本 / horizon（标签重叠修正）。"
                     "上涨与下跌区间重叠时，单次方向判断不显著。")}


def select_active(ev: dict) -> dict:
    """按预注册规则选择主用模型（见 config.model.selection_rule）。

    显著性一律用块 bootstrap（块长 = horizon）：标签按前视生成、区间互相重叠，
    iid 重抽样会低估方差，把噪声判成显著。只有块重抽样下 5% 分位仍 > 0 才升级。
    """
    b0, b1, b2 = ev["brier_base"], ev["brier_regime"], ev["brier"]
    blk = ev["bootstrap"].get("block", 1)
    best = min([("M0", b0), ("M1", b1), ("M2", b2)], key=lambda x: x[1])
    active, reason = "M0", "M0 基准率的样本外 Brier 最低"
    if best[0] == "M2" and ev["bootstrap"]["p05"] > 0:
        active = "M2"
        reason = (f"M2 样本外 Brier {b2:.4f} 低于基准 {b0:.4f}，"
                  f"块 bootstrap(块长 {blk}) 5% 分位 {ev['bootstrap']['p05']:+.4f} > 0")
    elif best[0] == "M1" and (b0 - b1) > 0.002 and ev["bootstrap_regime"]["p05"] > 0:
        active = "M1"
        reason = (f"M1 条件频率 Brier {b1:.4f} 优于基准 {b0:.4f} 超过 0.002，"
                  f"块 bootstrap 5% 分位 {ev['bootstrap_regime']['p05']:+.4f} > 0")
    elif ev["edge_status"] == "iid_only_gain":
        reason = (f"M2 {b2:.4f} 在 iid 重抽样下看似优于基准 {b0:.4f}，"
                  f"但块 bootstrap(块长 {blk}) 5% 分位 {ev['bootstrap']['p05']:+.4f} ≤ 0，"
                  f"增益不稳健，不升级")
    else:
        reason = (f"未通过增益门槛：M2 {b2:.4f} / M1 {b1:.4f} vs 基准 {b0:.4f}，"
                  f"块 bootstrap(块长 {blk}) 5% 分位 {ev['bootstrap']['p05']:+.4f}")
    return {"active": active, "reason": reason,
            "status": "ok" if active != "M0" else "degraded",
            "bootstrap_block": blk,
            "effective_n": ev.get("effective_n"),
            "edge_status": ev.get("edge_status"),
            "brier": {"M0": b0, "M1": b1, "M2": b2}}


def l2_sensitivity(feat: dict, thr: float, h: int, cfg: dict, fwd=None,
                   current: dict | None = None) -> list[dict]:
    """L2 敏感性诊断：若 Brier 随正则化单调下降，说明信号薄弱而非参数没调好。"""
    out = []
    for l2 in cfg["model"].get("l2_sensitivity_grid", []):
        if abs(l2 - cfg["model"]["l2"]) < 1e-12:
            continue
        m = dict(cfg["model"])
        m["l2"] = l2
        wf = M.walk_forward(feat, thr, h, m, fwd=fwd)
        if not wf["oos"]:
            continue
        ev = V.evaluate_oos(wf["oos"], cfg["calibration"], horizon=h)
        out.append({"l2": l2, "brier": ev["brier"], "ece": ev["ece"],
                    "acc": ev["acc"], "n": ev["n"]})
    cur = current or {}
    out.append({"l2": cfg["model"]["l2"],
                "brier": cur.get("brier"), "ece": cur.get("ece"),
                "acc": cur.get("acc"), "n": cur.get("n"),
                "note": "当前配置"})
    out.sort(key=lambda x: x["l2"])
    return out


# ---------------- 主流程 ----------------

def run(offline: bool = False) -> dict:
    cfg = C.load_config()
    key = C.load_api_key() if not offline else ""
    positions = load_positions()
    commit = git_commit()
    now = datetime.now(TZ_CN)
    log(f"配置 v{cfg['version']}｜{'离线' if offline else '联网'}｜标的 {len(cfg['symbols'])} 只")

    # 1) 取数 + 质量
    all_bars, quality, metas = {}, {}, {}
    for sym in cfg["symbols"]:
        code = sym["code"]
        try:
            rows, meta, warns = D.get_bars(code, sym["ths"], key, offline=offline)
        except Exception as e:                        # noqa: BLE001
            log(f"✗ {code} {sym['name']} 取数失败：{e}")
            quality[code] = {"status": "invalid", "error": str(e)}
            continue
        all_bars[code], metas[code] = rows, meta
        for w in warns:
            log(f"⚠ {w}")
        log(f"✓ {code} {sym['name']} {len(rows)} 根 bar {rows[0]['date']} → {rows[-1]['date']}")

    if not all_bars:
        raise SystemExit("无任何可用行情数据，终止（不生成虚构数据）")

    calendar = D.trading_calendar([r["date"] for rows in all_bars.values() for r in rows])
    for code, rows in all_bars.items():
        quality[code] = D.quality_check(rows, calendar)
        if metas.get(code, {}).get("intraday_bar_dropped"):
            quality[code]["issues"].append(
                {"level": "info", "code": "INTRADAY_BAR_DROPPED",
                 "detail": "末根为当日未收盘 bar，已剔除，按上一交易日收盘建模"})

    # 2) 指数：既是展示层，也是超额事件定义的基准（必需）
    try:
        idx_rows, idx_meta = D.get_index_cached(cfg["market_index"]["code"], key,
                                                offline=offline)
    except Exception as e:                            # noqa: BLE001
        raise SystemExit(f"指数基准不可用，无法计算超额收益：{e}")
    idx_close = {r["date"]: r["close"] for r in idx_rows}
    cl = [r["close"] for r in idx_rows]
    log(f"✓ 指数 {cfg['market_index']['name']} {len(idx_rows)} 根 bar "
        f"{idx_rows[0]['date']} → {idx_rows[-1]['date']}")
    market = {
        "available": True, "name": cfg["market_index"]["name"],
        "code": cfg["market_index"]["code"],
        "date": idx_rows[-1]["date"], "close": round(cl[-1], 2),
        "chg_1d": round(cl[-1] / cl[-2] - 1, 4),
        "chg_5d": round(cl[-1] / cl[-6] - 1, 4) if len(cl) > 6 else None,
        "chg_20d": round(cl[-1] / cl[-21] - 1, 4) if len(cl) > 21 else None,
        "chg_60d": round(cl[-1] / cl[-61] - 1, 4) if len(cl) > 61 else None,
        "series": [{"d": r["date"], "c": r["close"]} for r in idx_rows[-120:]],
        "bars": len(idx_rows), "first_date": idx_rows[0]["date"],
        "meta": idx_meta,
    }

    # 3) 每个标的 × 每个期限
    symbols_out = []
    validations = {}
    for sym in cfg["symbols"]:
        code = sym["code"]
        if code not in all_bars:
            symbols_out.append({"code": code, "name": sym["name"], "available": False,
                                "reason": quality[code].get("error", "数据缺失")})
            continue
        rows = all_bars[code]
        feat = F.build_features(rows)
        i_last = len(rows) - 1
        price_model, prev_model = rows[-1]["close"], rows[-2]["close"]
        chg = price_model / prev_model - 1
        # 展示/决策用真实价格；若前复权早期有非正价，建模序列已切后复权，价格水平不同
        price = float(metas[code].get("display_price") or price_model)
        prev = price / (1 + chg) if chg > -1 else price
        state = F.describe_state(feat, i_last)
        corr = correlation_pairs(feat)
        pos = positions.get(code, {"shares": 0, "cost": 0, "source": "无持仓记录"})

        # 基准对齐：逐日取上证收盘，缺失为 None（不做插值）
        dates = [r["date"] for r in rows]
        bench = [idx_close.get(d) for d in dates]
        bench_missing = sum(1 for b in bench if b is None)
        if bench_missing:
            log(f"  ⚠ {code}: {bench_missing} 个交易日缺指数收盘（这些时点不参与超额计算）")

        def excess_returns(h: int):
            """fwd[i] = 个股 h 日收益 − 指数同期收益；任一端缺失则 None。"""
            out = [None] * len(dates)
            for i in range(len(dates) - h):
                b0, b1 = bench[i], bench[i + h]
                if b0 and b1:
                    out[i] = (rows[i + h]["close"] / rows[i]["close"]
                              - b1 / b0)
            return out

        horizons_out = {}
        for h in cfg["event"]["horizons"]:
            thr = cfg["event"]["thresholds"][str(h)]
            fwd = excess_returns(h)
            wf = M.walk_forward(feat, thr, h, cfg["model"], fwd=fwd)
            if not wf["oos"]:
                horizons_out[h] = {"available": False, "reason": wf["meta"].get("error")}
                continue
            ev = V.evaluate_oos(wf["oos"], cfg["calibration"], horizon=h)
            stats = M.class_conditional_stats(feat["close"], thr, h, fwd=fwd)
            drift = V.drift_check(wf["oos"])
            event_def = {"basis": "excess",
                         "benchmark": cfg["event"]["benchmark"],
                         "up_excess_gt": thr, "down_excess_lt": -thr,
                         "flat_between": [-thr, thr],
                         "price_basis": metas[code].get("price_basis",
                                                        cfg["event"]["price_basis"]),
                         "definition": cfg["event"]["definition_note"]}
            live = wf["live"]
            sel = select_active(ev)
            active_probs = {"M0": live["m0"], "M1": live["m1"], "M2": live["probs"]}[sel["active"]]
            model_meta = {"model_id": cfg["model"]["model_id"] if sel["active"] == "M2" else sel["active"].lower(),
                          "version": cfg["model"]["version"],
                          "type": cfg["model"]["type"] if sel["active"] == "M2" else "baseline",
                          "feature_version": F.FEATURE_VERSION,
                          "params_version": cfg["version"],
                          "train_n": live["train_n"],
                          "code_commit": commit,
                          "active_model": sel["active"],
                          "active_reason": sel["reason"],
                          "model_status": sel["status"]}
            val_meta = {"sample_size": ev["n"],
                        "brier_score": ev["brier"],
                        "brier_base": ev["brier_base"],
                        "calibration_status": ev["calibration_status"],
                        "edge_status": ev["edge_status"]}
            uncertainty = probability_interval(active_probs, live["train_n"], h)

            # 4) 落库（live + 最近 OOS 样本）
            rec = S.build_prediction(
                symbol=code, name=sym["name"], market="CN_A",
                as_of=now.isoformat(timespec="seconds"),
                data_cutoff=f"{live['date']}T15:00:00+08:00",
                horizon=h, event_def=event_def, probs=active_probs,
                m0=live["m0"], m1=live["m1"], model=model_meta,
                validation=val_meta,
                data_quality={"status": quality[code]["status"],
                              "warnings": [i["detail"] for i in quality[code]["issues"]]},
                uncertainty=uncertainty, mode="live",
                extra={"regime_key": live["regime_key"],
                       "probs_by_model": {"M0": live["m0"], "M1": live["m1"],
                                          "M2": live["probs"]},
                       "explain": live["explain"]})
            S.append_prediction(rec)
            for o in wf["oos"][-150:]:
                orec = S.build_prediction(
                    symbol=code, name=sym["name"], market="CN_A",
                    as_of=f"{o['date']}T15:00:00+08:00",
                    data_cutoff=f"{o['date']}T15:00:00+08:00",
                    horizon=h, event_def=event_def, probs=o["probs"],
                    m0=o["m0"], m1=o["m1"], model=model_meta,
                    validation={"sample_size": o["train_n"], "brier_score": None,
                                "calibration_status": "walk_forward"},
                    data_quality={"status": quality[code]["status"], "warnings": []},
                    uncertainty=uncertainty, mode="walk_forward_oos",
                    extra={"regime_key": o.get("regime"), "train_n": o["train_n"]})
                if S.append_prediction(orec):
                    S.append_outcome(S.build_outcome(
                        orec, eval_time=f"{o['date']}T15:00:00+08:00",
                        realized_return=o["ret"], realized_class=o["label"],
                        note="walk-forward 样本外预测，到期结果已实现"))

            horizons_out[h] = {
                "available": True, "threshold": thr, "event_def": event_def,
                "probs": {"up": round(active_probs[2], 4),
                          "flat": round(active_probs[1], 4),
                          "down": round(active_probs[0], 4)},
                "probs_by_model": {
                    "M0": {"up": round(live["m0"][2], 4), "flat": round(live["m0"][1], 4),
                           "down": round(live["m0"][0], 4)},
                    "M1": {"up": round(live["m1"][2], 4), "flat": round(live["m1"][1], 4),
                           "down": round(live["m1"][0], 4)},
                    "M2": {"up": round(live["probs"][2], 4), "flat": round(live["probs"][1], 4),
                           "down": round(live["probs"][0], 4)},
                },
                "active_model": sel["active"], "selection": sel,
                "regime": live["regime_key"],
                "baseline_m0": {"up": round(live["m0"][2], 4),
                                "flat": round(live["m0"][1], 4),
                                "down": round(live["m0"][0], 4)},
                "baseline_m1": {"up": round(live["m1"][2], 4),
                                "flat": round(live["m1"][1], 4),
                                "down": round(live["m1"][0], 4)},
                "validation": ev, "drift": drift,
                "class_stats": {str(k): {kk: round(vv, 5) if isinstance(vv, float) else vv
                                         for kk, vv in v.items()} for k, v in stats.items()},
                "train_n": live["train_n"],
                "prediction_id": rec["prediction_id"],
                "uncertainty": uncertainty,
                "explain": live["explain"],
                # 归因恒来自 M2；当主用模型不是 M2 时，这些数值不参与当前概率
                "explain_source": "M2",
                "explain_applies_to_active": sel["active"] == "M2",
                "timeline": ([{"d": o["date"], "p": round(o["probs"][2], 4)}
                              for o in wf["oos"][-90:]] if h == 5 else None),
                "l2_sensitivity": (l2_sensitivity(feat, thr, h, cfg, fwd=fwd, current=ev)
                                   if h == cfg["decision"]["horizon_for_decision"] else None),
            }
            validations[f"{code}_{h}"] = ev
            log(f"  {code} h={h}d P(up)={active_probs[2]:.3f}[{sel['active']}] "
                f"Brier={ev['brier']:.4f}(基准 {ev['brier_base']:.4f}) "
                f"ECE={ev['ece']:.3f} {ev['calibration_status']}")

        # 5) 决策（用 config 指定期限的概率）
        h_dec = cfg["decision"]["horizon_for_decision"]
        hd = horizons_out.get(h_dec) or next(
            (v for v in horizons_out.values() if v.get("available")), None)
        decision = None
        if hd:
            probs = [hd["probs"]["down"], hd["probs"]["flat"], hd["probs"]["up"]]
            stats = {int(k): v for k, v in hd["class_stats"].items()}
            bh = [b for b in (bench[i + h_dec] / bench[i] - 1 if bench[i] and bench[i + h_dec]
                              else None for i in range(len(dates) - h_dec)) if b is not None]
            bench_ret = sum(bh) / len(bh) if bh else 0.0
            decision = DEC.build_candidates(
                price=price, prev_close=prev, probs=probs, class_stats=stats,
                position=pos, cfg=cfg, board=sym["board"],
                as_of=now.isoformat(timespec="seconds"),
                date_str=rows[-1]["date"], bench_return=bench_ret)
            decision["horizon"] = h_dec
            decision["prediction_id"] = hd["prediction_id"]
            decision["evidence_used"] = [
                {"name": e["cn"], "value": e["value"], "contribution": e["contribution"]}
                for e in evidence_list(feat, i_last, hd.get("explain") or [])[:6]]

        symbols_out.append({
            "code": code, "name": sym["name"], "board": sym["board"], "available": True,
            "price": round(price, 2), "prev_close": round(prev, 2),
            "chg": round(chg, 4),
            "model_price": round(price_model, 3),
            "price_basis": metas[code].get("price_basis", "前复权"),
            "amount": rows[-1]["amount"], "volume": rows[-1]["volume"],
            "date": rows[-1]["date"],
            "state": state, "quality": quality[code], "meta": metas[code],
            "position": {"shares": pos.get("shares", 0), "cost": pos.get("cost", 0),
                         "source": pos.get("source")},
            "horizons": {str(k): v for k, v in horizons_out.items()},
            # 证据统一取「决策期限」模型的归因，避免与决策页出现同一特征两个数值
            "evidence": evidence_list(feat, i_last, (hd or {}).get("explain") or []),
            "evidence_horizon": h_dec,
            "evidence_source": "M2",
            "evidence_applies_to_active": (hd or {}).get("active_model") == "M2",
            "correlations": corr,
            "decision": decision,
            "bars_tail": [{"d": r["date"], "c": r["close"]} for r in rows[-120:]],
            "spark": {"ma20": round(feat["ma20"][i_last], 3) if feat["ma20"][i_last] else None,
                      "ma60": round(feat["ma60"][i_last], 3) if feat["ma60"][i_last] else None,
                      "rsi": round(feat["rsi"][i_last], 1) if feat["rsi"][i_last] else None,
                      "atr_pct": round(feat["X"][i_last][9], 4)},
        })

    # 6) 模型卡 + 漂移总览
    card = {
        "model_id": cfg["model"]["model_id"], "version": cfg["model"]["version"],
        "type": cfg["model"]["type"], "feature_version": F.FEATURE_VERSION,
        "features": [{"name": f[0], "cn": f[1], "group": f[2], "definition": f[3]}
                     for f in F.FEATURE_SPEC],
        "params": {k: cfg["model"][k] for k in
                   ("l2", "learning_rate", "epochs", "min_train_samples",
                    "refit_every", "warmup_bars", "seed")},
        "code_commit": commit, "trained_at": now.isoformat(timespec="seconds"),
        "data_sources": {code: metas.get(code, {}) for code in all_bars},
        "validation_by_horizon": {k: {"brier": v.get("brier"), "brier_base": v.get("brier_base"),
                                      "ece": v.get("ece"), "n": v.get("n"),
                                      "edge": v.get("edge_status"),
                                      "cal": v.get("calibration_status")}
                                  for k, v in validations.items()},
        "notes": [
            "M2 为多项逻辑回归，概率来自确定性计算，非 AI 文本生成",
            "验证为扩展窗口 walk-forward，训练集只含标签已实现的样本",
            "未做后验校准（Platt/Isotonic），v1 只报告 ECE",
        ],
    }

    payload = {
        "generated_at": now.isoformat(timespec="seconds"),
        "config_version": cfg["version"],
        "config": {k: cfg[k] for k in ("event", "costs", "constraints", "decision",
                                       "calibration", "model")},
        "market": market,
        "symbols": symbols_out,
        "model_card": card,
        "quality": quality,
        "store": {"predictions": len(S.load_predictions()),
                  "outcomes": len(S.load_outcomes()),
                  "pending": len(S.pending_predictions())},
        "positions_source": positions,
        "disclaimer": ("本看板是研究与决策辅助工具：概率为统计估计而非保证，"
                       "不构成投资建议，不会自动下单，所有交易需用户确认。"),
    }
    C.write_json(os.path.join(C.DATA_DIR, "dashboard_payload.json"), payload)
    log(f"payload 已写入 data/dashboard_payload.json（预测 {payload['store']['predictions']} 条，"
        f"复盘 {payload['store']['outcomes']} 条）")
    return payload


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="只用本地缓存")
    ap.add_argument("--no-build", action="store_true", help="不出 HTML")
    a = ap.parse_args()
    payload = run(offline=a.offline)
    if not a.no_build:
        from engine.build_dashboard import build
        out = build(payload)
        log(f"完成：{out}")


if __name__ == "__main__":
    main()
