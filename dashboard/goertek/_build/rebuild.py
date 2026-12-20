#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
歌尔股份（002241.SZ）五层过滤看板 · 自动构建/刷新脚本
用法：
  cd dashboard/goertek && python3 _build/rebuild.py            # 自动判定盘中/收盘口径
  cd dashboard/goertek && python3 _build/rebuild.py --live     # 强制盘中口径（角色按上一根收盘判定）
  cd dashboard/goertek && python3 _build/rebuild.py --close    # 强制收盘口径
  cd dashboard/goertek && python3 _build/rebuild.py --no-fetch # 只用本地缓存，不联网
  python3 update.py [--持仓 N股@价格]                       # 仓库根总入口（见根目录 update.py）

账户数字（持仓 / 退出阈值 / 决策 / 执行窗口）一律来自 trading/config/执行口径.json，
本脚本与 template.html 不再硬编码任何账户数字（2026-11-02 修复：曾出现
持仓 800/200、止损 20.35/20.22/22.03/21.85 四处分叉，导致第三页给出无法执行的股数）。

数据源优先级（遵循 工作流协议.md 2.4.0 第0层规则）：
  1. hithink-finance REST（同花顺官方，前复权日线）  ← 首选
  2. 东方财富 push2his 公开行情（前复权日线）         ← 降级
  3. 腾讯行情 qfq（320 根）                          ← 再降级
  4. 本地 _build/data.json 已有 K 线                 ← 兜底（不伪造）

凭据：HITHINK_FINANCE_API_KEY 环境变量，或用户级
      ~/Library/Application Support/hithink-finance/credentials.env
      Key 不写入本目录任何文件。

流程：拉日线 → 周/月线现拉（失败降级缓存）→ 重算第一页观察区（R1/R2/R3/Z1/Z2/Z3/R4）
     → 写 data.json + 回写 mtf_state.json → 注入 template.html + lightweight-charts.js
     → 产出 ../goertek_5layer.html（单文件，双击即开）
