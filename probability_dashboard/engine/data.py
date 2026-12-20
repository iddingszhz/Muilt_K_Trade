"""行情数据层：取数（复用 hithink REST，与看板同一数据源）、缓存、质量检查。

原则：
- 只做数据采集与校验，不做任何投资结论。
- 取不到就报缺失，绝不填充虚构数值。
- 前复权口径写进 meta，供预测契约引用。
"""
from __future__ import annotations

import csv
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from . import config as C

BASE_URL = "https://fuyao.aicubes.cn"
TZ_CN = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}

FIELDS = ["date", "open", "high", "low", "close", "volume", "amount"]


# ---------------- 取数 ----------------

def _api(path: str, key: str, timeout: int = 40):
    req = urllib.request.Request(BASE_URL + path,
                                 headers=dict(UA, **{"X-api-key": key}))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _ms(y, m, d) -> int:
    return int(datetime(y, m, d, tzinfo=TZ_CN).timestamp() * 1000)


def fetch_stock_daily(ths_code: str, key: str, years: int = 9,
                      adjust: str = "forward") -> tuple[list[dict], dict]:
    """同花顺日线。上游限制单次区间 ≤10 年，这里取 9 年并留余量。

    adjust: forward(前复权) / backward(后复权) / none(不复权)。
    注意：累计分红较大的标的，前复权序列早期可能出现非正价格（300390 实测出现过），
    此时改用后复权，收益率等价但价格水平不同。
    """
    now = datetime.now(TZ_CN)
    start = _ms(now.year - years, now.month, 1)
    end = int(time.time() * 1000) + 2 * 86400000
    j = _api(f"/api/a-share/prices/historical?thscode={ths_code}&interval=1d"
             f"&start={start}&end={end}&adjust={adjust}", key)
    if j.get("code") != 0:
        raise RuntimeError(f"hithink code={j.get('code')} {j.get('message')}")
    rows = []
    for r in j["data"]["item"]:
        d = datetime.fromtimestamp(r["date_ms"] / 1000, TZ_CN).strftime("%Y-%m-%d")
        rows.append({
            "date": d,
            "open": float(r["open_price"]), "high": float(r["high_price"]),
            "low": float(r["low_price"]), "close": float(r["close_price"]),
            "volume": float(r["volume"]), "amount": float(r["turnover"]),
        })
    rows.sort(key=lambda x: x["date"])
    basis = {"forward": "前复权", "backward": "后复权", "none": "不复权"}[adjust]
    meta = {"source": "hithink-finance REST /api/a-share/prices/historical",
            "adjust": adjust, "price_basis": basis,
            "fetched_at": datetime.now(TZ_CN).isoformat(timespec="seconds")}
    return rows, meta


def fetch_index_eastmoney(ths_code: str, start: str = "20050101",
                          attempts: int = 4) -> tuple[list[dict], dict]:
    """东财指数长历史（用于事件基准）。上证指数 secid = 1.000001。

    该接口会间歇性 RemoteDisconnected（实测约 50% 概率首连失败），必须重试。
    """
    code = ths_code.split(".")[0]
    market = "1" if ths_code.endswith(".SH") else "0"
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
           f"secid={market}.{code}&klt=101&fqt=0&beg={start}&end=20500101"
           "&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56,f57")
    headers = dict(UA, Referer="https://quote.eastmoney.com/")
    j, last = None, None
    for k in range(attempts):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=25) as r:
                j = json.loads(r.read().decode("utf-8"))
            if (j.get("data") or {}).get("klines"):
                break
            last = RuntimeError(f"eastmoney 返回空数据：{ths_code}")
        except Exception as e:                        # noqa: BLE001
            last = e
            time.sleep(0.8 * (k + 1))
    d = (j or {}).get("data") or {}
    if not d.get("klines"):
        raise RuntimeError(f"eastmoney 指数取数失败（{type(last).__name__}: {last}）")
    rows = []
    for line in d["klines"]:
        p = line.split(",")
        rows.append({"date": p[0], "open": float(p[1]), "close": float(p[2]),
                     "high": float(p[3]), "low": float(p[4]),
                     "volume": float(p[5]) * 100, "amount": float(p[6] or 0)})
    rows.sort(key=lambda x: x["date"])
    meta = {"source": "eastmoney push2his /api/qt/stock/kline/get（不复权指数）",
            "adjust": "none", "name": d.get("name"),
            "fetched_at": datetime.now(TZ_CN).isoformat(timespec="seconds")}
    return rows, meta


