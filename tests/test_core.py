from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("TELEGRAM_TOKEN", "123:TEST_TOKEN")
_TEST_DATA = tempfile.mkdtemp(prefix="telegram-assistant-tests-")
os.environ["DATA_DIR"] = _TEST_DATA

import bot  # noqa: E402
import ui  # noqa: E402
from security import Security  # noqa: E402
from storage import Storage  # noqa: E402


class ParsingTests(unittest.TestCase):
    def test_duration_seconds(self) -> None:
        self.assertEqual(bot._duration_seconds("10m"), 600)
        self.assertEqual(bot._duration_seconds("2h30m"), 9000)
        self.assertEqual(bot._duration_seconds("in 1d"), 86400)

    def test_relative_time_is_future(self) -> None:
        due = bot._parse_due_at("10m")
        self.assertGreater(due, datetime.now(timezone.utc))

    def test_greedy_split(self) -> None:
        due, text = bot._split_reminder("tomorrow 09:00 Pay bills")
        self.assertEqual(text, "Pay bills")
        self.assertIsNotNone(due)

    def test_pipe_split(self) -> None:
        due, text = bot._split_reminder("in 30m | Check oven")
        self.assertEqual(text, "Check oven")
        self.assertIsNotNone(due)

    def test_absolute_future_date(self) -> None:
        future = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
        due, text = bot._split_reminder(f"{future} Meeting")
        self.assertEqual(text, "Meeting")
        self.assertIsNotNone(due)


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="storage-tests-"))
        self.store = Storage(self.root / "storage.json", self.root / "files")

    def test_notes_lifecycle(self) -> None:
        note = self.store.add_note(1, "original")
        self.assertTrue(self.store.edit_note(1, note["id"], "updated"))
        self.assertEqual(self.store.list_notes(1)[0]["text"], "updated")
        self.assertEqual(len(self.store.find_notes(1, "upd")), 1)
        self.assertTrue(self.store.delete_note(1, note["id"]))
        self.assertEqual(self.store.list_notes(1), [])

    def test_reminders_lifecycle(self) -> None:
        due = datetime.now(timezone.utc) + timedelta(minutes=10)
        reminder = self.store.add_reminder(1, 1, "test", due, interval_seconds=3600)
        self.assertEqual(reminder["interval_seconds"], 3600)
        self.assertEqual(len(self.store.pending_reminders()), 1)
        new_due = due + timedelta(hours=1)
        self.assertTrue(self.store.reschedule_reminder(1, reminder["id"], new_due))
        self.assertTrue(self.store.cancel_reminder(1, reminder["id"]))
        self.assertEqual(len(self.store.pending_reminders()), 0)

    def test_files_lifecycle(self) -> None:
        meta = self.store.add_file(1, "a.txt", "stored.txt", "document", 12)
        self.assertEqual(len(self.store.list_files(1)), 1)
        self.assertTrue(self.store.get_file(1, meta["id"])["path"].endswith("stored.txt"))
        self.assertIsNotNone(self.store.delete_file(1, meta["id"]))
        self.assertEqual(self.store.list_files(1), [])

    def test_ai_toggle(self) -> None:
        self.assertFalse(self.store.is_ai_enabled(1))
        self.store.set_ai_enabled(1, True)
        self.assertTrue(self.store.is_ai_enabled(1))


class SecurityTests(unittest.TestCase):
    def test_allowlist(self) -> None:
        security = Security({1}, rate_limit=5, window_seconds=60)
        self.assertTrue(security.is_allowed(1))
        self.assertFalse(security.is_allowed(2))

    def test_rate_limit(self) -> None:
        security = Security({1}, rate_limit=2, window_seconds=60)
        self.assertTrue(security.check_rate(1))
        self.assertTrue(security.check_rate(1))
        self.assertFalse(security.check_rate(1))

    def test_owner(self) -> None:
        security = Security({1, 2}, owner_id=1)
        self.assertTrue(security.is_owner(1))
        self.assertFalse(security.is_owner(2))


class UITests(unittest.TestCase):
    def test_escaping(self) -> None:
        self.assertEqual(ui.esc("<b>x</b>"), "&lt;b&gt;x&lt;/b&gt;")

    def test_dollar_card(self) -> None:
        card = ui.dollar_card({"rate": 12000, "updated": "now", "provider": "test"})
        self.assertIn("12,000.00", card)
        self.assertIn("USD", card)


if __name__ == "__main__":
    unittest.main()
