# -*- coding: utf-8 -*-
"""
A 股 30 分钟（分时）数据层 — akshare 新浪源

用途
    为看板第三页「多周期买卖点」提供 30min K 线，作为**展示层**（不参与三步裁决）。

数据源降级链（逐级降级，任一级成功即返回）
    1. akshare 进程内        ak.stock_zh_a_minute(symbol, period="30", adjust="qfq")  ← 新浪源
    2. akshare 子进程        当前解释器无 akshare 时，自动找装了 akshare 的解释器跑本文件 --emit
    3. stdlib 直连新浪       urllib 打 quotes.sina.cn（零依赖兜底，未复权）
    4. 本地 CSV              system/data/kline_cache/{code}/m30.csv，meta.stale=True

为什么不用东财
    ak.stock_zh_a_hist_min_em 走 push2his.eastmoney.com，该域名在当前网络直连与走代理均被重置，
    实测不可用；新浪源稳定返回 1970 根（约 1 年）30min，末根收盘与日线一致。

口径
    t     : "YYYY-MM-DD HH:MM"（bar 结束时间，北京时区）
    v/amt : 新浪已是「股 / 元」，不做换算（东财才是「手」，勿抄 ×100）
    落盘  : 每次全量覆盖，不按时间合并 —— qfq 因子在除权后整体变化，混存会造假跳空

用法
    python3 m30_fetch.py 002241
    /usr/local/bin/python3 m30_fetch.py 002241      # 走 akshare 进程内
    python3 m30_fetch.py 002241 --no-fetch          # 只用本地缓存
    python3 m30_fetch.py 002241 --emit              # 只输出 JSON（供子进程调用）
"""

import os
import sys
import csv
import json
import math
import time
import subprocess
import urllib.request
import ssl

VAULT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(VAULT_DIR, "system", "data", "kline_cache")

CSV_HEADER = ["时间", "开盘", "最高", "最低", "收盘", "成交量", "成交额"]
# 网络超时上限：看板 rebuild 在时间预算不足时调 set_timeouts() 收紧，避免拖过服务 240s 强杀
_PROBE_TIMEOUT = 45
_SUBPROC_TIMEOUT = 180
_SINA_TIMEOUT = 20
_SINA_RETRIES = 3


def set_timeouts(probe=45, subproc=180, sina=20, retries=3):
    """供 rebuild 在总预算紧张时收紧各级超时；不影响独立 CLI 默认行为。"""
    global _PROBE_TIMEOUT, _SUBPROC_TIMEOUT, _SINA_TIMEOUT, _SINA_RETRIES
    _PROBE_TIMEOUT = max(2, int(probe))
    _SUBPROC_TIMEOUT = max(5, int(subproc))
    _SINA_TIMEOUT = max(2, int(sina))
    _SINA_RETRIES = max(1, int(retries))
PERIOD = "30"
SINA_URL = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_=/CN_MarketDataService.getKLineData"
            "?symbol={sym}&scale=30&ma=no&datalen=1970")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}

_AKSHARE_PY = None          # 探测结果缓存


# ---------- 代码 / 路径 ----------

def pure_code(code):
    return str(code).split(".")[0].strip()


def sina_symbol(code):
    """002241 → sz002241；600519 → sh600519；430047 → bj430047"""
    c = pure_code(code)
    if c.startswith(("6", "9")):
        return f"sh{c}"
    if c.startswith(("4", "8")):
        return f"bj{c}"
    return f"sz{c}"


def csv_path(code):
    return os.path.join(CACHE_DIR, pure_code(code), "m30.csv")


def _norm_time(s):
    """'2026-10-29 15:00:00' / '2026-10-29 15:00' → '2026-10-29 15:00'"""
    s = str(s).strip().replace("T", " ")
    return s[:16] if len(s) >= 16 else s


# ---------- 清洗 ----------

