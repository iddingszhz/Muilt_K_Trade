#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
notify —— 消息推送（F14，WF-1 下游）：企业微信群机器人 + 飞书自定义机器人

凭据：trading/config/推送配置.json
  {
    "wecom_webhook_url":  "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxx",   // 可选
    "feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/xxxx"            // 可选
  }
  - 任一配置即启用该通道；两个都配则同一条摘要双发；都没配 → 优雅降级
  - 该文件含密钥，已加入 .gitignore，不进仓库（协议：Key 不写入本项目任何文件）

调用：python3 system/scripts/daily_check.py --notify（命中/逼近时推送）
幂等：system/data/today/{code}/notify_state.json 记录已推送 (date, trigger_id)，同日同触发不重发；
     状态升级（WATCH→NEAR→PASSED）视为新事件重发。
"""
import json
import os
import urllib.request

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NOTIFY_CONFIG = os.path.join(VAULT, "trading", "config", "推送配置.json")


def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _dump_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def load_webhook():
    """返回 {channel: url}。URL 为空/未配置的通道不启用。"""
    channels = {}
    why = []
    if not os.path.exists(NOTIFY_CONFIG):
        return channels, ["未找到 trading/config/推送配置.json（模板见同目录 推送配置.json.example）"]
    try:
        cfg = _load_json(NOTIFY_CONFIG)
        wecom = (cfg.get("wecom_webhook_url") or "").strip()
        feishu = (cfg.get("feishu_webhook_url") or "").strip()
        if wecom:
            channels["wecom"] = wecom
        else:
            why.append("wecom_webhook_url 为空")
        if feishu:
            channels["feishu"] = feishu
        else:
            why.append("feishu_webhook_url 为空")
        return channels, (why if not channels else [])
    except Exception as e:
        return {}, [f"推送配置解析失败：{e}"]


def build_plain(result):
    """飞书用纯文本版（飞书 text 消息不支持 markdown 语法）。"""
    md = build_markdown(result)
    plain = (md.replace("**", "").replace("> ", "").replace("## ", "")
              .replace("*", "").replace("｜", "｜"))
    return plain[:3900]


def build_markdown(result):
    """daily_check result → 企业微信 markdown 消息（markdown 语法 4096 字内）。"""
    code, name = result.get("code"), result.get("name")
    close, as_of = result.get("close"), result.get("price_as_of")
    lines = [f"**{name} {code} · 收盘触发检查 {result.get('date')}**",
             f"收盘 **{close}**（{as_of}）｜数据源 {result.get('data_source', '')[:24]}"]
    hits = [t for t in result.get("triggers", [])
            if t.get("kind") == "price" and t.get("state") == "PASSED"]
    nears = [t for t in result.get("triggers", [])
             if t.get("kind") == "price" and t.get("state") == "NEAR"]
    if hits:
        lines.append("")
        lines.append("**🔴 命中待确认**")
        for t in hits:
            lines.append(f"> {t['id']}（{t.get('level')}）→ {t.get('action')}")
    if nears:
        lines.append("")
        lines.append("**🟡 逼近（<1.5×ATR）**")
        for t in nears:
            lines.append(f"> {t['id']}（{t.get('level')}，距 {t.get('distance_pct')}%）")
    if not hits and not nears:
        lines.append("")
        lines.append("✅ 无价格触发命中")
    pnl = result.get("pnl") or {}
    lines.append("")
    lines.append(f"浮盈亏 **{pnl.get('unrealized_pnl')}**（{pnl.get('unrealized_pnl_pct')}%）")
    lines.append("*系统不自动交易，命中请到看板「今日」页复核后执行*")
    md = "\n".join(lines)
    return md[:4000]


def send_summary(result, dry=False):
    """推送 result 摘要到所有已配置通道。返回 (sent: bool, detail: str)。幂等去重基于 (date, trigger_id, state)。"""
    channels, why = load_webhook()
    if not channels:
        return False, "跳过推送：" + "；".join(why)

    today = result.get("date")
    code = result.get("code")
    state_path = os.path.join(VAULT, "system", "data", "today", code, "notify_state.json")
    sent_map = {}
    if os.path.exists(state_path):
        try:
            sent_map = _load_json(state_path)
        except Exception:
            sent_map = {}

    todo = [t for t in result.get("triggers", [])
            if t.get("kind") == "price" and t.get("state") in {"PASSED", "NEAR"}
            and sent_map.get(f"{today}:{t['id']}") != t["state"]]
    clean_key = f"{today}:__clean__"
    if not todo and result.get("hit_count", 0) == 0:
        # 无事件且未推送过"无事"摘要时也推一条（可让用户知道脚本在跑）
        if sent_map.get(clean_key):
            return False, "无新增触发事件（当日已推送过）"
        if dry:
            return False, "dry-run：无事件，不推送"
        results = _broadcast(channels, result)
        if all(ok for ok, _ in results.values()):
            sent_map[clean_key] = "sent"
            _dump_json(state_path, sent_map)
        detail = "；".join(f"{ch}:{dt}" for ch, (ok, dt) in results.items())
        return all(ok for ok, _ in results.values()), detail

    md = build_markdown(result)
    if dry:
        return False, f"dry-run：将推送 {len(todo)} 项事件 → 通道 {list(channels)}"
    results = _broadcast(channels, result, markdown=md)
    if all(ok for ok, _ in results.values()):
        for t in todo:
            sent_map[f"{today}:{t['id']}"] = t["state"]
        _dump_json(state_path, sent_map)
    detail = "；".join(f"{ch}:{dt}" for ch, (ok, dt) in results.items())
    ok_all = any(ok for ok, _ in results.values())
    return ok_all, detail


def _broadcast(channels, result, markdown=None):
    """向所有通道广播。wecom 用 markdown，feishu 用 text（其 text 不支持 md）。"""
    out = {}
    for ch, url in channels.items():
        try:
            if ch == "wecom":
                body = {"msgtype": "markdown", "markdown": {"content": markdown or build_markdown(result)}}
            elif ch == "feishu":
                body = {"msg_type": "text", "content": {"text": build_plain(result)}}
            else:
                out[ch] = (False, f"未知通道 {ch}")
                continue
            out[ch] = _post(url, body)
        except Exception as e:
            out[ch] = (False, f"推送失败：{str(e)[:100]}")
    return out


def _post(url, body):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read().decode("utf-8"))
        if resp.get("errcode") == 0:
            return True, "已推送"
        return False, f"返回 errcode={resp.get('errcode')}：{resp.get('errmsg')}"
    except Exception as e:
        return False, f"推送失败：{str(e)[:120]}"


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    print("本模块由 daily_check.py --notify 调用；单独调试：")
    print("  python3 -c \"import sys; sys.path.insert(0,'system/scripts'); "
          "from notify import load_webhook; print(load_webhook())\"")
