# -*- coding: utf-8 -*-
"""F14/F14b notify 推送测试：markdown/纯文本构造、双通道广播、幂等去重

运行：cd 仓库根 && python3 -m pytest tests/test_m5_notify.py -q
"""
import importlib.util
import json
import os

VAULT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location(
    "notify", os.path.join(VAULT, "system", "scripts", "notify.py"))
nf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(nf)

RESULT = {
    "date": "2026-11-23", "code": "002241", "name": "歌尔股份",
    "close": 21.0, "price_as_of": "2026-11-20", "hit_count": 2,
    "data_source": "hithink-finance 同花顺官方 · 前复权",
    "triggers": [
        {"id": "structure_stop", "kind": "price", "state": "PASSED",
         "level": 21.75, "action": "清仓"},
        {"id": "structure_stop2", "kind": "price", "state": "NEAR",
         "level": 20.6, "distance_pct": -1.9, "action": "清仓(保留仓)"},
    ],
    "pnl": {"unrealized_pnl": -4285.6, "unrealized_pnl_pct": -15.6},
}


def test_markdown_contains_hits_and_pnl():
    md = nf.build_markdown(RESULT)
    assert "🔴 命中待确认" in md and "structure_stop" in md
    assert "🟡 逼近" in md and "-4285.6" in md and "不自动交易" in md
    assert len(md) <= 4000


def test_plain_strips_markdown():
    plain = nf.build_plain(RESULT)
    assert "**" not in plain and "> " not in plain       # 飞书 text 不支持 md
    assert "structure_stop" in plain and "-4285.6" in plain


def test_load_webhook_dual_channel(tmp_path, monkeypatch):
    cfg = tmp_path / "推送配置.json"
    cfg.write_text(json.dumps({
        "wecom_webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=AAA",
        "feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/BBB"}), encoding="utf-8")
    monkeypatch.setattr(nf, "NOTIFY_CONFIG", str(cfg))
    channels, why = nf.load_webhook()
    assert set(channels) == {"wecom", "feishu"} and not why


def test_load_webhook_empty_degrades(tmp_path, monkeypatch):
    cfg = tmp_path / "推送配置.json"
    cfg.write_text(json.dumps({"wecom_webhook_url": "", "feishu_webhook_url": ""}), encoding="utf-8")
    monkeypatch.setattr(nf, "NOTIFY_CONFIG", str(cfg))
    channels, why = nf.load_webhook()
    assert channels == {} and len(why) == 2


def test_broadcast_channel_bodies(monkeypatch):
    """企微收 markdown、飞书收 text；返回逐通道结果"""
    bodies = {}
    def fake_post(url, body):
        bodies[url] = body
        return True, "已推送"
    monkeypatch.setattr(nf, "_post", fake_post)
    channels = {"wecom": "https://qyapi/AAA", "feishu": "https://feishu/BBB"}
    out = nf._broadcast(channels, RESULT)
    assert bodies["https://qyapi/AAA"]["msgtype"] == "markdown"
    assert bodies["https://feishu/BBB"]["msg_type"] == "text"
    assert all(ok for ok, _ in out.values())


def test_dedupe_state_upgrade_resend(tmp_path, monkeypatch):
    """已推送 PASSED 不重发；状态升级 NEAR 重发（notify_state 隔离到 tmp）"""
    import sys
    sys.path.insert(0, os.path.join(VAULT, "system", "scripts"))
    state_dir = tmp_path / "系统" / "数据" / "today" / "002241"
    state_dir.mkdir(parents=True)
    sp = state_dir / "notify_state.json"
    sp.write_text(json.dumps({"2026-11-23:structure_stop": "PASSED"}), encoding="utf-8")
    orig = nf.VAULT
    nf.VAULT = str(tmp_path)
    try:
        cfg = tmp_path / "推送配置.json"
        cfg.write_text(json.dumps({"feishu_webhook_url": "https://feishu/BBB"}), encoding="utf-8")
        monkeypatch.setattr(nf, "NOTIFY_CONFIG", str(cfg))
        posted = []
        monkeypatch.setattr(nf, "_post", lambda url, body: (posted.append(body), (True, "ok"))[1])
        ok, detail = nf.send_summary(RESULT)
        assert ok and "structure_stop2" in json.dumps(posted)
        assert json.dumps(posted).count("structure_stop\"") == 0  # 已推送项不重发
    finally:
        nf.VAULT = orig
