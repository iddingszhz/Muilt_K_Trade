#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多 Agent 分析 → 看板「多 Agent 分析」页 一键同步

用法：
  cd dashboard/goertek && python3 _build/sync_agent.py           # 校验 agent.json + 拉最新行情 + 重建
  python3 _build/sync_agent.py --no-fetch                    # 只换 agent.json，复用本地行情
  python3 _build/sync_agent.py --check                       # 只校验，不重建

职责边界：
  - 本脚本只负责「agent.json 结构校验 + 触发重建」，不生成分析内容。
  - 分析内容由交易分析团队（12 角色 5 阶段）产出，主理人把结论写进 _build/agent.json。
  - 校验失败直接退出（非 0），避免半截内容把看板打坏。

agent.json 必填字段见 REQUIRED，可选字段（notes / meta / source_dir）缺失时页面自动降级。
"""
import json, os, sys, io

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT = os.path.join(HERE, "agent.json")

REQUIRED = {
    "as_of": str,
    "position_at_analysis": dict,
    "stop_at_analysis": (int, float),
    "verdict": dict,
    "pipeline": list,
    "agents": list,
    "debate": list,
    "director": dict,
    "trader": dict,
    "risk": list,
    "risk_director": dict,
    "sources": list,
}

SUB_REQUIRED = {
    "position_at_analysis": ["shares", "cost"],
    "verdict": ["action", "text", "confidence", "bull", "bear", "headline", "detail"],
    "director": ["shares", "text", "hard_constraints"],
    "trader": ["text", "orders"],
    "risk_director": ["shares", "stop", "text", "remaining_plan"],
}

AGENT_REQUIRED = ["id", "role", "phase", "stance", "metric", "score", "headline", "points", "source"]
STANCES = {"bull", "bear", "neutral"}
# 交易员卡的 score 允许为 null（无评分，只给执行方案）
NULLABLE_SCORE = {"执行"}


def fail(msg):
    print(f"  ✗ {msg}")
    return False


def check():
    ok = True
    if not os.path.exists(AGENT):
        return fail(f"找不到 {AGENT}")

    try:
        with open(AGENT, encoding="utf-8") as f:
            a = json.load(f)
    except Exception as e:
        return fail(f"agent.json 解析失败：{e}")

    for k, t in REQUIRED.items():
        if k not in a:
            ok = fail(f"缺字段 {k}") and ok
        elif not isinstance(a[k], t):
            ok = fail(f"{k} 类型应为 {t}，实际 {type(a[k]).__name__}") and ok

    for parent, keys in SUB_REQUIRED.items():
        obj = a.get(parent) or {}
        for k in keys:
            if k not in obj:
                ok = fail(f"{parent}.{k} 缺失") and ok

    v = a.get("verdict") or {}
    if v.get("action") not in ("BUY", "SELL", "REDUCE", "HOLD", "ADD"):
        ok = fail(f"verdict.action = {v.get('action')!r}，应为 BUY/SELL/REDUCE/HOLD/ADD") and ok
    for k in ("confidence", "bull", "bear"):
        if k in v and not isinstance(v[k], (int, float)):
            ok = fail(f"verdict.{k} 应为数字") and ok

    agents = a.get("agents") or []
    if len(agents) < 4:
        ok = fail(f"agents 只有 {len(agents)} 个，至少 4 个") and ok
    seen = set()
    for i, ag in enumerate(agents):
        tag = f"agents[{i}]"
        for k in AGENT_REQUIRED:
            if k not in ag:
                ok = fail(f"{tag} 缺 {k}") and ok
        if ag.get("stance") not in STANCES:
            ok = fail(f"{tag}.stance = {ag.get('stance')!r}，应为 {STANCES}") and ok
        sc = ag.get("score")
        if sc is None:
            if ag.get("metric") not in NULLABLE_SCORE:
                ok = fail(f"{tag}.score 为空，但 metric={ag.get('metric')!r} 需要评分") and ok
        elif not isinstance(sc, (int, float)):
            ok = fail(f"{tag}.score 应为数字") and ok
        pts = ag.get("points") or []
        if not isinstance(pts, list) or len(pts) > 4:
            ok = fail(f"{tag}.points 应为 ≤4 条的列表") and ok
        for p in pts:
            if len(str(p)) > 90:
                ok = fail(f"{tag}.points 有过长条目（{len(str(p))} 字，建议 ≤55）") and ok
        if len(str(ag.get("headline", ""))) > 60:
            ok = fail(f"{tag}.headline 过长（{len(str(ag['headline']))} 字，建议 ≤28）") and ok
        if ag.get("id") in seen:
            ok = fail(f"{tag}.id={ag.get('id')!r} 重复") and ok
        seen.add(ag.get("id"))

    # 交叉校验：股数链终点应等于风险主管终裁股数
    chain = a.get("shares_chain") or []
    if chain:
        finals = [c for c in chain if c.get("final")]
        if finals and (a.get("risk_director") or {}).get("shares") != finals[-1].get("n"):
            ok = fail("shares_chain 终值与 risk_director.shares 不一致") and ok
    if a.get("director") and a.get("risk_director"):
        if a["director"].get("shares") == a["risk_director"].get("shares") and a.get("shares_chain"):
            print("  ⚠ 研究主管与风险主管股数相同——若本次终裁未改判，属正常；否则请核对")

    # 文件溯源：sources 指向的中间产物是否真实存在
    base = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))   # 仓库根
    sdir = a.get("source_dir") or "phase1"
    for s in a.get("sources") or []:
        f = s.get("file")
        if not f:
            continue
        p = os.path.join(base, "analysis", "trading-agent", sdir, f)
        if not os.path.exists(p):
            print(f"  ⚠ 来源文件不存在：analysis/trading-agent/{sdir}/{f}")

    if ok:
        print(f"  ✓ agent.json 校验通过：{a.get('as_of')} · {len(agents)} 个角色 · "
              f"{len(a.get('debate') or [])} 轮辩论 · {len(a.get('sources') or [])} 份来源")
    return ok


def main():
    args = sys.argv[1:]
    print("== 多 Agent 分析页同步 ==")
    print("[1/2] 校验 agent.json")
    if not check():
        print("\n校验未通过，已中止（看板保持上一版）。")
        sys.exit(2)
    if "--check" in args:
        print("仅校验模式，结束。")
        return

    print("[2/2] 重建看板")
    sys.path.insert(0, HERE)
    import rebuild

    # 透传标的与预算参数，避免同步多 Agent 页时恒定为歌尔
    code = name = None
    budget = None
    for i, a in enumerate(args):
        if a == "--code" and i + 1 < len(args):
            code = args[i + 1]
        elif a == "--name" and i + 1 < len(args):
            name = args[i + 1]
        elif a == "--budget" and i + 1 < len(args):
            try:
                budget = float(args[i + 1])
            except ValueError:
                pass
    rebuild.main(refetch="--no-fetch" not in args,
                 code=code, name=name, budget=budget)


if __name__ == "__main__":
    main()
