# -*- coding: utf-8 -*-
"""M2 daily_check 断言测试（research/11 断言表 A7/A9 + 触发判定方向）

运行：cd 仓库根 && python3 -m pytest tests/test_m2_daily_check.py -q
"""
import importlib.util
import json
import os

VAULT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location(
    "daily_check", os.path.join(VAULT, "system", "scripts", "daily_check.py"))
dc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dc)


# ---------- 触发方向判定（方向 bug 回归测试）----------

def _mk_ladder(trig):
    return {"decision": {"ladder": [{"id": "T", "trigger": trig, "action": "act"}]}}


def test_below_passed_and_near_and_watch():
    cfg = _mk_ladder("日线收盘跌破 23.63（11-04 突破位，不复权）")
    out = dc.parse_ladder_triggers(cfg["decision"], close=22.0, atr=1.0)
    assert out[0]["state"] == "PASSED"                      # 22.0 < 23.63
    out = dc.parse_ladder_triggers(cfg["decision"], close=24.0, atr=1.0)
    assert out[0]["state"] == "NEAR"                        # 距离 0.37 <= 1.5*ATR
    out = dc.parse_ladder_triggers(cfg["decision"], close=26.0, atr=1.0)
    assert out[0]["state"] == "WATCH"                       # 距离 2.37 > 1.5*ATR


def test_above_near_direction_fixed():
    """回归：above 未命中时 near 距离应取 level-close，不得为负值恒真"""
    cfg = _mk_ladder("日线收盘连续 2 日站上 25.48 且放量")
    out = dc.parse_ladder_triggers(cfg["decision"], close=21.0, atr=1.0)
    assert out[0]["state"] == "WATCH"                       # 距离 4.48 > 1.5*ATR（修复前误报 NEAR）


def test_below_eq_touch():
    cfg = _mk_ladder("价格触及 22.994（2% 单笔亏损预算红线）")
    out = dc.parse_ladder_triggers(cfg["decision"], close=22.994, atr=0.5)
    assert out[0]["state"] == "PASSED"                      # close == level


def test_band_trigger():
    cfg = _mk_ladder("反弹进入 25.04-25.48 压力带但放量不足（年线带冲关失败）")
    out = dc.parse_ladder_triggers(cfg["decision"], close=25.2, atr=1.0)
    assert out[0]["state"] == "IN_BAND"
    assert out[0]["level_low"] == 25.04 and out[0]["level_high"] == 25.48


def test_unparsed_explicit():
    cfg = _mk_ladder("出现极端行情时人工判断")
    out = dc.parse_ladder_triggers(cfg["decision"], close=21.0, atr=1.0)
    assert out[0]["state"] == "UNPARSED"                    # 解析失败显式标注，不伪造


# ---------- 硬位触发 ----------

def _mk_exit(risk=23.078, struct=21.75):
    return {"exit": {"risk_red_line": risk, "structure_stop": struct}}


def test_hard_levels_states():
    out = dc.hard_level_triggers(_mk_exit(), close=21.0, atr=1.0)
    by_id = {t["id"]: t["state"] for t in out}
    assert by_id["risk_red_line"] == "PASSED"               # 21.0 <= 23.078
    assert by_id["structure_stop"] == "PASSED"              # 21.0 < 21.75
    out = dc.hard_level_triggers(_mk_exit(), close=21.9, atr=1.0)
    by_id = {t["id"]: t["state"] for t in out}
    assert by_id["risk_red_line"] == "PASSED"
    assert by_id["structure_stop"] == "NEAR"                # 距离 0.15 <= 1.5*ATR


def test_hard_levels_below_near_direction_fixed():
    """回归：below 未命中（close > level）时 near 距离取 close-level，不得负值恒真"""
    out = dc.hard_level_triggers(_mk_exit(risk=23.078, struct=None), close=26.0, atr=1.0)
    assert out[0]["state"] == "WATCH"                       # 距离 2.92 > 1.5*ATR（修复前误报 NEAR）


# ---------- alert_history 幂等 ----------

def test_alert_history_idempotent():
    cfg = {"decision": {}}
    hits = [{"id": "down_1", "level": 23.63, "close": 21.0, "action": "减 200 股"}]
    dc.append_alert_history(cfg, "2026-11-23", hits)
    dc.append_alert_history(cfg, "2026-11-23", hits)        # 同日重跑
    assert len(cfg["decision"]["alert_history"]) == 1       # 去重
    dc.append_alert_history(cfg, "2026-11-24", hits)
    assert len(cfg["decision"]["alert_history"]) == 2       # 跨日新增


# ---------- pnl 重算 ----------

def test_recompute_pnl():
    cfg = {"position": {"shares": 1000, "cost": 20.0},
           "risk": {"account_principal": 100000}}
    pnl = dc.recompute_pnl(cfg, 21.0)
    assert pnl["unrealized_pnl"] == round(1000 * (21.0 - 20.0), 2)
    assert pnl["last_refreshed"]


# ---------- 新鲜度 ----------

def test_freshness_matrix_keys():
    fresh = dc.freshness_matrix(VAULT)
    assert set(fresh) >= {"执行口径.json", "data.json(看板行情)",
                          "mtf_state.json", "自选清单.md"}
    assert all("state" in v and "age_days" in v for v in fresh.values())
    # 11-22 审计已确认自选清单过期（>30 天）
    assert fresh["自选清单.md"]["state"] == "expired"


# ---------- 产出文件 ----------

def test_today_json_exists_and_valid():
    import glob
    files = glob.glob(os.path.join(VAULT, "system", "data", "today", "002241", "*.json"))
    assert files, "today 产出不存在"
    d = json.load(open(sorted(files)[-1], encoding="utf-8"))
    assert d["code"] == "002241" and d["close"] == 21.0
    assert d["hit_count"] >= 1
    for t in d["triggers"]:
        assert t["state"] in {"PASSED", "NEAR", "WATCH", "PENDING", "IN_BAND", "UNPARSED"}
