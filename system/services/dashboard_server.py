#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dashboard_server —— 投资决策工作台本地服务（MS1.5 F21c + F22）

启动：python3 system/services/dashboard_server.py [--port 8790]
  浏览器打开 http://127.0.0.1:8790

端点：
  GET /                    首页：搜索框 + 已构建标的列表
  GET /view/{code}         已构建标的秒开；未构建代码同步构建（?refresh=1 强制重建）
  GET /api/stocks          已构建标的 JSON
  GET /api/rebuild?code=X  一键刷新（SSE 流式回显：daily_check + rebuild 终端输出）
  GET /api/daily_check?code=X  只跑触发比对，返回终端输出
  GET /goertek_5layer.html 及静态资源   兼容旧离线入口（歌尔）

安全：仅绑定 127.0.0.1；子进程只调用仓库内脚本（条款工具化，research/02-H3）。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
VAULT = os.path.dirname(os.path.dirname(HERE))
REBUILD = os.path.join(VAULT, "dashboard", "goertek", "_build", "rebuild.py")
DAILY = os.path.join(VAULT, "system", "scripts", "daily_check.py")
BOARD = os.path.join(VAULT, "dashboard")
NAME_CACHE = os.path.join(VAULT, "system", "data", "股票名称缓存.json")
# 概率决策看板（独立产物，不嵌进五层看板；由 probability_dashboard/run.py 生成）
PROB_RUN = os.path.join(VAULT, "probability_dashboard", "run.py")
PROB_HTML = os.path.join(VAULT, "probability_dashboard", "output", "概率决策看板.html")
PROB_PAYLOAD = os.path.join(VAULT, "probability_dashboard", "data", "dashboard_payload.json")
_REBUILD_LOCK = threading.Lock()
_REBUILDING = set()                    # 同一标的只允许一个刷新流在跑


def cached_name(code):
    try:
        with open(NAME_CACHE, encoding="utf-8") as f:
            hit = (json.load(f) or {}).get(str(code)) or {}
        return hit.get("name") if hit.get("name") and not str(hit["name"]).isdigit() else None
    except Exception:
        return None


def board_html(dir_name, display_name=None):
    """在 dashboard/{dir_name} 内优先找 {display_name}_5layer.html，再回退旧名/任意 *_5layer.html。"""
    root = os.path.join(BOARD, str(dir_name))
    safe = re.sub(r'[\\/:*?"<>|]', "_", str(display_name or "")).strip()
    candidates = ([f"{safe}_5layer.html"] if safe else []) + ["goertek_5layer.html"]
    for f in candidates:
        p = os.path.join(str(dir_name), f)
        if os.path.exists(os.path.join(BOARD, p)):
            return p
    try:
        files = sorted(f for f in os.listdir(root) if f.endswith("_5layer.html"))
    except OSError:
        return None
    return os.path.join(str(dir_name), files[0]) if files else None

