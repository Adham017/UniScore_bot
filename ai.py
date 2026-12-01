from __future__ import annotations

import base64
import json
import logging
import re
from collections import defaultdict, deque
from typing import Any, Deque, Dict, Optional

logger = logging.getLogger(__name__)

try:
    from openai import AsyncOpenAI
except ImportError:  # pragma: no cover - dependency is in requirements.txt
    AsyncOpenAI = None  # type: ignore[assignment]

SYSTEM_PROMPT = (
    "You are a concise, friendly university assistant for students. "
    "Reply in plain text, keep answers focused, and use short paragraphs. "
    "You can explain academic progress, study strategy and grade targets. "
    "If the user asks for notes or reminders, tell them to use /note or /remind."
)

VISION_PROMPT = (
    "You read a photo of a university student's grade sheet and extract scores. "
    "Return ONLY valid JSON, with no markdown and no commentary, in this shape:\n"
    '{"results":[{"subject_code":"CS101","scores":[{"component":"Midterm","score":24}]}]}\n'
    "Rules:\n"
    "- Use the subject code from the known list when it matches; otherwise use the code in the image.\n"
    "- Match component names to the known components when possible.\n"
    "- Scores must be numbers only (no percent signs).\n"
    "- Skip entries you cannot read confidently.\n"
    "- If several subjects appear, include all of them.\n"
)


def _extract_json(text: str) -> Dict[str, Any]:
    """Best-effort JSON extraction from a model response."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("The model returned an empty response.")

    try:
        payload = json.loads(raw)
        if isinstance(payload, dict):
            return payload
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if fenced:
        try:
            payload = json.loads(fenced.group(1))
            if isinstance(payload, dict):
                return payload
        except json.JSONDecodeError:
            pass

    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            payload = json.loads(raw[start:end + 1])
            if isinstance(payload, dict):
                return payload
        except json.JSONDecodeError:
            pass

    raise ValueError("The model response was not valid JSON.")

NOT_CONFIGURED = (
    "AI replies aren't configured yet. Add AI_API_KEY to your .env file and restart the bot. "
    "In the meantime, try /note, /remind, /files, or /help."
)


class AIClient:
    """OpenAI-compatible chat client with a small per-user conversation memory."""

    def __init__(
        self,
        api_key: Optional[str],
        model: str = "gpt-4o-mini",
        base_url: Optional[str] = None,
        vision_model: Optional[str] = None,
    ) -> None:
        self.model = model or "gpt-4o-mini"
        self.vision_model = vision_model or self.model
        self.history: Dict[int, Deque[dict]] = defaultdict(lambda: deque(maxlen=20))
        self.client = None
        if api_key and AsyncOpenAI is not None:
            kwargs = {"api_key": api_key}
            if base_url:
                kwargs["base_url"] = base_url
            self.client = AsyncOpenAI(**kwargs)
        elif api_key and AsyncOpenAI is None:
            logger.warning("AI_API_KEY is set but the openai package is not installed.")

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def clear(self, user_id: int) -> None:
        self.history.pop(user_id, None)

    async def ask(self, user_id: int, question: str) -> str:
        question = (question or "").strip()
        if not question:
            return "Please send a question after /ai."
        if self.client is None:
            return NOT_CONFIGURED

        history = self.history[user_id]
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages.extend(history)
        messages.append({"role": "user", "content": question[:8000]})

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0.7,
            )
            answer = (response.choices[0].message.content or "").strip()
        except Exception as exc:  # noqa: BLE001 - surface API errors to the user
            logger.exception("AI request failed")
            return f"AI request failed ({type(exc).__name__}): {exc}"

        if not answer:
            answer = "I didn't get a response. Please try again."

        history.append({"role": "user", "content": question[:4000]})
        history.append({"role": "assistant", "content": answer[:4000]})
        return answer

    async def parse_grades_image(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        known_subjects: str = "",
    ) -> Dict[str, Any]:
        """Extract subject/component scores from a photo using a vision model."""
        if self.client is None:
            raise RuntimeError("AI is not configured, so photo scanning is unavailable.")
        if not image_bytes:
            raise ValueError("The image is empty.")

        encoded = base64.b64encode(image_bytes).decode("ascii")
        prompt = VISION_PROMPT
        if known_subjects:
            prompt += "\nKnown subjects and components:\n" + known_subjects

        messages = [
            {"role": "system", "content": "You extract structured grade data from images."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
                    },
                ],
            },
        ]

        try:
            response = await self.client.chat.completions.create(
                model=self.vision_model,
                messages=messages,
                temperature=0,
            )
        except Exception as exc:  # noqa: BLE001 - surface API errors to the user
            logger.exception("AI vision request failed")
            raise RuntimeError(f"AI vision request failed ({type(exc).__name__}): {exc}") from exc

        content: Any = response.choices[0].message.content
        if isinstance(content, list):
            content = " ".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        return _extract_json(str(content or ""))
