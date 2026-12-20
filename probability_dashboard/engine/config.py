"""配置加载与路径常量。

路径全部由 __file__ 推导，不依赖当前工作目录。
"""
from __future__ import annotations

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.dirname(HERE)                      # probability_dashboard/
VAULT = os.path.dirname(PKG_DIR)                     # 仓库根
DATA_DIR = os.path.join(PKG_DIR, "data")
BARS_DIR = os.path.join(DATA_DIR, "bars")
OUTPUT_DIR = os.path.join(PKG_DIR, "output")
DOCS_DIR = os.path.join(PKG_DIR, "docs")
CONFIG_PATH = os.path.join(PKG_DIR, "config.json")

for _d in (DATA_DIR, BARS_DIR, OUTPUT_DIR):
    os.makedirs(_d, exist_ok=True)


def load_config(path: str | None = None) -> dict:
    with open(path or CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_api_key() -> str:
    """按项目协议顺序取同花顺 Key：环境变量 → 用户级 credentials.env。"""
    key = os.environ.get("HITHINK_FINANCE_API_KEY", "").strip()
    if key:
        return key
    path = os.path.expanduser(
        "~/Library/Application Support/hithink-finance/credentials.env")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("HITHINK_FINANCE_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def write_json(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_json(path: str, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)
