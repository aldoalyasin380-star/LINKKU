#!/usr/bin/env bash
# Jalankan CONFESS+ dan Cloudflare quick tunnel di background.
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8090}"

if [ ! -x venv/bin/python ] || ! venv/bin/python -c "import flask, PIL" 2>/dev/null; then
  echo ">> Install dependensi..."
  if ! python3 -c "import ensurepip" 2>/dev/null; then
    SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
    $SUDO apt-get update -qq && $SUDO apt-get install -y -qq python3-venv curl
  fi
  python3 -m venv venv
  venv/bin/pip install -q flask pillow
fi

CF="$(command -v cloudflared || true)"
if [ -z "$CF" ]; then
  if [ ! -x ./cloudflared ]; then
    case "$(uname -m)" in
      x86_64) A=amd64 ;; aarch64|arm64) A=arm64 ;; armv7l) A=arm ;;
      *) echo "Arsitektur tidak didukung: $(uname -m)"; exit 1 ;;
    esac
    echo ">> Download cloudflared..."
    curl -fL -o cloudflared.tmp "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-$A"
    mv cloudflared.tmp cloudflared && chmod +x cloudflared
  fi
  CF="./cloudflared"
fi

./stop.sh >/dev/null 2>&1 || true

mkdir -p data
rm -f data/link.txt
venv/bin/python monitor.py init
: > app.log; : > tunnel.log
PORT="$PORT" nohup venv/bin/python app.py >> app.log 2>&1 &
echo $! > app.pid
sleep 2
kill -0 "$(cat app.pid)" 2>/dev/null || { echo "App gagal jalan (port $PORT kepakai?):"; tail -n 20 app.log; exit 1; }

nohup "$CF" tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" >> tunnel.log 2>&1 &
echo $! > tunnel.pid

echo ">> Menunggu link..."
for _ in $(seq 1 45); do
  URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' tunnel.log | grep -v '//api\.' | head -n1 || true)"
  if [ -n "$URL" ]; then
    printf '\n=====================================\n  LINK: %s\n=====================================\n' "$URL"
    echo "$URL" > data/link.txt
    echo "Admin  : $URL/admin"
    echo "Monitor: python3 monitor.py | Matikan: ./stop.sh"
    exit 0
  fi
  sleep 1
done
echo "Link belum muncul. Cek: cat tunnel.log"; exit 1