def fetch_index_sina(ths_code: str, datalen: int = 3000,
                     attempts: int = 3) -> tuple[list[dict], dict]:
    """新浪指数长历史（约 12 年）。东财失败时的第二选择。"""
    code = ths_code.split(".")[0]
    sym = ("sh" if ths_code.endswith(".SH") else "sz") + code
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={datalen}")
    j, last = None, None
    for k in range(attempts):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.loads(r.read().decode("utf-8"))
            if j:
                break
        except Exception as e:                        # noqa: BLE001
            last = e
            time.sleep(0.6 * (k + 1))
    if not j:
        raise RuntimeError(f"sina 指数取数失败（{type(last).__name__}: {last}）")
    rows = [{"date": it["day"], "open": float(it["open"]), "high": float(it["high"]),
             "low": float(it["low"]), "close": float(it["close"]),
             "volume": float(it.get("volume") or 0), "amount": 0.0} for it in j]
    rows.sort(key=lambda x: x["date"])
    meta = {"source": "sina CN_MarketData getKLineData（不复权指数）", "adjust": "none",
            "fetched_at": datetime.now(TZ_CN).isoformat(timespec="seconds")}
    return rows, meta


def get_index(ths_code: str, key: str) -> tuple[list[dict], dict]:
    """指数优先东财长历史（覆盖个股 9 年窗口），失败回退同花顺（近 5 年）。"""
    errs = []
    for name, fn in (("eastmoney", fetch_index_eastmoney), ("sina", fetch_index_sina)):
        try:
            rows, meta = fn(ths_code)
            if len(rows) > 2000:
                rows, dropped = drop_incomplete_bar(rows)
                meta["intraday_bar_dropped"] = dropped
                return rows, meta
            errs.append(f"{name} 仅 {len(rows)} 根")
        except Exception as e:                        # noqa: BLE001
            errs.append(f"{name} 失败（{type(e).__name__}）")
    rows, m2 = fetch_index_daily(ths_code, key)
    m2["source"] = "hithink（近5年兜底）｜" + "；".join(errs)
    rows, dropped = drop_incomplete_bar(rows)
    m2["intraday_bar_dropped"] = dropped
    return rows, m2


def get_index_cached(code: str, key: str, offline: bool = False) -> tuple[list[dict], dict]:
    """指数带本地缓存。事件按超额定义，缺基准就无法建模 —— 此时直接报错，不降级成绝对收益。"""
    cid = "index_" + code.replace(".", "")
    warns = []
    fetched = None
    if not offline:
        try:
            fetched = get_index(code, key)
        except Exception as e:                        # noqa: BLE001
            warns.append(f"指数取数失败（{type(e).__name__}: {e}）")
    cached = load_local_bars(cid)
    cached_rows = cached[0] if cached else []
    # 永远不拿更短的序列覆盖更长的缓存（东财偶发失败会回退成 5 年）
    if fetched and len(fetched[0]) >= len(cached_rows):
        save_bars(cid, fetched[0], fetched[1])
        return fetched
    if cached_rows:
        if warns:
            warns.append("改用本地指数缓存")
        return cached
    if fetched:
        save_bars(cid, fetched[0], fetched[1])
        return fetched
    raise RuntimeError("指数基准数据不可用（超额事件定义必需）：" + "；".join(warns))


def fetch_index_daily(ths_code: str, key: str) -> tuple[list[dict], dict]:
    """指数日线。上游指数历史仅开放近 5 年 —— 只用于大盘状态展示，不进模型特征。"""
    now = datetime.now(TZ_CN)
    start = _ms(now.year - 4, now.month, 1)
    end = int(time.time() * 1000) + 2 * 86400000
    j = _api(f"/api/a-share-index/prices/historical?thscode={ths_code}"
             f"&interval=1d&start={start}&end={end}", key)
    if j.get("code") != 0:
        raise RuntimeError(f"hithink index code={j.get('code')} {j.get('message')}")
    rows = []
    for r in j["data"]["item"]:
        d = datetime.fromtimestamp(r["date_ms"] / 1000, TZ_CN).strftime("%Y-%m-%d")
        rows.append({"date": d, "open": float(r["open_price"]),
                     "high": float(r["high_price"]), "low": float(r["low_price"]),
                     "close": float(r["close_price"]), "volume": float(r.get("volume") or 0),
                     "amount": float(r.get("turnover") or 0)})
    rows.sort(key=lambda x: x["date"])
    meta = {"source": "hithink-finance REST /api/a-share-index/prices/historical",
            "adjust": "none", "note": "指数不复权；上游仅提供近 5 年",
            "fetched_at": datetime.now(TZ_CN).isoformat(timespec="seconds")}
    return rows, meta


