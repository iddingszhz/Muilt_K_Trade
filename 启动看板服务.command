#!/bin/bash
# 双击启动投资看板本地服务（关闭本终端窗口 = 停止服务）
# 服务常驻运行后：浏览器任意打开看板（127.0.0.1:8790 或双击 goertek_5layer.html），
# 右上角「🔄 刷新」即可执行 python 拉数。
cd "$(dirname "$0")" || exit 1
PORT=8790

if lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; then
  echo "✓ 看板服务已在运行：http://127.0.0.1:$PORT"
  open "http://127.0.0.1:$PORT"
  exit 0
fi

echo "启动投资看板服务…（关闭本窗口即停止服务）"
echo "日志：system/data/服务日志/"
( sleep 1.5 && open "http://127.0.0.1:$PORT" ) &
python3 system/services/dashboard_server.py --port $PORT
