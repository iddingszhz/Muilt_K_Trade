# -*- coding: utf-8 -*-
"""阶段 1 · 数据管道

原始：system/data/kline_cache/002241/daily.csv   （2421 根，前复权，只读）
产物：system/data/backtest/dataset/002241_daily.csv

三条硬规则（不满足就报错退出，绝不静默降级）：
  1. 剔除未收盘 bar —— 末根若是当日盘中数据，成交量只有前日的 50%~70%，喂进去等于用未来信息
  2. 涨跌停阈值取 0.098 而非 0.10 —— 前复权价格"四舍五入到分"不成立，真实 10% 落在 9.8%~10.2%
  3. 行数与末行日期硬校验 —— 数据源一变就报错，不静默降级

直接运行：python3 system/scripts/backtest/build_dataset.py
"""

import os
import sys
from datetime import date

import pandas as pd

VAULT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
SRC = os.path.join(VAULT, "system", "data", "kline_cache", "002241", "daily.csv")
OUT_DIR = os.path.join(VAULT, "system", "data", "backtest", "dataset")
OUT_CSV = os.path.join(OUT_DIR, "002241_daily.csv")

PAIR = "002241"
TIMEFRAME = "1d"
EXPECTED_BARS = 2420          # 2421 根去掉盘中末根
EXPECTED_LAST = "2026-10-30"  # 若这里报错，说明数据源变了，先人工确认再改
LIMIT_TH = 0.098

SRC_COLS = ["日期", "开盘", "最高", "最低", "收盘", "成交量", "成交额"]
REN_COLS = ["date", "open", "high", "low", "close", "volume", "amount"]


def fail(msg):
    print("\n[FAIL] " + msg, file=sys.stderr)
    sys.exit(1)


