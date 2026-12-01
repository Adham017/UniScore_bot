from __future__ import annotations

import json
import logging
import os
import re
import tarfile
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import Conflict
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    JobQueue,
    MessageHandler,
    filters,
)

from academics import (
    AcademicCatalog,
    GRADE_ORDER,
    compute_subject,
    gpa_summary,
    grade_threshold,
    normalize_code,
    parse_subject_spec,
    slugify,
)
from ai import AIClient
from moodle import MoodleClient
from security import Security, parse_ids
from services import StudentServices
from storage import Storage
import ui

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

LOG_LEVEL = getattr(logging, (os.getenv("LOG_LEVEL") or "INFO").upper(), logging.INFO)
logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=LOG_LEVEL,
)
# httpx logs full request URLs at INFO, which would expose the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

TOKEN = (os.getenv("TELEGRAM_TOKEN") or "").strip()
if not TOKEN:
    raise SystemExit(
        "TELEGRAM_TOKEN is missing. Copy .env.example to .env and add your bot token."
    )

TIMEZONE_NAME = (os.getenv("TIMEZONE") or "UTC").strip() or "UTC"
try:
    LOCAL_TZ = ZoneInfo(TIMEZONE_NAME)
except (ZoneInfoNotFoundError, ValueError):
    logger = logging.getLogger("telegram-assistant")
    logger.warning("Invalid TIMEZONE %r; using UTC.", TIMEZONE_NAME)
    LOCAL_TZ = ZoneInfo("UTC")
    TIMEZONE_NAME = "UTC"

DATA_DIR = Path(os.getenv("DATA_DIR") or (BASE_DIR / "data")).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR = DATA_DIR / "backups"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("telegram-assistant")
_file_handler = RotatingFileHandler(
    DATA_DIR / "bot.log",
    maxBytes=5 * 1024 * 1024,
    backupCount=3,
    encoding="utf-8",
)
_file_handler.setFormatter(
    logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
)
logger.addHandler(_file_handler)


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.getenv(name) or "").strip() or default)
    except ValueError:
        logger.warning("Invalid %s; using %d.", name, default)
        return default


ALLOWED_IDS = parse_ids(os.getenv("ALLOWED_USER_IDS", ""))
OWNER_ID = next(iter(parse_ids(os.getenv("OWNER_ID", ""))), None)
RATE_LIMIT = _env_int("RATE_LIMIT", 20)
RATE_WINDOW = _env_int("RATE_WINDOW", 60)
DEFAULT_CITY = (os.getenv("DEFAULT_CITY") or "Tashkent").strip() or "Tashkent"
REQUIRED_CHANNEL = (os.getenv("REQUIRED_CHANNEL") or "").strip()  # @channel or -100...
MOODLE_URL = (os.getenv("MOODLE_URL") or "").strip().rstrip("/")
MOODLE_TOKEN = (os.getenv("MOODLE_TOKEN") or "").strip()
PAGE_SIZE = 8
STARTED_AT = datetime.now(timezone.utc)

storage = Storage(DATA_DIR / "storage.json", DATA_DIR / "files")
catalog = AcademicCatalog(DATA_DIR / "subjects.json")
security = Security(
    allowed_ids=ALLOWED_IDS,
    rate_limit=RATE_LIMIT,
    window_seconds=RATE_WINDOW,
    owner_id=OWNER_ID,
)
services = StudentServices(TIMEZONE_NAME)
moodle = MoodleClient(MOODLE_URL, MOODLE_TOKEN)
ai_api_key = (os.getenv("AI_API_KEY") or "").strip() or None
ai_base_url = (os.getenv("AI_BASE_URL") or "").strip() or None
if ai_base_url and not ai_api_key:
    ai_api_key = "local"
ai = AIClient(
    api_key=ai_api_key,
    model=(os.getenv("AI_MODEL") or "gpt-4o-mini").strip(),
    base_url=ai_base_url,
    vision_model=(os.getenv("AI_VISION_MODEL") or "").strip() or None,
)

Handler = Callable[..., Awaitable[None]]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "week": 604800, "weeks": 604800,
}

_DURATION_RE = re.compile(
    r"(?P<num>\d+)\s*"
    r"(?P<unit>seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|w)",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?$")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")

HELP_TEXT = """<b>UniScore — University Assistant</b>

<b>🎓 Academic monitoring</b>
/student — academic dashboard
/subjects — my subjects and scores
/subject &lt;code&gt; — subject details, grade, pass chance
/grade &lt;code&gt; &lt;component&gt;=&lt;score&gt; — save score
/target &lt;code&gt; &lt;grade or points&gt; — target grade/points
/gpa — GPA and projected GPA
/catalog — subjects for your course
/syllabus &lt;code&gt; — syllabus components
/scan — read scores from a photo

<b>📝 Tools</b>
/note, /notes, /remind, /repeat, /files
/weather [city], /dollar
/ai &lt;question&gt;, /aion, /aioff

<b>🛠 Admin</b>
/addsubject, /delsubject, /importsyllabus, /backup

Moodle sync: {moodle_status}
Timezone: {timezone}
""".format(
    moodle_status="enabled" if moodle.enabled else "not configured (set MOODLE_URL, MOODLE_TOKEN)",
    timezone=ui.esc(TIMEZONE_NAME),
)


def guarded(handler: Handler) -> Handler:
    @wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await security.allow(update):
            return
        user = update.effective_user
        if user:
            user_id = user.id
            if not storage.is_onboarded(user_id):
                # Allow onboarding-related updates through
                if update.callback_query and (update.callback_query.data or "").startswith("ob:"):
                    await handler(update, context)
                    return
                msg = update.effective_message
                text = (msg.text or "").strip() if msg and msg.text else ""
                if text.startswith("/start") or text.startswith("/cancel"):
                    await handler(update, context)
                    return
                # If in middle of onboarding, allow text for name/student_id
                step = context.user_data.get("ob_step")
                if step in {"name", "student_id"} and msg and msg.text and not text.startswith("/"):
                    await handler(update, context)
                    return
                # Otherwise prompt onboarding
                step = _onboarding_step(context, user_id)
                context.user_data["ob_step"] = step
                await _send_onboarding_prompt(update, context, step)
                return
        await handler(update, context)

    return wrapper


def _uid(update: Update) -> int:
    if update.effective_user:
        return update.effective_user.id
    if update.effective_chat:
        return update.effective_chat.id
    raise RuntimeError("No user or chat found in update.")


