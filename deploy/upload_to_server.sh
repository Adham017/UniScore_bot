#!/usr/bin/env bash
# Run this on your local computer.
# Usage: ./deploy/upload_to_server.sh SERVER_IP [USER]
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 SERVER_IP [USER]"
  exit 1
fi

SERVER_IP="$1"
SSH_USER="${2:-ubuntu}"
SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)/"

echo "Uploading project to ${SSH_USER}@${SERVER_IP}:~/telegram-assistant ..."
rsync -av \
  --exclude '.venv' \
  --exclude 'data' \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  --exclude '.git' \
  "$SOURCE_DIR" "${SSH_USER}@${SERVER_IP}:~/telegram-assistant/"

echo
echo "Uploaded. Now on the server run:"
echo "  ssh ${SSH_USER}@${SERVER_IP}"
echo "  bash ~/telegram-assistant/deploy/setup_server.sh"
