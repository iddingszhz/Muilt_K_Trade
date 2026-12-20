# -*- coding: utf-8 -*-
"""
多周期数据层 — 同花顺 REST 原生拉取 1d / 1w / 1mo

关键点：
1. 原生周期，不做日线降采样（降采样会让周/月 OHLC 失真且丢成交额）
2. 接口 [start, end] 跨度硬限制 10 年，故取 3640 天
3. 凭据只从环境变量或用户级 credentials.env 读取，不落盘到项目内
"""

import os
import csv
import json
import time
import urllib.request
import urllib.error
import ssl
from datetime import datetime, timezone, timedelta

TZ_CN = timezone(timedelta(hours=8))
BASE_URL = "https://fuyao.aicubes.cn"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}

VAULT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CACHE_DIR = os.path.join(VAULT_DIR, "system", "data", "kline_cache")

INTERVALS = {"daily": "1d", "weekly": "1w", "monthly": "1mo"}
CSV_HEADER = ["日期", "开盘", "最高", "最低", "收盘", "成交量", "成交额"]


# ---------- 工具 ----------

def to_thscode(code):
    """002241 → 002241.SZ；600519 → 600519.SH；已带后缀则原样返回"""
    if "." in code:
        return code.upper()
    c = str(code).strip()
    if c.startswith(("6", "9")):
        return f"{c}.SH"
    if c.startswith(("4", "8")):
        return f"{c}.BJ"
    return f"{c}.SZ"


def load_api_key():
    key = os.environ.get("HITHINK_FINANCE_API_KEY", "").strip()
    if key:
        return key
    candidates = [
        os.path.expanduser("~/Library/Application Support/hithink-finance/credentials.env"),
        os.path.expanduser("~/.config/hithink-finance/credentials.env"),
    ]
    for p in candidates:
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if "HITHINK" in k:
                return v.strip().strip('"').strip("'")
    return ""


def _request(url, api_key, timeout=30):
    req = urllib.request.Request(url, headers=dict(UA, **{"X-api-key": api_key}))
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


# ---------- 拉取 ----------

def fetch_bars(code, timeframe, years_days=3640):
    """返回 [{t,o,h,l,c,v,amt}, ...]，按时间升序"""
    thscode = to_thscode(code)
    iv = INTERVALS[timeframe]
    key = load_api_key()
    if not key:
        raise RuntimeError("未找到 HITHINK_FINANCE_API_KEY")

    start = int((datetime.now(TZ_CN) - timedelta(days=years_days)).timestamp() * 1000)
    end = int(time.time() * 1000) + 2 * 86400000  # 上游按日界排他，后延带上当日

    url = (f"{BASE_URL}/api/a-share/prices/historical?thscode={thscode}"
           f"&interval={iv}&start={start}&end={end}&adjust=forward")
    with _request(url, key, timeout=30) as r:
        payload = json.loads(r.read().decode("utf-8"))

    if payload.get("code") != 0:
        raise RuntimeError(f"{timeframe} 拉取失败 code={payload.get('code')} {payload.get('message')}")

    bars = []
    for row in payload["data"]["item"]:
        d = datetime.fromtimestamp(row["date_ms"] / 1000, tz=TZ_CN).strftime("%Y-%m-%d")
        bars.append({
            "t": d,
            "o": float(row["open_price"]),
            "h": float(row["high_price"]),
            "l": float(row["low_price"]),
            "c": float(row["close_price"]),
            "v": float(row.get("volume") or 0),
            "amt": float(row.get("turnover") or 0),
        })
    bars.sort(key=lambda x: x["t"])
    return bars


# ---------- 落盘 / 读取 ----------

def csv_path(code, timeframe):
    c = str(code).split(".")[0]
    return os.path.join(CACHE_DIR, c, f"{timeframe}.csv")


def save_csv(code, timeframe, bars):
    p = csv_path(code, timeframe)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for b in bars:
            w.writerow([b["t"], b["o"], b["h"], b["l"], b["c"], int(b["v"]), round(b["amt"], 2)])
    return p


def load_csv(code, timeframe):
    p = csv_path(code, timeframe)
    if not os.path.exists(p):
        return []
    bars = []
    with open(p, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                bars.append({
                    "t": row["日期"],
                    "o": float(row["开盘"]),
                    "h": float(row["最高"]),
                    "l": float(row["最低"]),
                    "c": float(row["收盘"]),
                    "v": float(row.get("成交量") or 0),
                    "amt": float(row.get("成交额") or 0),
                })
            except (KeyError, ValueError):
                continue
    bars.sort(key=lambda x: x["t"])
    return bars


def fetch_all(code, use_cache=False):
    """拉齐三周期并落盘，返回 {timeframe: bars}"""
    out = {}
    for tf in INTERVALS:
        if use_cache:
            bars = load_csv(code, tf)
            if bars:
                out[tf] = bars
                continue
        bars = fetch_bars(code, tf)
        save_csv(code, tf, bars)
        out[tf] = bars
    return out


if __name__ == "__main__":
    import sys
    code = sys.argv[1] if len(sys.argv) > 1 else "002241"
    data = fetch_all(code)
    for tf, bars in data.items():
        print(f"{tf}: {len(bars)} 根  {bars[0]['t']} → {bars[-1]['t']}  收 {bars[-1]['c']}")
