from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import academics
import ui
from storage import Storage

SUBJECT = {
    "code": "CS101",
    "name": "Introduction to Programming",
    "credits": 6,
    "passing_score": 60,
    "components": [
        {"name": "Attendance", "weight": 10},
        {"name": "Assignments", "weight": 20},
        {"name": "Midterm", "weight": 30},
        {"name": "Final", "weight": 40},
    ],
}


class SubjectValidationTests(unittest.TestCase):
    def test_normalize_subject(self) -> None:
        subject = academics.normalize_subject(SUBJECT)
        self.assertEqual(subject["code"], "CS101")
        self.assertEqual(len(subject["components"]), 4)
        self.assertEqual(subject["components"][0]["key"], "attendance")

    def test_weights_must_total_100(self) -> None:
        bad = dict(SUBJECT)
        bad["components"] = [{"name": "Final", "weight": 90}]
        with self.assertRaises(ValueError):
            academics.normalize_subject(bad)

    def test_parse_subject_spec(self) -> None:
        spec = "MATH201 | Linear Algebra | 5 | 60 | Attendance:10, Midterm:30, Final:60"
        raw = academics.parse_subject_spec(spec)
        subject = academics.normalize_subject(raw)
        self.assertEqual(subject["code"], "MATH201")
        self.assertEqual(subject["credits"], 5)
        self.assertEqual([c["weight"] for c in subject["components"]], [10, 30, 60])


class CalculationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.subject = academics.normalize_subject(SUBJECT)

    def test_partial_scores(self) -> None:
        calc = academics.compute_subject(
            self.subject,
            {"scores": {"attendance": 10, "assignments": 14}},
        )
        self.assertEqual(calc["earned"], 24)
        self.assertEqual(calc["remaining_max"], 70)
        self.assertEqual(calc["attempted_max"], 30)
        self.assertEqual(calc["grade_now"], "F")
        self.assertAlmostEqual(calc["current_pct"], 24.0)
        self.assertTrue(calc["feasible_pass"])
        self.assertGreater(calc["prob_pass"], 0)
        self.assertLess(calc["prob_pass"], 1)

    def test_target_not_achievable(self) -> None:
        calc = academics.compute_subject(
            self.subject,
            {"scores": {"attendance": 5, "assignments": 10}, "target": "A+"},
        )
        self.assertFalse(calc["feasible_target"])
        self.assertEqual(calc["prob_target"], 0.0)
        self.assertEqual(calc["required_target"], 75.0)

    def test_custom_point_goal(self) -> None:
        calc = academics.compute_subject(
            self.subject,
            {"scores": {"attendance": 10, "assignments": 14}, "target": "75"},
        )
        self.assertEqual(calc["target"], "75 pts")
        self.assertEqual(calc["target_threshold"], 75.0)
        self.assertEqual(calc["required_target"], 51.0)
        self.assertTrue(calc["feasible_target"])

    def test_target_reached(self) -> None:
        calc = academics.compute_subject(
            self.subject,
            {"scores": {"attendance": 10, "assignments": 20, "midterm": 30}, "target": "D"},
        )
        self.assertTrue(calc["reached_target"])
        self.assertEqual(calc["prob_target"], 1.0)

    def test_completed_pass_and_fail(self) -> None:
        passed = academics.compute_subject(
            self.subject,
            {"scores": {"attendance": 10, "assignments": 15, "midterm": 20, "final": 25}},
        )
        self.assertEqual(passed["status"], "passed")
        self.assertEqual(passed["grade_now"], "C+")

        failed = academics.compute_subject(
            self.subject,
            {"scores": {"attendance": 5, "assignments": 10, "midterm": 15, "final": 20}},
        )
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["grade_now"], "F")

    def test_grade_boundaries(self) -> None:
        self.assertEqual(academics.grade_for(90), "A+")
        self.assertEqual(academics.grade_for(85), "A")
        self.assertEqual(academics.grade_for(59.9), "F")

    def test_gpa_summary(self) -> None:
        second = academics.normalize_subject(
            {
                "code": "MATH1",
                "name": "Math",
                "credits": 3,
                "passing_score": 60,
                "components": [{"name": "Final", "weight": 100}],
            }
        )
        summary = academics.gpa_summary(
            [self.subject, second],
            {
                "CS101": {"scores": {"attendance": 10, "assignments": 20, "midterm": 30, "final": 30}},
                "MATH1": {"scores": {"final": 75}},
            },
        )
        self.assertEqual(summary["graded_subjects"], 2)
        self.assertEqual(summary["graded_credits"], 9)
        # CS101 = 90% -> A+ (4.0), MATH1 = 75% -> B (3.0)
        self.assertAlmostEqual(summary["gpa"], (6 * 4.0 + 3 * 3.0) / 9, places=2)


