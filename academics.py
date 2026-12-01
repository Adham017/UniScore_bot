from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Default 100-point scale used by most Uzbek universities.
DEFAULT_SCALE: List[Tuple[str, float]] = [
    ("A+", 90.0),
    ("A", 85.0),
    ("B+", 80.0),
    ("B", 75.0),
    ("C+", 70.0),
    ("C", 65.0),
    ("D", 60.0),
    ("F", 0.0),
]

GPA_POINTS: Dict[str, float] = {
    "A+": 4.0,
    "A": 3.7,
    "B+": 3.3,
    "B": 3.0,
    "C+": 2.7,
    "C": 2.3,
    "D": 2.0,
    "F": 0.0,
}

GRADE_ORDER: List[str] = ["A+", "A", "B+", "B", "C+", "C", "D", "F"]

_PRIOR_RATIO = 0.60
_PRIOR_WEIGHT = 20.0
_SIGMA = 0.18


def normalize_code(value: object) -> str:
    """Normalize a subject code such as `` cs 101 `` to ``CS101``."""
    cleaned = re.sub(r"[^A-Za-z0-9._\-]+", "", str(value or ""))
    return cleaned.upper()


def slugify(value: object) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower())
    return text.strip("_") or "component"


def _to_float(value: object, default: Optional[float] = None) -> Optional[float]:
    try:
        text = str(value).strip().replace("%", "").split("/")[0].strip()
        return float(text)
    except (TypeError, ValueError):
        return default


def _scale_for(subject: Dict[str, Any]) -> List[Tuple[str, float]]:
    raw = subject.get("scale")
    if not isinstance(raw, list) or not raw:
        return list(DEFAULT_SCALE)
    parsed: List[Tuple[str, float]] = []
    for item in raw:
        if isinstance(item, dict):
            grade = str(item.get("grade") or "").strip().upper()
            minimum = _to_float(item.get("min"))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            grade = str(item[0]).strip().upper()
            minimum = _to_float(item[1])
        else:
            continue
        if grade and minimum is not None:
            parsed.append((grade, minimum))
    if not parsed:
        return list(DEFAULT_SCALE)
    return sorted(parsed, key=lambda pair: pair[1], reverse=True)


def grade_for(score: float, scale: Optional[Iterable[Tuple[str, float]]] = None) -> str:
    bands = list(scale) if scale else list(DEFAULT_SCALE)
    for grade, minimum in sorted(bands, key=lambda pair: pair[1], reverse=True):
        if score + 1e-9 >= minimum:
            return grade
    return "F"


def grade_threshold(grade: str, scale: Optional[Iterable[Tuple[str, float]]] = None) -> Optional[float]:
    wanted = str(grade or "").strip().upper()
    for name, minimum in scale or DEFAULT_SCALE:
        if name.upper() == wanted:
            return float(minimum)
    return None