def _parse_int(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _clip(text: str, limit: int = 3800) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "\n… (truncated)"


def _format_due(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(iso)


def _duration_seconds(text: str) -> int:
    raw = " ".join((text or "").strip().split())
    lowered = raw.lower()
    body = lowered[3:].strip() if lowered.startswith("in ") else raw
    matches = list(_DURATION_RE.finditer(body))
    if not matches:
        raise ValueError(f"Duration not understood: {raw!r}")
    leftover = _DURATION_RE.sub("", body)
    leftover = re.sub(r"[\s,]+|and\b", "", leftover, flags=re.IGNORECASE)
    if leftover:
        raise ValueError(f"Duration not understood: {raw!r}")
    seconds = sum(
        int(match.group("num")) * _UNIT_SECONDS[match.group("unit").lower()]
        for match in matches
    )
    if seconds <= 0:
        raise ValueError("Duration must be positive.")
    return seconds


def _parse_due_at(text: str, now: Optional[datetime] = None) -> datetime:
    raw = " ".join((text or "").strip().split())
    if not raw:
        raise ValueError("No time given.")

    now = now or datetime.now(timezone.utc)
    local_now = now.astimezone(LOCAL_TZ)

    try:
        return (now + timedelta(seconds=_duration_seconds(raw))).astimezone(timezone.utc)
    except ValueError as exc:
        if raw.lower().startswith("in ") or _DURATION_RE.search(raw):
            raise exc

    match = _DATE_RE.match(raw)
    if match:
        year, month, day = (int(match.group(i)) for i in (1, 2, 3))
        hour = int(match.group(4) or 9)
        minute = int(match.group(5) or 0)
        due = datetime(year, month, day, hour, minute, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
        if due <= now:
            raise ValueError("That date/time is in the past.")
        return due

    parts = raw.split(None, 1)
    word = parts[0].lower()
    if word in {"today", "tomorrow"}:
        time_text = parts[1].strip() if len(parts) > 1 else "09:00"
        time_match = _TIME_RE.match(time_text)
        if not time_match:
            raise ValueError(f"Use '{word} HH:MM' or just '{word}'.")
        hour, minute = int(time_match.group(1)), int(time_match.group(2))
        base = local_now.date() + timedelta(days=1 if word == "tomorrow" else 0)
        due = datetime(base.year, base.month, base.day, hour, minute, tzinfo=LOCAL_TZ)
        due = due.astimezone(timezone.utc)
        if due <= now:
            raise ValueError("That time is in the past.")
        return due

    if raw.lower().startswith("at "):
        time_match = _TIME_RE.match(raw.lower()[3:].strip())
        if time_match:
            hour, minute = int(time_match.group(1)), int(time_match.group(2))
            base = local_now.date()
            due = datetime(base.year, base.month, base.day, hour, minute, tzinfo=LOCAL_TZ)
            if due <= local_now:
                due += timedelta(days=1)
            return due.astimezone(timezone.utc)

    raise ValueError(f"I couldn't understand the time {raw!r}.")


def _safe_filename(original: str) -> str:
    original = Path(original or "file").name
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original).stem).strip("._")[:60] or "file"
    suffix = re.sub(r"[^A-Za-z0-9.]", "", Path(original).suffix)[:12]
    return f"{uuid.uuid4().hex}_{stem}{suffix}"


def _extract_media(message: Any) -> Optional[Tuple[str, Any, str]]:
    if message.document:
        document = message.document
        return "document", document, document.file_name or f"file_{document.file_id}"
    if message.photo:
        photo = message.photo[-1]
        return "photo", photo, f"photo_{photo.file_id}.jpg"
    if message.video:
        video = message.video
        return "video", video, video.file_name or f"video_{video.file_id}.mp4"
    if message.audio:
        audio = message.audio
        return "audio", audio, audio.file_name or f"audio_{audio.file_id}.mp3"
    if message.voice:
        voice = message.voice
        return "voice", voice, f"voice_{voice.file_id}.oga"
    if message.video_note:
        note = message.video_note
        return "video_note", note, f"video_note_{note.file_id}.mp4"
    if message.sticker:
        sticker = message.sticker
        ext = "tgs" if sticker.is_animated else "webm" if sticker.is_video else "webp"
        return "sticker", sticker, f"sticker_{sticker.file_id}.{ext}"
    return None


async def _reply_ai(update: Update, question: str) -> None:
    message = update.effective_message
    if not message:
        return
    await message.reply_chat_action(ChatAction.TYPING)
    answer = await ai.ask(_uid(update), question)
    await message.reply_text(_clip(answer))


async def _send_stored_file(context: ContextTypes.DEFAULT_TYPE, chat_id: int, meta: dict) -> bool:
    path = Path(meta["path"])
    if not path.is_file():
        return False
    caption = meta.get("caption") or None
    media_type = meta.get("type")
    name = meta.get("name") or path.name

    with path.open("rb") as handle:
        if media_type == "photo":
            await context.bot.send_photo(chat_id=chat_id, photo=handle, caption=caption)
        elif media_type == "video":
            await context.bot.send_video(chat_id=chat_id, video=handle, caption=caption)
        elif media_type == "audio":
            await context.bot.send_audio(chat_id=chat_id, audio=handle, caption=caption, title=name)
        elif media_type == "voice":
            await context.bot.send_voice(chat_id=chat_id, voice=handle, caption=caption)
        elif media_type == "video_note":
            await context.bot.send_video_note(chat_id=chat_id, video_note=handle)
        elif media_type == "sticker":
            await context.bot.send_sticker(chat_id=chat_id, sticker=handle)
        else:
            await context.bot.send_document(
                chat_id=chat_id, document=handle, filename=name, caption=caption
            )
    return True


def _paginate(items: list, page: int) -> tuple[list, int, int]:
    total_pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(1, page), total_pages)
    start = (page - 1) * PAGE_SIZE
    return items[start:start + PAGE_SIZE], page, total_pages


def _notes_card(user_id: int, page: int) -> tuple[str, Any]:
    notes = storage.list_notes(user_id)
    shown, page, total = _paginate(notes, page)
    rows = [f"#{n['id']} {ui.esc(str(n.get('text', ''))[:90])}" for n in shown]
    return (
        ui.list_card("📝 Notes", rows, page, total, "notes"),
        ui.paged_keyboard("notes", page, total),
    )


def _reminders_card(user_id: int, page: int) -> tuple[str, Any]:
    reminders = storage.list_reminders(user_id)
    shown, page, total = _paginate(reminders, page)
    rows = [
        f"#{r['id']} {_format_due(r['due_at'])} — {ui.esc(r.get('text', ''))}"
        for r in shown
    ]
    return (
        ui.list_card("⏰ Reminders", rows, page, total, "reminders"),
        ui.paged_keyboard("reminders", page, total),
    )


def _files_card(user_id: int, page: int) -> tuple[str, Any]:
    files = storage.list_files(user_id)
    shown, page, total = _paginate(files, page)
    rows = [
        f"#{f['id']} [{ui.esc(f.get('type'))}] {ui.esc(f.get('name'))}"
        for f in shown
    ]
    return (
        ui.list_card("📁 Files", rows, page, total, "files"),
        ui.paged_keyboard("files", page, total),
    )


def _subject_calc(user_id: int, code: object) -> tuple[Optional[dict], Optional[dict]]:
    subject = catalog.get(code)
    if not subject:
        return None, None
    state = storage.academic_state(user_id, subject["code"])
    return subject, compute_subject(subject, state)


def _subject_view(user_id: int, code: object) -> tuple[Optional[str], Any]:
    subject, calc = _subject_calc(user_id, code)
    if not subject or not calc:
        return None, None
    normalized = normalize_code(code)
    enrolled = normalized in storage.enrolled_subjects(user_id)
    return ui.subject_card(calc, enrolled), ui.subject_keyboard(normalized, enrolled)


def _enrolled_calcs(user_id: int) -> list[dict]:
    states = storage.academic_states(user_id)
    result = []
    for code in storage.enrolled_subjects(user_id):
        subject = catalog.get(code)
        if subject:
            result.append(compute_subject(subject, states.get(code, {})))
    return result


def _subjects_view(user_id: int, page: int) -> tuple[str, Any]:
    calcs = _enrolled_calcs(user_id)
    shown, page, total = _paginate(calcs, page)
    return ui.subject_list_card(shown, page, total), ui.subjects_keyboard(shown, page, total)


def _catalog_view(page: int, course_year: str = "") -> tuple[str, Any]:
    subjects = catalog.list()
    if course_year:
        subjects = [s for s in subjects if not s.get("course") or str(s.get("course")) == str(course_year)]
    shown, page, total = _paginate(subjects, page)
    return (
        ui.catalog_card(shown, page, total, len(subjects)),
        ui.catalog_keyboard(shown, page, total),
    )


def _gpa_view(user_id: int) -> str:
    enrolled = set(storage.enrolled_subjects(user_id))
    subjects = [subject for subject in catalog.list() if subject["code"] in enrolled]
    summary = gpa_summary(subjects, storage.academic_states(user_id))
    return ui.gpa_card(summary, storage.academic_profile(user_id))


def _dashboard_text(user_id: int) -> str:
    profile = storage.academic_profile(user_id)
    enrolled = storage.enrolled_subjects(user_id)
    calcs = _enrolled_calcs(user_id)
    graded = [calc for calc in calcs if calc["attempted_max"] > 0]
    summary = gpa_summary(
        [subject for subject in catalog.list() if subject["code"] in set(enrolled)],
        storage.academic_states(user_id),
    )

    lines = ["<b>🎓 Academic dashboard</b>", ""]
    if profile.get("name"):
        lines.append(f"👤 {ui.esc(profile.get('name'))}")
    meta = " • ".join(
        part for part in (profile.get("group"), profile.get("faculty")) if part
    )
    if meta:
        lines.append(f"🏫 {ui.esc(meta)}")
    if profile.get("name") or meta:
        lines.append("")
    lines.append(f"📚 Enrolled subjects: <b>{len(enrolled)}</b>")
    lines.append(f"✅ Subjects with scores: <b>{len(graded)}</b>")
    lines.append(f"📊 GPA: <b>{summary['gpa']:.2f}</b> / 4.00")
    lines.append(f"🧮 Projected GPA: <b>{summary['projected_gpa']:.2f}</b> / 4.00")
    if not enrolled:
        lines.append("")
        lines.append("Start with /catalog to enroll in your subjects.")
    lines.append("")
    lines.append(f"Timezone: {ui.esc(TIMEZONE_NAME)}")
    return "\n".join(lines)


def _match_component(subject: dict, text: str) -> Optional[dict]:
    wanted = slugify(text)
    if not wanted:
        return None
    for comp in subject.get("components", []):
        if comp["key"] == wanted or slugify(comp["name"]) == wanted:
            return comp
    for comp in subject.get("components", []):
        if wanted in comp["key"] or comp["key"] in wanted:
            return comp
    return None


