#!/usr/bin/env bash
set -euo pipefail

SERVICE="voxfield-jtts.service"
PORT="${VOXFIELD_JTTS_PORT:-5598}"
TOKEN_FILE="/etc/voxfield-jtts/token"

usage() {
  cat <<'EOF'
VOXFIELD jTTS 网站合成服务控制

用法：
  voxfield-jtts-ctl on       开启并设置开机自启
  voxfield-jtts-ctl off      立即停止并取消开机自启（网站立刻无法调用合成）
  voxfield-jtts-ctl start    临时启动（重启服务器后仍按自启状态决定）
  voxfield-jtts-ctl stop     临时停止
  voxfield-jtts-ctl restart  重启服务
  voxfield-jtts-ctl status   查看服务和本机健康状态
  voxfield-jtts-ctl token    显示网站连接令牌
  voxfield-jtts-ctl logs     跟踪服务日志
EOF
}

case "${1:-status}" in
  on)
    systemctl enable --now "$SERVICE"
    ;;
  off)
    systemctl disable --now "$SERVICE"
    echo "VOXFIELD jTTS 网站合成已关闭；现有 QQ 机器人和其他服务不受影响。"
    ;;
  start)
    systemctl start "$SERVICE"
    ;;
  stop)
    systemctl stop "$SERVICE"
    ;;
  restart)
    systemctl restart "$SERVICE"
    ;;
  status)
    systemctl --no-pager -l status "$SERVICE" || true
    echo
    curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/healthz" || true
    echo
    ;;
  token)
    cat "$TOKEN_FILE"
    echo
    ;;
  logs)
    journalctl -u "$SERVICE" -f
    ;;
  *)
    usage
    exit 2
    ;;
esac