INDEX_HTML = """<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>投资决策工作台</title><style>
body{font-family:-apple-system,'PingFang SC',sans-serif;margin:0;background:#0d1117;color:#e6edf3}
.wrap{max-width:860px;margin:40px auto;padding:0 16px}
h1{font-size:22px} input{width:220px;padding:9px 12px;font-size:15px;border-radius:8px;
  border:1px solid #30363d;background:#161b22;color:#e6edf3;outline:none}
button{padding:9px 14px;font-size:14px;border-radius:8px;border:1px solid #30363d;
  background:#1f6feb;color:#fff;cursor:pointer}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px;margin-top:24px}
.stk{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:14px;cursor:pointer}
.stk:hover{border-color:#1f6feb}
.stk b{font-size:16px}.stk small{color:#8b949e;display:block;margin-top:4px}
.hint{color:#8b949e;font-size:13px;margin-top:16px;line-height:1.7}
.prob{display:flex;align-items:center;justify-content:space-between;gap:14px;
  margin-top:22px;padding:14px 16px;border-radius:10px;cursor:pointer;
  background:linear-gradient(120deg,#12233d,#161b22);border:1px solid #1f6feb55}
.prob:hover{border-color:#1f6feb}
.prob b{font-size:15px}.prob small{display:block;color:#8b949e;margin-top:3px;font-size:12px}
.prob .go{color:#58a6ff;font-size:13px;white-space:nowrap}
.prob.off{background:#161b22;border-color:#30363d;cursor:default}
</style></head><body><div class="wrap">
<h1>投资决策工作台</h1>
<div><input id="q" placeholder="输入代码，如 002475 / 600519" onkeydown="if(event.key==='Enter')go()">
<button onclick="go()">构建 / 打开</button></div>

<div class="prob" id="prob" onclick="openProb()">
  <div><b>概率决策看板</b><small id="probinfo">检查中…</small></div>
  <span class="go" id="probgo">打开 →</span>
</div>

<div class="grid" id="list"></div>
<div class="hint">已构建标的点击秒开；输入新代码将实时拉取数据并构建（约 10-40 秒）。<br>
刷新数据：看板右上角「🔄 刷新」按钮（终端进度实时回显），同一标的重复点击会被自动忽略。<br>
概率看板是独立产物（三分类概率 / 决策 / 模型实验室 / 复盘），由 <code>python3 update.py</code> 一并刷新；<br>
离线入口：dashboard/*/{股票名称}_5layer.html 双击即开（静态，旧 goertek_5layer.html 仍兼容）；静态页的「🔄 刷新」会自动桥接本服务拉取数据，本服务需保持运行。</div>
</div><script>
function go(){const c=document.getElementById('q').value.trim();if(c)location.href='/view/'+encodeURIComponent(c)}
function openProb(){if(document.getElementById('prob').classList.contains('off'))return;location.href='/prob'}
fetch('/api/stocks').then(r=>r.json()).then(d=>{
  document.getElementById('list').innerHTML = d.stocks.map(s=>
    `<div class="stk" onclick="location.href='/view/${s.code}'"><b>${s.name} ${s.code}</b>
     <small>更新：${s.updated||'—'} ｜ 决策：${s.action||'—'}</small></div>`).join('') || '<div class="hint">暂无已构建标的</div>';
});
fetch('/api/prob').then(r=>r.json()).then(d=>{
  const el=document.getElementById('prob');
  if(!d.available){
    el.classList.add('off');
    document.getElementById('probinfo').textContent='尚未生成 —— 运行 python3 probability_dashboard/run.py 或 python3 update.py';
    document.getElementById('probgo').textContent='未生成';
    return;
  }
  document.getElementById('probinfo').textContent =
    `生成：${d.generated_at||'—'} ｜ 标的 ${d.symbols} 只 ｜ 预测 ${d.predictions} 条 ｜ 复盘 ${d.outcomes} 条`;
});
</script></body></html>"""


def built_stocks():
    """扫描 dashboard/*/goertek_5layer.html → {code,name,updated,action}"""
    out = []
    if not os.path.isdir(BOARD):
        return out
    for d in sorted(os.listdir(BOARD)):
        data = os.path.join(BOARD, d, "_build", "data.json")
        if not os.path.exists(data):
            continue
        try:
            with open(data, encoding="utf-8") as f:
                dj = json.load(f)
            code = str(dj.get("thscode", "")).split(".")[0]
            name = dj.get("name") or cached_name(code) or d
            if not board_html(d, name):
                continue
            dec = (dj.get("exec") or {}).get("decision") or {}
            out.append({"code": code,
                        "dir": d,
                        "name": name,
                        "updated": dj.get("generated"),
                        "action": f"{dec.get('action')}→{dec.get('target_shares')}股"
                        if dec.get("action") else "—"})
        except Exception:
            continue
    return out


PROB_MISSING_HTML = """<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>概率决策看板未生成</title><style>
body{font-family:-apple-system,'PingFang SC',sans-serif;background:#0d1117;color:#e6edf3;
  padding:40px;line-height:1.9}code{background:#161b22;padding:2px 6px;border-radius:5px}
a{color:#58a6ff}</style></head><body>
<h3>概率决策看板尚未生成</h3>
<p>在仓库根目录执行任一条命令：</p>
<p><code>python3 update.py</code>（与五层看板一起刷新）<br>
<code>python3 probability_dashboard/run.py</code>（只刷新概率看板）</p>
<p><a href="/">← 返回工作台首页</a></p></body></html>"""


