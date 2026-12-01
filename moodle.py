from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)


class MoodleClient:
    """Minimal Moodle Web Services client. Configure via MOODLE_URL and MOODLE_TOKEN."""

    def __init__(self, base_url: str = "", token: str = "") -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.token = (token or "").strip()
        self._client: Optional[httpx.AsyncClient] = None

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.token)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=15.0)
        return self._client

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def call(self, wsfunction: str, **params: Any) -> Any:
        if not self.enabled:
            raise RuntimeError("Moodle is not configured. Set MOODLE_URL and MOODLE_TOKEN in .env.")
        client = await self._get_client()
        payload = {
            "wstoken": self.token,
            "wsfunction": wsfunction,
            "moodlewsrestformat": "json",
            **params,
        }
        resp = await client.post(f"{self.base_url}/webservice/rest/server.php", data=payload)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict) and data.get("exception"):
            raise RuntimeError(data.get("message") or data["exception"])
        return data

    async def get_user_grades(self, userid: int) -> List[Dict[str, Any]]:
        """Placeholder: fetch grades. Requires Moodle grade/report endpoints enabled."""
        data = await self.call("gradereport_user_get_grade_items", userid=userid)
        if isinstance(data, dict):
            return data.get("usergrades", [])
        return []