def _parse_score_pairs(text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for part in re.split(r"[,;]", text or ""):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            name, value = part.split("=", 1)
        elif ":" in part:
            name, value = part.split(":", 1)
        else:
            tokens = part.rsplit(None, 1)
            if len(tokens) < 2:
                raise ValueError(f"Could not read '{part}'. Use component=score.")
            name, value = tokens
        if not name.strip() or not value.strip():
            raise ValueError(f"Could not read '{part}'. Use component=score.")
        pairs.append((name.strip(), value.strip()))
    if not pairs:
        raise ValueError("No scores found. Use component=score.")
    return pairs


def _apply_score_text(user_id: int, subject: dict, text: str) -> tuple[list[str], list[str]]:
    applied: list[str] = []
    errors: list[str] = []
    try:
        pairs = _parse_score_pairs(text)
    except ValueError as exc:
        return [], [str(exc)]

    for name, raw_value in pairs:
        comp = _match_component(subject, name)
        if not comp:
            available = ", ".join(c["name"] for c in subject.get("components", []))
            errors.append(f"Unknown component '{name}'. Available: {available}.")
            continue
        try:
            value = float(raw_value.replace("%", "").split("/")[0].strip())
        except ValueError:
            errors.append(f"'{raw_value}' is not a number for {comp['name']}.")
            continue
        if value < 0 or value > float(comp["weight"]) + 1e-9:
            errors.append(
                f"{comp['name']} must be between 0 and {float(comp['weight']):g}."
            )
            continue
        storage.set_subject_score(user_id, subject["code"], comp["key"], value)
        applied.append(f"{comp['name']} = {value:g}/{float(comp['weight']):g}")
    return applied, errors


def _known_subjects_hint(user_id: int) -> str:
    lines = []
    for code in storage.enrolled_subjects(user_id):
        subject = catalog.get(code)
        if not subject:
            continue
        components = ", ".join(
            f"{comp['name']} ({float(comp['weight']):g})" for comp in subject["components"]
        )
        lines.append(f"- {subject['code']}: {subject['name']} — {components}")
    return "\n".join(lines)


def _normalize_scan(user_id: int, payload: dict) -> tuple[list[dict], list[str]]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raw_results = [payload]

    results: list[dict] = []
    errors: list[str] = []
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        raw_code = str(raw.get("subject_code") or raw.get("code") or "").strip()
        code = normalize_code(raw_code)
        subject = catalog.get(code) if code else None
        if not subject and raw_code:
            wanted = raw_code.lower()
            for candidate in catalog.list():
                if (
                    candidate["name"].strip().lower() == wanted
                    or normalize_code(candidate["name"]) == code
                ):
                    subject = candidate
                    break
        if not subject:
            errors.append(f"Unknown subject '{raw_code or '?'}' — skipped.")
            continue
        raw_scores = raw.get("scores") or raw.get("items") or []
        if not isinstance(raw_scores, list):
            continue
        items = []
        for entry in raw_scores:
            if not isinstance(entry, dict):
                continue
            comp = _match_component(subject, str(entry.get("component") or entry.get("name") or ""))
            if not comp:
                errors.append(
                    f"{subject['code']}: unknown component "
                    f"'{entry.get('component') or entry.get('name')}' — skipped."
                )
                continue
            try:
                value = float(str(entry.get("score")).replace("%", "").split("/")[0].strip())
            except (TypeError, ValueError):
                continue
            if value < 0 or value > float(comp["weight"]) + 1e-9:
                errors.append(
                    f"{subject['code']}: {comp['name']} score {value:g} is out of range."
                )
                continue
            items.append(
                {
                    "key": comp["key"],
                    "name": comp["name"],
                    "score": value,
                    "max": float(comp["weight"]),
                }
            )
        if items:
            results.append({"code": subject["code"], "name": subject["name"], "items": items})
    return results, errors


def _apply_scan(user_id: int, results: list[dict]) -> int:
    applied = 0
    enrolled = set(storage.enrolled_subjects(user_id))
    for result in results:
        if result["code"] not in enrolled:
            storage.enroll_subject(user_id, result["code"])
            enrolled.add(result["code"])
        for item in result.get("items", []):
            storage.set_subject_score(
                user_id, result["code"], item["key"], float(item["score"])
            )
            applied += 1
    return applied


def _schedule_reminder(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    chat_id: int,
    reminder: dict,
    when: Optional[datetime] = None,
) -> None:
    job_queue = context.job_queue
    if job_queue is None:
        return
    if when is None:
        when = datetime.fromisoformat(reminder["due_at"])
    job_queue.run_once(
        reminder_callback,
        when=when,
        data={
            "user_id": user_id,
            "chat_id": chat_id,
            "reminder_id": int(reminder["id"]),
            "text": reminder.get("text", ""),
        },
        name=f"reminder:{user_id}:{reminder['id']}",
    )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Onboarding
# ---------------------------------------------------------------------------

ONBOARDING_STEPS = ("name", "student_id", "channel", "course")


def _onboarding_step(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> str:
    step = context.user_data.get("ob_step")
    if step in ONBOARDING_STEPS:
        return str(step)
    profile = storage.academic_profile(user_id)
    if not (profile.get("first_name") or profile.get("name")):
        return "name"
    if not profile.get("student_id"):
        return "student_id"
    if REQUIRED_CHANNEL and not profile.get("channel_verified"):
        return "channel"
    if not profile.get("course_year"):
        return "course"
    return "done"


async def _send_onboarding_prompt(
    update: Update, context: ContextTypes.DEFAULT_TYPE, step: str
) -> None:
    message = update.effective_message
    if not message:
        return
    if step == "name":
        await message.reply_text(
            "Welcome to <b>UniScore</b>! 🎓\n\n"
            "Let's set up your account.\n"
            "Please enter your <b>first and last name</b>:\n"
            "<i>Example: Ali Karimov</i>",
            parse_mode=ParseMode.HTML,
        )
        return
    if step == "student_id":
        await message.reply_text(
            "Great. Now enter your <b>Student ID</b>:",
            parse_mode=ParseMode.HTML,
        )
        return
    if step == "channel":
        channel = REQUIRED_CHANNEL or "our channel"
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ I subscribed", callback_data="ob:checksub")],
            ]
        )
        if REQUIRED_CHANNEL.startswith("@"):
            url = f"https://t.me/{REQUIRED_CHANNEL.lstrip('@')}"
            keyboard = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📣 Open channel", url=url)],
                    [InlineKeyboardButton("✅ I subscribed", callback_data="ob:checksub")],
                ]
            )
        await message.reply_text(
            f"Please subscribe to {ui.esc(channel)} to continue.\n"
            "After subscribing, press the button below.",
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return
    if step == "course":
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("1st year", callback_data="ob:course:1"),
                    InlineKeyboardButton("2nd year", callback_data="ob:course:2"),
                ],
                [
                    InlineKeyboardButton("3rd year", callback_data="ob:course:3"),
                    InlineKeyboardButton("4th year", callback_data="ob:course:4"),
                ],
            ]
        )
        await message.reply_text(
            "Which course/year are you in?",
            reply_markup=keyboard,
        )
        return