def prob_status():
    """概率看板状态：供首页卡片与 /prob 路由判断（文件不存在则视为未生成）。"""
    if not os.path.exists(PROB_HTML):
        return {"available": False}
    out = {"available": True,
           "mtime": time.strftime("%Y-%m-%d %H:%M",
                                  time.localtime(os.path.getmtime(PROB_HTML))),
           "generated_at": None, "symbols": 0, "predictions": 0, "outcomes": 0}
    try:
        with open(PROB_PAYLOAD, encoding="utf-8") as f:
            p = json.load(f)
        out["generated_at"] = (p.get("generated_at") or "").replace("T", " ")[:16]
        out["symbols"] = len([s for s in p.get("symbols", []) if s.get("available")])
        out["predictions"] = (p.get("store") or {}).get("predictions", 0)
        out["outcomes"] = (p.get("store") or {}).get("outcomes", 0)
    except Exception:
        pass                                     # 载荷损坏不影响看板本体
    return out


def run_stream(handler, cmds, key=None):
    """SSE 流式执行命令序列；同一标的并发刷新会被跳过，客户端断开不影响落盘。"""
    import select
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Access-Control-Allow-Origin", "*")  # 静态页桥接刷新
    handler.end_headers()

    aborted = False

    def emit(line):
        nonlocal aborted
        if aborted:
            return
        try:
            handler.wfile.write(f"data: {line}\n\n".encode("utf-8"))
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, OSError):
            aborted = True             # 客户端已离开：继续跑完子进程，但不再写 socket

    if key:
        with _REBUILD_LOCK:
            if key in _REBUILDING:
                emit("[SKIP] 该标的正在刷新中，本次重复请求已忽略")
                emit("[DONE]")
                return
            _REBUILDING.add(key)

    try:
        any_failed = False
        for cmd, timeout in cmds:
            emit(f"── $ {' '.join(cmd)}（超时 {timeout}s）")
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True,
                                    bufsize=1, cwd=VAULT,
                                    stdin=subprocess.DEVNULL,
                                    start_new_session=True)
            timed_out = False
            deadline = time.time() + timeout
            fd = proc.stdout.fileno()
            while True:
                remain = deadline - time.time()
                if remain <= 0:
                    proc.kill()
                    timed_out = True
                    emit(f"⚠ 命令超时 {timeout}s，已强杀（可稍后重试，或为 rebuild 传更小的 --budget）")
                    break
                r, _, _ = select.select([fd], [], [], min(2.0, remain))
                if r:
                    line = proc.stdout.readline()
                    if line == "":
                        break              # 进程结束
                    emit(line.rstrip("\n"))
                if proc.poll() is not None:
                    for rest in proc.stdout:
                        emit(rest.rstrip("\n"))
                    break
            proc.wait()
            if timed_out or proc.returncode != 0:
                any_failed = True
            emit(f"── exit {proc.returncode}")
        if aborted:
            return                          # 断连不补发标记，避免前端误判
        if any_failed:
            emit("[FAILED] 有命令执行失败或超时，本次刷新未完整落盘")
        emit("[DONE]")
    except Exception as e:                  # noqa: BLE001 服务端异常也要给前端明确终止标记
        emit(f"[ERROR] 服务端异常：{str(e)[:150]}")
        emit("[DONE]")
    finally:
        if key:
            with _REBUILD_LOCK:
                _REBUILDING.discard(key)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        """请求日志：打印 stdout + 按天落盘（排查「点了刷新没反应」类问题）。"""
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {fmt % args}"
        print(line, flush=True)
        try:
            logdir = os.path.join(VAULT, "system", "data", "服务日志")
            os.makedirs(logdir, exist_ok=True)
            with open(os.path.join(logdir, f"dashboard_server_{time.strftime('%Y%m%d')}.log"),
                      "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass  # 日志失败不影响服务

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        # 允许离线静态页（file://）跨源桥接 /api/*，实现一键刷新
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.wfile.write(body)

    def _redirect_html(self, path):
        """读已构建 HTML 文件（限制在 dashboard/ 下，防路径穿越）。"""
        full = os.path.realpath(os.path.join(BOARD, path))
        if not full.startswith(os.path.realpath(BOARD)) or not os.path.exists(full):
            return None
        with open(full, encoding="utf-8") as f:
            return f.read()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path, qs = urllib.parse.unquote(parsed.path), urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [None])[0]

        if path == "/":
            return self._send(200, "text/html", INDEX_HTML)
        if path == "/api/stocks":
            return self._send(200, "application/json",
                              json.dumps({"stocks": built_stocks()}, ensure_ascii=False))
        # ---- 概率决策看板（独立产物，只读服务 + 一键重建） ----
        if path == "/api/prob":
            return self._send(200, "application/json",
                              json.dumps(prob_status(), ensure_ascii=False))
        if path == "/prob":
            if not os.path.exists(PROB_HTML):
                return self._send(404, "text/html", PROB_MISSING_HTML)
            with open(PROB_HTML, encoding="utf-8") as f:
                return self._send(200, "text/html", f.read())
        if path == "/api/rebuild_prob":
            offline = (qs.get("offline") or ["0"])[0] == "1"
            cmd = [sys.executable, PROB_RUN] + (["--offline"] if offline else [])
            run_stream(self, [(cmd, 600)], key="prob")
            return
        if path == "/api/rebuild" and code:
            c = re.sub(r"\D", "", code)[:6]
            run_stream(self, [
                ([sys.executable, DAILY, "--code", c], 60),
                ([sys.executable, REBUILD, "--code", c], 240),
            ], key=c)
            return
        if path == "/api/daily_check" and code:
            c = re.sub(r"\D", "", code)[:6]
            r = subprocess.run([sys.executable, DAILY, "--code", c],
                               capture_output=True, text=True, timeout=60, cwd=VAULT)
            return self._send(200, "text/plain", r.stdout + r.stderr)
        if path.startswith("/view/"):
            code = re.sub(r"\D", "", path.split("/")[2])[:6]
            if not code:
                return self._send(400, "text/html", "代码无效")
            # 已构建标的默认秒开（产品逻辑：打开 ≠ 重建；重建只属于看板内「🔄 刷新」
            # 按钮 / /api/rebuild）。仅未构建代码或显式 refresh=1 才同步重建。
            force = (qs.get("refresh") or ["0"])[0] == "1"
            target = None
            for s in built_stocks():
                if s["code"] == code:
                    target = board_html(s.get("dir") or s["name"], s["name"])
            if target and not force:
                html = self._redirect_html(target)
                if html:
                    return self._send(200, "text/html", html)
            # 未构建（或显式强制）→ 同步构建（10-40s），完成后重定向回 refresh=0
            r = subprocess.run([sys.executable, REBUILD, "--code", code],
                               capture_output=True, text=True, timeout=180, cwd=VAULT)
            m = re.search(r"完成：(.+_5layer\.html)", r.stdout + r.stderr)
            if not m:
                msg = (r.stdout[-2000:] + r.stderr[-800:]).replace("\n", "<br>")
                return self._send(500, "text/html",
                                  f"<html><body style='background:#0d1117;color:#e6edf3;padding:30px'>"
                                  f"<h3>构建失败（{code}）</h3><pre>{msg}</pre>"
                                  f"<a href='/' style='color:#1f6feb'>返回首页</a></body></html>")
            rel = os.path.relpath(m.group(1), BOARD)
            self.send_response(302)
            self.send_header("Location", f"/{urllib.parse.quote(rel)}?refresh=0")
            self.end_headers()
            return
        # 静态兼容：/goertek_5layer.html → 歌尔
        if path.endswith(".html") or path.endswith(".js"):
            rel = path.lstrip("/")
            full = os.path.join(BOARD, rel)
            if os.path.exists(full):
                ctype = "application/javascript" if path.endswith(".js") else "text/html"
                with open(full, encoding="utf-8") as f:
                    return self._send(200, ctype, f.read())
        return self._send(404, "text/html", "404")


def main():
    ap = argparse.ArgumentParser(description="投资决策工作台本地服务")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"✓ 工作台服务已启动：http://127.0.0.1:{args.port}  （Ctrl+C 停止）")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
