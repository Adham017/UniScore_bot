#!/usr/bin/env bash
# Run this ON the Oracle Cloud Ubuntu ARM server.
# It installs Python deps, Ollama, and a systemd service for the bot.
set -euo pipefail

APP_DIR="$HOME/telegram-assistant"
cd "$APP_DIR"

echo "==> Installing system packages..."
sudo apt update
sudo apt install -y python3 python3-venv python3-pip curl

echo "==> Preparing Python environment..."
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "==> Installing Ollama..."
if ! command -v ollama >/dev/null 2>&1; then
  curl -fsSL https://ollama.com/install.sh | sh
fi
sudo systemctl enable --now ollama
ollama pull llama3.2:3b

echo "==> Updating .env for local Ollama..."
if [ -f .env ]; then
  python3 - <<'PY'
from pathlib import Path

p = Path('.env')
lines = p.read_text(encoding='utf-8').splitlines()

def set_value(key: str, value: str) -> None:
    for index, line in enumerate(lines):
        if line.startswith(key + '='):
            lines[index] = key + '=' + value
            return
    lines.append(key + '=' + value)

set_value('TIMEZONE', 'Asia/Tashkent')
set_value('AI_BASE_URL', 'http://localhost:11434/v1')
set_value('AI_MODEL', 'llama3.2:3b')
set_value('AI_API_KEY', '')
p.write_text('\n'.join(lines).rstrip() + '\n', encoding='utf-8')
PY
else
  echo "WARNING: .env not found. Copy it from your computer before running this script."
  exit 1
fi

echo "==> Creating systemd service..."
SERVICE_FILE="/etc/systemd/system/telegram-assistant.service"
cat > /tmp/telegram-assistant.service <<EOF
[Unit]
Description=Telegram Assistant
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo mv /tmp/telegram-assistant.service "$SERVICE_FILE"

sudo systemctl daemon-reload
sudo systemctl enable --now telegram-assistant

echo
echo "==> Status:"
sudo systemctl status telegram-assistant --no-pager
echo
echo "Done. Follow logs with:"
echo "  journalctl -u telegram-assistant -f"