class CatalogTests(unittest.TestCase):
    def test_import_upsert_delete(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="catalog-tests-"))
        catalog = academics.AcademicCatalog(root / "subjects.json")
        count = catalog.import_payload({"subjects": [SUBJECT]})
        self.assertEqual(count, 1)
        self.assertIsNotNone(catalog.get("cs101"))
        self.assertEqual(len(catalog.list()), 1)

        updated = dict(SUBJECT)
        updated["name"] = "Programming 1"
        catalog.upsert(updated)
        self.assertEqual(catalog.get("CS101")["name"], "Programming 1")
        self.assertTrue(catalog.delete("CS101"))
        self.assertEqual(catalog.list(), [])

    def test_import_rejects_bad_payload(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="catalog-tests-"))
        catalog = academics.AcademicCatalog(root / "subjects.json")
        with self.assertRaises(ValueError):
            catalog.import_payload({"subjects": []})


class AcademicStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="academic-storage-tests-"))
        self.store = Storage(root / "storage.json", root / "files")

    def test_profile_and_enrollment(self) -> None:
        profile = self.store.set_academic_profile(
            7, name="Ali", group="CS-21", faculty="Computer Science"
        )
        self.assertEqual(profile["name"], "Ali")
        self.assertEqual(self.store.academic_profile(7)["group"], "CS-21")

        self.assertTrue(self.store.enroll_subject(7, "cs101"))
        self.assertFalse(self.store.enroll_subject(7, "CS101"))
        self.assertEqual(self.store.enrolled_subjects(7), ["CS101"])

    def test_scores_and_target(self) -> None:
        self.store.enroll_subject(1, "CS101")
        self.store.set_subject_score(1, "CS101", "midterm", 24)
        state = self.store.academic_state(1, "CS101")
        self.assertEqual(state["scores"]["midterm"], 24.0)

        self.store.set_subject_target(1, "CS101", "a")
        self.assertEqual(self.store.academic_state(1, "CS101")["target"], "A")

        self.assertTrue(self.store.clear_subject_score(1, "CS101", "midterm"))
        self.assertEqual(self.store.academic_state(1, "CS101")["scores"], {})

        self.store.unenroll_subject(1, "CS101")
        self.assertEqual(self.store.enrolled_subjects(1), [])
        self.assertEqual(self.store.academic_state(1, "CS101")["scores"], {})


class AcademicUITests(unittest.TestCase):
    def test_subject_card_contains_key_facts(self) -> None:
        subject = academics.normalize_subject(SUBJECT)
        calc = academics.compute_subject(
            subject,
            {"scores": {"attendance": 10, "assignments": 14}, "target": "B"},
        )
        card = ui.subject_card(calc)
        self.assertIn("CS101", card)
        self.assertIn("24.0 / 100", card)
        self.assertIn("Target", card)
        self.assertIn("Pass probability", card)

    def test_syllabus_card(self) -> None:
        subject = academics.normalize_subject(SUBJECT)
        card = ui.syllabus_card(subject)
        self.assertIn("Attendance", card)
        self.assertIn("Grading scale", card)


if __name__ == "__main__":
    unittest.main()
