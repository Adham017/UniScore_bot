from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm_code(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9._\-]+", "", str(value or "")).upper()


def _new_user() -> Dict[str, Any]:
    return {
        "notes": [],
        "reminders": [],
        "files": [],
        "ai_enabled": False,
        "academics": {"profile": {}, "enrolled": [], "subjects": {}},
        "next": {"note": 1, "reminder": 1, "file": 1},
    }


class Storage:
    """Small JSON-backed store for notes, reminders, files and user settings."""

    def __init__(self, path: Path, files_dir: Path) -> None:
        self.path = path
        self.files_dir = files_dir
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self.data: Dict[str, Any] = {"users": {}}
        self.load()

    def load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        self.data = loaded
                    else:
                        logger.warning("Storage file was not a JSON object; starting empty.")
                except (OSError, json.JSONDecodeError) as exc:
                    logger.warning("Could not read storage file (%s); starting empty.", exc)
            self._normalize()

    def _normalize(self) -> None:
        users = self.data.setdefault("users", {})
        if not isinstance(users, dict):
            users = {}
            self.data["users"] = users
        for key, user in list(users.items()):
            if not isinstance(user, dict):
                users[key] = _new_user()
                continue
            for field in ("notes", "reminders", "files"):
                if not isinstance(user.get(field), list):
                    user[field] = []
            if not isinstance(user.get("ai_enabled"), bool):
                user["ai_enabled"] = False

            academics = user.get("academics")
            if not isinstance(academics, dict):
                academics = {}
                user["academics"] = academics
            if not isinstance(academics.get("profile"), dict):
                academics["profile"] = {}
            profile = academics["profile"]
            for key in ("first_name", "last_name", "student_id", "course_year"):
                if key in profile and profile[key] is not None:
                    profile[key] = str(profile[key]).strip()
            if not isinstance(profile.get("onboarded"), bool):
                profile["onboarded"] = bool(
                    profile.get("student_id") and (profile.get("first_name") or profile.get("name"))
                )
            if not isinstance(profile.get("channel_verified"), bool):
                profile["channel_verified"] = False
            if not isinstance(academics.get("enrolled"), list):
                academics["enrolled"] = []
            academics["enrolled"] = list(
                dict.fromkeys(
                    _norm_code(code) for code in academics["enrolled"] if _norm_code(code)
                )
            )
            subjects = academics.get("subjects")
            if not isinstance(subjects, dict):
                subjects = {}
                academics["subjects"] = subjects
            for code, state in list(subjects.items()):
                if not isinstance(state, dict):
                    subjects[code] = {"scores": {}, "target": None}
                    continue
                if not isinstance(state.get("scores"), dict):
                    state["scores"] = {}
                target = state.get("target")
                state["target"] = str(target).strip().upper() if target else None

            next_ids = user.get("next")
            if not isinstance(next_ids, dict):
                next_ids = {}
                user["next"] = next_ids
            for kind in ("note", "reminder", "file"):
                value = next_ids.get(kind, 1)
                if not isinstance(value, int) or value < 1:
                    next_ids[kind] = 1

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self.path)

    def user(self, telegram_id: int) -> Dict[str, Any]:
        key = str(int(telegram_id))
        with self._lock:
            existing = self.data["users"].get(key)
            if not isinstance(existing, dict):
                existing = _new_user()
                self.data["users"][key] = existing
            return existing

    @staticmethod
    def _take_id(user: Dict[str, Any], kind: str) -> int:
        next_ids = user["next"]
        value = int(next_ids.get(kind, 1))
        next_ids[kind] = value + 1
        return value

    # ------------------------------------------------------------------ notes

    def add_note(self, telegram_id: int, text: str) -> Dict[str, Any]:
        with self._lock:
            user = self.user(telegram_id)
            note = {"id": self._take_id(user, "note"), "text": text, "created_at": _utc_now()}
            user["notes"].append(note)
            self.save()
            return dict(note)

    def list_notes(self, telegram_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(note) for note in self.user(telegram_id)["notes"]]

    def delete_note(self, telegram_id: int, note_id: int) -> bool:
        with self._lock:
            notes = self.user(telegram_id)["notes"]
            for index, note in enumerate(notes):
                if int(note.get("id", -1)) == int(note_id):
                    notes.pop(index)
                    self.save()
                    return True
            return False

    def edit_note(self, telegram_id: int, note_id: int, text: str) -> bool:
        with self._lock:
            for note in self.user(telegram_id)["notes"]:
                if int(note.get("id", -1)) == int(note_id):
                    note["text"] = text
                    note["updated_at"] = _utc_now()
                    self.save()
                    return True
            return False

    def find_notes(self, telegram_id: int, query: str) -> List[Dict[str, Any]]:
        needle = (query or "").strip().lower()
        if not needle:
            return []
        with self._lock:
            return [
                dict(note)
                for note in self.user(telegram_id)["notes"]
                if needle in str(note.get("text", "")).lower()
            ]

    # -------------------------------------------------------------- reminders

    def add_reminder(
        self,
        telegram_id: int,
        chat_id: int,
        text: str,
        due_at: Any,
        interval_seconds: Optional[int] = None,
    ) -> Dict[str, Any]:
        if isinstance(due_at, datetime):
            due_iso = due_at.astimezone(timezone.utc).isoformat()
        else:
            due_iso = str(due_at)
        with self._lock:
            user = self.user(telegram_id)
            reminder = {
                "id": self._take_id(user, "reminder"),
                "chat_id": int(chat_id),
                "text": text,
                "due_at": due_iso,
                "created_at": _utc_now(),
                "status": "pending",
                "interval_seconds": int(interval_seconds) if interval_seconds else None,
            }
            user["reminders"].append(reminder)
            self.save()
            return dict(reminder)

    def get_reminder(self, telegram_id: int, reminder_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            for reminder in self.user(telegram_id)["reminders"]:
                if int(reminder.get("id", -1)) == int(reminder_id):
                    return dict(reminder)
            return None

    def list_reminders(self, telegram_id: int, pending_only: bool = True) -> List[Dict[str, Any]]:
        with self._lock:
            reminders = self.user(telegram_id)["reminders"]
            if pending_only:
                reminders = [r for r in reminders if r.get("status") == "pending"]
            return [dict(reminder) for reminder in reminders]

    def _set_reminder_status(self, telegram_id: int, reminder_id: int, status: str) -> bool:
        with self._lock:
            for reminder in self.user(telegram_id)["reminders"]:
                if int(reminder.get("id", -1)) == int(reminder_id):
                    reminder["status"] = status
                    self.save()
                    return True
            return False

    def cancel_reminder(self, telegram_id: int, reminder_id: int) -> bool:
        return self._set_reminder_status(telegram_id, reminder_id, "cancelled")

    def complete_reminder(self, telegram_id: int, reminder_id: int) -> bool:
        return self._set_reminder_status(telegram_id, reminder_id, "done")

    def reschedule_reminder(self, telegram_id: int, reminder_id: int, due_at: Any) -> bool:
        if isinstance(due_at, datetime):
            due_iso = due_at.astimezone(timezone.utc).isoformat()
        else:
            due_iso = str(due_at)
        with self._lock:
            for reminder in self.user(telegram_id)["reminders"]:
                if int(reminder.get("id", -1)) == int(reminder_id):
                    reminder["due_at"] = due_iso
                    reminder["status"] = "pending"
                    self.save()
                    return True
            return False

    def pending_reminders(self) -> List[tuple[int, Dict[str, Any]]]:
        with self._lock:
            result: List[tuple[int, Dict[str, Any]]] = []
            for user_key, user in self.data["users"].items():
                if not isinstance(user, dict):
                    continue
                for reminder in user.get("reminders", []):
                    if isinstance(reminder, dict) and reminder.get("status") == "pending":
                        try:
                            result.append((int(user_key), dict(reminder)))
                        except (TypeError, ValueError):
                            continue
            return result

    # ------------------------------------------------------------------ files

    def add_file(
        self,
        telegram_id: int,
        original_name: str,
        filename: str,
        media_type: str,
        size: int,
        caption: str = "",
    ) -> Dict[str, Any]:
        with self._lock:
            user = self.user(telegram_id)
            meta = {
                "id": self._take_id(user, "file"),
                "name": original_name,
                "filename": filename,
                "type": media_type,
                "size": int(size),
                "caption": caption or "",
                "created_at": _utc_now(),
            }
            user["files"].append(meta)
            self.save()
            return dict(meta)

    def list_files(self, telegram_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(meta) for meta in self.user(telegram_id)["files"]]

    def get_file(self, telegram_id: int, file_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            for meta in self.user(telegram_id)["files"]:
                if int(meta.get("id", -1)) == int(file_id):
                    result = dict(meta)
                    result["path"] = str(
                        self.files_dir / str(int(telegram_id)) / meta["filename"]
                    )
                    return result
            return None

    def delete_file(self, telegram_id: int, file_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            files = self.user(telegram_id)["files"]
            for index, meta in enumerate(files):
                if int(meta.get("id", -1)) == int(file_id):
                    removed = dict(files.pop(index))
                    removed["path"] = str(
                        self.files_dir / str(int(telegram_id)) / removed["filename"]
                    )
                    self.save()
                    return removed
            return None

    # --------------------------------------------------------------- settings

    def set_ai_enabled(self, telegram_id: int, enabled: bool) -> None:
        with self._lock:
            self.user(telegram_id)["ai_enabled"] = bool(enabled)
            self.save()

    def is_ai_enabled(self, telegram_id: int) -> bool:
        with self._lock:
            return bool(self.user(telegram_id).get("ai_enabled", False))

    # -------------------------------------------------------------- academics

    def _academics(self, telegram_id: int) -> Dict[str, Any]:
        user = self.user(telegram_id)
        academics = user.setdefault("academics", {})
        academics.setdefault("profile", {})
        academics.setdefault("enrolled", [])
        academics.setdefault("subjects", {})
        return academics

    def academic_profile(self, telegram_id: int) -> Dict[str, Any]:
        with self._lock:
            return dict(self._academics(telegram_id)["profile"])

    def set_academic_profile(self, telegram_id: int, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            profile = self._academics(telegram_id)["profile"]
            for key, value in fields.items():
                if isinstance(value, bool):
                    profile[key] = value
                    continue
                text = str(value).strip() if value is not None else ""
                if text:
                    profile[key] = text
                else:
                    profile.pop(key, None)
            profile["updated_at"] = _utc_now()
            self.save()
            return dict(profile)

    def is_onboarded(self, telegram_id: int) -> bool:
        with self._lock:
            profile = self._academics(telegram_id)["profile"]
            return bool(
                profile.get("onboarded")
                and profile.get("student_id")
                and (profile.get("first_name") or profile.get("name"))
            )

    def enrolled_subjects(self, telegram_id: int) -> List[str]:
        with self._lock:
            return list(self._academics(telegram_id)["enrolled"])

    def enroll_subject(self, telegram_id: int, code: object) -> bool:
        key = _norm_code(code)
        if not key:
            return False
        with self._lock:
            enrolled = self._academics(telegram_id)["enrolled"]
            if key in enrolled:
                return False
            enrolled.append(key)
            self.save()
            return True

    def unenroll_subject(self, telegram_id: int, code: object) -> bool:
        key = _norm_code(code)
        with self._lock:
            academics = self._academics(telegram_id)
            if key in academics["enrolled"]:
                academics["enrolled"].remove(key)
            if key in academics["subjects"]:
                academics["subjects"].pop(key, None)
            self.save()
            return True

    def _subject_state(self, telegram_id: int, code: object) -> Dict[str, Any]:
        key = _norm_code(code)
        subjects = self._academics(telegram_id)["subjects"]
        state = subjects.get(key)
        if not isinstance(state, dict):
            state = {"scores": {}, "target": None}
            subjects[key] = state
        if not isinstance(state.get("scores"), dict):
            state["scores"] = {}
        return state

    def academic_state(self, telegram_id: int, code: object) -> Dict[str, Any]:
        with self._lock:
            state = self._subject_state(telegram_id, code)
            return {
                "scores": dict(state.get("scores", {})),
                "target": state.get("target"),
                "updated_at": state.get("updated_at"),
            }

    def academic_states(self, telegram_id: int) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            subjects = self._academics(telegram_id)["subjects"]
            return {
                code: {
                    "scores": dict(state.get("scores", {})),
                    "target": state.get("target"),
                    "updated_at": state.get("updated_at"),
                }
                for code, state in subjects.items()
                if isinstance(state, dict)
            }

    def set_subject_score(
        self, telegram_id: int, code: object, component_key: str, value: float
    ) -> Dict[str, Any]:
        with self._lock:
            state = self._subject_state(telegram_id, code)
            state["scores"][str(component_key)] = float(value)
            state["updated_at"] = _utc_now()
            self.save()
            return self.academic_state(telegram_id, code)

    def clear_subject_score(self, telegram_id: int, code: object, component_key: str) -> bool:
        with self._lock:
            state = self._subject_state(telegram_id, code)
            if str(component_key) not in state["scores"]:
                return False
            state["scores"].pop(str(component_key), None)
            state["updated_at"] = _utc_now()
            self.save()
            return True

    def set_subject_target(self, telegram_id: int, code: object, target: Optional[str]) -> bool:
        with self._lock:
            state = self._subject_state(telegram_id, code)
            state["target"] = str(target).strip().upper() if target else None
            state["updated_at"] = _utc_now()
            self.save()
            return True