# ---------------- 本地缓存 ----------------

def bars_path(code: str) -> str:
    return os.path.join(C.BARS_DIR, f"{code}.csv")


def meta_path(code: str) -> str:
    return os.path.join(C.BARS_DIR, f"{code}.meta.json")


def save_bars(code: str, rows: list[dict], meta: dict) -> None:
    with open(bars_path(code), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in FIELDS})
    C.write_json(meta_path(code), meta)


def load_local_bars(code: str) -> tuple[list[dict], dict]:
    p = bars_path(code)
    if not os.path.exists(p):
        return [], {}
    rows = []
    with open(p, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append({"date": r["date"], "open": float(r["open"]),
                         "high": float(r["high"]), "low": float(r["low"]),
                         "close": float(r["close"]), "volume": float(r["volume"]),
                         "amount": float(r["amount"])})
    return rows, C.read_json(meta_path(code), {}) or {}


def load_legacy_bars(code: str) -> tuple[list[dict], dict]:
    """回退：复用看板已有的 system/data/kline_cache/<code>/daily.csv（同源前复权）。"""
    p = os.path.join(C.VAULT, "system", "data", "kline_cache", code, "daily.csv")
    if not os.path.exists(p):
        return [], {}
    rows = []
    with open(p, encoding="utf-8-sig") as f:
        rd = csv.reader(f)
        head = next(rd)
        idx = {h: i for i, h in enumerate(head)}
        for r in rd:
            if len(r) < 7:
                continue
            rows.append({"date": r[idx["日期"]], "open": float(r[idx["开盘"]]),
                         "high": float(r[idx["最高"]]), "low": float(r[idx["最低"]]),
                         "close": float(r[idx["收盘"]]), "volume": float(r[idx["成交量"]]),
                         "amount": float(r[idx["成交额"]])})
    rows.sort(key=lambda x: x["date"])
    meta = {"source": f"本地缓存 {os.path.relpath(p, C.VAULT)}",
            "adjust": "forward", "price_basis": "前复权（沿用看板缓存口径）",
            "fetched_at": datetime.fromtimestamp(os.path.getmtime(p), TZ_CN)
                          .isoformat(timespec="seconds")}
    return rows, meta


def truncate_nonpositive(rows: list[dict]) -> tuple[list[dict], int]:
    """截掉前段非正价格（前复权累计分红导致），返回 (rows, 被截断根数)。"""
    for i, r in enumerate(rows):
        if r["close"] > 0 and r["open"] > 0:
            return (rows[i:], i) if i else (rows, 0)
    return [], len(rows)


def drop_incomplete_bar(rows: list[dict]) -> tuple[list[dict], bool]:
    """剔除当日未收盘 bar（盘中取数时最后一根是未完成 K 线，不能当收盘价用）。"""
    if not rows:
        return rows, False
    now = datetime.now(TZ_CN)
    today = now.strftime("%Y-%m-%d")
    if rows[-1]["date"] == today and (now.hour, now.minute) < (15, 5):
        return rows[:-1], True
    return rows, False


def get_bars(code: str, ths_code: str, key: str, offline: bool = False):
    """优先网络取数，失败回退本地缓存；返回 (rows, meta, warnings)。"""
    warns = []
    if not offline:
        try:
            rows, meta = fetch_stock_daily(ths_code, key, adjust="forward")
            if rows and any(r["close"] <= 0 for r in rows):
                # 前复权早期出现非正价格：收益率不可用，改用后复权建模
                disp = rows[-1]["close"]
                rows_b, meta_b = fetch_stock_daily(ths_code, key, adjust="backward")
                bad = sum(1 for r in rows if r["close"] <= 0)
                meta_b.update({"display_price": disp,
                               "forward_nonpositive_bars": bad,
                               "note": f"前复权序列有 {bad} 根非正价格（累计分红所致），"
                                       f"模型改用后复权；展示价格取前复权最新值"})
                warns.append(f"{code}: 前复权早期有 {bad} 根非正价格，已改用后复权序列建模")
                rows, meta = rows_b, meta_b
            if len(rows) > 200:
                rows, dropped = drop_incomplete_bar(rows)
                meta["intraday_bar_dropped"] = dropped
                if dropped:
                    warns.append(f"{code}: 剔除当日未收盘 bar，用上一交易日收盘建模")
                save_bars(code, rows, meta)
                return rows, meta, warns
            warns.append(f"{code}: 网络返回仅 {len(rows)} 根 bar，不足 200，回退本地")
        except Exception as e:                       # noqa: BLE001
            warns.append(f"{code}: 网络取数失败（{type(e).__name__}: {e}），回退本地")
    rows, meta = load_local_bars(code)
    if rows:
        rows, dropped = drop_incomplete_bar(rows)
        if dropped:
            warns.append(f"{code}: 本地缓存末根为当日未收盘 bar，已剔除")
        rows, cut = truncate_nonpositive(rows)
        if cut:
            warns.append(f"{code}: 本地缓存前 {cut} 根为非正价格，已截断")
        meta = dict(meta or {})
        meta["intraday_bar_dropped"] = dropped
        meta["nonpositive_truncated"] = cut
        return rows, meta, warns
    rows, meta = load_legacy_bars(code)
    if rows:
        rows, cut = truncate_nonpositive(rows)
        if cut:
            warns.append(f"{code}: 旧缓存前 {cut} 根为非正价格，已截断（建议联网重取）")
        warns.append(f"{code}: 使用看板旧缓存 daily.csv")
        save_bars(code, rows, meta)
        return rows, meta, warns
    raise RuntimeError(f"{code}: 无任何可用行情数据（不填充虚构值）")


# ---------------- 质量检查 ----------------

def quality_check(rows: list[dict], calendar: list[str]) -> dict:
    """对单标的做可复现的质量检查，输出结构化结论（不修复数据）。"""
    issues = []
    dates = [r["date"] for r in rows]
    n = len(rows)

    dup = n - len(set(dates))
    if dup:
        issues.append({"level": "error", "code": "DUPLICATE_DATE", "detail": f"{dup} 条重复日期"})

    missing = [d for d in calendar if dates and dates[0] <= d <= dates[-1] and d not in set(dates)]
    if missing:
        issues.append({"level": "warn", "code": "MISSING_BARS",
                       "detail": f"区间内缺 {len(missing)} 个交易日（停牌或数据缺口）",
                       "sample": missing[:8]})

    nonpos = [r["date"] for r in rows if r["close"] <= 0 or r["open"] <= 0]
    if nonpos:
        issues.append({"level": "error", "code": "NON_POSITIVE_PRICE",
                       "detail": f"{len(nonpos)} 根非正价格（复权口径问题，收益率不可用）",
                       "sample": nonpos[:6]})

    zero_vol = [r["date"] for r in rows if r["volume"] <= 0]
    if zero_vol:
        issues.append({"level": "warn", "code": "ZERO_VOLUME",
                       "detail": f"{len(zero_vol)} 根零成交量 bar", "sample": zero_vol[:8]})

    bad_ohlc = [r["date"] for r in rows
                if not (r["low"] <= min(r["open"], r["close"]) + 1e-9
                        and r["high"] >= max(r["open"], r["close"]) - 1e-9)]
    if bad_ohlc:
        issues.append({"level": "error", "code": "OHLC_INCONSISTENT",
                       "detail": f"{len(bad_ohlc)} 根 bar 高低价与开收不符", "sample": bad_ohlc[:8]})

    jumps = []
    for i in range(1, n):
        p0, p1 = rows[i - 1]["close"], rows[i]["close"]
        if p0 > 0 and abs(p1 / p0 - 1) > 0.21:
            jumps.append({"date": rows[i]["date"], "chg": round(p1 / p0 - 1, 4)})
    if jumps:
        issues.append({"level": "info", "code": "PRICE_JUMP",
                       "detail": f"{len(jumps)} 处单日涨跌超 ±21%（复核除权或异常）",
                       "sample": jumps[:6]})

    last = dates[-1] if dates else None
    lag_days = None
    if last:
        lag_days = (datetime.now(TZ_CN).date() - datetime.strptime(last, "%Y-%m-%d").date()).days
        if lag_days > 5:
            issues.append({"level": "warn", "code": "STALE_DATA",
                           "detail": f"最后一根 bar 距今 {lag_days} 天"})

    status = "valid"
    if any(i["level"] == "error" for i in issues):
        status = "invalid"
    elif any(i["level"] == "warn" for i in issues):
        status = "valid_with_warnings"

    return {"status": status, "bars": n, "first": dates[0] if dates else None,
            "last": last, "lag_days": lag_days, "issues": issues,
            "checked_at": datetime.now(TZ_CN).isoformat(timespec="seconds")}


def trading_calendar(all_dates: list[str]) -> list[str]:
    """用全部标的日期并集近似交易日历（A 股全市场日历的可用代理）。"""
    return sorted(set(all_dates))