def normalize_subject(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize one syllabus subject."""
    if not isinstance(raw, dict):
        raise ValueError("Each subject must be a JSON object.")

    code = normalize_code(raw.get("code") or raw.get("id"))
    if not code:
        raise ValueError("Subject code is required.")

    name = str(raw.get("name") or raw.get("title") or "").strip()
    if not name:
        raise ValueError(f"{code}: subject name is required.")

    credits = _to_float(raw.get("credits"), 0.0) or 0.0
    if credits <= 0:
        raise ValueError(f"{code}: credits must be greater than 0.")

    passing = _to_float(raw.get("passing_score"), 60.0)
    if passing is None or passing < 0 or passing > 100:
        raise ValueError(f"{code}: passing_score must be between 0 and 100.")

    components_raw = raw.get("components")
    if not isinstance(components_raw, list) or not components_raw:
        raise ValueError(f"{code}: at least one component is required.")

    components: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    for item in components_raw:
        if isinstance(item, str):
            comp_name, _, weight_text = item.rpartition(":")
            weight = _to_float(weight_text)
            item = {"name": comp_name, "weight": weight}
        if not isinstance(item, dict):
            raise ValueError(f"{code}: components must be objects or 'Name:weight' strings.")

        comp_name = str(item.get("name") or item.get("title") or "").strip()
        if not comp_name:
            raise ValueError(f"{code}: every component needs a name.")
        weight = _to_float(item.get("weight", item.get("max_points", item.get("max"))))
        if weight is None or weight <= 0:
            raise ValueError(f"{code}: component '{comp_name}' needs a positive weight.")

        key = slugify(item.get("key") or comp_name)
        base_key = key
        counter = 2
        while key in seen_keys:
            key = f"{base_key}_{counter}"
            counter += 1
        seen_keys.add(key)
        components.append({"key": key, "name": comp_name, "weight": round(float(weight), 2)})

    total_weight = sum(comp["weight"] for comp in components)
    if abs(total_weight - 100.0) > 0.01:
        raise ValueError(
            f"{code}: component weights must add up to 100 (got {total_weight:g})."
        )

    scale = _scale_for(raw)
    course_raw = raw.get("course", raw.get("year", raw.get("course_year", "")))
    course = str(course_raw).strip()

    return {
        "code": code,
        "name": name,
        "credits": round(float(credits), 2),
        "passing_score": round(float(passing), 2),
        "components": components,
        "scale": [{"grade": grade, "min": minimum} for grade, minimum in scale],
        "semester": str(raw.get("semester") or "").strip(),
        "course": course,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def parse_components(text: str) -> List[Dict[str, Any]]:
    """Parse ``Attendance:10, Midterm:30, Final:40`` into component dicts."""
    parts = [part.strip() for part in re.split(r"[,;]", text or "") if part.strip()]
    if not parts:
        raise ValueError("Add at least one component, e.g. Midterm:30, Final:40.")
    components = []
    for part in parts:
        name, separator, weight = part.rpartition(":")
        if not separator or not name.strip():
            raise ValueError(f"Could not read component '{part}'. Use Name:weight.")
        components.append({"name": name.strip(), "weight": weight.strip()})
    return components


def parse_subject_spec(text: str) -> Dict[str, Any]:
    """Parse the /addsubject one-liner.

    Format: ``CODE | Name | credits | passing | Component:weight, ...``
    """
    parts = [part.strip() for part in (text or "").split("|")]
    if len(parts) < 5:
        raise ValueError(
            "Format: CODE | Subject name | credits | passing score | Component:weight, ..."
        )
    code, name, credits, passing = parts[:4]
    components_text = "|".join(parts[4:]).strip()
    return {
        "code": code,
        "name": name,
        "credits": credits,
        "passing_score": passing,
        "components": parse_components(components_text),
    }


def _probability(
    earned: float,
    attempted: float,
    remaining: float,
    threshold: float,
) -> float:
    """Estimate P(final score >= threshold) with a normal approximation."""
    if remaining <= 0:
        return 1.0 if earned + 1e-9 >= threshold else 0.0
    if earned + 1e-9 >= threshold:
        return 1.0
    need = threshold - earned
    if need > remaining + 1e-9:
        return 0.0

    ratio = (
        (earned + _PRIOR_RATIO * _PRIOR_WEIGHT) / (attempted + _PRIOR_WEIGHT)
        if attempted > 0
        else _PRIOR_RATIO
    )
    mean_remaining = ratio * remaining
    sigma = max(remaining * _SIGMA, 0.5)
    z = (need - mean_remaining) / sigma
    probability = 0.5 * math.erfc(z / math.sqrt(2.0))
    return max(0.0, min(1.0, probability))


def compute_subject(subject: Dict[str, Any], state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Combine a syllabus with one student's entered scores and target."""
    state = state or {}
    scores = state.get("scores") if isinstance(state.get("scores"), dict) else {}
    target_raw = str(state.get("target") or "").strip()
    target: Optional[str] = target_raw or None

    scale = _scale_for(subject)
    total_max = sum(float(comp["weight"]) for comp in subject.get("components", []))
    components: List[Dict[str, Any]] = []
    earned = 0.0
    attempted_max = 0.0

    for comp in subject.get("components", []):
        weight = float(comp["weight"])
        raw_value = scores.get(comp["key"])
        value = _to_float(raw_value)
        entered = value is not None
        if entered:
            value = max(0.0, min(weight, float(value)))
            earned += value
            attempted_max += weight
        components.append(
            {
                "key": comp["key"],
                "name": comp["name"],
                "weight": weight,
                "earned": value if entered else None,
                "entered": entered,
            }
        )

    remaining_max = max(0.0, total_max - attempted_max)
    current_pct = (earned / total_max * 100.0) if total_max > 0 else 0.0
    passing = float(subject.get("passing_score", 60.0))
    grade_now = grade_for(current_pct, scale)
    pass_grade = grade_for(passing, scale)

    required_pass = max(0.0, passing - earned)
    feasible_pass = required_pass <= remaining_max + 1e-9
    prob_pass = _probability(earned, attempted_max, remaining_max, passing)

    target_threshold: Optional[float] = None
    if target:
        numeric_goal = _to_float(target)
        if numeric_goal is not None:
            if 0 <= numeric_goal <= 100:
                target_threshold = numeric_goal
                target = f"{numeric_goal:g} pts"
            else:
                target = None
        else:
            target = target.upper()
            target_threshold = grade_threshold(target, scale)
            if target_threshold is None:
                target = None

    required_target = 0.0
    feasible_target = True
    prob_target = 0.0
    reached_target = False
    if target_threshold is not None:
        required_target = max(0.0, target_threshold - earned)
        feasible_target = required_target <= remaining_max + 1e-9
        prob_target = _probability(earned, attempted_max, remaining_max, target_threshold)
        reached_target = earned + 1e-9 >= target_threshold

    ratio = (
        (earned + _PRIOR_RATIO * _PRIOR_WEIGHT) / (attempted_max + _PRIOR_WEIGHT)
        if attempted_max > 0
        else _PRIOR_RATIO
    )
    projected = min(total_max, earned + ratio * remaining_max)
    projected_pct = (projected / total_max * 100.0) if total_max > 0 else 0.0

    if remaining_max <= 0:
        status = "passed" if earned + 1e-9 >= passing else "failed"
    elif prob_pass >= 0.80:
        status = "safe"
    elif prob_pass >= 0.50:
        status = "at_risk"
    else:
        status = "critical"

    return {
        "code": subject.get("code", ""),
        "name": subject.get("name", ""),
        "credits": float(subject.get("credits", 0) or 0),
        "passing_score": passing,
        "total_max": total_max,
        "earned": round(earned, 2),
        "attempted_max": round(attempted_max, 2),
        "remaining_max": round(remaining_max, 2),
        "current_pct": round(current_pct, 2),
        "grade_now": grade_now,
        "pass_grade": pass_grade,
        "target": target,
        "target_threshold": target_threshold,
        "required_pass": round(required_pass, 2),
        "feasible_pass": feasible_pass,
        "prob_pass": round(prob_pass, 4),
        "required_target": round(required_target, 2),
        "feasible_target": feasible_target,
        "prob_target": round(prob_target, 4),
        "reached_target": reached_target,
        "projected": round(projected, 2),
        "projected_pct": round(projected_pct, 2),
        "projected_grade": grade_for(projected_pct, scale),
        "status": status,
        "components": components,
    }


def gpa_summary(
    subjects: Iterable[Dict[str, Any]],
    states: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Credit-weighted GPA over subjects that have at least one score."""
    states = states or {}
    rows: List[Dict[str, Any]] = []
    total_credits = 0.0
    total_points = 0.0
    projected_points = 0.0
    all_credits = 0.0

    for subject in subjects:
        code = subject.get("code", "")
        calc = compute_subject(subject, states.get(code, {}))
        credits = float(calc["credits"] or 0)
        all_credits += credits
        if calc["attempted_max"] <= 0:
            continue
        points = GPA_POINTS.get(calc["grade_now"], 0.0)
        projected = GPA_POINTS.get(calc["projected_grade"], 0.0)
        total_credits += credits
        total_points += credits * points
        projected_points += credits * projected
        rows.append(
            {
                "code": code,
                "name": calc["name"],
                "credits": credits,
                "grade": calc["grade_now"],
                "points": points,
                "percent": calc["current_pct"],
                "projected_grade": calc["projected_grade"],
                "projected_points": projected,
            }
        )

    gpa = (total_points / total_credits) if total_credits > 0 else 0.0
    projected_gpa = (projected_points / total_credits) if total_credits > 0 else 0.0
    return {
        "gpa": round(gpa, 2),
        "projected_gpa": round(projected_gpa, 2),
        "graded_credits": round(total_credits, 2),
        "total_credits": round(all_credits, 2),
        "graded_subjects": len(rows),
        "rows": rows,
    }


class AcademicCatalog:
    """JSON-backed catalog of subject syllabi shared by all students."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self.subjects: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                self.subjects = {}
                return
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("Could not read subject catalog (%s); starting empty.", exc)
                self.subjects = {}
                return

            items = payload.get("subjects") if isinstance(payload, dict) else payload
            loaded: Dict[str, Dict[str, Any]] = {}
            if isinstance(items, list):
                for raw in items:
                    try:
                        subject = normalize_subject(raw)
                    except ValueError as exc:
                        logger.warning("Skipping invalid subject in catalog: %s", exc)
                        continue
                    loaded[subject["code"]] = subject
            self.subjects = loaded

    def save(self) -> None:
        with self._lock:
            payload = {
                "version": 1,
                "subjects": [self.subjects[code] for code in sorted(self.subjects)],
            }
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(self.subjects[code]) for code in sorted(self.subjects)]

    def get(self, code: object) -> Optional[Dict[str, Any]]:
        key = normalize_code(code)
        with self._lock:
            subject = self.subjects.get(key)
            return dict(subject) if subject else None

    def upsert(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        subject = normalize_subject(raw)
        with self._lock:
            self.subjects[subject["code"]] = subject
            self.save()
        return dict(subject)

    def delete(self, code: object) -> bool:
        key = normalize_code(code)
        with self._lock:
            if key not in self.subjects:
                return False
            self.subjects.pop(key)
            self.save()
            return True

    def import_payload(self, payload: Any) -> int:
        """Import ``{"subjects": [...]}`` or a bare list. Validates all first."""
        items = payload.get("subjects") if isinstance(payload, dict) else payload
        if not isinstance(items, list) or not items:
            raise ValueError("JSON must contain a non-empty 'subjects' list.")

        normalized = [normalize_subject(raw) for raw in items]
        with self._lock:
            for subject in normalized:
                self.subjects[subject["code"]] = subject
            self.save()
        return len(normalized)