def _finite_price(x):
    """OHLC 有效性：None / nan / inf / <=0 一律无效"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0


def sanitize(bars):
    """
    剔除 OHLC 无效的 bar，返回 (clean, dropped_ts)。

    为什么必须有这一步：akshare 的 adjust="qfq" 要把分钟线乘上当日复权因子，
    而当日因子要收盘后才生成，于是**当日盘中 bar 的 OHLC 全为 NaN，量额却是好的**。
    旧实现直接 float() 照收并落盘，NaN 一路进 m30.csv → 指标层 None 空洞 → 整页降级。
    """
    clean, dropped = [], []
    for b in bars:
        if all(_finite_price(b.get(k)) for k in ("o", "h", "l", "c")):
            clean.append(b)
        else:
            dropped.append(b.get("t"))
    return clean, dropped


def _backfill_unadjusted(code, missing_ts):
    """
    用未复权新浪源补齐被剔除的 bar。
    前复权以最新价为基准，最新一根的复权因子恒为 1，故当日未复权价 ≈ 当日 qfq 价，
    盘中补这一根不会引入假跳空；比直接丢掉当日数据更接近真实。
    """
    want = set(t for t in missing_ts if t)
    if not want:
        return [], "无可补时间戳"
    try:
        raw = _fetch_sina_stdlib(code)
    except Exception as e:
        return [], f"未复权源不可用：{str(e)[:80]}"
    got = [b for b in raw if b["t"] in want]
    return got, ("" if got else "未复权源无对应时间戳")


# ---------- 数据源 1：akshare 进程内 ----------

def _fetch_akshare(code):
    import akshare as ak                     # 可能 ImportError，由调用方降级
    df = ak.stock_zh_a_minute(symbol=sina_symbol(code), period=PERIOD, adjust="qfq")
    if df is None or len(df) == 0:
        raise RuntimeError("akshare 返回空数据")
    bars = []
    for _, r in df.iterrows():
        bars.append({
            "t": _norm_time(r["day"]),
            "o": float(r["open"]), "h": float(r["high"]),
            "l": float(r["low"]), "c": float(r["close"]),
            "v": float(r["volume"]), "amt": float(r["amount"]),
        })
    bars.sort(key=lambda x: x["t"])
    return bars


# ---------- 数据源 2：akshare 子进程 ----------

def detect_python():
    """找一个能 import akshare 的解释器，找不到返回 None"""
    global _AKSHARE_PY
    if _AKSHARE_PY is not None:
        return _AKSHARE_PY or None
    cands = [os.environ.get("AKSHARE_PY", ""), "/usr/local/bin/python3", sys.executable]
    for p in cands:
        if not p or not os.path.exists(p):
            continue
        try:
            r = subprocess.run([p, "-c", "import akshare"], capture_output=True, timeout=_PROBE_TIMEOUT)
            if r.returncode == 0:
                _AKSHARE_PY = p
                return p
        except Exception:
            continue
    _AKSHARE_PY = ""
    return None


def _fetch_subprocess(code):
    py = detect_python()
    if not py:
        raise RuntimeError("未找到可 import akshare 的解释器")
    r = subprocess.run([py, os.path.abspath(__file__), "--emit", pure_code(code)],
                       capture_output=True, text=True, timeout=_SUBPROC_TIMEOUT)
    if r.returncode != 0:
        raise RuntimeError(f"子进程失败 rc={r.returncode} {r.stderr.strip()[:160]}")
    for line in reversed(r.stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            payload = json.loads(line)
            if not payload.get("bars"):
                raise RuntimeError("子进程返回空 bars")
            return payload["bars"]
    raise RuntimeError("子进程输出无法解析")


# ---------- 数据源 3：stdlib 直连新浪（未复权） ----------

def _fetch_sina_stdlib(code, retries=None):
    retries = _SINA_RETRIES if retries is None else retries
    url = SINA_URL.format(sym=sina_symbol(code))
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            try:
                with urllib.request.urlopen(req, timeout=_SINA_TIMEOUT) as r:
                    text = r.read().decode("utf-8", "ignore")
            except Exception as e:
                # 证书链不完整时降级为不校验（与 rebuild.py:_open() 同款兜底）
                if "CERTIFICATE" in str(e).upper() or "SSL" in type(e).__name__.upper():
                    ctx = ssl.create_default_context()
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                    with urllib.request.urlopen(req, timeout=_SINA_TIMEOUT, context=ctx) as r:
                        text = r.read().decode("utf-8", "ignore")
                else:
                    raise
            raw = json.loads(text.split("=(", 1)[1].rsplit(");", 1)[0])
            bars = []
            for r0 in raw:
                bars.append({
                    "t": _norm_time(r0["day"]),
                    "o": float(r0["open"]), "h": float(r0["high"]),
                    "l": float(r0["low"]), "c": float(r0["close"]),
                    "v": float(r0["volume"]), "amt": float(r0["amount"]),
                })
            if not bars:
                raise RuntimeError("新浪返回空数据")
            bars.sort(key=lambda x: x["t"])
            return bars
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"新浪直连失败：{last}")


# ---------- 落盘 / 读取 ----------

def save_m30_csv(code, bars):
    p = csv_path(code)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for b in bars:
            w.writerow([b["t"], b["o"], b["h"], b["l"], b["c"],
                        int(b["v"]), round(b["amt"], 2)])
    return p


def load_m30_csv(code):
    p = csv_path(code)
    if not os.path.exists(p):
        return []
    bars = []
    with open(p, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                bars.append({
                    "t": _norm_time(row["时间"]),
                    "o": float(row["开盘"]), "h": float(row["最高"]),
                    "l": float(row["最低"]), "c": float(row["收盘"]),
                    "v": float(row.get("成交量") or 0),
                    "amt": float(row.get("成交额") or 0),
                })
            except (KeyError, ValueError):
                continue
    bars.sort(key=lambda x: x["t"])
    # 历史缓存里可能已经混进 OHLC=nan 的 bar（旧版落盘不过滤），读的时候再兜一次
    return sanitize(bars)[0]


# ---------- 主入口 ----------

def fetch_m30(code="002241", allow_network=True):
    """
    返回 (bars, meta)
      meta = {"source", "adjusted", "stale", "fetched_at", "bars", "error"?}
    任何异常都不抛给调用方，最差返回本地缓存 + stale=True。
    """
    if not allow_network:
        bars = load_m30_csv(code)
        return bars, {"source": "csv", "adjusted": True, "stale": True,
                      "fetched_at": None, "bars": len(bars)}

    errs = []
    for tag, fn, adjusted in (
        ("akshare/sina", _fetch_akshare, True),
        ("akshare-subproc", _fetch_subprocess, True),
        ("sina-stdlib", _fetch_sina_stdlib, False),
    ):
        try:
            bars = fn(code)
            bars, dropped = sanitize(bars)
            patched, note = [], ""
            if dropped:
                # 当日 qfq bar 价格缺失 → 用未复权源补齐，不把脏数据写进缓存
                patched, note = _backfill_unadjusted(code, dropped)
                if patched:
                    bars = sorted(bars + patched, key=lambda x: x["t"])
                    errs.append(f"{tag}: {len(dropped)} 根 OHLC 无效，已用未复权价补齐 {len(patched)} 根")
                else:
                    errs.append(f"{tag}: 剔除 {len(dropped)} 根 OHLC 无效 bar（{note}）")
            if not bars:
                raise RuntimeError("清洗后无有效 bar")
            try:
                save_m30_csv(code, bars)
            except OSError as e:
                errs.append(f"CSV 写入失败：{e}")
            return bars, {"source": tag, "adjusted": adjusted and not patched, "stale": False,
                          "fetched_at": time.strftime("%Y-%m-%d %H:%M"),
                          "bars": len(bars), "dropped": len(dropped),
                          "backfilled": len(patched),
                          "error": " | ".join(errs) or None}
        except ImportError:
            errs.append(f"{tag}: 无 akshare")
        except Exception as e:
            errs.append(f"{tag}: {str(e)[:120]}")

    bars = load_m30_csv(code)
    meta = {"source": "csv", "adjusted": True, "stale": bool(bars),
            "fetched_at": None, "bars": len(bars), "error": " | ".join(errs)}
    return bars, meta


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    code = args[0] if args else "002241"
    emit = "--emit" in sys.argv
    no_fetch = "--no-fetch" in sys.argv

    bars, meta = fetch_m30(code, allow_network=not no_fetch)

    if emit:
        print(json.dumps({"bars": bars, "meta": meta}, ensure_ascii=False))
        return

    if not bars:
        print(f"✗ {code} 无 30min 数据：{meta.get('error') or '本地无缓存'}")
        sys.exit(1)

    print(f"📊 {pure_code(code)} 30min（{meta['source']}{' · 未复权' if not meta['adjusted'] else ' · 前复权'}）")
    print(f"   {len(bars)} 根  {bars[0]['t']} → {bars[-1]['t']}  收 {bars[-1]['c']}")
    print(f"   今日高/低：{max(b['h'] for b in bars[-8:]):.2f} / {min(b['l'] for b in bars[-8:]):.2f}")
    if meta.get("stale"):
        print(f"   ⚠ 本地缓存（非最新）")
    if meta.get("dropped"):
        print(f"   ⚠ 剔除 OHLC 无效 bar {meta['dropped']} 根，其中未复权补齐 {meta.get('backfilled', 0)} 根")
    if meta.get("error"):
        print(f"   ⚠ 降级原因：{meta['error']}")
    print(f"   → {csv_path(code)}")


if __name__ == "__main__":
    main()
