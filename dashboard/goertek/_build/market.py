#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
大盘分析数据模块（看板第四页的唯一数据源）

用法：
  cd 歌尔股份看板 && python3 _build/market.py            # 拉数 + 计算 + 落盘
  cd 歌尔股份看板 && python3 _build/market.py --dry      # 只算不落盘（打印判定与证据）
  cd 歌尔股份看板 && python3 _build/market.py --no-fetch # 只读缓存 market.json（离线）

被 rebuild.py 调用：market.build(api_key, refetch=True) → data["market"]

数据源（hithink-finance REST，第0层）：
  指数快照 / 指数日线 / 全市场个股快照（涨跌家数）/ 涨停池 / 跌停池 /
  连板天梯 / 龙虎榜 / 行业指数目录+快照 / 交易日历
不支持（不编造）：北向资金、主力资金流、宏观数据 → 写入 limits 并在页面标注。

设计原则：
  1. 任何一块失败只降级该块，build() 永不 raise（看板必须能构建）
  2. 判定全部由确定性规则从数据推出，每条结论挂 evidence（实测值 vs 阈值）
  3. 原始全市场快照不进 data.json，另存 _build/cache/market_raw_YYYYMMDD.json
  4. 每次判断存档 market_history.json，供次日「与上次判断对比」
