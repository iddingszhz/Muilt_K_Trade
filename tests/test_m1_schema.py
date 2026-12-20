# -*- coding: utf-8 -*-
"""M1 schema 断言测试（research/11 §2 A7 子集 + 09 不变量）

运行：cd 仓库根 && python3 -m pytest tests/ -q
"""
import json
import os
import re

import pytest

VAULT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(VAULT, "trading", "config", "执行口径.json")
PLANS = os.path.join(VAULT, "trading", "trade_plans")

VALID_DECISION_STATUS = {"DRAFT", "PENDING_APPROVAL", "ACTIVE",
                         "INVALIDATED", "COMPLETED", "REVIEWED"}
VALID_PLAN_STATUS = {"Draft", "Active", "Triggered", "Executed",
                     "Invalidated", "Completed", "Reviewed", "Superseded"}


@pytest.fixture(scope="module")
def cfg():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


# ---------- 口径 schema v1.3 ----------

def test_decision_status_exists_and_valid(cfg):
    d = cfg["decision"]
    assert d["status"] in VALID_DECISION_STATUS


def test_decision_status_history_appended(cfg):
    hist = cfg["decision"]["status_history"]
    assert isinstance(hist, list) and len(hist) >= 1
    for h in hist:
        assert {"at", "to", "by"} <= set(h)


def test_decision_new_fields_present(cfg):
    d = cfg["decision"]
    assert "source_run" in d
    assert set(d["user_override"]) >= {"at", "reason"}
    assert isinstance(d["alert_history"], list)


def test_pnl_last_refreshed(cfg):
    pnl = cfg["position"]["pnl"]
    assert "last_refreshed" in pnl
    # ISO 格式粗校验
    assert re.match(r"\d{4}-\d{2}-\d{2}T", str(pnl["last_refreshed"]))


def test_schema_version_marker(cfg):
    assert cfg.get("schema_version") == "1.3"


# ---------- 口径不变量（09 §4）----------

def test_position_shares_lot_size(cfg):
    shares = cfg["position"]["shares"]
    assert shares % 100 == 0


def test_ladder_prices_present(cfg):
    ladder = cfg["decision"]["ladder"]
    assert len(ladder) >= 5
    for item in ladder:
        assert "trigger" in item and "action" in item


def test_old_fields_untouched(cfg):
    """只增不改校验：关键旧字段语义仍在（M3 后现行裁决为 Q1 方案A 采纳的 11-19 终裁）"""
    assert cfg["decision"]["action"] == "SELL"
    assert cfg["decision"]["target_shares"] == 0
    assert cfg["position"]["shares"] == 1100
    assert cfg["version"] == "1.2"          # 原版本号不动，schema_version 独立标记


def test_decision_history_superseded(cfg):
    """旧裁决留痕：11-06 HOLD → decision_history[-1] SUPERSEDED"""
    hist = cfg.get("decision_history") or []
    assert len(hist) >= 1
    last = hist[-1]
    assert last["action"] == "HOLD_CONDITIONAL"
    assert last["status"] == "SUPERSEDED"
    assert last["superseded_at"]


# ---------- 计划 front-matter ----------

def test_all_plans_have_status():
    files = [f for f in os.listdir(PLANS) if f.endswith("交易计划.md")]
    assert len(files) == 6        # 5 份存量 + 2026-11-23 --decision 同源留档
    for fn in files:
        head = open(os.path.join(PLANS, fn), encoding="utf-8").read().split("---")[1]
        m = re.search(r"^status: (\S+)", head, re.M)
        assert m, f"{fn} 缺 status"
        assert m.group(1) in VALID_PLAN_STATUS, f"{fn} status 非法: {m.group(1)}"


def test_20261030_invalidated():
    head = open(os.path.join(PLANS, "2026-10-30-歌尔股份-交易计划.md"),
                encoding="utf-8").read().split("---")[1]
    assert re.search(r"^status: Invalidated$", head, re.M)


def test_20261106_superseded():
    head = open(os.path.join(PLANS, "2026-11-06-歌尔股份-交易计划.md"),
                encoding="utf-8").read().split("---")[1]
    assert re.search(r"^status: Superseded$", head, re.M)


def test_20261123_active():
    head = open(os.path.join(PLANS, "2026-11-23-歌尔股份-交易计划.md"),
                encoding="utf-8").read().split("---")[1]
    assert re.search(r"^status: Active$", head, re.M)
    assert re.search(r'linked_decision: "2026-11-23', head)
