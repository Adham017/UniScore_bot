"""Safely store an OpenAI API key in .env without printing it.

Usage:
    .venv/bin/python set_ai_key.py
    .venv/bin/python set_ai_key.py --from-clipboard
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path
from typing import Optional

ENV_PATH = Path(__file__).resolve().parent / ".env"
PREFIX = "AI_API_KEY="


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


def clean_key(value: str) -> str:
    value = value.strip().strip('"\'').strip()
    for prefix in ("sk-proj-", "sk-"):
        first = value.find(prefix)
        if first >= 0:
            second = value.find(prefix, first + len(prefix))
            if second > 0:
                value = value[:second]
    return value.strip()


def main() -> None:
    if "--from-clipboard" in sys.argv:
        raw = read_clipboard()
        if not raw:
            raise SystemExit("Clipboard is empty. Copy the API key first.")
    else:
        raw = getpass.getpass("Paste the OpenAI API key: ")

    key = clean_key(raw)
    if not key.startswith("sk-"):
        raise SystemExit("That doesn't look like an OpenAI key. Nothing was changed.")

    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    replaced = False
    for index, line in enumerate(lines):
        if line.startswith(PREFIX):
            lines[index] = PREFIX + key
            replaced = True
            break
    if not replaced:
        lines.append(PREFIX + key)

    ENV_PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print(f"Saved AI_API_KEY to .env (length {len(key)}). Restart the bot to apply it.")


if __name__ == "__main__":
    main()