"""
import json, os, sys, time, urllib.request, urllib.error, ssl
from datetime import datetime, timezone, timedelta
from statistics import median

HERE = os.path.dirname(os.path.abspath(__file__))
VAULT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))   # 仓库根
TZ_CN = timezone(timedelta(hours=8))
BASE = "https://fuyao.aicubes.cn"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}

sys.path.insert(0, os.path.join(VAULT, "system", "scripts"))

# 指数口径：前 4 个为框架要求的核心指数，其余为风格/广度参照
INDEXES = [
    ("000001.SH", "上证指数", True),
    ("399001.SZ", "深证成指", True),
    ("399006.SZ", "创业板指", True),
    ("000300.SH", "沪深300", True),
    ("000688.SH", "科创50", False),
    ("000905.SH", "中证500", False),
    ("000852.SH", "中证1000", False),
    ("899050.BJ", "北证50", False),
]
CORE4 = ["000001.SH", "399001.SZ", "399006.SZ", "000300.SH"]
STATE_BUF = 0.003          # 状态/情景切换缓冲 0.3%（与第一页 ZONE_BUF 同口径）
HIST_DAYS = 420            # 指数日线窗口（覆盖 MA60 + 250 根图）
HISTORY_KEEP = 400

# rebuild 全局预算：由 set_budget() 注入；未注入时保持原有超时/重试行为
_DEADLINE = None
_FAST = False
RAW_TUPLE_KEYS = ("mkt_snap", "lu_pool", "ld_pool")


def set_budget(deadline=None):
    """deadline 为 time.monotonic() 绝对时刻；注入后收紧单次请求并允许跳块复用缓存。"""
    global _DEADLINE, _FAST
    _DEADLINE = deadline
    _FAST = deadline is not None


def _out_of_time(reserve=1.0):
    return _DEADLINE is not None and time.monotonic() + reserve >= _DEADLINE


def _load_cached_raw():
    """读最近一次落盘的原始块（finalize 把 tuple 转成 list，这里还原）。"""
    d = os.path.join(HERE, "cache")
    try:
        files = [os.path.join(d, f) for f in os.listdir(d) if f.startswith("market_raw_") and f.endswith(".json")]
    except OSError:
        return {}
    if not files:
        return {}
    try:
        with open(max(files, key=os.path.getmtime), encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return {}
    for k in RAW_TUPLE_KEYS:
        if isinstance(raw.get(k), list):
            raw[k] = (raw[k], None)
    return raw


# ---------------- 基础设施 ----------------

def _open(url, timeout=25, headers=None):
    req = urllib.request.Request(url, headers=headers or UA)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None)
        if isinstance(reason, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(reason):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        raise


def load_api_key():
    """环境变量 → 用户级 credentials.env（与 rebuild.py 同序，不落盘、不打印）。"""
    key = os.environ.get("HITHINK_FINANCE_API_KEY", "").strip()
    if key:
        return key
    paths = []
    if sys.platform == "darwin":
        paths.append(os.path.expanduser("~/Library/Application Support/hithink-finance/credentials.env"))
    elif os.name == "nt":
        paths.append(os.path.join(os.environ.get("APPDATA", ""), "hithink-finance", "credentials.env"))
    else:
        paths.append(os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                                  "hithink-finance", "credentials.env"))
    for p in paths:
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("HITHINK_FINANCE_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def api(key, path, params=None, timeout=25, attempts=2):
    """调 hithink REST，返回 data 段；失败抛异常（由调用方降级）。"""
    qs = ""
    if params:
        from urllib.parse import urlencode
        qs = "?" + urlencode(params)
    url = BASE + path + qs
    if _FAST:
        timeout, attempts = min(timeout, 10), 1
    last = None
    for _ in range(attempts):
        if _out_of_time(2):
            raise RuntimeError("构建时间预算耗尽，跳过该数据块")
        try:
            with _open(url, timeout=timeout, headers=dict(UA, **{"X-api-key": key})) as r:
                j = json.loads(r.read().decode("utf-8"))
            if j.get("code") != 0:
                raise RuntimeError(f"code={j.get('code')} {j.get('message')}")
            return j.get("data") or {}
        except Exception as e:                     # noqa: BLE001 逐层降级，不抛给上层
            last = e
            time.sleep(1)
    raise RuntimeError(f"{path} 失败：{last}")


def rnd(v, nd=2):
    if v is None:
        return None
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return None


def _date_of(ms):
    return datetime.fromtimestamp(ms / 1000, tz=TZ_CN).strftime("%Y-%m-%d")


def _today():
    return datetime.now(TZ_CN).strftime("%Y-%m-%d")


# ---------------- 取数 ----------------

def fetch_index_snapshot(key):
    codes = ",".join(c for c, _, _ in INDEXES)
    d = api(key, "/api/a-share-index/prices/snapshot", {"thscodes": codes})
    return {it["thscode"]: it for it in d.get("item", [])}


def fetch_index_hist(key, code):
    end = int(time.time() * 1000) + 2 * 86400000      # 上游按日界排他，需后延
    start = end - HIST_DAYS * 86400000
    d = api(key, "/api/a-share-index/prices/historical",
            {"thscode": code, "interval": "1d", "start": start, "end": end})
    out = []
    for row in d.get("item", []):
        out.append({
            "t": _date_of(row["date_ms"]),
            "o": float(row["open_price"]), "h": float(row["high_price"]),
            "l": float(row["low_price"]), "c": float(row["close_price"]),
            "v": float(row.get("volume") or 0), "amt": float(row.get("turnover") or 0),
        })
    out.sort(key=lambda x: x["t"])
    return out


def fetch_market_snapshot(key, page=1000, max_pages=12):
    """全市场个股快照分页（涨跌家数、成交额加总、集中度都用它）。"""
    items, offset, total = [], 0, None
    for _ in range(max_pages):
        d = api(key, "/api/a-share/prices/snapshot", {"limit": page, "offset": offset})
        chunk = d.get("item", [])
        total = d.get("total") or total
        items.extend(chunk)
        if len(chunk) < page:
            break
        offset += page
    return items, total


def fetch_pool(key, kind):
    d = api(key, f"/api/a-share/special-data/{kind}-pool", {"page": 1, "size": 200})
    return d.get("item", []), (d.get("pagination") or {}).get("total")


def fetch_ladder(key):
    return api(key, "/api/a-share/special-data/limit-up-ladder")


def fetch_dragon_tiger(key):
    return api(key, "/api/a-share/special-data/dragon-tiger-list", {"board_type": "all"})


def fetch_industry(key):
    d = api(key, "/api/a-share-index/catalog/ths-index-list", {"tag": "industry"})
    lst = d.get("item", [])
    quotes = {}
    for i in range(0, len(lst), 80):                  # 分批，避免 URL 过长
        codes = ",".join(x["thscode"] for x in lst[i:i + 80])
        try:
            s = api(key, "/api/a-share-index/prices/snapshot", {"thscodes": codes}, attempts=1)
            for it in s.get("item", []):
                quotes[it["thscode"]] = it
        except Exception:
            continue
    return [{"name": x["name"], "code": x["thscode"],
             "pct": rnd((quotes.get(x["thscode"]) or {}).get("price_change_ratio_pct"))}
            for x in lst]


def fetch_all(key, log=print):
    """按块取数，每块独立降级；预算不足时复用上次原始块并显式标 stale。"""
    raw, sources, missing = {}, [], []
    cached = _load_cached_raw() if _FAST else {}

    def block(label, fn, target, src, estimated=12):
        t0 = time.time()
        try:
            if _out_of_time(estimated):
                if target in cached and cached[target]:
                    raw[target] = cached[target]
                    sources.append({"k": label, "src": src, "ok": False, "as_of": None,
                                    "err": "时间预算不足，复用上次缓存", "stale": True})
                    missing.append(f"{label}：时间预算不足，复用缓存")
                    log(f"  ↩ {label}：预算不足，复用上次缓存")
                    return
                raise RuntimeError("构建时间预算耗尽，跳过该数据块")
            raw[target] = fn()
            ok = bool(raw[target])
            sources.append({"k": label, "src": src, "ok": ok, "as_of": _today(),
                            "sec": rnd(time.time() - t0, 1)})
            log(f"  ✓ {label}：{_size(raw[target])}（{time.time() - t0:.1f}s）")
            if not ok:
                missing.append(f"{label} 返回空集")
        except Exception as e:                          # noqa: BLE001
            if target in cached and cached[target]:
                raw[target] = cached[target]
                sources.append({"k": label, "src": src, "ok": False, "as_of": None,
                                "err": f"{str(e)[:80]}（复用缓存）", "stale": True})
                missing.append(f"{label}：实时失败，复用缓存")
                log(f"  ↩ {label}：实时失败，复用缓存（{str(e)[:60]}）")
            else:
                raw[target] = None
                sources.append({"k": label, "src": src, "ok": False, "as_of": None, "err": str(e)})
                missing.append(f"{label}：{e}")
                log(f"  ⚠ {label} 失败：{e}")

    # 优先级：快照类先取（判定必需），日线/行业等耗时块靠后，预算不足时跳块复用缓存
    block("指数快照", lambda: fetch_index_snapshot(key), "idx_snap",
          "hithink /a-share-index/prices/snapshot", 12)
    block("全市场快照", lambda: fetch_market_snapshot(key), "mkt_snap",
          "hithink /a-share/prices/snapshot（全市场分页）", 25)
    block("涨停池", lambda: fetch_pool(key, "limit-up"), "lu_pool",
          "hithink /special-data/limit-up-pool", 12)
    block("跌停池", lambda: fetch_pool(key, "limit-down"), "ld_pool",
          "hithink /special-data/limit-down-pool", 12)
    block("指数日线", lambda: {c: fetch_index_hist(key, c) for c, _, _ in INDEXES}, "idx_hist",
          "hithink /a-share-index/prices/historical", 60)
    block("连板天梯", lambda: fetch_ladder(key), "ladder",
          "hithink /special-data/limit-up-ladder", 12)
    block("龙虎榜", lambda: fetch_dragon_tiger(key), "dragon",
          "hithink /special-data/dragon-tiger-list", 12)
    block("行业板块", lambda: fetch_industry(key), "industry",
          "hithink /a-share-index/catalog + snapshot", 25)
    return raw, sources, missing


def _size(x):
    if isinstance(x, tuple):                 # (items, total) 形式
        return f"{len(x[0]) if x[0] else 0} 条 / total {x[1] if x[1] is not None else '—'}"
    if isinstance(x, (list, tuple)):
        return f"{len(x)} 条"
    if isinstance(x, dict):
        return f"{len(x)} 项"
    return "—"


# ---------------- 计算：指数 ----------------

def build_indices(raw):
    """每个指数的收盘/涨跌/均线/ADX/20 日高低/ATR%，并给出趋势标签。"""
    from mtf import indicators as I
    snap = raw.get("idx_snap") or {}
    hist = raw.get("idx_hist") or {}
    out = []
    for code, name, core in INDEXES:
        bars = hist.get(code) or []
        s = snap.get(code) or {}
        item = {"code": code, "name": name, "core": core,
                "close": rnd(s.get("last_price")), "pct": rnd(s.get("price_change_ratio_pct")),
                "amt": s.get("turnover"), "ok": bool(s)}
        if len(bars) >= 65:
            c = [b["c"] for b in bars]
            h = [b["h"] for b in bars]
            l = [b["l"] for b in bars]
            ma20a, ma60a = I.sma(c, 20), I.sma(c, 60)
            ma20, ma60 = I.last(ma20a), I.last(ma60a)
            atr = I.last(I.atr(h, l, c, 14)) or 0.0
            adx = None
            try:
                _, _, adx_a = I.dmi(h, l, c, 14)
                adx = I.last(adx_a)
            except Exception:
                pass
            slope = None
            if len(ma20a) > 6 and ma20a[-6] and ma20:
                slope = (ma20 / ma20a[-6] - 1) * 100
            item.update({
                "bars": len(bars), "as_of": bars[-1]["t"],
                "ma20": rnd(ma20), "ma60": rnd(ma60), "ma20_slope_pct": rnd(slope),
                "adx": rnd(adx), "hi20": rnd(max(h[-20:])), "lo20": rnd(min(l[-20:])),
                "atr_pct": rnd(atr / c[-1] * 100 if c[-1] else None),
                "chg5_pct": rnd((c[-1] / c[-6] - 1) * 100 if len(c) > 6 and c[-6] else None),
            })
            # 位置：MA20/MA60 上下四象限
            pos = []
            pos.append("MA20上方" if ma20 and c[-1] > ma20 else "MA20下方")
            pos.append("MA60上方" if ma60 and c[-1] > ma60 else "MA60下方")
            item["pos"] = " · ".join(pos)
            item["above_ma60"] = bool(ma60 and c[-1] > ma60)
            # 趋势标签：均线排列 + 斜率
            if ma20 and ma60 and ma20 > ma60 and slope is not None and slope > 0.2:
                item["trend"] = "上行"
            elif ma20 and ma60 and ma20 < ma60 and slope is not None and slope < -0.2:
                item["trend"] = "下行"
            else:
                item["trend"] = "震荡"
        else:
            item.update({"pos": "均线数据不足", "trend": "—", "above_ma60": None,
                         "bars": len(bars), "as_of": (bars[-1]["t"] if bars else None)})
        out.append(item)
    # 相对强弱排名（按当日涨跌幅）
    ranked = sorted([x for x in out if x.get("pct") is not None], key=lambda x: -x["pct"])
    for i, x in enumerate(ranked, 1):
        x["rank"] = i
    return out


# ---------------- 计算：量能 / 广度 / 风格 ----------------

def build_volume(raw):
    """两市成交额统一口径 = 上证 + 深成 turnover（不含北交所），并算 5/20 日均。"""
    from mtf import indicators as I
    hist = raw.get("idx_hist") or {}
    sh, sz = hist.get("000001.SH") or [], hist.get("399001.SZ") or []
    series = []
    if sh:
        szmap = {b["t"]: b["amt"] for b in sz}
        for b in sh:
            a = (b["amt"] or 0) + (szmap.get(b["t"]) or 0)
            if a > 0:
                series.append({"t": b["t"], "amt": a})
    out = {"series": series[-250:], "ok": len(series) >= 21}
    if series:
        amts = [x["amt"] for x in series]
        ma5, ma20 = I.last(I.sma(amts, 5)), I.last(I.sma(amts, 20))
        out.update({
            "amt": amts[-1], "ma5": ma5, "ma20": ma20,
            "ratio5": rnd(amts[-1] / ma5 if ma5 else None),
            "ratio20": rnd(amts[-1] / ma20 if ma20 else None),
            "amt_yi": rnd(amts[-1] / 1e8), "ma5_yi": rnd(ma5 / 1e8 if ma5 else None),
            "ma20_yi": rnd(ma20 / 1e8 if ma20 else None),
            "chg5_pct": rnd((amts[-1] / amts[-6] - 1) * 100 if len(amts) > 6 and amts[-6] else None),
        })
        r5, r20 = out.get("ratio5"), out.get("ratio20")
        if r5 and r20:
            out["label"] = "放量" if (r5 > 1.1 and r20 > 1.1) else ("缩量" if (r5 < 0.9 and r20 < 0.9) else "平量")
    else:
        out.update({"amt": None, "label": "—"})
    return out


def build_breadth(raw):
    """涨跌家数 / 涨跌停 / 中位涨幅 / 成交额集中度（TOP50 占比）。"""
    items, total = raw.get("mkt_snap") or ([], None)
    lu, lu_total = raw.get("lu_pool") or ([], None)
    ld, ld_total = raw.get("ld_pool") or ([], None)
    out = {"ok": False, "total": total or len(items)}
    if items:
        valid = [x for x in items if (x.get("last_price") or 0) > 0]
        pcts = [float(x.get("price_change_ratio_pct") or 0) for x in valid]
        up = sum(1 for p in pcts if p > 0)
        down = sum(1 for p in pcts if p < 0)
        flat = len(pcts) - up - down
        amts = sorted((float(x.get("turnover") or 0) for x in valid), reverse=True)
        tot_amt = sum(amts) or 1
        top50 = sum(amts[:50]) / tot_amt * 100
        out.update({
            "ok": True, "count": len(valid), "up": up, "down": down, "flat": flat,
            "ratio": rnd(up / down, 2) if down else None,
            "up5": sum(1 for p in pcts if p >= 5),
            "dn5": sum(1 for p in pcts if p <= -5),
            "median_pct": rnd(median(pcts)) if pcts else None,
            "up_pct_share": rnd(up / len(pcts) * 100, 1) if pcts else None,
            "concentration_pct": rnd(top50, 1),
            "amt_yi": rnd(tot_amt / 1e8),
        })
    out["limit_up"] = lu_total if lu_total is not None else len(lu)
    out["limit_down"] = ld_total if ld_total is not None else len(ld)
    out["limit_up_ok"] = bool(lu)
    out["limit_down_ok"] = bool(ld)
    # 扩散度：普涨 / 普跌 / 结构性
    if out.get("up_pct_share") is not None:
        share = out["up_pct_share"]
        out["diffusion"] = ("普涨" if share >= 70 else "普跌" if share <= 30 else "结构性")
        if 30 < share < 70:
            out["diffusion_note"] = f"上涨占比 {share}% —— 指数表现与个股赚钱效应不一致，按结构性行情对待"
    else:
        out["diffusion"] = "—"
    return out


def build_alignment(idx, br):
    """指数涨跌 vs 个股上涨占比：回答「指数上涨是否伴随多数股票上涨」。"""
    core = [x for x in idx if x.get("core") and x.get("pct") is not None]
    if not core or br.get("up_pct_share") is None:
        return {"ok": False}
    avg = sum(x["pct"] for x in core) / len(core)
    share = br["up_pct_share"]
    if avg > 0 and share >= 70:
        text = "指数与个股同向（普涨），赚钱效应扩散"
    elif avg > 0 and share < 50:
        text = "指数上涨但多数个股下跌 —— 权重股拉动，赚钱效应未扩散"
    elif avg > 0:
        text = "指数上涨、个股分化，赚钱效应局部"
    elif avg < 0 and share <= 30:
        text = "指数与个股同向（普跌），亏钱效应扩散"
    elif avg < 0 and share > 50:
        text = "指数下跌但多数个股上涨 —— 权重股拖累，个股韧性尚可"
    else:
        text = "指数下跌、个股分化"
    return {"ok": True, "avg_pct": rnd(avg), "share": share, "text": text}


def build_style(idx):
    """大小盘 / 成长价值 / 高波动防御 的当日价差与 5 日持续性。"""
    by = {x["code"]: x for x in idx}
    hs, zz1000, cyb, sh, kc = (by.get(c) or {} for c in
                               ("000300.SH", "000852.SH", "399006.SZ", "000001.SH", "000688.SH"))
    out = {"ok": all(x.get("pct") is not None for x in (hs, zz1000, cyb, sh))}
    if not out["ok"]:
        return out
    out["large_vs_small"] = rnd(hs["pct"] - zz1000["pct"])
    out["growth_vs_value"] = rnd(cyb["pct"] - hs["pct"])
    out["hi_vol_vs_def"] = rnd(kc["pct"] - sh["pct"]) if kc.get("pct") is not None else None
    # 5 日持续性：今日价差与 5 日累计价差同号 = 风格延续，异号 = 切换迹象
    if hs.get("chg5_pct") is not None and zz1000.get("chg5_pct") is not None:
        spread5 = hs["chg5_pct"] - zz1000["chg5_pct"]
        out["large_vs_small_5d"] = rnd(spread5)
        if spread5 * out["large_vs_small"] < 0:
            out["switch_hint"] = f"大小盘 5 日价差 {spread5:+.2f}% 与今日 {out['large_vs_small']:+.2f}% 反向 → 风格切换迹象"
        else:
            out["switch_hint"] = f"大小盘 5 日价差 {spread5:+.2f}% 与今日同向 → 风格延续"
    leader = []
    if out["large_vs_small"] > 0.3:
        leader.append("大盘权重")
    elif out["large_vs_small"] < -0.3:
        leader.append("中小盘")
    if out["growth_vs_value"] > 0.3:
        leader.append("成长")
    elif out["growth_vs_value"] < -0.3:
        leader.append("价值")
    out["leader"] = " + ".join(leader) if leader else "风格均衡"
    return out


def build_sectors(raw):
    lst = [x for x in (raw.get("industry") or []) if x.get("pct") is not None]
    if not lst:
        return {"ok": False}
    lst.sort(key=lambda x: -x["pct"])
    return {"ok": True, "total": len(lst),
            "up_cnt": sum(1 for x in lst if x["pct"] > 0),
            "down_cnt": sum(1 for x in lst if x["pct"] < 0),
            "top": lst[:10], "bottom": lst[-10:][::-1],
            "median_pct": rnd(median([x["pct"] for x in lst]))}


def build_emotion(raw):
    """连板梯队（近 5 日）+ 龙虎榜机构/游资净额 + 涨停原因关键词聚合。"""
    out = {"ok": False}
    lad = raw.get("ladder") or {}
    rows = lad.get("item") or []
    if rows:
        # 上游按日期倒序（最新在前），统一改成升序再取尾部
        rows = sorted(rows, key=lambda d: d.get("date") or "")
        recent = rows[-5:]

        def cnt(day, key):
            return len(((day.get("boards") or {}).get(key)) or [])

        out["ladder"] = [{
            "date": d.get("date"),
            "two": cnt(d, "two_board"), "three": cnt(d, "three_board"),
            "four": cnt(d, "four_board"), "five": cnt(d, "five_board"),
            "six": cnt(d, "six_board"), "seven": cnt(d, "seven_over"),
        } for d in recent]
        last = recent[-1]
        out["ladder_date"] = last.get("date")
        boards = last.get("boards") or {}
        picks = []
        for k, lv in (("seven_over", 7), ("six_board", 6), ("five_board", 5),
                      ("four_board", 4), ("three_board", 3), ("two_board", 2)):
            for st in (boards.get(k) or []):
                picks.append((st.get("board_num") or lv, st.get("name")))
        picks.sort(key=lambda x: -x[0])
        out["max_board"] = picks[0][0] if picks else 0
        out["top_board"] = [f"{n}({b}板)" for b, n in picks[:6]]
        out["ok"] = True

    dt = raw.get("dragon") or {}
    stocks = dt.get("stock_items") or []
    if stocks:
        out["dragon_tiger"] = {
            "ok": True, "trade_date": dt.get("trade_date"),
            "stock_count": dt.get("stock_count") or len(stocks),
            "inst_net": rnd(sum(float(x.get("org_net_value") or 0) for x in stocks) / 1e8),
            "hot_net": rnd(sum(float(x.get("hot_money_net_value") or 0) for x in stocks) / 1e8),
        }
    else:
        out["dragon_tiger"] = {"ok": False, "note": "当日无上榜记录（接口可能未更新）"}

    # 涨停原因按「+」拆成题材关键词再聚合 —— 原始串几乎每股唯一，整串计数没有意义
    lu = raw.get("lu_pool") or ([], None)
    lu_items = lu[0] if isinstance(lu, tuple) else (lu or [])
    words = {}
    for x in lu_items:
        rs = (x.get("limit_up_reason") or "").strip()
        for w in rs.replace("＋", "+").replace("、", "+").replace("；", "+").split("+"):
            w = w.strip()
            if len(w) < 2:
                continue
            words[w] = words.get(w, 0) + 1
    out["limit_up_reasons"] = [{"reason": k, "n": v}
                               for k, v in sorted(words.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
                               if v >= 2] or [{"reason": k, "n": v}
                                              for k, v in sorted(words.items(), key=lambda kv: -kv[1])[:8]]
    return out


# ---------------- 判定：状态 / 五维 / 情景 / 观察清单 ----------------

def judge(idx, vol, br, style, emo, align=None):
    from mtf import indicators as I
    by = {x["code"]: x for x in idx}
    sh, hs = by.get("000001.SH") or {}, by.get("000300.SH") or {}
    ev = []

    # 1) 趋势分：上证 + 沪深300 各 4 项，合计后 /2 → [-4,4]
    raw_score, n = 0, 0
    for name, it in (("上证", sh), ("沪深300", hs)):
        if not it.get("ma20") or not it.get("ma60"):
            continue
        n += 1
        checks = [
            (f"{name} 收盘 vs MA20",
             f"{it['close']} vs {it['ma20']}（{(it['close'] / it['ma20'] - 1) * 100:+.2f}%）",
             it["close"] > it["ma20"]),
            (f"{name} 收盘 vs MA60",
             f"{it['close']} vs {it['ma60']}（{(it['close'] / it['ma60'] - 1) * 100:+.2f}%）",
             it["close"] > it["ma60"]),
            (f"{name} MA20 5 日斜率",
             f"{it.get('ma20_slope_pct')}%",
             (it.get("ma20_slope_pct") or 0) > 0),
            (f"{name} MA20 vs MA60",
             f"{it['ma20']} vs {it['ma60']}（{'多头排列' if it['ma20'] > it['ma60'] else '空头排列'}）",
             it["ma20"] > it["ma60"]),
        ]
        for k, v, hit in checks:
            raw_score += 1 if hit else -1
            ev.append({"k": k, "v": v, "hit": hit})
    score = rnd(raw_score / n, 1) if n else 0

    # 2) 辅助证据（不参与打分，只作判据）
    adx = sh.get("adx")
    chg5 = sh.get("chg5_pct")
    ratio = br.get("ratio")
    if adx is not None:
        ev.append({"k": "上证 ADX(14)", "v": f"{adx}（≥22 视为有趋势）", "hit": adx >= 22})
    if chg5 is not None:
        ev.append({"k": "上证 5 日涨幅", "v": f"{chg5:+.2f}%", "hit": chg5 > 0})
    if ratio is not None:
        ev.append({"k": "涨跌家数比", "v": f"{ratio}（≥1.2 偏强 / ≤0.8 偏弱）", "hit": ratio >= 1.2})
    if vol.get("ratio5"):
        ev.append({"k": "成交额 / MA5", "v": f"{vol['ratio5']}（{vol.get('label')}）", "hit": vol["ratio5"] >= 1})

    # 3) 五选一（顺序命中，先严后宽）
    if score >= 3 and (adx or 0) >= 22 and (ratio or 0) >= 1.2 and (chg5 or 0) > 0:
        label = "趋势性上涨"
    elif score <= -3 and (adx or 0) >= 22 and (ratio or 0) <= 0.8:
        label = "趋势性下跌"
    elif score >= 2:
        label = "震荡偏强"
    elif score <= -2:
        label = "震荡偏弱"
    else:
        label = "区间震荡"

    # 4) 五维定性
    if adx is not None and adx >= 25 and abs(score) >= 2:
        strength = "强"
    elif adx is not None and adx >= 18:
        strength = "中"
    else:
        strength = "弱"
    if ratio is not None:
        diff = (br.get("limit_up") or 0) - (br.get("limit_down") or 0)
        breadth_v = "改善" if (ratio >= 1.5 and diff >= 30) else ("恶化" if ratio <= 0.7 else "稳定")
        breadth_basis = f"涨跌比 {ratio} · 涨停−跌停 {diff:+d}"
    else:
        breadth_v, breadth_basis = "数据缺失", "全市场快照未取到，广度未参与判定"
    r5, r20 = vol.get("ratio5"), vol.get("ratio20")
    if r5 and r20:
        act_v = "增强" if (r5 > 1.1 and r20 > 1.1) else ("减弱" if (r5 < 0.9 and r20 < 0.9) else "稳定")
        act_basis = f"成交额 {vol.get('amt_yi')} 亿 · /MA5 {r5} · /MA20 {r20}"
    else:
        act_v, act_basis = "数据缺失", "指数日线不足 21 根"
    # 风险偏好：成长-价值 + 大小盘 + 涨停数 + 最高连板
    rp_pts = []
    if style.get("ok"):
        if style["growth_vs_value"] > 0.3:
            rp_pts.append("成长强于价值")
        elif style["growth_vs_value"] < -0.3:
            rp_pts.append("价值强于成长")
        if style["large_vs_small"] < -0.3:
            rp_pts.append("小盘强于大盘")
        elif style["large_vs_small"] > 0.3:
            rp_pts.append("大盘强于小盘")
    pts = 0
    if style.get("ok"):
        pts += 1 if style["growth_vs_value"] > 0.3 else (-1 if style["growth_vs_value"] < -0.3 else 0)
        pts += 1 if style["large_vs_small"] < -0.3 else (-1 if style["large_vs_small"] > 0.3 else 0)
    pts += 1 if (br.get("limit_up") or 0) >= 60 else (-1 if (br.get("limit_up") or 0) <= 20 else 0)
    pts += 1 if (emo.get("max_board") or 0) >= 4 else 0
    rp = "上升" if pts >= 2 else ("下降" if pts <= -1 else "中性")
    rp_basis = "；".join(rp_pts) if rp_pts else "风格价差不足 ±0.3%"
    rp_basis += f"；涨停 {br.get('limit_up')} 家 · 最高 {emo.get('max_board') or 0} 板"

    # 5) 系统性风险（计数式，避免单指标一票定罪）
    risk_hits = []
    if (br.get("limit_down") or 0) >= 30:
        risk_hits.append(f"跌停 {br['limit_down']} 家 ≥30")
    broke = [x["name"] for x in idx if x["code"] in CORE4 and x.get("above_ma60") is False]
    if len(broke) >= 3:
        risk_hits.append(f"{len(broke)}/4 核心指数跌破 MA60（{'、'.join(broke)}）")
    if (sh.get("atr_pct") or 0) > 2.5:
        risk_hits.append(f"上证 ATR% {sh['atr_pct']} > 2.5")
    if (sh.get("pct") or 0) <= -2:
        risk_hits.append(f"上证单日 {sh['pct']}% ≤ -2%")
    sysrisk = "高" if len(risk_hits) >= 2 else ("中" if len(risk_hits) == 1 else "低")

    dims = [
        {"k": "趋势强度", "v": strength, "basis": f"ADX {adx if adx is not None else '—'} · 趋势分 {score}"},
        {"k": "市场广度", "v": breadth_v, "basis": breadth_basis},
        {"k": "成交活跃度", "v": act_v, "basis": act_basis},
        {"k": "风险偏好", "v": rp, "basis": rp_basis},
        {"k": "系统性风险", "v": sysrisk, "basis": "；".join(risk_hits) if risk_hits else "无风险计数项命中"},
    ]
    cap = {"趋势性上涨": 0.8, "震荡偏强": 0.6, "区间震荡": 0.5,
           "震荡偏弱": 0.3, "趋势性下跌": 0.2}.get(label, 0.5)

    # 6) 指标矛盾（用户要求：不同指标相互矛盾时必须明确指出）
    conflicts = []
    if score <= -2 and breadth_v == "改善":
        conflicts.append(f"指数趋势偏弱（趋势分 {score}）但市场广度改善（涨跌比 {ratio}）：更像超跌反弹，"
                         f"趋势反转尚未确认 —— 不因单日普涨改变中期判断")
    if score >= 2 and breadth_v == "恶化":
        conflicts.append(f"指数偏强但广度恶化（涨跌比 {ratio}）：涨幅集中在权重股，指数与个股背离")
    if score >= 2 and act_v == "减弱":
        conflicts.append("价格走强但成交额低于 5/20 日均：上涨缺乏增量配合，持续性存疑")
    if score <= -2 and act_v == "增强":
        conflicts.append("下跌伴随放量：抛压释放中，不宜按缩量调整对待")
    if rp == "上升" and sysrisk != "低":
        conflicts.append(f"风险偏好上升与系统性风险{sysrisk}背离：短线情绪好于中期结构")
    if align and align.get("ok") and ("权重股拉动" in align["text"] or "权重股拖累" in align["text"]):
        conflicts.append(f"指数与个股背离：{align['text']}（核心指数均值 {align['avg_pct']:+.2f}%，"
                         f"上涨占比 {align['share']}%）")

    return {
        "label": label, "trend_score": score, "evidence": ev, "dims": dims,
        "conflicts": conflicts,
        "position_cap": cap,
        "position_note": "环境仓位上限：本页独立口径，仅作市场环境参考，不与第三页多周期裁决联动",
    }


def build_scenarios(sh, vol, br):
    """三情景的触发/失效位全部由当日价位推导，不给点位预测。"""
    if not sh.get("ma20"):
        return []
    px, ma20, ma60 = sh["close"], sh["ma20"], sh["ma60"]
    hi20, lo20 = sh.get("hi20") or px, sh.get("lo20") or px
    bull_lv = round(max(hi20, ma20) * (1 + STATE_BUF), 2)
    bear_lv = round(min(lo20, ma60) * (1 - STATE_BUF), 2)
    return [
        {"id": "bull", "name": "看涨情景",
         "trigger": f"上证日收盘站上 {bull_lv}（20 日高 {hi20} 与 MA20 {ma20} 的较高者 +0.3% 缓冲）",
         "confirm": [f"成交额 / MA5 > 1.1（当前 {vol.get('ratio5') or '—'}）",
                     f"涨跌家数比 > 1.2 且涨停−跌停 > 30（当前 {br.get('ratio') or '—'} / {(br.get('limit_up') or 0) - (br.get('limit_down') or 0):+d}）",
                     "MA20 斜率转正、核心指数 ≥3 个站上 MA20"],
         "invalidate": f"收盘跌回 MA20 {ma20} 下方（−0.3% 缓冲，即 <{round(ma20 * (1 - STATE_BUF), 2)}）",
         "watch": ["两市成交额能否连续 2 日站上 MA5", "涨跌家数比是否维持 1.2 上方"],
         "level": bull_lv},
        {"id": "range", "name": "震荡情景",
         "trigger": f"上证在 {round(lo20 * (1 + STATE_BUF), 2)} ~ {round(hi20 * (1 - STATE_BUF), 2)} 区间内反复（20 日高低 ±0.3%）",
         "confirm": ["成交额 / MA20 在 0.9–1.1 之间（无明显增量）",
                     "涨跌家数比 0.8–1.2，涨停−跌停在 −10 ~ +30 之间",
                     "板块涨跌各半、无持续 3 日以上的领涨主线"],
         "invalidate": f"收盘突破 {bull_lv} 或跌破 {bear_lv}",
         "watch": ["区间上下沿是否被单日放量突破", "MA20 与 MA60 的距离是否收敛"],
         "level": None},
        {"id": "bear", "name": "看跌情景",
         "trigger": f"上证日收盘跌破 {bear_lv}（20 日低 {lo20} 与 MA60 {ma60} 的较低者 −0.3% 缓冲）",
         "confirm": [f"跌停家数 ≥30（当前 {br.get('limit_down')}）",
                     "核心指数 ≥3 个跌破 MA60",
                     "成交额在下跌中放大（放量下跌）或广度持续恶化"],
         "invalidate": f"收盘重回 MA20 {ma20} 上方",
         "watch": ["跌停家数是否连续 2 日 ≥30", "MA60 是否由支撑转为压力（角色翻转）"],
         "level": bear_lv},
    ]


def build_watchlist(idx, vol, br, style):
    by = {x["code"]: x for x in idx}
    sh = by.get("000001.SH") or {}
    out = []
    if sh.get("ma20"):
        out.append({"k": "ma20", "label": "上证 MA20",
                    "now": f"{sh['ma20']}（收盘 {sh['close']}，偏离 {(sh['close'] / sh['ma20'] - 1) * 100:+.2f}%）",
                    "change": "收盘跌破 → 趋势分转负，倾向震荡偏弱/看跌验证",
                    "v": sh["ma20"]})
    if vol.get("ratio5") is not None:
        out.append({"k": "amt_ratio5", "label": "两市成交额 / MA5",
                    "now": f"{vol['ratio5']}（{vol.get('amt_yi')} 亿 vs MA5 {vol.get('ma5_yi')} 亿）",
                    "change": "<0.9 → 活跃度转弱，趋势延续性打折；>1.1 → 增量资金入场（不代表净流入）",
                    "v": vol["ratio5"]})
    if br.get("ratio") is not None:
        out.append({"k": "adv_dec", "label": "涨跌家数比",
                    "now": f"{br['ratio']}（涨 {br['up']} / 跌 {br['down']}）",
                    "change": "<0.8 → 广度恶化，即使指数红盘也按结构性对待",
                    "v": br["ratio"]})
    out.append({"k": "limit_down", "label": "跌停家数",
                "now": f"{br.get('limit_down')}（涨停 {br.get('limit_up')}）",
                "change": "≥30 → 系统性风险升为中/高",
                "v": br.get("limit_down")})
    if style.get("ok"):
        out.append({"k": "style_spread", "label": "创业板 − 沪深300",
                    "now": f"{style['growth_vs_value']:+.2f}%（当日）",
                    "change": "由正转负 → 风格向价值/大盘切换，成长股仓位需收敛",
                    "v": style["growth_vs_value"]})
    return out[:5]


# ---------------- 历史对比 ----------------

def load_history():
    p = os.path.join(HERE, "market_history.json")
    if not os.path.exists(p):
        return {"version": 1, "items": []}
    try:
        with open(p, encoding="utf-8") as f:
            h = json.load(f)
        h.setdefault("items", [])
        return h
    except Exception:
        return {"version": 1, "items": []}


def build_compare(hist, trade_date, state, scenarios, watch, close=None):
    """对比上一次判断：状态是否延续、昨日情景位今日是否被触发、观察项变化。"""
    prev = None
    for it in reversed(hist.get("items", [])):
        if it.get("trade_date") != trade_date:
            prev = it
            break
    if not prev:
        return {"prev_date": None, "prev_state": None, "rows": [],
                "note": "首次记录，暂无上一次判断可比对"}
    rows = []
    same = prev.get("state") == state["label"]
    rows.append({"item": f"上次状态：{prev.get('state')}",
                 "verdict": "验证" if same else "修正",
                 "note": f"今日 {state['label']}，趋势分 {state['trend_score']}"})
    pv = prev.get("levels") or {}
    by = {s["id"]: s for s in scenarios}
    today = close if close is not None else prev.get("close")
    if pv.get("bull") and today is not None:
        rows.append({"item": f"上次看涨触发位 {pv['bull']}",
                     "verdict": "触发" if today > pv["bull"] else "未触发",
                     "note": f"昨日收盘 {prev.get('close')} → 今日 {today}；"
                             f"今日新触发位 {(by.get('bull') or {}).get('level', '—')}"})
    if pv.get("bear") and today is not None:
        rows.append({"item": f"上次看跌触发位 {pv['bear']}",
                     "verdict": "触发" if today < pv["bear"] else "未触发",
                     "note": f"昨日收盘 {prev.get('close')} → 今日 {today}；"
                             f"今日新触发位 {(by.get('bear') or {}).get('level', '—')}"})
    pvw = {x.get("k"): x for x in (prev.get("watch") or [])}
    for w in watch:
        old = pvw.get(w["k"])
        if not old or old.get("v") is None or w.get("v") is None:
            continue
        a, b = float(old["v"]), float(w["v"])
        chg = (b / a - 1) * 100 if a else 0
        rows.append({"item": f"上次观察：{old.get('label')}",
                     "verdict": "持平" if abs(chg) < 1 else ("上升" if chg > 0 else "下降"),
                     "note": f"上次 {old['v']} → 今日 {w['v']}（{chg:+.1f}%）"})
    return {"prev_date": prev.get("trade_date"), "prev_state": prev.get("state"),
            "rows": rows[:8], "note": None}


def save_history(hist, rec):
    items = [x for x in hist.get("items", []) if x.get("trade_date") != rec["trade_date"]]
    items.append(rec)
    items.sort(key=lambda x: x.get("trade_date") or "")
    hist["items"] = items[-HISTORY_KEEP:]
    with open(os.path.join(HERE, "market_history.json"), "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=1)


# ---------------- 组装 ----------------

def derive(raw, sources, missing):
    idx = build_indices(raw)
    vol = build_volume(raw)
    br = build_breadth(raw)
    style = build_style(idx)
    sec = build_sectors(raw)
    emo = build_emotion(raw)
    align = build_alignment(idx, br)
    state = judge(idx, vol, br, style, emo, align)
    sh = next((x for x in idx if x["code"] == "000001.SH"), {})
    scen = build_scenarios(sh, vol, br)
    watch = build_watchlist(idx, vol, br, style)

    trade_date = (sh.get("as_of") or _today())
    non_trading = trade_date != _today()
    chart = [{"t": b["t"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"],
              "amt": b["amt"]} for b in (raw.get("idx_hist") or {}).get("000001.SH", [])][-250:]

    limits = [
        "成交额口径：沪指 + 深成指 turnover 合计（不含北交所）；个股加总见广度块交叉校验",
        "涨跌家数：全市场个股快照自算，剔除停牌（最新价 = 0）",
        "集中度：成交额 TOP50 个股占全市场成交额比例（非市值集中度）",
        "不支持：北向资金 / 主力资金流 / 宏观数据 —— 本页不给相关数字",
        "所有定性评级为规则推导，不是统计校准的概率",
    ]
    if non_trading:
        limits.insert(0, f"今日非交易日或行情未更新，展示最近交易日 {trade_date}")

    stale_blocks = [s.get("k") for s in sources if s.get("stale")]
    m = {
        "available": bool(idx and any(x.get("close") for x in idx)),
        "trade_date": trade_date, "generated": time.strftime("%Y-%m-%d %H:%M"),
        "non_trading": non_trading, "realtime": True, "stale": stale_blocks,
        "sources": sources, "missing": missing, "limits": limits,
        "indices": idx, "volume": vol, "breadth": br, "style": style,
        "sectors": sec, "emotion": emo, "alignment": align, "state": state,
        "scenarios": scen, "watchlist": watch, "chart": chart,
    }
    hist = load_history()
    m["compare"] = build_compare(hist, trade_date, state, scen, watch, sh.get("close"))
    m["_history"] = hist
    return m


def build(api_key=None, refetch=True, verbose=True, deadline=None):
    """rebuild.py 入口：永不 raise；失败时降级到 market.json 缓存。"""
    log = print if verbose else (lambda *a, **k: None)
    set_budget(deadline)
    key = api_key or load_api_key()
    cache = os.path.join(HERE, "market.json")

    if refetch and key:
        try:
            if _out_of_time(6):
                raise RuntimeError("构建时间预算耗尽，大盘块整体跳过")
            log("  → 大盘数据（第0层 hithink-finance）")
            raw, sources, missing = fetch_all(key, log)
            m = derive(raw, sources, missing)
            m["_raw"] = raw
            return finalize(m, log)
        except Exception as e:                              # noqa: BLE001
            log(f"  ⚠ 大盘数据构建失败：{e}")
            missing_reason = str(e)
    else:
        missing_reason = "未配置 API Key" if not key else "离线模式（--no-fetch）"

    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            m = json.load(f)
        m["realtime"] = False
        m["stale"] = [missing_reason]
        m["missing"] = [f"实时数据未更新：{missing_reason}"]
        log(f"  ⚠ 大盘页降级为缓存（{m.get('trade_date')}）：{missing_reason}")
        return m
    log(f"  ⚠ 大盘页无数据可用：{missing_reason}")
    return {"available": False, "error": missing_reason, "realtime": False}


def finalize(m, log):
    """落盘 market.json / market_history.json / system/data/market/*.md，返回可注入的 dict。"""
    raw = m.pop("_raw", None)
    hist = m.pop("_history", None)

    if raw:
        d = os.path.join(HERE, "cache")
        os.makedirs(d, exist_ok=True)
        try:
            with open(os.path.join(d, f"market_raw_{m['trade_date'].replace('-', '')}.json"),
                      "w", encoding="utf-8") as f:
                json.dump({k: (v if not isinstance(v, tuple) else v[0]) for k, v in raw.items()},
                          f, ensure_ascii=False)
        except OSError:
            pass

    with open(os.path.join(HERE, "market.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)

    if hist is not None and m.get("available"):
        rec = {
            "trade_date": m["trade_date"], "state": m["state"]["label"],
            "trend_score": m["state"]["trend_score"],
            "dims": {d["k"]: d["v"] for d in m["state"]["dims"]},
            "close": next((x["close"] for x in m["indices"] if x["code"] == "000001.SH"), None),
            "levels": {s["id"]: s.get("level") for s in m["scenarios"]},
            "indices_pct": {x["name"]: x["pct"] for x in m["indices"]},
            "breadth": {k: m["breadth"].get(k) for k in
                        ("up", "down", "ratio", "limit_up", "limit_down", "median_pct", "diffusion")},
            "volume": {k: m["volume"].get(k) for k in ("amt_yi", "ratio5", "ratio20", "label")},
            "watch": m["watchlist"],
        }
        try:
            save_history(hist, rec)
        except OSError as e:
            log(f"  ⚠ market_history.json 写入失败：{e}")

    try:
        write_md(m)
    except OSError as e:
        log(f"  ⚠ 大盘 md 写入失败：{e}")

    st = m.get("state") or {}
    log(f"  ✓ 大盘：{m.get('trade_date')} · {st.get('label')}（趋势分 {st.get('trend_score')}）"
        f" · 上证 {next((x['close'] for x in m['indices'] if x['code'] == '000001.SH'), '—')}"
        f"（{next((x['pct'] for x in m['indices'] if x['code'] == '000001.SH'), '—')}%）")
    dims = " ".join(f"{d['k']}{d['v']}" for d in st.get("dims") or [])
    log(f"    {dims}")
    if m.get("missing"):
        for x in m["missing"]:
            log(f"    【数据缺失】【待补充: {x}】")
    return m


def write_md(m):
    """落 system/data/market/YYYY-MM-DD-大盘分析.md —— 与页面同源，便于全文检索与历史对比。"""
    st = m.get("state") or {}
    L = [f"# 大盘分析 {m.get('trade_date')}", ""]
    if not m.get("realtime", True):
        L += [f"> ⚠ 非实时：{'; '.join(m.get('missing') or [])}", ""]
    L += ["## 1. 核心结论", "",
          f"- 市场状态：**{st.get('label')}**（趋势分 {st.get('trend_score')}）",
          "- 五维：" + " · ".join(f"{d['k']} **{d['v']}**（{d['basis']}）" for d in st.get("dims") or []),
          f"- 环境仓位上限（独立口径，不与多周期裁决联动）：**{st.get('position_cap')}**", ""]
    L += ["### 证据链", "", "| 判据 | 实测 vs 阈值 | 命中 |", "|---|---|---|"]
    for e in st.get("evidence") or []:
        L.append(f"| {e['k']} | {e['v']} | {'✓' if e['hit'] else '✗'} |")
    if st.get("conflicts"):
        L += ["", "### 指标矛盾", ""] + [f"- {c}" for c in st["conflicts"]]
    L += ["", "## 2. 指数表现", "", "| 指数 | 收盘 | 涨跌幅 | 成交额(亿) | MA20 | MA60 | 位置 | 趋势 |",
          "|---|---|---|---|---|---|---|---|"]
    for x in m.get("indices") or []:
        L.append(f"| {x['name']} | {x.get('close')} | {x.get('pct')}% | "
                 f"{rnd((x.get('amt') or 0) / 1e8, 0)} | {x.get('ma20')} | {x.get('ma60')} | "
                 f"{x.get('pos')} | {x.get('trend')} |")
    v, b = m.get("volume") or {}, m.get("breadth") or {}
    L += ["", "## 3. 成交额与市场广度", "",
          f"- 两市成交额 {v.get('amt_yi')} 亿（MA5 {v.get('ma5_yi')} / MA20 {v.get('ma20_yi')} 亿，"
          f"量比 {v.get('ratio5')} / {v.get('ratio20')} → **{v.get('label')}**）",
          f"- 涨跌家数：涨 {b.get('up')} / 跌 {b.get('down')} / 平 {b.get('flat')}，涨跌比 {b.get('ratio')}，"
          f"中位涨幅 {b.get('median_pct')}%",
          f"- 涨停 {b.get('limit_up')} / 跌停 {b.get('limit_down')}，涨幅≥5% {b.get('up5')} 家",
          f"- 扩散度：**{b.get('diffusion')}**；成交额 TOP50 占比 {b.get('concentration_pct')}%",
          f"- 交叉校验：个股成交额加总 {b.get('amt_yi')} 亿（与指数口径存在差异属正常）", ""]
    s = m.get("style") or {}
    L += ["## 4. 市场风格", "",
          f"- 大盘 − 中小盘（沪深300 − 中证1000）：{s.get('large_vs_small')}%",
          f"- 成长 − 价值（创业板指 − 沪深300）：{s.get('growth_vs_value')}%",
          f"- 高波动 − 防御（科创50 − 上证）：{s.get('hi_vol_vs_def')}%",
          f"- 领涨风格：**{s.get('leader')}**；{s.get('switch_hint') or ''}", ""]
    sec = m.get("sectors") or {}
    if sec.get("ok"):
        L += [f"- 行业板块：涨 {sec['up_cnt']} / 跌 {sec['down_cnt']}（共 {sec['total']}）",
              "- 领涨：" + "、".join(f"{x['name']}{x['pct']:+.2f}%" for x in sec["top"][:5]),
              "- 领跌：" + "、".join(f"{x['name']}{x['pct']:+.2f}%" for x in sec["bottom"][:5]), ""]
    e = m.get("emotion") or {}
    L += ["## 5. 情绪细节", ""]
    if e.get("ladder"):
        L.append("- 连板梯队（近 5 日，单位：家）：")
        L.append("")
        L.append("| 日期 | 2板 | 3板 | 4板 | 5板 | 6板 | 7板+ |")
        L.append("|---|---|---|---|---|---|---|")
        for d in e["ladder"]:
            L.append(f"| {d['date']} | {d['two']} | {d['three']} | {d['four']} | {d['five']} | {d['six']} | {d['seven']} |")
        L += ["", f"- 最高连板：{e.get('max_board')} 板（{'、'.join(e.get('top_board') or [])}）"]
    dt = e.get("dragon_tiger") or {}
    if dt.get("ok"):
        lag = f"（滞后 {dt.get('trade_date')}）" if dt.get("trade_date") != m.get("trade_date") else ""
        L.append(f"- 龙虎榜：机构净额 {dt.get('inst_net')} 亿 · 游资净额 {dt.get('hot_net')} 亿{lag}")
    else:
        L.append(f"- 龙虎榜：{dt.get('note') or '数据缺失'}")
    if e.get("limit_up_reasons"):
        L.append("- 涨停原因 TOP：" + "、".join(f"{x['reason']}({x['n']})" for x in e["limit_up_reasons"]))
    L += ["", "## 6. 三种市场情景", ""]
    for sc in m.get("scenarios") or []:
        L += [f"### {sc['name']}", f"- 触发条件：{sc['trigger']}"]
        L += [f"- 验证信号：{c}" for c in sc["confirm"]]
        L += [f"- 失效条件：{sc['invalidate']}",
              f"- 后续观察：{'；'.join(sc['watch'])}", ""]
    L += ["## 7. 下一交易日观察清单", ""]
    for i, w in enumerate(m.get("watchlist") or [], 1):
        L.append(f"{i}. **{w['label']}**：{w['now']} —— {w['change']}")
    cmp_ = m.get("compare") or {}
    if cmp_.get("rows"):
        L += ["", f"### 与上次判断对比（{cmp_.get('prev_date')}）", "",
              "| 项 | 结论 | 说明 |", "|---|---|---|"]
        for r in cmp_["rows"]:
            L.append(f"| {r['item']} | {r['verdict']} | {r['note']} |")
    L += ["", "## 8. 数据来源与不确定性", "",
          f"- 行情日期：{m.get('trade_date')}（生成于 {m.get('generated')}）",
          "- 来源：" + "；".join(f"{s['k']}（{'OK' if s.get('ok') else '失败'}）" for s in m.get("sources") or []),
          "- 限制："]
    L += [f"  - {x}" for x in m.get("limits") or []]
    L += ["- 分层：指数/成交额/涨跌家数为**客观事实**；状态标签与五维评级为**规则推断**；情景为**未来假设**，不构成点位预测。", ""]
    d = os.path.join(VAULT, "system", "data", "market")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, f"{m['trade_date']}-大盘分析.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


# ---------------- CLI ----------------

def main():
    dry = "--dry" in sys.argv
    refetch = "--no-fetch" not in sys.argv
    if dry:
        key = load_api_key()
        raw, sources, missing = fetch_all(key)
        m = derive(raw, sources, missing)
        m.pop("_history", None)
        st = m["state"]
        print(f"\n{m['trade_date']} → {st['label']}（趋势分 {st['trend_score']}）")
        for e in st["evidence"]:
            print(f"  [{'✓' if e['hit'] else '✗'}] {e['k']:<22}{e['v']}")
        for d in st["dims"]:
            print(f"  · {d['k']}：{d['v']} —— {d['basis']}")
        print(f"  环境仓位上限 {st['position_cap']}")
        for sc in m["scenarios"]:
            print(f"  {sc['name']}：{sc['trigger']}")
        for w in m["watchlist"]:
            print(f"  观察 · {w['label']}：{w['now']}")
        return
    build(refetch=refetch)


if __name__ == "__main__":
    main()
