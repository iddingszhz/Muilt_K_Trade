# 概率决策看板

> A 股三分类概率 + 决策 + 鲁棒性看板。与五层看板并存，互不干扰。
> 核心产物：**市场状态 + 概率预测 + 证据解释 + 决策方案 + 风险边界 + 事后验证**。

---

## 快速开始

```bash
# 方式一：跟着总入口一起刷（已并入，收盘后最常用）
python3 update.py            # 五层看板 + 概率看板
python3 update.py --no-prob  # 只刷五层看板

# 方式二：只刷概率看板
python3 probability_dashboard/run.py

# 只用本地缓存（无网/盘后快速重建）
python3 probability_dashboard/run.py --offline

# 只算数据不出 HTML
python3 probability_dashboard/run.py --no-build

# 单元测试（19 项，含前视泄漏检验）
python3 -m pytest probability_dashboard/tests -q
```

产物：`probability_dashboard/output/概率决策看板.html`（单文件，双击即开，**禁止手改**）

### 三种打开方式

| 方式 | 地址 | 说明 |
|---|---|---|
| 工作台首页（推荐） | `http://127.0.0.1:8790/` → 点「概率决策看板」卡片 | 卡片显示生成时间/标的数/预测条数 |
| 直接路由 | `http://127.0.0.1:8790/prob` | 页面右上角有「← 工作台首页」 |
| 本地文件 | 双击 `output/概率决策看板.html` | 右上角变「← 五层看板」，刷新按钮需 8790 在跑 |

启动服务：`python3 system/services/dashboard_server.py --port 8790`

页面内标签支持深链：`/prob#decision`、`/prob#lab`、`/prob#review` 等（`#` 后为页 id）。

> **刷新耗时**：页内「🔄 刷新数据」会跑完整流水线，离线实测约 **5.5–6 分钟**（3 标的 × 4 期限
> walk-forward + L2 敏感性），日志实时流式输出，结束时显示 `[DONE]`。
> 日常无人值守刷新走 `update.py` 即可。注意：**不要同时开两个重建**，会互相抢 CPU 拖到 20 分钟。

依赖：Python 3.10+、numpy（`pip install numpy`）。指标计算复用 `system/scripts/mtf/indicators.py`，不需要 pandas。

---

## 目录

```
概率看板/
├── run.py                 一键流水线（取数 → 特征 → 模型 → 验证 → 落库 → 决策 → 看板）
├── config.json            全部参数（标的/阈值/成本/约束/模型/校准/决策）
├── engine/
│   ├── data.py            hithink 取数、缓存、质量检查、复权切换
│   ├── features.py        feat_v1（复用 mtf/indicators.py）
│   ├── models.py          M0 基准率 / M1 条件频率 / M2 逻辑回归 + walk-forward
│   ├── validate.py        Brier / LogLoss / ECE / 可靠性 / bootstrap / 漂移
│   ├── costs.py           A 股成本与涨跌停/T+1/整手
│   ├── decision.py        候选行动 / 期望效用 / 情景 / minimax regret / λ 扫描
│   ├── store.py           append-only JSONL（预测 + 结果）
│   └── build_dashboard.py 单文件 HTML 渲染
├── data/                  bars 缓存 + predictions.jsonl + outcomes.jsonl + payload
├── output/                概率决策看板.html
├── docs/                  00 审计 / 01 产品 / 02 模型 / 03 决策 / 04 数据 / 05 路线 / 06 待确认
└── tests/                 单元测试
```

---

## 六个页面

| 页 | 回答什么 |
|---|---|
| 总览 | 模型状态、大盘、持仓风险、自选股概率榜、数据质量 |
| 个股概率 | 1/5/10/20 日三分类概率条、概率时间线、先验→后验 |
| 证据解释 | 12 项特征的观测值/历史分位/边际效应、相关性冲突 |
| 决策工作台 | 候选行动、期望损益、情景效用、6 项鲁棒性检查 |
| 模型实验室 | 三模型样本外对比、校准曲线、L2 敏感性、分年度/分状态、漂移 |
| 复盘 | 实盘预测流水（待到期）、实际结果分布、复盘纪律 |

---

## 三条不能破的规矩

1. **概率只能来自确定性计算**，不允许 AI 文本生成概率。
2. **复杂模型必须自证**：样本外 Brier 低于基准，且 **circular block bootstrap（块长 = horizon）** 的 5% 分位 > 0，否则退回基准率。iid 重抽样不作升级依据——标签按 horizon 前视生成、区间重叠，有效独立样本仅 n/horizon，iid 会低估方差、把噪声判成显著。
3. **预测不可覆盖**：`predictions.jsonl` append-only，复盘只追加 `outcomes.jsonl`。

---

## 当前实测结论（2026-12-07）

事件口径：**相对上证指数超额收益**（1 日 ±1.0%、5 日 ±2.0%、10 日 ±3.0%、20 日 ±4.5%）。

| 标的 | 1 日 | 5 日 | 10 日 | 20 日 |
|---|---|---|---|---|
| 歌尔股份 | M2 ✅ | M0 | M0 | M0 |
| 立讯精密 | M0 | M0 | M0 | M0 |
| 天华新能 | M2 ✅ | M2 ✅ | M2 ✅ | M0 |

12 格中 4 格通过门槛。**20 日全部不通过**，且 M2 明显劣于基准 —— 技术特征在中长周期
没有稳定增量，看板如实显示"主用基准率"，而不是硬塞一个模型。详见 `docs/02`。

决策层风险厌恶 λ = **0.3（保守）**；歌尔当前判"清仓"且鲁棒性检查全过，
立讯/天华判"观察"但标"复核"（λ=0.1 时会变成建仓）。

---

## 与既有系统的关系

- **只读**：`trading/config/执行口径.json`（持仓）、`system/scripts/mtf/indicators.py`（指标）。
- **不写**：既有看板产物、策略、回测、交易记录一律不动。
- **独立**：自己的 data/output；与五层看板是两个独立产物，互不覆盖。
- **已并入**：`update.py` 末尾调用本包（`--no-prob` 可跳过，失败不影响五层看板退出码）。
- **已挂载**：`system/services/dashboard_server.py` 提供 `/prob`（页面）、`/api/prob`（状态）、
  `/api/rebuild_prob`（SSE 流式重建）三个路由，首页有入口卡片。

---

## 边界声明

本看板是研究与决策辅助工具。概率是统计估计而非保证；不构成投资建议；
不自动下单；所有交易决策需用户确认。