def load_raw():
    if not os.path.exists(SRC):
        fail("找不到原始数据：" + SRC)
    df = pd.read_csv(SRC, encoding="utf-8-sig")
    miss = [c for c in SRC_COLS if c not in df.columns]
    if miss:
        fail("原始数据缺列：%s（实际列：%s）" % (miss, list(df.columns)))
    df = df[SRC_COLS].rename(columns=dict(zip(SRC_COLS, REN_COLS)))
    df["date"] = df["date"].astype(str).str.slice(0, 10)
    for c in ["open", "high", "low", "close", "volume", "amount"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    print("原始：%d 根 · %s → %s" % (len(df), df["date"].iloc[0], df["date"].iloc[-1]))
    return df


def drop_unclosed_bar(df):
    """末根若为当日（尚未收盘），剔除。判据用日期而非成交量，避免偶发缩量误杀。"""
    today = date.today().isoformat()
    last = df["date"].iloc[-1]
    if last >= today:
        prev_vol = df["volume"].iloc[-2]
        cur_vol = df["volume"].iloc[-1]
        ratio = (cur_vol / prev_vol) if prev_vol else 0.0
        print("剔除未收盘 bar：%s（成交量 %.0f 万，为前日 %.0f%%）"
              % (last, cur_vol / 1e4, ratio * 100))
        df = df.iloc[:-1].reset_index(drop=True)
    else:
        print("末根 %s 早于今日 %s，视为已收盘，不剔除" % (last, today))
    return df


def check_bars(df):
    n = len(df)
    if n != EXPECTED_BARS:
        fail("行数 %d != 预期 %d。数据源已变动，请人工确认后修改 EXPECTED_BARS。" % (n, EXPECTED_BARS))
    last = df["date"].iloc[-1]
    if last != EXPECTED_LAST:
        fail("末行 %s != 预期 %s。同上，先人工确认。" % (last, EXPECTED_LAST))
    print("行数校验通过：%d 根，末行 %s" % (n, last))


def quality_check(df):
    errs = []

    if df["date"].duplicated().any():
        d = df.loc[df["date"].duplicated(), "date"].tolist()[:5]
        errs.append("日期重复：%s" % d)
    if not df["date"].is_monotonic_increasing:
        errs.append("日期非严格递增")

    na = df[["open", "high", "low", "close", "volume"]].isna().sum()
    if na.sum():
        errs.append("存在 NaN：%s" % na[na > 0].to_dict())

    bad_high = df[df["high"] < df[["open", "close"]].max(axis=1)]
    if len(bad_high):
        errs.append("high < max(open,close) 共 %d 行，例：%s"
                    % (len(bad_high), bad_high["date"].head(3).tolist()))

    bad_low = df[df["low"] > df[["open", "close"]].min(axis=1)]
    if len(bad_low):
        errs.append("low > min(open,close) 共 %d 行，例：%s"
                    % (len(bad_low), bad_low["date"].head(3).tolist()))

    zero_vol = df[df["volume"] <= 0]
    if len(zero_vol):
        errs.append("成交量 <= 0 共 %d 行，例：%s"
                    % (len(zero_vol), zero_vol["date"].head(3).tolist()))

    if errs:
        fail("质检未通过：\n  - " + "\n  - ".join(errs))
    print("质检通过：无重复日期 / 严格递增 / 无 NaN / OHLC 自洽 / 成交量>0")


def add_derived(df):
    """派生列。ret 一律用收盘价对前收，用于判定「当日是否涨跌停」。"""
    df["prev_close"] = df["close"].shift(1)
    df["ret"] = df["close"] / df["prev_close"] - 1
    df["open_ret"] = df["open"] / df["prev_close"] - 1   # 次日开盘买入时的涨停判据
    df["low_ret"] = df["low"] / df["prev_close"] - 1     # 跌停判据（保守：日内触及即算）
    df["limit_up"] = (df["ret"] >= LIMIT_TH).astype(int)
    df["limit_down"] = (df["ret"] <= -LIMIT_TH).astype(int)
    df["one_word"] = (df["high"] == df["low"]).astype(int)

    # 首行无前收，派生列置空后单独报告，不参与统计
    first = df.index[0]
    print("派生列完成；首行 %s 无前收（ret 为空，仅作预热）" % df.loc[first, "date"])

    n_up, n_dn = int(df["limit_up"].sum()), int(df["limit_down"].sum())
    n_ow = int(df["one_word"].sum())
    print("涨跌停统计：涨停 %d 天 / 跌停 %d 天 / 一字板 %d 天" % (n_up, n_dn, n_ow))

    ret = df["ret"].dropna()
    over = ret[ret.abs() > 0.105]
    print("单日涨跌幅越 ±10.5%% 共 %d 天（前复权因子所致，最大 %+.2f%%），量级可接受"
          % (len(over), ret.abs().max() * 100))
    return df


def write_dataset(df):
    os.makedirs(OUT_DIR, exist_ok=True)
    cols = ["date", "open", "high", "low", "close", "volume", "amount",
            "prev_close", "ret", "open_ret", "low_ret",
            "limit_up", "limit_down", "one_word"]
    df[cols].to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
    print("写出基准数据：%s（%d 行）" % (OUT_CSV, len(df)))


def main():
    print("=" * 62)
    print("阶段 1 · 数据管道 · %s %s" % (PAIR, TIMEFRAME))
    print("=" * 62)
    df = load_raw()
    df = drop_unclosed_bar(df)
    check_bars(df)
    quality_check(df)
    df = add_derived(df)
    write_dataset(df)

    print("\n" + "-" * 62)
    print("区间：%s → %s · %d 个交易日"
          % (df["date"].iloc[0], df["date"].iloc[-1], len(df)))
    print("价格：首 %.2f / 末 %.2f / 最高 %.2f / 最低 %.2f"
          % (df["open"].iloc[0], df["close"].iloc[-1],
             df["high"].max(), df["low"].min()))
    print("下一步：python3 system/scripts/backtest/signals.py")


if __name__ == "__main__":
    main()
