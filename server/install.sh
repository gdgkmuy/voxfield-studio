#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "请使用 root 运行：sudo bash server/install.sh" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_DIR="/opt/voxfield-jtts"
ETC_DIR="/etc/voxfield-jtts"
SITE_DIR="$APP_DIR/site"
PORT="5598"

mkdir -p "$APP_DIR/home" "$SITE_DIR" "$ETC_DIR"
chmod 700 "$ETC_DIR" "$APP_DIR/home"

install -m 0755 "$SCRIPT_DIR/voxfield_jtts_server.py" "$APP_DIR/voxfield_jtts_server.py"
install -m 0755 "$SCRIPT_DIR/voxfield-jtts-ctl.sh" /usr/local/bin/voxfield-jtts-ctl
install -m 0644 "$SCRIPT_DIR/voxfield-jtts.service" /etc/systemd/system/voxfield-jtts.service

# Deploy only the static website files owned by this project.
for file in index.html jtts.html jtts-bridge.zip .nojekyll; do
  if [[ -f "$SRC_ROOT/$file" ]]; then
    install -m 0644 "$SRC_ROOT/$file" "$SITE_DIR/$file"
  fi
done

if [[ ! -f "$ETC_DIR/voxfield-jtts.env" ]]; then
  cat > "$ETC_DIR/voxfield-jtts.env" <<'EOF'
VOXFIELD_JTTS_HOST=0.0.0.0
VOXFIELD_JTTS_PORT=5598
VOXFIELD_JTTS_SITE_DIR=/opt/voxfield-jtts/site
VOXFIELD_JTTS_TOKEN_FILE=/etc/voxfield-jtts/token
VOXFIELD_JTTS_ENABLED_FILE=/etc/voxfield-jtts/enabled
VOXFIELD_JTTS_ENGINE_ROOT=/opt/jtts
VOXFIELD_JTTS_LIB_DIR=/opt/jtts/bin
VOXFIELD_JTTS_SYNTH_EXE=/opt/jtts/jtts_synth.exe
VOXFIELD_JTTS_WINEPREFIX=/opt/jtts/.wine
VOXFIELD_JTTS_ALLOWED_ORIGINS=https://gdgkmuy.github.io
VOXFIELD_JTTS_ALLOWED_HOSTS=110.42.96.27,172.16.1.51,localhost,127.0.0.1,110-42-96-27.sslip.io
VOXFIELD_JTTS_ALLOWED_HOST_SUFFIXES=sslip.io
# The same internal port accepts plain HTTP and TLS for the provider gateway.
VOXFIELD_JTTS_TLS_CERT=/etc/voxfield-jtts/cert.pem
VOXFIELD_JTTS_TLS_KEY=/etc/voxfield-jtts/key.pem
EOF
  chmod 600 "$ETC_DIR/voxfield-jtts.env"
fi

if [[ ! -f "$ETC_DIR/token" ]]; then
  python3 - <<'PY'
import secrets
from pathlib import Path
p = Path('/etc/voxfield-jtts/token')
p.write_text(secrets.token_urlsafe(32) + '\n', encoding='utf-8')
p.chmod(0o600)
PY
fi

if [[ ! -f "$ETC_DIR/enabled" ]]; then
  printf 'on\n' > "$ETC_DIR/enabled"
  chmod 644 "$ETC_DIR/enabled"
fi

if [[ ! -f "$ETC_DIR/cert.pem" || ! -f "$ETC_DIR/key.pem" ]]; then
  openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$ETC_DIR/key.pem" \
    -out "$ETC_DIR/cert.pem" \
    -days 825 \
    -subj "/CN=110.42.96.27" \
    -addext "subjectAltName=IP:110.42.96.27,IP:172.16.1.51,DNS:localhost,DNS:110-42-96-27.sslip.io"
  chmod 600 "$ETC_DIR/key.pem"
  chmod 644 "$ETC_DIR/cert.pem"
fi

# The provider NAT rule already maps external 11009 -> internal 5598.
# Only open the internal port in the host firewall; do not touch other rules.
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q '^Status: active'; then
  if ! ufw status | grep -qE '^5598/tcp[[:space:]]'; then
    ufw allow 5598/tcp comment 'VOXFIELD jTTS web bridge'
  fi
fi

systemctl daemon-reload
systemctl enable voxfield-jtts.service >/dev/null
systemctl restart voxfield-jtts.service

for _ in $(seq 1 15); do
  if curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo
echo "== VOXFIELD jTTS bridge installed =="
systemctl --no-pager -l status voxfield-jtts.service || true
echo
echo "本机健康检查："
curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/healthz" || true
echo
echo "外网地址（NAT 11009 -> 5598）：http://110.42.96.27:11009/"
echo "HTTPS 入口：https://110.42.96.27:11009/ ；若浏览器提示证书不匹配，需手动信任一次。"
echo "令牌已保存到 $ETC_DIR/token；可用 voxfield-jtts-ctl token 查看。"