async def _check_channel_subscription(
    context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> bool:
    if not REQUIRED_CHANNEL:
        return True
    try:
        member = await context.bot.get_chat_member(REQUIRED_CHANNEL, user_id)
        return member.status not in {"left", "kicked"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Channel subscription check failed: %s", exc)
        return False


def _subjects_for_course(course_year: str) -> list[dict]:
    course_year = str(course_year).strip()
    result = []
    for subject in catalog.list():
        sc = str(subject.get("course") or "").strip()
        if not sc or sc == course_year:
            result.append(subject)
    return result


def _course_subjects_keyboard(course_year: str) -> InlineKeyboardMarkup:
    subjects = _subjects_for_course(course_year)
    rows = []
    for subject in subjects[:12]:
        rows.append(
            [InlineKeyboardButton(
                f"📘 {subject['code']} — {subject['name'][:28]}",
                callback_data=f"subj:{subject['code']}",
            )]
        )
    rows.append([InlineKeyboardButton("🏠 Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(rows)


async def _finish_onboarding(
    update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> None:
    profile = storage.academic_profile(user_id)
    profile["onboarded"] = True
    storage.set_academic_profile(user_id, onboarded=True)
    context.user_data.pop("ob_step", None)
    course = str(profile.get("course_year") or "1")
    subjects = _subjects_for_course(course)
    msg = update.effective_message
    if not msg:
        return
    if subjects:
        await msg.reply_text(
            f"✅ You're all set!\n\n"
            f"<b>Course {ui.esc(course)} subjects:</b>\n"
            "Select a subject to view your grades and recommendations.",
            parse_mode=ParseMode.HTML,
            reply_markup=_course_subjects_keyboard(course),
        )
    else:
        await msg.reply_text(
            "✅ You're all set! No subjects found for your course yet.\n"
            "Use /catalog or ask the admin to add subjects.",
            parse_mode=ParseMode.HTML,
            reply_markup=ui.menu_keyboard(),
        )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = _uid(update)
    if storage.is_onboarded(user_id):
        context.user_data.pop("ob_step", None)
        await update.effective_message.reply_text(
            _dashboard_text(user_id),
            parse_mode=ParseMode.HTML,
            reply_markup=ui.academic_keyboard(),
        )
        return
    step = _onboarding_step(context, user_id)
    context.user_data["ob_step"] = step
    await _send_onboarding_prompt(update, context, step)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    await update.effective_message.reply_text(
        HELP_TEXT, parse_mode=ParseMode.HTML, reply_markup=ui.menu_keyboard()
    )


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    user_id = _uid(update)
    if not storage.is_onboarded(user_id):
        step = _onboarding_step(context, user_id)
        context.user_data["ob_step"] = step
        await _send_onboarding_prompt(update, context, step)
        return
    await update.effective_message.reply_text(
        "<b>UniScore</b>\n\nChoose a section:",
        parse_mode=ParseMode.HTML,
        reply_markup=ui.menu_keyboard(),
    )


async def echo_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip()
    if not text:
        await update.effective_message.reply_text("Usage: /echo <text>")
        return
    await update.effective_message.reply_text(ui.esc(_clip(text, 2000)))


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    user_id = _uid(update)
    await update.effective_message.reply_text(
        "Assistant status\n"
        f"• Timezone: {TIMEZONE_NAME}\n"
        f"• AI: {'ready' if ai.enabled else 'not configured'}\n"
        f"• Auto-AI: {'on' if storage.is_ai_enabled(user_id) else 'off'}\n"
        f"• Notes: {len(storage.list_notes(user_id))}\n"
        f"• Pending: {len(storage.list_reminders(user_id))}\n"
        f"• Files: {len(storage.list_files(user_id))}\n"
        f"• Subjects enrolled: {len(storage.enrolled_subjects(user_id))}\n"
        f"• Catalog subjects: {len(catalog.list())}\n"
        f"• Allowed users: {len(ALLOWED_IDS) or 'all'}\n"
        f"• Rate limit: {RATE_LIMIT}/{RATE_WINDOW}s\n"
        f"• Data: {DATA_DIR}"
    )


async def health_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uptime = datetime.now(timezone.utc) - STARTED_AT
    await update.effective_message.reply_text(
        "✅ Bot healthy\n"
        f"• Uptime: {int(uptime.total_seconds() // 60)} min\n"
        f"• Storage: {'ok' if storage.path.exists() else 'missing'}\n"
        f"• Job queue: {'ok' if context.job_queue else 'off'}\n"
        f"• Catalog: {len(catalog.list())} subjects\n"
        f"• Weather cache: {len(services._weather_cache)} cities\n"
        f"• Rate cache: {len(security._calls)} users"
    )


async def note_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip()
    if not text:
        await update.effective_message.reply_text("Usage: /note <text>")
        return
    note = storage.add_note(_uid(update), text[:2000])
    await update.effective_message.reply_text(f"Saved note #{note['id']}.")


async def notes_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    page = _parse_int(" ".join(context.args)) or 1
    text, keyboard = _notes_card(_uid(update), page)
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def editnote_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = " ".join(context.args).strip()
    parts = raw.split(None, 1)
    if len(parts) < 2:
        await update.effective_message.reply_text("Usage: /editnote <id> <new text>")
        return
    note_id = _parse_int(parts[0])
    if note_id is None:
        await update.effective_message.reply_text("Usage: /editnote <id> <new text>")
        return
    if storage.edit_note(_uid(update), note_id, parts[1][:2000]):
        await update.effective_message.reply_text(f"Updated note #{note_id}.")
    else:
        await update.effective_message.reply_text(f"Note #{note_id} not found.")


async def findnote_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip()
    if not query:
        await update.effective_message.reply_text("Usage: /findnote <word>")
        return
    found = storage.find_notes(_uid(update), query)
    if not found:
        await update.effective_message.reply_text(f"Nothing found for {ui.esc(query)}.", parse_mode=ParseMode.HTML)
        return
    rows = [f"#{n['id']} {ui.esc(str(n.get('text', ''))[:100])}" for n in found[:PAGE_SIZE]]
    await update.effective_message.reply_text(
        ui.list_card(f"🔎 {query}", rows, 1, 1, "notes"),
        parse_mode=ParseMode.HTML,
    )


async def delnote_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    note_id = _parse_int(" ".join(context.args))
    if note_id is None:
        await update.effective_message.reply_text("Usage: /delnote <id>")
        return
    await update.effective_message.reply_text(
        f"Delete note #{note_id}?",
        reply_markup=ui.confirm_keyboard(f"delnote:{_uid(update)}:{note_id}"),
    )


async def remind_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = " ".join(context.args).strip()
    if not raw:
        await update.effective_message.reply_text(
            "Usage: /remind 10m Take a break\nAlso: /remind tomorrow 09:00 Pay bills"
        )
        return

    due, text = _split_reminder(raw)
    if due is None or not text:
        await update.effective_message.reply_text(
            "I need a time and a message. Examples:\n"
            "/remind 10m Take a break\n"
            "/remind 2h30m Review notes\n"
            "/remind tomorrow 09:00 Pay bills\n"
            "/remind 2026-11-27 15:30 Call mom"
        )
        return
    if context.job_queue is None:
        await update.effective_message.reply_text("Reminders are unavailable (job queue not loaded).")
        return

    user_id = _uid(update)
    chat_id = update.effective_chat.id if update.effective_chat else user_id
    reminder = storage.add_reminder(user_id, chat_id, text, due)
    _schedule_reminder(context, user_id, chat_id, reminder, due)
    await update.effective_message.reply_text(
        f"Reminder #{reminder['id']} set for {_format_due(reminder['due_at'])} ({TIMEZONE_NAME}): {text}"
    )


async def repeat_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = " ".join(context.args).strip()
    if not raw:
        await update.effective_message.reply_text(
            "Usage: /repeat tomorrow 09:00 1d Pay bills"
        )
        return

    due, rest = _split_reminder(raw, split_only=True)
    if due is None or not rest:
        await update.effective_message.reply_text("Usage: /repeat tomorrow 09:00 1d Pay bills")
        return

    interval_seconds: Optional[int] = None
    interval_text = ""
    tokens = rest.split()
    for index in range(len(tokens), 0, -1):
        candidate = " ".join(tokens[:index])
        try:
            interval_seconds = _duration_seconds(candidate)
            interval_text = candidate
            rest = " ".join(tokens[index:])
            break
        except ValueError:
            continue
    if interval_seconds is None or not rest:
        await update.effective_message.reply_text(
            "I need a repeat interval, e.g. 1h, 1d, 1w.\n"
            "/repeat tomorrow 09:00 1d Pay bills"
        )
        return

    user_id = _uid(update)
    chat_id = update.effective_chat.id if update.effective_chat else user_id
    reminder = storage.add_reminder(user_id, chat_id, rest, due, interval_seconds)
    _schedule_reminder(context, user_id, chat_id, reminder, due)
    await update.effective_message.reply_text(
        f"Recurring reminder #{reminder['id']} set for {_format_due(reminder['due_at'])} "
        f"every {ui.esc(interval_text)}: {ui.esc(rest)}",
        parse_mode=ParseMode.HTML,
    )


def _split_reminder(raw: str, split_only: bool = False) -> tuple[Optional[datetime], str]:
    if "|" in raw:
        when_text, text = (part.strip() for part in raw.split("|", 1))
        if not when_text or not text:
            return None, ""
        try:
            return _parse_due_at(when_text), text
        except (ValueError, OverflowError):
            return None, ""

    tokens = raw.split()
    for index in range(len(tokens), 0, -1):
        candidate = " ".join(tokens[:index])
        try:
            due = _parse_due_at(candidate)
            return due, " ".join(tokens[index:])
        except (ValueError, OverflowError):
            continue
    return None, ""


async def reminders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    page = _parse_int(" ".join(context.args)) or 1
    text, keyboard = _reminders_card(_uid(update), page)
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def cancelrem_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    reminder_id = _parse_int(" ".join(context.args))
    if reminder_id is None:
        await update.effective_message.reply_text("Usage: /cancelrem <id>")
        return
    await update.effective_message.reply_text(
        f"Cancel reminder #{reminder_id}?",
        reply_markup=ui.confirm_keyboard(f"cancelrem:{_uid(update)}:{reminder_id}"),
    )


async def files_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    page = _parse_int(" ".join(context.args)) or 1
    text, keyboard = _files_card(_uid(update), page)
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def file_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    file_id = _parse_int(" ".join(context.args))
    if file_id is None:
        await update.effective_message.reply_text("Usage: /file <id>")
        return
    meta = storage.get_file(_uid(update), file_id)
    if not meta:
        await update.effective_message.reply_text(f"File #{file_id} not found.")
        return
    if not await _send_stored_file(context, update.effective_chat.id, meta):
        await update.effective_message.reply_text("That file is missing from disk.")


async def delfile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    file_id = _parse_int(" ".join(context.args))
    if file_id is None:
        await update.effective_message.reply_text("Usage: /delfile <id>")
        return
    await update.effective_message.reply_text(
        f"Delete file #{file_id}?",
        reply_markup=ui.confirm_keyboard(f"delfile:{_uid(update)}:{file_id}"),
    )


async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    question = " ".join(context.args).strip()
    if not question and update.message and update.message.reply_to_message:
        replied = update.message.reply_to_message
        question = (replied.text or replied.caption or "").strip()
    if not question:
        await update.effective_message.reply_text("Usage: /ai <question>")
        return
    await _reply_ai(update, question[:4000])


async def aion_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    storage.set_ai_enabled(_uid(update), True)
    mode = "ready" if ai.enabled else "not configured (add AI_API_KEY)"
    await update.effective_message.reply_text(f"Auto-AI replies are on ({mode}).")


async def aioff_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    storage.set_ai_enabled(_uid(update), False)
    await update.effective_message.reply_text("Auto-AI replies are off.")


async def clearai_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    ai.clear(_uid(update))
    await update.effective_message.reply_text("AI conversation cleared.")


async def weather_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    city = " ".join(context.args).strip() or DEFAULT_CITY
    await update.effective_message.reply_chat_action(ChatAction.TYPING)
    try:
        data = await services.weather(city)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Weather lookup failed: %s", exc)
        await update.effective_message.reply_text(f"Weather lookup failed: {ui.esc(exc)}", parse_mode=ParseMode.HTML)
        return
    await update.effective_message.reply_text(ui.weather_card(data), parse_mode=ParseMode.HTML)


async def dollar_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    await update.effective_message.reply_chat_action(ChatAction.TYPING)
    try:
        data = await services.usd_uzs()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Rate lookup failed: %s", exc)
        await update.effective_message.reply_text(f"Rate lookup failed: {ui.esc(exc)}", parse_mode=ParseMode.HTML)
        return
    await update.effective_message.reply_text(ui.dollar_card(data), parse_mode=ParseMode.HTML)


async def student_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    await update.effective_message.reply_text(
        _dashboard_text(_uid(update)),
        parse_mode=ParseMode.HTML,
        reply_markup=ui.academic_keyboard(),
    )


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = _uid(update)
    raw = " ".join(context.args).strip()
    if not raw:
        await update.effective_message.reply_text(
            ui.profile_card(storage.academic_profile(user_id)),
            parse_mode=ParseMode.HTML,
            reply_markup=ui.academic_keyboard(),
        )
        return
    if raw.lower() in {"clear", "reset"}:
        storage.set_academic_profile(user_id, name="", group="", faculty="", student_id="", semester="")
        await update.effective_message.reply_text("Profile cleared.")
        return

    parts = [part.strip() for part in raw.split("|")]
    if len(parts) < 3:
        await update.effective_message.reply_text(
            "Usage: /profile Full Name | Group | Faculty | Student ID | Semester\n"
            "Only the first three fields are required."
        )
        return
    fields = {}
    for key, value in zip(("name", "group", "faculty", "student_id", "semester"), parts):
        if value:
            fields[key] = value[:120]
    storage.set_academic_profile(user_id, **fields)
    await update.effective_message.reply_text(
        ui.profile_card(storage.academic_profile(user_id)),
        parse_mode=ParseMode.HTML,
        reply_markup=ui.academic_keyboard(),
    )


async def subjects_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    page = _parse_int(" ".join(context.args)) or 1
    text, keyboard = _subjects_view(_uid(update), page)
    await update.effective_message.reply_text(
        text, parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


async def subject_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    code = " ".join(context.args).strip()
    if not code:
        await update.effective_message.reply_text("Usage: /subject <code>  e.g. /subject CS101")
        return
    text, keyboard = _subject_view(_uid(update), code)
    if not text:
        await update.effective_message.reply_text(
            f"Subject {ui.esc(code)} not found. Open /catalog to see available subjects.",
            parse_mode=ParseMode.HTML,
        )
        return
    await update.effective_message.reply_text(
        text, parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


async def catalog_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    page = _parse_int(" ".join(context.args)) or 1
    course = str(storage.academic_profile(_uid(update)).get("course_year") or "")
    text, keyboard = _catalog_view(page, course)
    await update.effective_message.reply_text(
        text, parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


async def enroll_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    code = normalize_code(" ".join(context.args))
    if not code:
        await update.effective_message.reply_text("Usage: /enroll <code>  e.g. /enroll CS101")
        return
    subject = catalog.get(code)
    if not subject:
        await update.effective_message.reply_text(
            f"Subject {ui.esc(code)} not found. Open /catalog to see available subjects.",
            parse_mode=ParseMode.HTML,
        )
        return
    user_id = _uid(update)
    added = storage.enroll_subject(user_id, code)
    text, keyboard = _subject_view(user_id, code)
    prefix = "Enrolled in" if added else "Already enrolled in"
    await update.effective_message.reply_text(
        f"{prefix} <b>{ui.esc(code)}</b>.\n\n{text}",
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def unenroll_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    code = normalize_code(" ".join(context.args))
    if not code:
        await update.effective_message.reply_text("Usage: /unenroll <code>")
        return
    user_id = _uid(update)
    storage.unenroll_subject(user_id, code)
    await update.effective_message.reply_text(
        f"Removed <b>{ui.esc(code)}</b> from your subjects and deleted its saved scores.",
        parse_mode=ParseMode.HTML,
        reply_markup=ui.academic_keyboard(),
    )


async def grade_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = " ".join(context.args).strip()
    if not raw:
        await update.effective_message.reply_text(
            "Usage: /grade CS101 midterm=24, final=35\n"
            "Component names can be short, e.g. midterm=24."
        )
        return
    parts = raw.split(None, 1)
    code = normalize_code(parts[0])
    rest = parts[1].strip() if len(parts) > 1 else ""
    subject = catalog.get(code)
    if not subject:
        await update.effective_message.reply_text(
            f"Subject {ui.esc(code)} not found. Open /catalog first.",
            parse_mode=ParseMode.HTML,
        )
        return
    if not rest:
        await update.effective_message.reply_text(
            "Add scores after the code, e.g. /grade CS101 midterm=24, final=35"
        )
        return

    user_id = _uid(update)
    if code not in storage.enrolled_subjects(user_id):
        storage.enroll_subject(user_id, code)
    applied, errors = _apply_score_text(user_id, subject, rest)
    lines = []
    if applied:
        lines.append("Saved: " + "; ".join(applied))
    if errors:
        lines.append("Problems:\n" + "\n".join(f"• {error}" for error in errors))
    text, keyboard = _subject_view(user_id, code)
    lines.append("")
    lines.append(text or "")
    await update.effective_message.reply_text(
        "\n".join(lines).strip(),
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def target_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    parts = " ".join(context.args).split()
    if len(parts) < 2:
        await update.effective_message.reply_text(
            "Usage: /target <code> <grade or points>  e.g. /target CS101 A+\n"
            "Examples: /target CS101 75  or  /target CS101 clear"
        )
        return
    code = normalize_code(parts[0])
    grade = parts[1].strip().upper()
    subject = catalog.get(code)
    if not subject:
        await update.effective_message.reply_text(f"Subject {ui.esc(code)} not found.", parse_mode=ParseMode.HTML)
        return
    if code not in storage.enrolled_subjects(_uid(update)):
        storage.enroll_subject(_uid(update), code)

    numeric_goal: Optional[float] = None
    try:
        numeric_goal = float(grade)
    except ValueError:
        numeric_goal = None

    if grade in {"CLEAR", "NONE", "RESET"}:
        storage.set_subject_target(_uid(update), code, None)
    elif numeric_goal is not None:
        if not 0 <= numeric_goal <= 100:
            await update.effective_message.reply_text("Point goal must be between 0 and 100.")
            return
        storage.set_subject_target(_uid(update), code, f"{numeric_goal:g}")
    elif grade_threshold(grade, [(item["grade"], float(item["min"])) for item in subject.get("scale", [])]) is None:
        await update.effective_message.reply_text(
            "Unknown target. Use a grade (" + ", ".join(GRADE_ORDER) + ") or 0–100 points."
        )
        return
    else:
        storage.set_subject_target(_uid(update), code, grade)
    text, keyboard = _subject_view(_uid(update), code)
    await update.effective_message.reply_text(
        text or "", parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


async def syllabus_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    code = normalize_code(" ".join(context.args))
    if not code:
        await update.effective_message.reply_text("Usage: /syllabus <code>")
        return
    subject = catalog.get(code)
    if not subject:
        await update.effective_message.reply_text(f"Subject {ui.esc(code)} not found.", parse_mode=ParseMode.HTML)
        return
    await update.effective_message.reply_text(
        ui.syllabus_card(subject),
        parse_mode=ParseMode.HTML,
        reply_markup=ui.subject_keyboard(code, code in storage.enrolled_subjects(_uid(update))),
    )


async def gpa_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    await update.effective_message.reply_text(
        _gpa_view(_uid(update)),
        parse_mode=ParseMode.HTML,
        reply_markup=ui.academic_keyboard(),
    )


async def scan_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not ai.enabled:
        await update.effective_message.reply_text(
            "Photo scanning needs AI. Add AI_API_KEY (or a local AI endpoint) to .env, "
            "then restart the bot.\n\n"
            "You can still enter scores with /grade or the ✏️ button."
        )
        return
    if not storage.enrolled_subjects(_uid(update)):
        await update.effective_message.reply_text(
            "Enroll in at least one subject first: /catalog"
        )
        return
    context.user_data["awaiting_scan"] = True
    await update.effective_message.reply_text(
        "📷 Send a clear photo of your grade sheet (all subjects or one subject).\n"
        "I'll read the scores and show them for confirmation before saving.\n\n"
        "Use /cancel to stop."
    )


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("awaiting_score", None)
    context.user_data.pop("awaiting_target", None)
    context.user_data.pop("awaiting_scan", None)
    context.user_data.pop("awaiting_syllabus", None)
    context.user_data.pop("pending_scan", None)
    await update.effective_message.reply_text("Cancelled.")


async def addsubject_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not security.is_owner(_uid(update)):
        await update.effective_message.reply_text("This command is for the bot owner only.")
        return
    raw = " ".join(context.args).strip()
    if not raw:
        await update.effective_message.reply_text(
            "Usage:\n"
            "<code>/addsubject CS101 | Introduction to Programming | 6 | 60 | "
            "Attendance:10, Assignments:20, Midterm:30, Final:40</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    try:
        subject = catalog.upsert(parse_subject_spec(raw))
    except ValueError as exc:
        await update.effective_message.reply_text(f"Could not add subject: {exc}")
        return
    await update.effective_message.reply_text(
        f"✅ Saved <b>{ui.esc(subject['code'])} — {ui.esc(subject['name'])}</b> "
        f"({subject['credits']:g} credits, {len(subject['components'])} components).\n"
        "Students can now enroll with /catalog.",
        parse_mode=ParseMode.HTML,
    )


async def delsubject_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not security.is_owner(_uid(update)):
        await update.effective_message.reply_text("This command is for the bot owner only.")
        return
    code = normalize_code(" ".join(context.args))
    if not code:
        await update.effective_message.reply_text("Usage: /delsubject <code>")
        return
    if catalog.delete(code):
        await update.effective_message.reply_text(f"Deleted subject {ui.esc(code)}.", parse_mode=ParseMode.HTML)
    else:
        await update.effective_message.reply_text(f"Subject {ui.esc(code)} not found.", parse_mode=ParseMode.HTML)


async def importsyllabus_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not security.is_owner(_uid(update)):
        await update.effective_message.reply_text("This command is for the bot owner only.")
        return
    context.user_data["awaiting_syllabus"] = True
    await update.effective_message.reply_text(
        "📄 Send a syllabus JSON file now.\n\n"
        'Format: {"subjects": [{"code": "CS101", "name": "...", "credits": 6, '
        '"passing_score": 60, "components": [{"name": "Midterm", "weight": 30}, ...]}]}\n\n'
        "Use /cancel to stop."
    )


async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    if not security.is_owner(_uid(update)):
        await update.effective_message.reply_text("This command is for the bot owner only.")
        return
    stamp = datetime.now(LOCAL_TZ).strftime("%Y%m%d_%H%M%S")
    archive = BACKUP_DIR / f"assistant_{stamp}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for item in DATA_DIR.iterdir():
            if item.name == "backups":
                continue
            tar.add(item, arcname=item.name)
    await update.effective_message.reply_text(
        f"Backup ready: {archive.name} ({archive.stat().st_size // 1024} KB)"
    )


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    await update.effective_message.reply_text("Unknown command. Try /help.", reply_markup=ui.menu_keyboard())


# ---------------------------------------------------------------------------
# Callback queries
# ---------------------------------------------------------------------------

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    data = query.data or ""
    action, *parts = data.split(":")
    user_id = _uid(update)

    # Onboarding callbacks
    if action == "ob":
        sub = parts[0] if parts else ""
        if sub == "checksub":
            ok = await _check_channel_subscription(context, user_id)
            if not ok:
                await query.answer("Subscription not detected yet. Please subscribe and try again.", show_alert=True)
                return
            storage.set_academic_profile(user_id, channel_verified=True)
            context.user_data["ob_step"] = "course"
            keyboard = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("1st year", callback_data="ob:course:1"),
                        InlineKeyboardButton("2nd year", callback_data="ob:course:2"),
                    ],
                    [
                        InlineKeyboardButton("3rd year", callback_data="ob:course:3"),
                        InlineKeyboardButton("4th year", callback_data="ob:course:4"),
                    ],
                ]
            )
            await query.edit_message_text("✅ Subscription verified!\n\nWhich course/year are you in?", reply_markup=keyboard)
            return
        if sub == "course":
            course_year = parts[1] if len(parts) > 1 else "1"
            if course_year not in {"1", "2", "3", "4"}:
                course_year = "1"
            storage.set_academic_profile(user_id, course_year=course_year, onboarded=True)
            context.user_data.pop("ob_step", None)
            subjects = _subjects_for_course(course_year)
            if subjects:
                await query.edit_message_text(
                    f"✅ You're all set!\n\n<b>Course {ui.esc(course_year)} subjects:</b>\n"
                    "Select a subject to view your grades and recommendations.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=_course_subjects_keyboard(course_year),
                )
            else:
                await query.edit_message_text(
                    "✅ You're all set! No subjects found for your course yet.\n"
                    "Use /catalog or ask the admin to add subjects.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=ui.menu_keyboard(),
                )
            return

    if action == "menu":
        target = parts[0] if parts else "home"
        if target == "academic":
            text = _dashboard_text(user_id)
            keyboard = ui.academic_keyboard()
        elif target == "subjects":
            text, keyboard = _subjects_view(user_id, 1)
        elif target == "catalog":
            course = str(storage.academic_profile(user_id).get("course_year") or "")
            text, keyboard = _catalog_view(1, course)
        elif target == "gpa":
            text = _gpa_view(user_id)
            keyboard = ui.academic_keyboard()
        elif target == "profile":
            text = ui.profile_card(storage.academic_profile(user_id))
            keyboard = ui.academic_keyboard()
        elif target == "scan":
            if not ai.enabled:
                text = (
                    "Photo scanning needs AI. Add AI_API_KEY (or a local AI endpoint) "
                    "to .env, then restart the bot.\n\n"
                    "You can still enter scores with /grade or the ✏️ button."
                )
            elif not storage.enrolled_subjects(user_id):
                text = "Enroll in at least one subject first: /catalog"
            else:
                context.user_data["awaiting_scan"] = True
                text = (
                    "📷 Send a clear photo of your grade sheet.\n"
                    "I'll read the scores and show them for confirmation before saving.\n\n"
                    "Use /cancel to stop."
                )
            keyboard = ui.academic_keyboard()
        elif target == "notes":
            text, keyboard = _notes_card(user_id, 1)
        elif target == "reminders":
            text, keyboard = _reminders_card(user_id, 1)
        elif target == "files":
            text, keyboard = _files_card(user_id, 1)
        elif target == "weather":
            try:
                text = ui.weather_card(await services.weather(DEFAULT_CITY))
            except Exception as exc:  # noqa: BLE001
                text = f"Weather lookup failed: {ui.esc(exc)}"
            keyboard = ui.menu_keyboard()
        elif target == "dollar":
            try:
                text = ui.dollar_card(await services.usd_uzs())
            except Exception as exc:  # noqa: BLE001
                text = f"Rate lookup failed: {ui.esc(exc)}"
            keyboard = ui.menu_keyboard()
        elif target == "ai":
            text = "Ask with /ai &lt;question&gt;. Auto-replies: /aion."
            keyboard = ui.menu_keyboard()
        else:
            text = "<b>University assistant</b>\n\nChoose a section:"
            keyboard = ui.menu_keyboard()
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action in {"notes", "reminders", "files", "subjects", "catalog"}:
        page = _parse_int(parts[0]) if parts else 1
        page = page or 1
        if action == "notes":
            text, keyboard = _notes_card(user_id, page)
        elif action == "reminders":
            text, keyboard = _reminders_card(user_id, page)
        elif action == "files":
            text, keyboard = _files_card(user_id, page)
        elif action == "subjects":
            text, keyboard = _subjects_view(user_id, page)
        else:
            course = str(storage.academic_profile(user_id).get("course_year") or "")
            text, keyboard = _catalog_view(page, course)
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action == "subj":
        code = normalize_code(parts[0] if parts else "")
        text, keyboard = _subject_view(user_id, code)
        if not text:
            await query.answer("Subject not found.", show_alert=True)
            return
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action == "score":
        code = normalize_code(parts[0] if parts else "")
        subject = catalog.get(code)
        if not subject:
            await query.answer("Subject not found.", show_alert=True)
            return
        context.user_data["awaiting_score"] = code
        components = ", ".join(
            f"{comp['name']} (max {float(comp['weight']):g})"
            for comp in subject["components"]
        )
        await query.edit_message_text(
            f"✏️ <b>{ui.esc(code)} — enter scores</b>\n\n"
            "Send one or more scores in this format:\n"
            "<code>midterm=24, final=35</code>\n\n"
            f"<b>Components:</b> {ui.esc(components)}\n\n"
            "Use /cancel to stop.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Back", callback_data=f"subj:{code}")]]
            ),
        )
        return

    if action == "targetpts":
        code = normalize_code(parts[0] if parts else "")
        if not catalog.get(code):
            await query.answer("Subject not found.", show_alert=True)
            return
        context.user_data["awaiting_target"] = code
        await query.edit_message_text(
            f"✏️ <b>{ui.esc(code)}</b> — send the target score in points (0–100), e.g. <code>75</code>.\n"
            "Use /cancel to stop.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Back", callback_data=f"subj:{code}")]]
            ),
        )
        return

    if action == "targetmenu":
        code = normalize_code(parts[0] if parts else "")
        if not catalog.get(code):
            await query.answer("Subject not found.", show_alert=True)
            return
        await query.edit_message_text(
            f"🎯 Choose a target for <b>{ui.esc(code)}</b>.\n"
            "The bot will show how many points you still need and your chances.\n"
            "Use <b>✏️ Custom points</b> to set any score goal, e.g. 75.",
            parse_mode=ParseMode.HTML,
            reply_markup=ui.target_keyboard(code),
        )
        return

    if action == "tgt":
        code = normalize_code(parts[0] if parts else "")
        grade = parts[1].strip().upper() if len(parts) > 1 else ""
        if not catalog.get(code):
            await query.answer("Subject not found.", show_alert=True)
            return
        if code not in storage.enrolled_subjects(user_id):
            storage.enroll_subject(user_id, code)
        storage.set_subject_target(user_id, code, None if grade == "NONE" else grade)
        text, keyboard = _subject_view(user_id, code)
        if text:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return

    if action in {"enroll", "unenroll"}:
        code = normalize_code(parts[0] if parts else "")
        if not catalog.get(code):
            await query.answer("Subject not found.", show_alert=True)
            return
        if action == "enroll":
            storage.enroll_subject(user_id, code)
            text, keyboard = _subject_view(user_id, code)
            if text:
                await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        else:
            storage.unenroll_subject(user_id, code)
            await query.edit_message_text(
                f"Removed <b>{ui.esc(code)}</b> and its saved scores.",
                parse_mode=ParseMode.HTML,
                reply_markup=ui.academic_keyboard(),
            )
        return

    if action == "syllabus":
        code = normalize_code(parts[0] if parts else "")
        subject = catalog.get(code)
        if not subject:
            await query.answer("Subject not found.", show_alert=True)
            return
        await query.edit_message_text(
            ui.syllabus_card(subject),
            parse_mode=ParseMode.HTML,
            reply_markup=ui.subject_keyboard(code, code in storage.enrolled_subjects(user_id)),
        )
        return

    if action == "scanok":
        pending = context.user_data.pop("pending_scan", None)
        context.user_data.pop("awaiting_scan", None)
        if not pending:
            await query.edit_message_text("Nothing to save. Send a new photo with /scan.")
            return
        applied = _apply_scan(user_id, pending.get("results", []))
        await query.edit_message_text(
            f"✅ Saved <b>{applied}</b> score(s).\n\nUse /subjects to review.",
            parse_mode=ParseMode.HTML,
            reply_markup=ui.academic_keyboard(),
        )
        return

    if action == "scancancel":
        context.user_data.pop("pending_scan", None)
        context.user_data.pop("awaiting_scan", None)
        await query.edit_message_text("Cancelled. Nothing was saved.")
        return

    if action == "ok":
        if not parts or parts[0] == "cancel":
            await query.edit_message_text("Cancelled.")
            return
        operation = parts[0]
        if len(parts) < 3:
            return
        try:
            target_user = int(parts[1])
            target_id = int(parts[2])
        except ValueError:
            return
        if target_user != user_id:
            await query.answer("This action isn't yours.", show_alert=True)
            return
        if operation == "delnote":
            done = storage.delete_note(user_id, target_id)
            message = f"Note #{target_id} deleted." if done else "Not found."
        elif operation == "cancelrem":
            done = storage.cancel_reminder(user_id, target_id)
            message = f"Reminder #{target_id} cancelled." if done else "Not found."
        elif operation == "delfile":
            meta = storage.delete_file(user_id, target_id)
            if meta:
                path = Path(meta.get("path", ""))
                if path.is_file():
                    path.unlink(missing_ok=True)
                message = f"File #{target_id} deleted."
            else:
                message = "Not found."
        else:
            message = "Unknown action."
        await query.edit_message_text(message)
        return

    await query.answer("Unknown button.", show_alert=True)


# ---------------------------------------------------------------------------
# Message handlers
# ---------------------------------------------------------------------------

async def _handle_syllabus_document(
    update: Update, context: ContextTypes.DEFAULT_TYPE, message: Any
) -> None:
    user_id = _uid(update)
    document = message.document
    filename = (document.file_name or "").lower()
    if not filename.endswith(".json"):
        await message.reply_text(
            "Please send a <b>.json</b> syllabus file. Use /cancel to stop.",
            parse_mode=ParseMode.HTML,
        )
        return

    context.user_data.pop("awaiting_syllabus", None)
    try:
        telegram_file = await document.get_file()
        raw = await telegram_file.download_as_bytearray()
        payload = json.loads(bytes(raw).decode("utf-8"))
        count = catalog.import_payload(payload)
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        await message.reply_text(
            f"Could not import that file: {ui.esc(exc)}\n"
            "Check the JSON format and try /importsyllabus again.",
            parse_mode=ParseMode.HTML,
        )
        return
    except Exception as exc:  # noqa: BLE001
        logger.exception("Syllabus import failed")
        await message.reply_text(f"Syllabus import failed: {ui.esc(exc)}", parse_mode=ParseMode.HTML)
        return

    await message.reply_text(
        f"✅ Imported <b>{count}</b> subject(s).\n"
        f"Catalog now has <b>{len(catalog.list())}</b> subjects. Students can enroll with /catalog.",
        parse_mode=ParseMode.HTML,
    )


async def _handle_scan_photo(
    update: Update, context: ContextTypes.DEFAULT_TYPE, message: Any
) -> None:
    user_id = _uid(update)
    context.user_data.pop("awaiting_scan", None)
    photo = message.photo[-1]
    try:
        telegram_file = await photo.get_file()
        raw = await telegram_file.download_as_bytearray()
        payload = await ai.parse_grades_image(
            bytes(raw), "image/jpeg", _known_subjects_hint(user_id)
        )
        results, errors = _normalize_scan(user_id, payload)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Grade scan failed: %s", exc)
        await message.reply_text(
            f"I couldn't read that photo: {ui.esc(exc)}\n\n"
            "Enter scores manually with /grade or the ✏️ button.",
            parse_mode=ParseMode.HTML,
        )
        return

    if not results:
        detail = ("\n" + "\n".join(f"• {error}" for error in errors)) if errors else ""
        await message.reply_text(
            "I couldn't match any scores from that photo." + detail + "\n\n"
            "Try a clearer photo, or enter scores with /grade.",
            parse_mode=ParseMode.HTML,
        )
        return

    context.user_data["pending_scan"] = {"results": results}
    text = ui.scan_preview_card(results)
    if errors:
        text += "\n\n⚠️ " + "\n".join(f"• {ui.esc(error)}" for error in errors)
    await message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=ui.scan_confirm_keyboard(),
    )


async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return

    if context.user_data.get("awaiting_syllabus") and security.is_owner(_uid(update)):
        if message.document:
            await _handle_syllabus_document(update, context, message)
        else:
            await message.reply_text("Send the syllabus as a .json document.")
        return

    if context.user_data.get("awaiting_scan"):
        if message.photo:
            await _handle_scan_photo(update, context, message)
        else:
            await message.reply_text("Send a photo of your grade sheet, or use /cancel.")
        return

    extracted = _extract_media(message)
    if not extracted:
        return

    media_type, file_object, original_name = extracted
    user_id = _uid(update)
    user_dir = DATA_DIR / "files" / str(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    filename = _safe_filename(original_name)
    destination = user_dir / filename

    try:
        await message.reply_chat_action(ChatAction.UPLOAD_DOCUMENT)
        await file_object.download_to_drive(destination)
        meta = storage.add_file(
            user_id,
            original_name,
            filename,
            media_type,
            destination.stat().st_size,
            (message.caption or "")[:1000],
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Could not save media")
        await message.reply_text(f"Sorry, I couldn't save that file: {ui.esc(exc)}", parse_mode=ParseMode.HTML)
        return

    await message.reply_text(
        f"Saved as file #{meta['id']} ({media_type}).\n"
        f"/files to list • /file {meta['id']} to get it back."
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.text:
        return
    text = message.text.strip()
    if not text:
        return
    user_id = _uid(update)

    # Onboarding flow
    ob_step = context.user_data.get("ob_step")
    if not storage.is_onboarded(user_id) and ob_step in {"name", "student_id"}:
        if ob_step == "name":
            parts = text.split(None, 1)
            first = parts[0].strip()[:60]
            last = parts[1].strip()[:60] if len(parts) > 1 else ""
            if len(first) < 2:
                await message.reply_text("Please enter your real first and last name.")
                return
            storage.set_academic_profile(
                user_id,
                first_name=first,
                last_name=last,
                name=f"{first} {last}".strip(),
            )
            context.user_data["ob_step"] = "student_id"
            await _send_onboarding_prompt(update, context, "student_id")
            return
        if ob_step == "student_id":
            student_id = re.sub(r"\s+", "", text).upper()[:40]
            if not re.fullmatch(r"[A-Z0-9\-_/]{3,40}", student_id):
                await message.reply_text(
                    "Please enter a valid Student ID (letters/numbers, at least 3 characters)."
                )
                return
            storage.set_academic_profile(user_id, student_id=student_id)
            if REQUIRED_CHANNEL:
                context.user_data["ob_step"] = "channel"
                await _send_onboarding_prompt(update, context, "channel")
            else:
                context.user_data["ob_step"] = "course"
                await _send_onboarding_prompt(update, context, "course")
            return

    if context.user_data.get("awaiting_target"):
        code = normalize_code(context.user_data.pop("awaiting_target"))
        subject = catalog.get(code)
        if not subject:
            await message.reply_text("That subject no longer exists. Open /catalog.")
            return
        try:
            goal = float(text.replace("%", "").strip())
        except ValueError:
            await message.reply_text("Send a number between 0 and 100, e.g. 75.")
            context.user_data["awaiting_target"] = code
            return
        if not 0 <= goal <= 100:
            await message.reply_text("The target must be between 0 and 100 points.")
            context.user_data["awaiting_target"] = code
            return
        storage.set_subject_target(user_id, code, f"{goal:g}")
        card, keyboard = _subject_view(user_id, code)
        await message.reply_text(
            f"🎯 Target set to <b>{goal:g} points</b>.\n\n{card or ''}",
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return

    if context.user_data.get("awaiting_score"):
        code = normalize_code(context.user_data.pop("awaiting_score"))
        subject = catalog.get(code)
        if not subject:
            await message.reply_text("That subject no longer exists. Open /catalog.")
            return
        if code not in storage.enrolled_subjects(user_id):
            storage.enroll_subject(user_id, code)
        applied, errors = _apply_score_text(user_id, subject, text)
        lines = []
        if applied:
            lines.append("✅ Saved: " + "; ".join(applied))
        if errors:
            lines.append("⚠️ Problems:\n" + "\n".join(f"• {error}" for error in errors))
        card, keyboard = _subject_view(user_id, code)
        if card:
            lines.append("")
            lines.append(card)
        await message.reply_text(
            "\n".join(lines).strip() or "No scores were saved.",
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return

    if context.user_data.get("awaiting_syllabus"):
        await message.reply_text("Send the syllabus as a .json document, or use /cancel.")
        return

    if storage.is_ai_enabled(user_id):
        await _reply_ai(update, text[:4000])
    else:
        await message.reply_text(
            f"You said: {ui.esc(_clip(text, 1000))}\n\n"
            "Use /ai <question> for AI replies, or /aion to enable AI for all messages.",
            parse_mode=ParseMode.HTML,
        )


# ---------------------------------------------------------------------------
# Jobs and lifecycle
# ---------------------------------------------------------------------------

async def reminder_callback(context: ContextTypes.DEFAULT_TYPE) -> None:
    job = context.job
    if not job or not job.data:
        return
    data = job.data
    user_id = int(data["user_id"])
    reminder_id = int(data["reminder_id"])
    reminder = storage.get_reminder(user_id, reminder_id)
    if not reminder or reminder.get("status") != "pending":
        return

    text = data.get("text") or reminder.get("text", "")
    await context.bot.send_message(
        chat_id=int(data["chat_id"]),
        text=f"⏰ Reminder #{reminder_id}: {text}",
    )

    interval = reminder.get("interval_seconds")
    if interval and context.job_queue:
        next_due = datetime.now(timezone.utc) + timedelta(seconds=int(interval))
        storage.reschedule_reminder(user_id, reminder_id, next_due)
        updated = storage.get_reminder(user_id, reminder_id)
        if updated:
            _schedule_reminder(context, user_id, int(data["chat_id"]), updated, next_due)
    else:
        storage.complete_reminder(user_id, reminder_id)


async def restore_reminders(application: Application) -> None:
    job_queue = application.job_queue
    if job_queue is None:
        logger.warning("Job queue unavailable; existing reminders won't be restored.")
        return

    now = datetime.now(timezone.utc)
    restored = 0
    for user_id, reminder in storage.pending_reminders():
        try:
            due = datetime.fromisoformat(reminder["due_at"])
        except (KeyError, TypeError, ValueError):
            continue
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        when = due if due > now else now + timedelta(seconds=1)
        reminder_id = int(reminder["id"])
        job_queue.run_once(
            reminder_callback,
            when=when,
            data={
                "user_id": user_id,
                "chat_id": int(reminder.get("chat_id", user_id)),
                "reminder_id": reminder_id,
                "text": reminder.get("text", ""),
            },
            name=f"reminder:{user_id}:{reminder_id}",
        )
        restored += 1
    if restored:
        logger.info("Restored %d pending reminder(s).", restored)


async def shutdown_services(application: Application) -> None:
    del application
    await services.close()
    await moodle.close()


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    del update
    error = context.error
    if isinstance(error, Conflict):
        logger.error(
            "This bot token is already being used by another process. "
            "Stop the old bot (or remove its webhook) before running this one."
        )
        return
    if isinstance(error, BaseException):
        logger.error(
            "Unhandled error while processing an update",
            exc_info=(type(error), error, error.__traceback__),
        )
    else:
        logger.error("Unhandled error while processing an update: %s", error)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    application: Application = (
        ApplicationBuilder()
        .token(TOKEN)
        .job_queue(JobQueue())
        .post_init(restore_reminders)
        .post_shutdown(shutdown_services)
        .build()
    )

    commands = [
        (["start"], start_command),
        (["help"], help_command),
        (["menu"], menu_command),
        (["status"], status_command),
        (["health"], health_command),
        (["echo"], echo_command),
        (["note"], note_command),
        (["notes"], notes_command),
        (["editnote"], editnote_command),
        (["findnote"], findnote_command),
        (["delnote", "deletenote"], delnote_command),
        (["remind", "reminder"], remind_command),
        (["repeat"], repeat_command),
        (["reminders"], reminders_command),
        (["cancelrem", "remindcancel"], cancelrem_command),
        (["files"], files_command),
        (["file"], file_command),
        (["delfile"], delfile_command),
        (["ai", "ask"], ai_command),
        (["aion"], aion_command),
        (["aioff"], aioff_command),
        (["clearai"], clearai_command),
        (["weather"], weather_command),
        (["dollar"], dollar_command),
        (["student", "academic"], student_command),
        (["profile"], profile_command),
        (["subjects"], subjects_command),
        (["subject"], subject_command),
        (["catalog"], catalog_command),
        (["enroll"], enroll_command),
        (["unenroll"], unenroll_command),
        (["grade", "score"], grade_command),
        (["target"], target_command),
        (["syllabus"], syllabus_command),
        (["gpa"], gpa_command),
        (["scan"], scan_command),
        (["cancel"], cancel_command),
        (["addsubject"], addsubject_command),
        (["delsubject"], delsubject_command),
        (["importsyllabus"], importsyllabus_command),
        (["backup"], backup_command),
    ]
    for names, handler in commands:
        application.add_handler(CommandHandler(names, guarded(handler)))

    application.add_handler(CallbackQueryHandler(guarded(callback_handler)))

    media_filter = (
        filters.Document.ALL
        | filters.PHOTO
        | filters.VIDEO
        | filters.AUDIO
        | filters.VOICE
        | filters.VIDEO_NOTE
        | filters.Sticker.ALL
    )
    application.add_handler(MessageHandler(media_filter & ~filters.COMMAND, guarded(handle_media)))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, guarded(handle_text)))
    application.add_handler(MessageHandler(filters.COMMAND, guarded(unknown_command)))
    application.add_error_handler(on_error)

    logger.info(
        "Starting university assistant (timezone=%s, data=%s, allowed=%s)",
        TIMEZONE_NAME,
        DATA_DIR,
        len(ALLOWED_IDS) or "all",
    )
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