一次重建同时刷新第一页（五层流程）与第三页（多周期），两页共用同一份日线，现价永远一致。
"""
import json, re, sys, time, os, urllib.request, urllib.error, ssl, importlib.util
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
TZ_CN = timezone(timedelta(hours=8))   # date_ms 为 Asia/Shanghai 零点，必须按 +08:00 换算
CODE_DEFAULT = "002241"
SECID = "0.002241"          # 东方财富：0=深市 1=沪市
TENCENT_CODE = "sz002241"
NAME = "歌尔股份"
THSCODE = "002241.SZ"
BASE_URL = "https://fuyao.aicubes.cn"
OUT_DIR = os.path.dirname(HERE)          # 歌尔兼容：dashboard/goertek
OUT_BUILD = HERE
VAULT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))   # 仓库根
NAME_CACHE = os.path.join(VAULT, "system", "data", "股票名称缓存.json")
DEFAULT_BUDGET = 165.0                   # rebuild 自身预算；服务 240s 强杀前留 ~75s 收尾


class Budget:
    """构建总时间预算：网络层在剩余时间不足时主动降级，避免被服务 240s 强杀。"""

    def __init__(self, seconds=DEFAULT_BUDGET):
        self.total = max(30.0, float(seconds))
        self.t0 = time.monotonic()

    def left(self):
        return self.total - (time.monotonic() - self.t0)

    def enough(self, need):
        return self.left() > need

    def deadline(self, reserve=0.0):
        return time.monotonic() + max(0.0, min(self.left() - reserve, self.total))

    def report(self):
        print(f"  ⏱ 构建耗时 {self.total - self.left():.1f}s / 预算 {self.total:.0f}s")


BUDGET = Budget()


def market_prefix(code):
    """6/9 开头 → 沪（1/sh）；0/3 开头 → 深（0/sz）；8/4 开头 → 北证（0/bj）。"""
    c = str(code).split(".")[0]
    if c.startswith(("6", "9")):
        return "1", "sh"
    if c.startswith(("8", "4")):
        return "0", "bj"
    return "0", "sz"


def _valid_name(v):
    """纯代码不是展示名（如 300390 目录），不能作为题头中文名。"""
    return bool(v) and not str(v).strip().isdigit()


def _load_name_cache():
    try:
        with open(NAME_CACHE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_name_cache(cache):
    try:
        os.makedirs(os.path.dirname(NAME_CACHE), exist_ok=True)
        tmp = NAME_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
        os.replace(tmp, NAME_CACHE)
    except OSError as e:
        print(f"  ⚠ 股票名称缓存写入失败（不影响构建）：{e}")


def cached_or_meta_name(code, use_net=True):
    """本地缓存优先（30 天有效），失效/缺名时查 hithink meta 并回写缓存。离线静默降级。"""
    c = str(code).split(".")[0]
    cache = _load_name_cache()
    hit = cache.get(c) or {}
    hit_name = hit.get("name")
    if _valid_name(hit_name):
        try:
            age = time.time() - float(hit.get("ts") or 0)
        except (TypeError, ValueError):
            age = 0
        if age < 30 * 86400:
            return hit_name
    if not use_net or not BUDGET.enough(12):
        return hit_name if _valid_name(hit_name) else None
    try:
        key = load_api_key()
        if not key:
            return hit_name if _valid_name(hit_name) else None
        url = (f"{BASE_URL}/api/meta/tickers/search?q={c}"
               f"&asset_type=a-share&limit=10")
        with _open(url, timeout=10, headers=dict(UA, **{"X-api-key": key})) as r:
            j = json.loads(r.read().decode("utf-8"))
        for it in ((j.get("data") or {}).get("item") or []):
            if str(it.get("ticker") or "").split(".")[0] == c and _valid_name(it.get("name")):
                name = str(it["name"]).strip()
                cache[c] = {"name": name, "thscode": it.get("thscode"),
                            "ts": time.time(), "source": "meta"}
                _save_name_cache(cache)
                print(f"  ✓ 股票名称（meta）：{c} → {name}")
                return name
    except Exception as e:
        print(f"  ⚠ 股票名称查询失败，使用缓存/代码：{str(e)[:80]}")
    return hit_name if _valid_name(hit_name) else None


def resolve_stock(code=None, name=None, use_net=True):
    """F21a：按 code/name 派生标的相关常量与输出目录（模块全局）。
    name 缺省时依次尝试：口径文件 cfg.name → 已构建目录名 → 本地名称缓存 →
    hithink meta 检索 → code。展示名必须是中文/非纯数字，否则继续回退。
    输出目录优先沿用已存在的看板目录（防止中文名与代码目录分裂）；
    展示名 NAME 独立保存中文名，仅用于题头与产物文件名。
    共享资产（template.html/lightweight-charts.js/market.py）沿用脚本所在 _build。"""
    global SECID, TENCENT_CODE, NAME, THSCODE, OUT_DIR, OUT_BUILD
    c = str(code or CODE_DEFAULT).split(".")[0]
    num, ex = market_prefix(c)
    SECID = f"{num}.{c}"
    TENCENT_CODE = f"{ex}{c}"
    THSCODE = f"{c}.SZ" if ex == "sz" else (f"{c}.SH" if ex == "sh" else f"{c}.BJ")
    built_dir = None
    try:
        from mtf import config as _cfg
        built_dir = _cfg.lookup_built_name(c)
    except Exception:
        pass
    if not _valid_name(name):
        try:
            cfg = execution.load(c)
            name = (cfg or {}).get("name")
        except Exception:
            name = None
        if not _valid_name(name) and _valid_name(built_dir):
            name = built_dir
        if not _valid_name(name):
            name = cached_or_meta_name(c, use_net=use_net)
    NAME = name or c
    board = os.path.dirname(os.path.dirname(HERE))     # dashboard/
    # 已有目录（如 dashboard/300390）优先，避免补到中文名后分裂出第二个目录
    dir_name = built_dir or NAME
    OUT_DIR = os.path.join(board, dir_name)
    OUT_BUILD = os.path.join(OUT_DIR, "_build")
    os.makedirs(OUT_BUILD, exist_ok=True)
    return c

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
      "Referer": "https://quote.eastmoney.com/"}


def _open(url, timeout=20, headers=None):
    req = urllib.request.Request(url, headers=headers or UA)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(e.reason):
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        raise


# ---------- 凭据 ----------

def load_api_key():
    """按协议顺序取统一 Key：环境变量 → 用户级 credentials.env。"""
    key = os.environ.get("HITHINK_FINANCE_API_KEY", "").strip()
    if key:
        return key
    candidates = []
    if sys.platform == "darwin":
        candidates.append(os.path.expanduser("~/Library/Application Support/hithink-finance/credentials.env"))
    elif os.name == "nt":
        candidates.append(os.path.join(os.environ.get("APPDATA", ""), "hithink-finance", "credentials.env"))
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        candidates.append(os.path.join(base, "hithink-finance", "credentials.env"))
    for path in candidates:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("HITHINK_FINANCE_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


# ---------- 数据源 1：hithink-finance（首选） ----------

def fetch_klines_hithink(api_key):
    """同花顺官方前复权日线。volume 单位已是股，turnover 单位元。"""
    start_ms = int(datetime(2024, 1, 1, tzinfo=TZ_CN).timestamp() * 1000)
    # 上游按日界排他过滤，end 需后延 2 天才能带上当日盘中 bar
    end_ms = int(time.time() * 1000) + 2 * 86400000
    url = (f"{BASE_URL}/api/a-share/prices/historical?thscode={THSCODE}"
           f"&interval=1d&start={start_ms}&end={end_ms}&adjust=forward")
    headers = dict(UA, **{"X-api-key": api_key})
    with _open(url, timeout=12, headers=headers) as r:
        j = json.loads(r.read().decode("utf-8"))
    if j.get("code") != 0:
        raise RuntimeError(f"hithink code={j.get('code')} {j.get('message')}")
    out = []
    for row in j["data"]["item"]:
        d = datetime.fromtimestamp(row["date_ms"] / 1000, tz=TZ_CN).strftime("%Y-%m-%d")
        out.append({
            "t": d,
            "o": float(row["open_price"]), "c": float(row["close_price"]),
            "h": float(row["high_price"]), "l": float(row["low_price"]),
            "v": float(row["volume"]),          # 已是股
            "amt": float(row["turnover"]),      # 已是元
        })
    out.sort(key=lambda x: x["t"])
    return out


# ---------- 数据源 2：东方财富（降级） ----------

def fetch_klines_eastmoney():
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
           f"secid={SECID}&klt=101&fqt=1&beg=20240101&end=20500101"
           "&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56,f57")
    with _open(url, timeout=8) as r:
        j = json.loads(r.read().decode("utf-8"))
    out = []
    for row in j["data"]["klines"]:
        p = row.split(",")
        out.append({
            "t": p[0], "o": float(p[1]), "c": float(p[2]),
            "h": float(p[3]), "l": float(p[4]),
            "v": float(p[5]) * 100,          # 东财单位：手 → 股
            "amt": float(p[6]) if p[6] not in ("", "-") else float(p[5]) * 100 * (float(p[1]) + float(p[2])) / 2,
        })
    return out


# ---------- 数据源 3：腾讯行情（再降级） ----------

def fetch_klines_tencent():
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={TENCENT_CODE},day,,,320,qfq"
    with _open(url, timeout=10) as r:
        j = json.loads(r.read().decode("utf-8"))
    d = j["data"][TENCENT_CODE]
    rows = d.get("qfqday") or d.get("day")
    out = []
    for p in rows:
        out.append({
            "t": p[0], "o": float(p[1]), "c": float(p[2]), "h": float(p[3]), "l": float(p[4]),
            "v": float(p[5]) * 100,               # 腾讯单位：手 → 股
            "amt": float(p[6]) if len(p) > 6 and isinstance(p[6], str) else float(p[5]) * 100 * (float(p[1]) + float(p[2])) / 2,
        })
    return out


# ---------- 多 Agent 分析内容（静态，AI 维护） ----------

def load_agent():
    """读 OUT_BUILD/agent.json（第二页内容）。缺失时返回 available=False，看板仍可构建。"""
    p = os.path.join(OUT_BUILD, "agent.json")
    if not os.path.exists(p):
        return {"available": False}
    try:
        with open(p, encoding="utf-8") as f:
            a = json.load(f)
        a["available"] = True
        return a
    except Exception as e:
        print(f"  ⚠ agent.json 解析失败，第二页降级为空：{e}")
        return {"available": False, "error": str(e)}


# ---------- 多周期（第三页） ----------

sys.path.insert(0, os.path.join(VAULT, "system", "scripts"))       # mtf 多周期包
sys.path.insert(0, HERE)                     # market.py 与 rebuild.py 同目录
sys.path.insert(0, os.path.join(VAULT, "system"))   # system/m30_fetch.py（30min 取数）
import market                                # noqa: E402  大盘页（第四页）数据
import m30_fetch                             # noqa: E402  30min 展示层数据（akshare 新浪源）
from mtf import execution                    # noqa: E402  执行口径：持仓/止损/决策唯一来源


def detect_mode(explicit=None, klines=None):
    """
    盘中 / 收盘口径。显式参数优先，否则按时钟自动判定：
      最后一根 bar 是今天 且 现在 < 15:00 → live（盘中）
      其余 → close（收盘）
    区别只在「压力/支撑角色按哪个价格翻转」：live 用上一根已收盘 bar 的收盘价，
    close 用当日收盘价。现价永远用于「在区域上方/下方/带内」的位置判断。
    """
    if explicit in ("live", "close"):
        return explicit
    now = datetime.now(TZ_CN)
    last_t = (klines or [{}])[-1].get("t") if klines else None
    if last_t == now.strftime("%Y-%m-%d") and (now.hour, now.minute) < (15, 0):
        return "live"
    return "close"


def build_agent_exec(agent, ex):
    """第二页执行窗口状态：agent.json 是历史快照，窗口可能早已过期，必须显式标出。"""
    if not agent.get("available"):
        return {"available": False}
    d = (ex or {}).get("decision") or {}
    pos_now = ((ex or {}).get("position") or {}).get("shares")
    pos_then = (agent.get("position_at_analysis") or {}).get("shares")
    return {
        "available": True,
        "as_of": agent.get("as_of"),
        "window_start": d.get("window_start"),
        "window_end": d.get("window_end"),
        "absolute_end": d.get("absolute_end"),
        "state": d.get("state"),
        "state_text": d.get("state_text"),
        "hours_left": d.get("hours_left"),
        "position_at_analysis": pos_then,
        "position_now": pos_now,
        "position_mismatch": (pos_then is not None and pos_now is not None and pos_then != pos_now),
    }



def build_mtf(klines, refetch=True):
    """
    第三页三周期数据。与第一页共用同一份日线，保证两页现价永远一致：
      日线   = 第一页刚拉到的 klines（唯一价源），同时回写 daily.csv 保持缓存同步
      周线/月线 = refetch 时现拉并落盘；拉取失败才降级本地缓存，并把该周期标 stale
      --no-fetch 时三周期全部走缓存（离线模式，语义不变）
    构建完把 state 回写 mtf_state.json —— 旧版只有 CLI 会写，导致 prev 锁存/死区永远停在旧值。
    任何失败都不阻断主看板构建，只让第三页降级显示原因。
    """
    try:
        from mtf import fetch as mfetch, state as mstate
        from mtf.config import load_holdings, load_prev, slim, state_path

        pure = THSCODE.split(".")[0]
        bars = {"daily": klines}
        as_of = {"daily": klines[-1]["t"]}
        stale = []

        if refetch:
            try:
                # 与旧缓存按日期合并，避免把 2024 年前的日线历史截断（新数据覆盖同日旧值）
                old = mfetch.load_csv(pure, "daily")
                merged = {b["t"]: b for b in old}
                merged.update({b["t"]: b for b in klines})
                mfetch.save_csv(pure, "daily", [merged[t] for t in sorted(merged)])
            except OSError as e:
                print(f"  ⚠ daily.csv 回写失败（不影响看板）：{e}")

        net_ok = refetch and BUDGET.enough(50)
        for tf in ("weekly", "monthly"):
            b = []
            if net_ok:
                try:
                    b = mfetch.fetch_bars(pure, tf)
                    mfetch.save_csv(pure, tf, b)
                except Exception as e:
                    print(f"  ⚠ {tf} 拉取失败，降级本地缓存：{e}")
            elif refetch:
                print(f"  ⚠ {tf} 跳过联网（时间预算不足），使用本地缓存")
            if not b:
                b = mfetch.load_csv(pure, tf)
                if b:
                    stale.append(tf)
            if not b:
                raise RuntimeError(f"{tf} 既无网络数据也无本地缓存")
            bars[tf] = b
            as_of[tf] = b[-1]["t"]

        # 30 分钟（展示层）：数据源不同（akshare 新浪源），单独 try，失败只降级这一张图
        m30_meta = {"source": "none", "stale": True}
        try:
            m30_net = refetch and BUDGET.enough(55)
            if m30_net:
                m30_fetch.set_timeouts(probe=5, subproc=20, sina=6, retries=1)
            b, m30_meta = m30_fetch.fetch_m30(pure, allow_network=m30_net)
            if b:
                bars["m30"] = b
                as_of["m30"] = b[-1]["t"]
            else:
                print(f"  ⚠ 30min 无数据：{m30_meta.get('error') or '无本地缓存'}")
        except Exception as e:
            print(f"  ⚠ 30min 拉取失败，第三页该图降级：{e}")
            m30_meta = {"source": "none", "stale": True, "error": str(e)[:120]}

        s = mstate.build_state(
            THSCODE, NAME, bars,
            holdings=load_holdings(pure),
            prev=slim(load_prev(pure)),
        )

        try:
            with open(state_path(pure), "w", encoding="utf-8") as f:
                json.dump(s, f, ensure_ascii=False, indent=2)
        except OSError as e:
            print(f"  ⚠ mtf_state.json 回写失败（不影响看板）：{e}")

        # 各周期落后日线多少个交易日（同周期最后一根通常就是当日，滞后应为 0）
        lag = {tf: sum(1 for b in klines if b["t"] > as_of[tf]) for tf in ("weekly", "monthly")}
        print(f"  ✓ 三周期：M={s['monthly']['M']} W={s['weekly']['W']} "
              f"D={s['daily']['D']} → {s['adjudication']['gate']}")
        print(f"    基准日：日线 {as_of['daily']} / 周线 {as_of['weekly']} / 月线 {as_of['monthly']}")
        if s.get("m30"):
            print(f"  ✓ 30min（展示层）：T={s['m30']['T']} {s['m30']['label']} · "
                  f"{len(bars['m30'])} 根 至 {as_of.get('m30')} · 源 {m30_meta.get('source')}")
            if m30_meta.get("dropped"):
                print(f"    ⚠ 剔除 OHLC 无效 bar {m30_meta['dropped']} 根，"
                      f"未复权补齐 {m30_meta.get('backfilled', 0)} 根")
        elif s.get("m30_error"):
            print(f"  ⚠ 30min 分析失败，该图降级：{s['m30_error']}")
        if stale:
            print(f"  ⚠ 以下周期为本地缓存（非最新）：{'、'.join(stale)}")

        return {
            "available": True,
            "generated": time.strftime("%Y-%m-%d %H:%M"),
            "as_of": as_of,
            "stale": stale + (["m30"] if m30_meta.get("stale") else []),
            "lag": lag,
            "monthly": bars["monthly"],
            "weekly": bars["weekly"],
            "m30": bars.get("m30", []),
            "m30_meta": m30_meta,
            "state": s,
        }
    except Exception as e:
        print(f"  ⚠ 多周期数据不可用，第三页降级：{e}")
        return {"available": False, "error": str(e)}


# ---------- 策略体系（买卖点，可切换） ----------
# 目录：<vault>/strategies/sNN_*.py。每个策略只回答「在哪买/在哪卖」，
# 不回答「能不能做/做多大」——后者属五层卡片与 mtf 裁决，冲突时前端并列展示。
# 所有策略一次算完写进 data.strategies，前端只做切换渲染，绝不在 JS 里重算（避免双实现漂移）。

def load_strategy_registry():
    """按路径加载 system/strategies/_registry.py（中文目录名不做 package，避免 import 语义歧义）。"""
    p = os.path.join(VAULT, "system", "strategies", "_registry.py")
    if not os.path.exists(p):
        print(f"  ⚠ 策略注册表不存在：{p}")
        return None
    try:
        spec = importlib.util.spec_from_file_location("strategy_registry", p)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    except Exception as e:                       # noqa: BLE001
        print(f"  ⚠ 策略注册表加载失败，策略切换降级为空：{type(e).__name__}: {e}")
        return None


def build_strategies(klines, mtf, mode, price):
    """
    返回 (strategies, zones)。
    zones 由基准策略 s01 产出（吸收原 build_plan_zones），保证五层页观察区表口径不变；
    s01 不可用时回退 rebuild 自带的 build_plan_zones()，再不行返回不可用。
    """
    empty = {"available": False, "schema": 0, "default": None,
             "as_of": klines[-1]["t"], "confirmed": mode == "close", "items": []}
    reg = load_strategy_registry()
    if reg is None:
        return empty, None

    st = (mtf or {}).get("state") or {}
    daily = st.get("daily") or {}
    from mtf import indicators as _I
    h = [b["h"] for b in klines]
    l = [b["l"] for b in klines]
    c = [b["c"] for b in klines]
    ctx = {
        "code": THSCODE, "name": NAME, "price": price,
        "atr": _I.last(_I.atr(h, l, c, 14)),
        "ma20": _I.last(_I.sma(c, 20)), "ma60": _I.last(_I.sma(c, 60)),
        "confirmed": bool(daily.get("confirmed", mode == "close")),
        "last_date": klines[-1]["t"],
        "mode": mode,
        "state": st or None,
    }
    bars_by_tf = {
        "daily": klines,
        "weekly": (mtf or {}).get("weekly") or [],
        "monthly": (mtf or {}).get("monthly") or [],
    }
    try:
        strategies = reg.run_all(bars_by_tf, ctx)
    except Exception as e:                       # noqa: BLE001
        print(f"  ⚠ 策略批量计算失败，降级为空：{type(e).__name__}: {e}")
        return empty, None

    base = next((x for x in strategies["items"]
                 if x.get("id") == reg.DEFAULT_ID and x.get("zones")), None)
    return strategies, (base["zones"] if base else None)


# ---------- 第一页观察区（自动重算 + 压力/支撑翻转） ----------

ZONE_BUF = 0.003        # 0.3% 缓冲：收盘贴线时不判翻转，避免角色逐日抖动
ZONE_LB = 3             # 摆动点需左右各 3 根确认
ZONE_WIN = 60           # 与第三页日线结构窗口一致
ZONE_ATR_N = 14


def _role_line(px, level, native):
    """单线位角色：突破缓冲后翻转。native ∈ 压力 / 支撑 / 均线"""
    if level is None:
        return "临界", False
    if px > level * (1 + ZONE_BUF):
        side = "支撑"
    elif px < level * (1 - ZONE_BUF):
        side = "压力"
    else:
        return "临界", False
    return side, (native in ("压力", "支撑") and side != native)


def _role_band(px, top, bot, native):
    """色带角色：站上上沿=支撑带，跌破下沿=压力带，带内=执行区"""
    if px > top * (1 + ZONE_BUF):
        side = "支撑"
    elif px < bot * (1 - ZONE_BUF):
        side = "压力"
    else:
        return "带内", False
    return side, (native in ("压力", "支撑") and side != native)


def build_plan_zones(klines, mode="close"):
    """
    第一页 R1/R2/R3/Z1/Z2/Z3/R4 —— 全部按当日 K 线重算，不再写死。
    口径：
      R1 近 10 日最高（不含当日）
      R2 SMA20（= BOLL 中轨）      R3 SMA60
      Z1 现价下方最近的摆动低点 ± 0.5×ATR
      Z2 60 日最低（剔除最近 3 根）
      Z3 破位预警带：S1 −1.5ATR ~ S1 −0.5ATR（与 Z1 下沿相接）
      R4 反弹出清带：60 日最高 ± 0.5×ATR
    角色翻转：收盘越过 0.3% 缓冲后，原压力转支撑、原支撑转压力（均线天然跟随，不算翻转）。

    mode（2026-11-02 新增）：
      "close" 收盘口径 —— 角色用当日收盘判定（15:00 后）
      "live"  盘中口径 —— 角色改用「上一根已收盘 bar」的收盘价判定，现价只决定位置（上方/下方）。
              否则 10:49 的一个价格就会被当成「日收盘」去翻转压力/支撑，而页面写着「收盘越过」。
    """
    from mtf import indicators as I

    h = [b["h"] for b in klines]
    l = [b["l"] for b in klines]
    c = [b["c"] for b in klines]
    px = c[-1]

    # 当日最后一根是否就是今天（盘中即未完成 bar）
    last_is_today = klines[-1]["t"] == time.strftime("%Y-%m-%d")
    live = (mode == "live") and last_is_today and len(klines) >= 2
    ref_px = klines[-2]["c"] if live else px          # 角色判定基准
    ref_date = klines[-2]["t"] if live else klines[-1]["t"]
    atr = I.last(I.atr(h, l, c, ZONE_ATR_N)) or 0.0
    ma20 = I.last(I.sma(c, 20))
    ma60 = I.last(I.sma(c, 60))
    hi60, lo60 = max(h[-ZONE_WIN:]), min(l[-ZONE_WIN:])
    lo60_ex = min(l[-(ZONE_WIN + 3):-3]) if len(l) >= ZONE_WIN + 3 else lo60
    hi10 = max(h[-11:-1]) if len(h) >= 11 else hi60

    _, sd = I.structure(h, l, lookback=ZONE_LB, recent=6, window=ZONE_WIN)
    sw_hi = [p for p in (sd.get("highs") or []) if I._valid(p)]
    sw_lo = [p for p in (sd.get("lows") or []) if I._valid(p)]

    r1 = hi10
    r1_hi = [p for p in sw_hi if p > r1]          # 上一档摆动高点，仅作说明
    r1_src = f"近 10 日最高（不含当日）{I.r2(hi10)}"
    if r1_hi:
        r1_src += f"；上方摆动高点 {I.r2(min(r1_hi))} 为下一档"

    # 支撑侧：现价下方最近的摆动低点（贴线的不算，避免角色抖动）；没有则 ATR 外推。
    # 注意：不额外加「≥1×ATR」过滤——那会让价格靠近某个支撑时该支撑突然消失、Z1 整段跳空。
    sup_lo = [p for p in sw_lo if p < px * (1 - ZONE_BUF)]
    if sup_lo:
        s1, s1_src = max(sup_lo), f"现价下方最近摆动低点 {I.r2(max(sup_lo))}"
    else:
        s1, s1_src = px - atr, f"下方无摆动低点 → ATR 外推 {I.r2(px - atr)}"

    z1_top, z1_bot = s1 + 0.5 * atr, s1 - 0.5 * atr
    z3_top, z3_bot = s1 - 0.5 * atr, s1 - 1.5 * atr
    r4_top, r4_bot = hi60 + 0.5 * atr, hi60 - 0.5 * atr

    # 现价贴近 60 日低时，Z3 会压到 Z2 之下（无缓冲可退）→ 该带失效，如实标注而不是画一条假带
    z3_valid = z3_bot > lo60_ex * (1 - ZONE_BUF) and z3_bot < z3_top - 0.01

    items = [
        {"id": "R4", "name": "R4 前高出清带", "kind": "band", "native": "压力",
         "top": I.r2(r4_top), "bot": I.r2(r4_bot),
         "basis": f"60 日最高 {I.r2(hi60)} ± 0.5×ATR（{I.r2(atr)}）",
         "invalid": f"站上 {I.r2(r4_top)} → 转支撑；进入带内即执行减仓批次"},
        {"id": "R1", "name": "R1 近期高点", "kind": "line", "native": "压力",
         "price": I.r2(r1), "basis": r1_src,
         "invalid": f"日收盘站上 {I.r2(r1)}（+0.3% 缓冲）→ 转支撑，上方看 R4 带"},
        {"id": "R3", "name": "R3 趋势分水岭", "kind": "line", "native": "均线",
         "price": I.r2(ma60), "basis": f"日线 SMA60（{I.r2(ma60)}），中期格局线",
         "invalid": f"日收盘跌破 {I.r2(ma60)} → 转压力"},
        {"id": "R2", "name": "R2 均线位（SMA20）", "kind": "line", "native": "均线",
         "price": I.r2(ma20), "basis": f"日线 SMA20（{I.r2(ma20)}）= BOLL 中轨",
         "invalid": f"日收盘跌破 {I.r2(ma20)} → 转压力"},
        {"id": "Z1", "name": "Z1 摆动位带", "kind": "band", "native": "支撑",
         "top": I.r2(z1_top), "bot": I.r2(z1_bot),
         "basis": f"{s1_src} ± 0.5×ATR",
         "invalid": f"日收盘跌破 {I.r2(z1_bot)} → 支撑带作废，进入 Z3 预警"},
        {"id": "Z3", "name": "Z3 破位预警带",
         "kind": "band" if z3_valid else "none", "native": "支撑",
         "top": I.r2(z3_top) if z3_valid else None,
         "bot": I.r2(z3_bot) if z3_valid else None,
         "basis": (f"Z1 下沿再下 1×ATR（S1 −1.5ATR ~ S1 −0.5ATR）" if z3_valid
                   else f"现价贴近 60 日低 {I.r2(lo60_ex)}，Z1 下方已无 1×ATR 缓冲 → 预警带失效"),
         "invalid": (f"站稳 {I.r2(z3_top)} 之上 → 预警解除" if z3_valid
                     else f"下一道防线即 Z2 {I.r2(lo60_ex)}")},
        {"id": "Z2", "name": "Z2 生命线", "kind": "line", "native": "支撑",
         "price": I.r2(lo60_ex), "basis": f"60 日最低（剔除最近 3 根）{I.r2(lo60_ex)}",
         "invalid": "盘中跌破且不收回 → 看 18.92（第二目标参考）"},
    ]

    for z in items:
        if z["kind"] == "none":          # Z3 失效：保留行位，但不画带、不参与状态判定
            z.update({"role": "中性", "flipped": False, "px": I.r2(px),
                      "role_text": "预警带失效", "sort_price": I.r2(z3_top),
                      "group": "现价下方", "color": "rgba(140,143,154,.55)"})
            continue
        if z["kind"] == "band":
            if z["bot"] is not None and z["top"] is not None and z["bot"] > z["top"]:
                z["bot"], z["top"] = z["top"], z["bot"]
            role, flipped = _role_band(ref_px, z["top"], z["bot"], z["native"])
            if z["id"] == "Z3" and role == "支撑":
                role, flipped = "中性", False           # 现价在预警带上方 = 预警未触发
        else:
            role, flipped = _role_line(ref_px, z["price"], z["native"])

        z["role"] = role
        z["flipped"] = flipped
        z["px"] = I.r2(px)

        lo = z["bot"] if z["kind"] == "band" else z["price"]
        hi = z["top"] if z["kind"] == "band" else z["price"]
        # 色带按中值排序，表格自上而下才读得顺
        z["sort_price"] = (z["bot"] + z["top"]) / 2 if z["kind"] == "band" else z["price"]
        z["group"] = "现价上方" if px < lo * (1 - ZONE_BUF) else (
            "现价下方" if px > hi * (1 + ZONE_BUF) else "现价所在")

        if role == "临界":
            z["role_text"] = f"临界（±{ZONE_BUF * 100:.1f}% 缓冲内）"
        elif role == "带内":
            z["role_text"] = "带内（执行区）"
        elif role == "中性":
            z["role_text"] = "预警未触发"
        elif flipped:
            z["role_text"] = f"{role}（原{z['native']}·已翻转）"
        elif z["kind"] == "band":
            z["role_text"] = f"{role}带（{'已站上' if role == '支撑' else '未突破'}）"
        else:
            z["role_text"] = role

        # 色系跟着角色走：压力红 / 支撑绿 / 带内琥珀 / 中性灰
        if role == "压力":
            z["color"] = "rgba(239,83,80,0.16)" if z["kind"] == "band" else "rgba(239,83,80,.85)"
        elif role == "支撑":
            z["color"] = "rgba(38,166,154,0.15)" if z["kind"] == "band" else "rgba(38,166,154,.85)"
        elif role == "带内":
            z["color"] = "rgba(255,167,38,0.18)" if z["kind"] == "band" else "rgba(255,167,38,.9)"
        else:
            z["color"] = "rgba(140,143,154,0.14)" if z["kind"] == "band" else "rgba(178,181,190,.7)"

    # 均线位若落在某个色带内，注明叠加关系（例：R2 落在 Z1 带内 = 双重支撑）
    bands = [z for z in items if z["kind"] == "band"]
    for z in items:
        if z["kind"] != "line":
            continue
        for b in bands:
            if b["bot"] <= z["price"] <= b["top"]:
                z["in_band"] = b["id"]
                z["basis"] += f"（落在 {b['id']} 带内 → {b['id']}+{z['id']} 叠加）"
                break

    items.sort(key=lambda z: z["sort_price"], reverse=True)

    return {
        "available": True,
        "as_of": klines[-1]["t"],
        "px": I.r2(px),
        "mode": "live" if live else "close",
        "ref_px": I.r2(ref_px),
        "ref_date": ref_date,
        "atr": I.r2(atr),
        "ma20": I.r2(ma20),
        "ma60": I.r2(ma60),
        "hi60": I.r2(hi60),
        "lo60": I.r2(lo60),
        "buf_pct": ZONE_BUF * 100,
        "items": items,
    }


# ---------- 调度 ----------

def fetch_klines():
    """返回 (klines, source_label)。"""
    api_key = load_api_key()
    if not api_key:
        print("  ⚠ 未找到统一 API Key（HITHINK_FINANCE_API_KEY / credentials.env），跳过第0层")
    elif BUDGET.enough(15):
        try:
            kl = fetch_klines_hithink(api_key)
            print(f"  ✓ 第0层 hithink-finance：{len(kl)} 根前复权日线")
            return kl, "hithink-finance 同花顺官方 · 前复权（adjust=forward）"
        except Exception as e:
            print(f"  hithink 失败：{e}")

    if not BUDGET.enough(10):
        print("  ⚠ 时间预算不足，日线直接复用本地缓存")
        return load_local()

    for attempt in range(2):
        if not BUDGET.enough(12):
            break
        try:
            kl = fetch_klines_eastmoney()
            print(f"  ✓ 第1层降级 东方财富：{len(kl)} 根前复权日线")
            return kl, "东方财富公开行情 · 前复权（fqt=1）"
        except Exception as e:
            print(f"  东财抓取失败（第 {attempt + 1}/2 次）：{e}")
            time.sleep(1)

    print("  → 切换备用源：腾讯行情")
    try:
        kl = fetch_klines_tencent()
        print(f"  ✓ 腾讯行情：{len(kl)} 根前复权日线")
        return kl, "腾讯行情 · qfq 前复权（320 根上限）"
    except Exception as e:
        print(f"  腾讯源亦失败：{e}")

    print("网络抓取全部失败，尝试复用本地 data.json …")
    local = os.path.join(OUT_BUILD, "data.json")
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            d = json.load(f)
        print(f"  ⚠ 复用本地旧数据（{d.get('generated')}），非最新行情")
        return d["klines"], _strip_offline_tag(d.get("source", "本地缓存")) + "（复用旧数据）"

    print("本地亦无 data.json，中止"); sys.exit(1)


def _strip_offline_tag(src):
    """data.json 的 source 会被反复写回，离线标记必须幂等剥离，否则每跑一次多叠一个「（未刷新）」。"""
    for tag in ("（未刷新）", "（复用旧数据）"):
        while src.endswith(tag):
            src = src[:-len(tag)]
    return src


def load_local():
    """不联网，直接复用本地 data.json 的 K 线（仅换 agent.json 时用）。"""
    local = os.path.join(OUT_BUILD, "data.json")
    if not os.path.exists(local):
        print("本地无 data.json，中止"); sys.exit(1)
    with open(local, encoding="utf-8") as f:
        d = json.load(f)
    print(f"  ⚠ 未拉取行情，复用本地 data.json（{d.get('generated')}）")
    return d["klines"], _strip_offline_tag(d.get("source", "本地缓存")) + "（未刷新）"


def load_today():
    """M4：读最新 daily_check 产出（system/data/today/{code}/YYYY-MM-DD.json）。缺失/解析失败降级 available=False。"""
    code = THSCODE.split(".")[0]
    tdir = os.path.join(VAULT, "system", "data", "today", code)
    try:
        files = sorted(f for f in os.listdir(tdir) if f.endswith(".json"))
        if not files:
            return {"available": False, "error": "无 daily_check 产出（运行 python3 system/scripts/daily_check.py）"}
        with open(os.path.join(tdir, files[-1]), encoding="utf-8") as f:
            t = json.load(f)
        t["available"] = True
        t["file"] = files[-1]
        return t
    except Exception as e:
        return {"available": False, "error": str(e)[:120]}


def main(refetch=True, mode=None, code=None, name=None, budget=None):
    global BUDGET
    BUDGET = Budget(budget if budget is not None else DEFAULT_BUDGET)
    resolve_stock(code, name, use_net=refetch)
    klines, source = fetch_klines() if refetch else load_local()
    if not klines or len(klines) < 210:
        print(f"K 线数量不足（EMA200 需要 ≥200 根，当前 {len(klines)}），中止"); sys.exit(1)

    mode = detect_mode(mode, klines)

    last, prev = klines[-1], klines[-2]
    snapshot = {
        "last_price": last["c"],
        "prev_price": prev["c"],
        "price_change": round(last["c"] - prev["c"], 2),
        "price_change_ratio_pct": round((last["c"] / prev["c"] - 1) * 100, 2),
        "open_price": last["o"], "high_price": last["h"], "low_price": last["l"],
        "volume": last["v"], "turnover": last["amt"],
    }
    agent = load_agent()
    ex = execution.summary(THSCODE, price=snapshot["last_price"])
    mtf = build_mtf(klines, refetch)
    mk = market.build(api_key=load_api_key(), refetch=refetch,
                      deadline=BUDGET.deadline(reserve=12))

    # 策略：一次算完全部，前端只做切换。基准策略 s01 同时产出 zones，
    # 保证五层页「观察区域状态表」口径与改造前完全一致；s01 不可用时回退旧实现。
    strategies, zones = build_strategies(klines, mtf, mode, snapshot["last_price"])
    if not zones:
        try:
            zones = build_plan_zones(klines, mode)
        except Exception as e:
            print(f"  ⚠ 观察区自动重算失败，第一页回退静态口径：{e}")
            zones = {"available": False, "error": str(e)}

    # 口径状态：页面顶部据此显示「盘中/收盘」以及角色判定用的是哪个价格
    bar_state = {
        "mode": mode,
        "as_of": klines[-1]["t"],
        "confirmed": mode == "close",
        "price": snapshot["last_price"],
        "ref_close": zones.get("ref_px", last["c"]) if zones.get("available") else last["c"],
        "ref_date": zones.get("ref_date", last["t"]) if zones.get("available") else last["t"],
    }
    data = {
        "thscode": THSCODE, "name": NAME,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "source": source,
        "klines": klines, "snapshot": snapshot,
        "bar_state": bar_state,
        "exec": ex,
        "agent": agent,
        "agent_exec": build_agent_exec(agent, ex),
        "mtf": mtf,
        "zones": zones,
        "strategies": strategies,
        "market": mk,
        "today": load_today(),
    }

    with open(os.path.join(OUT_BUILD, "data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    with open(os.path.join(HERE, "template.html"), encoding="utf-8") as f:
        tpl = f.read()
    with open(os.path.join(HERE, "lightweight-charts.js"), encoding="utf-8") as f:
        lib = f.read()

    if "@@LIB@@" not in tpl or "@@DATA@@" not in tpl:
        print("模板占位符缺失，中止"); sys.exit(1)

    html = tpl.replace("@@LIB@@", lib).replace("@@DATA@@", "window.__DATA__ = " + json.dumps(data, ensure_ascii=False) + ";")
    safe_name = re.sub(r'[\\/:*?"<>|]', "_", NAME).strip() or THSCODE.split(".")[0]
    out_html = os.path.join(OUT_DIR, f"{safe_name}_5layer.html")
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html)
    # 兼容旧书签：仅歌尔保留 goertek_5layer.html 副本；其他标的历史文件保持原貌不动
    if safe_name == "歌尔股份":
        legacy = os.path.join(OUT_DIR, "goertek_5layer.html")
        with open(legacy, "w", encoding="utf-8") as f:
            f.write(html)

    print(f"完成：{out_html}")
    BUDGET.report()
    print(f"  数据源：{source}")
    print(f"  K线 {len(klines)} 根（{klines[0]['t']} → {klines[-1]['t']}）")
    if agent.get("available"):
        print(f"  多Agent页：{agent.get('as_of')} · {len(agent.get('agents', []))} 个角色")
    else:
        print("  多Agent页：agent.json 缺失或无效，第二页将显示占位提示")
    if mtf.get("available"):
        st_ = mtf["state"]
        print(f"  多周期页：月线 {len(mtf['monthly'])} 根 / 周线 {len(mtf['weekly'])} 根 · "
              f"M{st_['monthly']['M']} W{st_['weekly']['W']} D{st_['daily']['D']} → {st_['action']}")
    else:
        print("  多周期页：数据不可用，第三页将显示占位提示")
    if zones.get("available"):
        print(f"  观察区：基准 {zones['as_of']} 现价 {zones['px']} · ATR {zones['atr']}")
        for z in zones["items"]:
            if z["kind"] == "band" and z.get("bot") is not None and z.get("top") is not None:
                band = f"{z['bot']}–{z['top']}"
            elif z.get("price") is not None:
                band = f"{z['price']}"
            else:
                band = "失效"   # kind=none（如 Z3 预警带失效），无 price / bot / top
            print(f"    {z['id']:<3}{band:<14}{z.get('role_text', ''):<22}{z.get('group', '')}")
    else:
        print("  观察区：自动重算失败，第一页将回退静态口径")
    if strategies.get("available"):
        print(f"  策略：{len(strategies['items'])} 个 · 默认 {strategies['default']}"
              f" · {'收盘' if strategies['confirmed'] else '盘中（最新点强制 pending）'}口径")
        for s in strategies["items"]:
            if s.get("available"):
                last = (s["summary"].get("last") or {})
                print(f"    {s['name']:<14} 买 {s['summary']['buy']:>2} / 卖 {s['summary']['sell']:>2}"
                      f" · 带 {len(s['bands'])} 条 · 最近 {last.get('t', '—')} {last.get('side', '')}")
            else:
                print(f"    {s['name']:<14} 降级：{s.get('error')}")
    else:
        print("  策略：无可用策略，页面切换器将隐藏")
    if mk.get("available"):
        st = mk["state"]
        print(f"  大盘页：{mk['trade_date']} · {st['label']}（趋势分 {st['trend_score']}）· "
              f"环境仓位上限 {st['position_cap']}")
        if mk.get("missing"):
            print(f"    数据缺失：{'；'.join(mk['missing'])}")
    else:
        print(f"  大盘页：数据不可用（{mk.get('error')}），第四页将显示占位提示")
    if data["today"].get("available"):
        t = data["today"]
        print(f"  今日页：{t['date']} · close {t['close']} · 触发命中 {t['hit_count']} · "
              f"新鲜度异常 {sum(1 for v in t['freshness'].values() if v['state'] not in ('fresh',))} 项")
    else:
        print(f"  今日页：无 daily_check 产出（{data['today'].get('error')}），将显示占位提示")
    if ex.get("available"):
        ep, ed = ex["position"], ex["decision"]
        _floor = ex.get('exit_price_floor')
        _floor_txt = (f"卖限价下限 {_floor}（现价高于下限即可成交，不是等跌到该价）"
                      if _floor is not None else "条件单模式（无固定卖限价，按预设触发执行）")
        print(f"  执行口径：{ep['shares']} 股 @{ep['cost']}（{ep['status']}）· "
              f"决策 {ed['action']} → {ed['target_shares']} 股 · "
              f"{_floor_txt} · {ed['state']}")
        print(f"    {ed['state_text']}")
        for c in (ex.get("risk_check") or {}).get("checks", []):
            print(f"    {'✓' if c['ok'] else '⚠'} {c['item']}：{c['detail']}")
    else:
        print(f"  ⚠ 执行口径缺失：{ex.get('error')}")
        print(f"    {ex.get('hint', '')}")
    print(f"  口径：{mode}（压力/支撑角色按 {bar_state['ref_date']} 收盘 {bar_state['ref_close']} 判定，"
          f"现价 {bar_state['price']} 只用于位置）")
    print(f"  最新：{snapshot['last_price']}（{snapshot['price_change_ratio_pct']:+.2f}%）")


if __name__ == "__main__":
    import argparse as _ap
    _ap = _ap.ArgumentParser(description="看板构建（F21a 支持 --code 多标的）")
    _ap.add_argument("--code", default=None, help="标的代码，如 002475")
    _ap.add_argument("--name", default=None, help="标的名称（缺省用代码）")
    _ap.add_argument("--live", action="store_true")
    _ap.add_argument("--close", action="store_true")
    _ap.add_argument("--no-fetch", action="store_true")
    _ap.add_argument("--budget", type=float, default=DEFAULT_BUDGET,
                     help=f"构建总时间预算秒数（默认 {DEFAULT_BUDGET:.0f}，网络层按余量降级）")
    _a = _ap.parse_args()
    _mode = "live" if _a.live else ("close" if _a.close else None)
    main(refetch=not _a.no_fetch, mode=_mode, code=_a.code, name=_a.name, budget=_a.budget)
