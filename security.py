from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Iterable, Optional

from telegram import Update

logger = logging.getLogger(__name__)


def parse_ids(raw: str) -> set[int]:
    """Parse a comma/space separated list of Telegram user IDs."""
    result: set[int] = set()
    for part in (raw or "").replace(",", " ").split():
        try:
            result.add(int(part))
        except ValueError:
            logger.warning("Ignoring invalid user ID %r in ALLOWED_USER_IDS", part)
    return result


class Security:
    """Simple access control and in-memory per-user rate limiting."""

    def __init__(
        self,
        allowed_ids: Iterable[int],
        rate_limit: int = 20,
        window_seconds: int = 60,
        owner_id: Optional[int] = None,
    ) -> None:
        self.allowed = set(allowed_ids)
        self.owner = owner_id
        self.rate_limit = max(1, int(rate_limit))
        self.window = max(1, int(window_seconds))
        self._calls: Dict[int, Deque[float]] = defaultdict(deque)
        if not self.allowed:
            logger.warning("ALLOWED_USER_IDS is empty: every Telegram user can use the bot.")

    def is_allowed(self, user_id: int) -> bool:
        return not self.allowed or user_id in self.allowed

    def is_owner(self, user_id: int) -> bool:
        return self.owner is not None and user_id == self.owner

    def check_rate(self, user_id: int) -> bool:
        now = time.monotonic()
        calls = self._calls[user_id]
        while calls and now - calls[0] > self.window:
            calls.popleft()
        if len(calls) >= self.rate_limit:
            return False
        calls.append(now)
        return True

    async def allow(self, update: Update, *, rate_limit: bool = True) -> bool:
        message = update.effective_message
        user = update.effective_user
        if not user:
            if message:
                await message.reply_text("I can't identify you.")
            return False

        if not self.is_allowed(user.id):
            logger.warning("Blocked access from user %s", user.id)
            if message:
                await message.reply_text("You don't have access to this bot.")
            return False

        if rate_limit and not self.check_rate(user.id):
            if message:
                await message.reply_text("Too many requests. Please wait a moment and try again.")
            return False

        return True
