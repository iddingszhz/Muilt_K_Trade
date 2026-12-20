# -*- coding: utf-8 -*-
"""
多周期分析 CLI

用法：
    cd system/scripts && python3 -m mtf 002241 歌尔股份
    python3 -m mtf 002241 歌尔股份 --cache     # 只用本地 CSV，不联网

产出：
    system/data/kline_cache/{code}/{daily,weekly,monthly}.csv
    system/data/kline_cache/{code}/mtf_state.json
    system/data/stock_technical/YYYY-MM-DD-{name}-多周期分析.md
"""

import os
import sys
import json

VAULT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
SYSTEM_DIR = os.path.join(VAULT_DIR, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)         # system/m30_fetch.py（30min 展示层）

from . import fetch, state as st, report
from .config import load_holdings, load_prev, slim, state_path


# ---------- 主流程 ----------

def run(code="002241", name=None, use_cache=False):
    code_full = fetch.to_thscode(code)
    pure = str(code).split(".")[0]

    print(f"📊 多周期分析 {name or pure}（{code_full}）")
    bars = fetch.fetch_all(pure, use_cache=use_cache)
    for tf, b in bars.items():
        print(f"   {tf:8s} {len(b):5d} 根  {b[0]['t']} → {b[-1]['t']}")

    # 30 分钟（展示层）：独立数据源（akshare 新浪源），失败不影响三周期
    try:
        import m30_fetch
        m30_bars, _ = m30_fetch.fetch_m30(pure, allow_network=not use_cache)
        if m30_bars:
            bars["m30"] = m30_bars
            print(f"   {'m30':8s} {len(m30_bars):5d} 根  {m30_bars[0]['t']} → {m30_bars[-1]['t']}")
    except Exception as e:
        print(f"   ⚠ 30min 不可用（不影响三周期）：{e}")

    prev = slim(load_prev(pure))
    holdings = load_holdings(pure)
    if holdings:
        print(f"   持仓 {holdings['shares']} 股 @ {holdings['cost']}")

    s = st.build_state(code_full, name or pure, bars, holdings=holdings, prev=prev)

    # 写 JSON
    out_json = os.path.join(fetch.CACHE_DIR, pure, "mtf_state.json")
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)

    # 写 Markdown
    md = report.save(s)

    print(f"\n✅ M={s['monthly']['M']}（{s['monthly']['label']}） "
          f"W={s['weekly']['W']}（{s['weekly']['label']}） "
          f"D={s['daily']['D']}（{s['daily']['label']}）")
    if s.get("m30"):
        print(f"   30min（展示层，不参与裁决）：T={s['m30']['T']}（{s['m30']['label']}）")
    print(f"   裁决：{s['adjudication']['gate']} → 仓位系数 {s['size_coef']}")
    print(f"   动作：{s['action']}")
    print(f"📄 {md}")
    print(f"🧾 {out_json}")
    return s


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    use_cache = "--cache" in sys.argv
    code = args[0] if args else "002241"
    name = args[1] if len(args) > 1 else None
    run(code, name, use_cache)


if __name__ == "__main__":
    main()
