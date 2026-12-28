#!/usr/bin/env bash
set -euo pipefail

SERVICE="voxfield-jtts.service"
TUNNEL_SERVICE="voxfield-jtts-ngrok.service"
PORT="${VOXFIELD_JTTS_PORT:-5598}"
TOKEN_FILE="/etc/voxfield-jtts/token"
NGROK_CONFIG="/etc/voxfield-jtts/ngrok.yml"

usage() {
  cat <<'EOF'
VOXFIELD jTTS 网站合成服务控制

用法：
  voxfield-jtts-ctl on       开启 API、ngrok 隧道并设置开机自启
  voxfield-jtts-ctl off      立即停止 API 和隧道，并取消开机自启
  voxfield-jtts-ctl start    临时启动（重启服务器后仍按自启状态决定）
  voxfield-jtts-ctl stop     临时停止 API 和隧道
  voxfield-jtts-ctl restart  重启 API 和隧道
  voxfield-jtts-ctl status   查看服务、隧道和本机健康状态
  voxfield-jtts-ctl url      显示当前 ngrok HTTPS 地址
  voxfield-jtts-ctl token    显示网站连接令牌
  voxfield-jtts-ctl admin-password 显示管理后台初始密码
  voxfield-jtts-ctl logs     跟踪 API 和隧道日志
EOF
}

tunnel_configured() {
  [[ -f "$NGROK_CONFIG" ]]
}

start_tunnel() {
  if tunnel_configured; then
    systemctl enable --now "$TUNNEL_SERVICE"
  else
    echo "未找到 $NGROK_CONFIG，已跳过 ngrok 隧道；API 仍可单独运行。"
  fi
}

stop_tunnel() {
  systemctl disable --now "$TUNNEL_SERVICE" >/dev/null 2>&1 || true
}

show_tunnel_url() {
  if ! tunnel_configured; then
    echo "ngrok 尚未配置。"
    return 0
  fi
  if curl -fsS --max-time 3 http://127.0.0.1:4040/api/tunnels >/tmp/voxfield-ngrok-tunnels.json 2>/dev/null; then
    python3 - <<'PY'
import json
from pathlib import Path
try:
    data = json.loads(Path('/tmp/voxfield-ngrok-tunnels.json').read_text())
    urls = [t.get('public_url') for t in data.get('tunnels', []) if t.get('public_url', '').startswith('https://')]
    print(urls[-1] if urls else '隧道已启动，但暂未获取到 HTTPS 地址。')
except Exception:
    print('隧道已启动，但本地状态接口暂不可读。')
PY
  else
    journalctl -u "$TUNNEL_SERVICE" -n 80 --no-pager 2>/dev/null \
      | grep -Eo 'https://[A-Za-z0-9.-]+\.ngrok-(free\.)?(dev|app)' \
      | tail -1 || echo "隧道未运行或地址尚未出现。"
  fi
  rm -f /tmp/voxfield-ngrok-tunnels.json
}

case "${1:-status}" in
  on)
    systemctl enable --now "$SERVICE"
    start_tunnel
    echo "VOXFIELD jTTS 网站合成已开启；现有 QQ 机器人和其他服务不受影响。"
    ;;
  off)
    stop_tunnel
    systemctl disable --now "$SERVICE"
    echo "VOXFIELD jTTS 网站合成和 ngrok 隧道已关闭；现有 QQ 机器人和其他服务不受影响。"
    ;;
  start)
    systemctl start "$SERVICE"
    start_tunnel
    ;;
  stop)
    stop_tunnel
    systemctl stop "$SERVICE"
    ;;
  restart)
    systemctl restart "$SERVICE"
    if tunnel_configured; then
      systemctl restart "$TUNNEL_SERVICE"
    fi
    ;;
  status)
    systemctl --no-pager -l status "$SERVICE" || true
    echo
    if tunnel_configured; then
      systemctl --no-pager -l status "$TUNNEL_SERVICE" || true
      echo
      show_tunnel_url
    fi
    echo
    curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/healthz" || true
    echo
    ;;
  url)
    show_tunnel_url
    ;;
  token)
    cat "$TOKEN_FILE"
    echo
    ;;
  admin-password)
    if [[ -f /etc/voxfield-jtts/admin-password ]]; then
      cat /etc/voxfield-jtts/admin-password
      echo
    else
      echo "管理后台密码尚未生成；请先启动一次 voxfield-jtts.service。" >&2
      exit 1
    fi
    ;;
  logs)
    if tunnel_configured; then
      journalctl -u "$SERVICE" -u "$TUNNEL_SERVICE" -f
    else
      journalctl -u "$SERVICE" -f
    fi
    ;;
  *)
    usage
    exit 2
    ;;
esac
