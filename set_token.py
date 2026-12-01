"""Safely store a Telegram bot token in .env without printing it.

Usage:
    .venv/bin/python set_token.py
    .venv/bin/python set_token.py --from-clipboard
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path
from typing import Optional

ENV_PATH = Path(__file__).resolve().parent / ".env"
PREFIX = "TELEGRAM_TOKEN="


def read_clipboard() -> Optional[str]:
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            value = root.clipboard_get().strip()
        finally:
            root.destroy()
        return value or None
    except Exception:
        return None


def main() -> None:
    if "--from-clipboard" in sys.argv:
        token = read_clipboard()
        if not token:
            raise SystemExit(
                "Clipboard is empty or unavailable. Copy the token first, then run again."
            )
    else:
        token = getpass.getpass("Paste the bot token from @BotFather: ").strip()

    if not token or ":" not in token:
        raise SystemExit("That doesn't look like a Telegram bot token. Nothing was changed.")

    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    replaced = False
    for index, line in enumerate(lines):
        if line.startswith(PREFIX) or line.startswith("# " + PREFIX):
            lines[index] = PREFIX + token
            replaced = True
            break
    if not replaced:
        lines.append(PREFIX + token)

    ENV_PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print("Saved token to .env. You can now run: .venv/bin/python bot.py")


if __name__ == "__main__":
    main()
