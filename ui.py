from __future__ import annotations

import html
from typing import Any, Dict, Iterable, List

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

PARSE_MODE = "HTML"

STATUS_LABELS = {
    "safe": "safe ✅",
    "at_risk": "at risk ⚠️",
    "critical": "critical 🚨",
    "passed": "passed ✅",
    "failed": "failed ❌",
}

STATUS_EMOJI = {
    "safe": "🟢",
    "at_risk": "🟡",
    "critical": "🔴",
    "passed": "✅",
    "failed": "❌",
}


def esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def progress_bar(percent: float, width: int = 10) -> str:
    percent = max(0.0, min(100.0, float(percent or 0)))
    filled = int(round(percent / 100.0 * width))
    return "█" * filled + "░" * (width - filled)


def weather_card(data: dict) -> str:
    return (
        f"🌤️ <b>Weather: {esc(data.get('city'))}</b>\n"
        f"<i>{esc(data.get('country'))}</i>\n\n"
        f"{data.get('emoji', '🌡️')} <b>{esc(data.get('description'))}</b>\n"
        f"🌡️ Temperature: <b>{esc(data.get('temperature'))}°C</b>\n"
        f"🧑‍🌾 Feels like: {esc(data.get('feels_like'))}°C\n"
        f"💧 Humidity: {esc(data.get('humidity'))}%\n"
        f"💨 Wind: {esc(data.get('wind'))} km/h\n"
        f"🕒 Local time: {esc(data.get('local_time'))}"
    )


def dollar_card(data: dict) -> str:
    rate = float(data.get("rate", 0))
    return (
        "💵 <b>USD / UZS rate</b>\n\n"
        f"1 USD = <b>{rate:,.2f} UZS</b>\n"
        f"🕒 Updated: {esc(data.get('updated'))}\n"
        f"📊 Source: {esc(data.get('provider'))}"
    )


# ---------------------------------------------------------------------------
# Keyboards
# ---------------------------------------------------------------------------


def paged_keyboard(prefix: str, page: int, total_pages: int) -> InlineKeyboardMarkup:
    row: list[InlineKeyboardButton] = []
    if page > 1:
        row.append(InlineKeyboardButton("◀️ Previous", callback_data=f"{prefix}:{page - 1}"))
    if page < total_pages:
        row.append(InlineKeyboardButton("Next ▶️", callback_data=f"{prefix}:{page + 1}"))
    keyboard = [row] if row else []
    keyboard.append([InlineKeyboardButton("🏠 Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(keyboard)


def list_card(title: str, rows: Iterable[str], page: int, total_pages: int, prefix: str) -> str:
    del prefix
    body = "\n".join(rows) if rows else "Nothing here yet."
    return f"<b>{esc(title)}</b> — {page}/{total_pages}\n\n{body}"


def confirm_keyboard(action: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Confirm", callback_data=f"ok:{action}"),
                InlineKeyboardButton("❌ Cancel", callback_data="ok:cancel"),
            ]
        ]
    )


def menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🎓 Academics", callback_data="menu:academic"),
                InlineKeyboardButton("📚 My subjects", callback_data="menu:subjects"),
            ],
            [
                InlineKeyboardButton("📊 GPA", callback_data="menu:gpa"),
                InlineKeyboardButton("🗂 Catalog", callback_data="menu:catalog"),
            ],
            [
                InlineKeyboardButton("📷 Scan grades", callback_data="menu:scan"),
                InlineKeyboardButton("👤 Profile", callback_data="menu:profile"),
            ],
            [
                InlineKeyboardButton("📝 Notes", callback_data="menu:notes"),
                InlineKeyboardButton("⏰ Reminders", callback_data="menu:reminders"),
            ],
            [
                InlineKeyboardButton("📁 Files", callback_data="menu:files"),
                InlineKeyboardButton("🌤️ Weather", callback_data="menu:weather"),
            ],
            [
                InlineKeyboardButton("💵 Dollar", callback_data="menu:dollar"),
                InlineKeyboardButton("🤖 AI", callback_data="menu:ai"),
            ],
        ]
    )


def academic_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📚 My subjects", callback_data="menu:subjects"),
                InlineKeyboardButton("📊 GPA", callback_data="menu:gpa"),
            ],
            [
                InlineKeyboardButton("🗂 Catalog", callback_data="menu:catalog"),
                InlineKeyboardButton("📷 Scan grades", callback_data="menu:scan"),
            ],
            [
                InlineKeyboardButton("👤 Profile", callback_data="menu:profile"),
                InlineKeyboardButton("🏠 Menu", callback_data="menu:home"),
            ],
        ]
    )


def subject_keyboard(code: str, enrolled: bool = True) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("✏️ Enter scores", callback_data=f"score:{code}"),
            InlineKeyboardButton("🎯 Target", callback_data=f"targetmenu:{code}"),
        ],
        [
            InlineKeyboardButton("📖 Syllabus", callback_data=f"syllabus:{code}"),
            InlineKeyboardButton("🔄 Refresh", callback_data=f"subj:{code}"),
        ],
    ]
    if enrolled:
        rows.append([InlineKeyboardButton("🗑 Unenroll", callback_data=f"unenroll:{code}")])
    else:
        rows.append([InlineKeyboardButton("➕ Enroll", callback_data=f"enroll:{code}")])
    rows.append([InlineKeyboardButton("🏠 Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(rows)


def target_keyboard(code: str) -> InlineKeyboardMarkup:
    grades = ["A+", "A", "B+", "B", "C+", "C", "D"]
    rows: List[List[InlineKeyboardButton]] = []
    for index in range(0, len(grades), 4):
        rows.append(
            [
                InlineKeyboardButton(
                    f"🎯 {grade}", callback_data=f"tgt:{code}:{grade}"
                )
                for grade in grades[index:index + 4]
            ]
        )
    rows.append(
        [InlineKeyboardButton("✏️ Custom points", callback_data=f"targetpts:{code}")]
    )
    rows.append([InlineKeyboardButton("♻️ Clear target", callback_data=f"tgt:{code}:none")])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data=f"subj:{code}")])
    return InlineKeyboardMarkup(rows)


def subjects_keyboard(items: List[Dict[str, Any]], page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for item in items:
        emoji = STATUS_EMOJI.get(item.get("status", ""), "📘")
        label = f"{emoji} {item.get('code')} — {float(item.get('current_pct', 0)):.0f}%"
        rows.append([InlineKeyboardButton(label, callback_data=f"subj:{item.get('code')}")])

    navigation: list[InlineKeyboardButton] = []
    if page > 1:
        navigation.append(InlineKeyboardButton("◀️ Previous", callback_data=f"subjects:{page - 1}"))
    if page < total_pages:
        navigation.append(InlineKeyboardButton("Next ▶️", callback_data=f"subjects:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton("🏠 Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(rows)


def catalog_keyboard(items: List[Dict[str, Any]], page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for item in items:
        rows.append(
            [
                InlineKeyboardButton(
                    f"📘 {item.get('code')} — {item.get('name', '')[:30]}",
                    callback_data=f"subj:{item.get('code')}",
                )
            ]
        )
    navigation: list[InlineKeyboardButton] = []
    if page > 1:
        navigation.append(InlineKeyboardButton("◀️ Previous", callback_data=f"catalog:{page - 1}"))
    if page < total_pages:
        navigation.append(InlineKeyboardButton("Next ▶️", callback_data=f"catalog:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton("🏠 Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(rows)


def scan_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Save scores", callback_data="scanok:yes"),
                InlineKeyboardButton("❌ Cancel", callback_data="scancancel:yes"),
            ]
        ]
    )


# ---------------------------------------------------------------------------
# Cards
# ---------------------------------------------------------------------------


def subject_card(calc: Dict[str, Any], enrolled: bool = True) -> str:
    code = esc(calc.get("code"))
    name = esc(calc.get("name"))
    credits = float(calc.get("credits", 0) or 0)
    passing = float(calc.get("passing_score", 60) or 60)
    total = float(calc.get("total_max", 100) or 100)
    earned = float(calc.get("earned", 0) or 0)
    pct = float(calc.get("current_pct", 0) or 0)
    remaining = float(calc.get("remaining_max", 0) or 0)
    status = calc.get("status", "critical")

    lines = [
        f"📘 <b>{code} — {name}</b>",
        f"<i>{credits:g} credits • passing score {passing:g}/{total:g}</i>",
        "",
        f"📊 Current: <b>{earned:.1f} / {total:g}</b> ({pct:.1f}%) — grade <b>{esc(calc.get('grade_now'))}</b>",
        f"<code>{progress_bar(pct)}</code> {pct:.1f}%",
        f"🧮 Projected: <b>{float(calc.get('projected_pct', 0)):.1f}%</b> "
        f"({esc(calc.get('projected_grade'))}) if this pace continues",
        f"🎲 Pass probability: <b>{float(calc.get('prob_pass', 0)) * 100:.0f}%</b> "
        f"— {esc(STATUS_LABELS.get(status, status))}",
    ]

    target = calc.get("target")
    if target:
        threshold = calc.get("target_threshold")
        label = str(target) if str(target).endswith("pts") else f"{target} ({threshold:g})"
        if calc.get("reached_target"):
            target_line = f"🎯 Target <b>{esc(label)}</b> — already reached 🎉"
        elif not calc.get("feasible_target"):
            target_line = (
                f"🎯 Target <b>{esc(label)}</b> — need "
                f"<b>{float(calc.get('required_target', 0)):.1f}</b> more, but only "
                f"{remaining:g} left → <b>not achievable</b>"
            )
        else:
            target_line = (
                f"🎯 Target <b>{esc(label)}</b> — need "
                f"<b>{float(calc.get('required_target', 0)):.1f}</b> more from {remaining:g} remaining "
                f"• probability <b>{float(calc.get('prob_target', 0)) * 100:.0f}%</b>"
            )
    else:
        target_line = "🎯 Target: not set — tap <b>Target</b> to choose a grade."
    lines.append(target_line)

    if not calc.get("feasible_pass") and remaining > 0:
        lines.append(
            f"⚠️ Passing now needs <b>{float(calc.get('required_pass', 0)):.1f}</b> points "
            f"but only {remaining:g} remain."
        )

    lines.append("")
    lines.append("<b>Components</b>")
    for comp in calc.get("components", []):
        weight = float(comp.get("weight", 0))
        if comp.get("entered"):
            lines.append(
                f"✅ {esc(comp.get('name'))} — <b>{float(comp.get('earned', 0)):.1f}</b>/{weight:g}"
            )
        else:
            lines.append(f"⬜ {esc(comp.get('name'))} — not entered (max {weight:g})")

    if not enrolled:
        lines.append("")
        lines.append("<i>You are not enrolled in this subject yet.</i>")
    return "\n".join(lines)


def subject_list_card(
    items: List[Dict[str, Any]], page: int, total_pages: int
) -> str:
    if not items:
        return (
            "<b>📚 My subjects</b>\n\n"
            "You have no subjects yet.\n"
            "Open <b>🗂 Catalog</b> to enroll, or ask the admin to import your syllabus."
        )
    lines = [f"<b>📚 My subjects</b> — {page}/{total_pages}", ""]
    for item in items:
        emoji = STATUS_EMOJI.get(item.get("status", ""), "📘")
        lines.append(
            f"{emoji} <b>{esc(item.get('code'))}</b> — {float(item.get('earned', 0)):.1f}/"
            f"{float(item.get('total_max', 100)):g} ({float(item.get('current_pct', 0)):.1f}%) "
            f"• {esc(item.get('grade_now'))} • pass {float(item.get('prob_pass', 0)) * 100:.0f}%"
        )
    return "\n".join(lines)


def catalog_card(
    items: List[Dict[str, Any]], page: int, total_pages: int, total: int
) -> str:
    if not items:
        return (
            "<b>🗂 Subject catalog</b>\n\n"
            "The catalog is empty. The admin can add syllabi with /addsubject "
            "or /importsyllabus."
        )
    lines = [f"<b>🗂 Subject catalog</b> — {page}/{total_pages} ({total} subjects)", ""]
    for item in items:
        lines.append(
            f"📘 <b>{esc(item.get('code'))}</b> — {esc(item.get('name'))}\n"
            f"   {float(item.get('credits', 0)):g} credits • pass {float(item.get('passing_score', 60)):g}"
        )
    lines.append("")
    lines.append("Tap a subject to view its syllabus and enroll.")
    return "\n".join(lines)


def gpa_card(summary: Dict[str, Any], profile: Dict[str, Any]) -> str:
    lines = ["<b>📊 GPA summary</b>"]
    if profile.get("name"):
        lines.append(f"👤 {esc(profile.get('name'))}")
    group = " • ".join(
        part for part in (profile.get("group"), profile.get("faculty")) if part
    )
    if group:
        lines.append(f"🏫 {esc(group)}")
    lines.append("")
    lines.append(f"GPA: <b>{float(summary.get('gpa', 0)):.2f} / 4.00</b>")
    lines.append(f"Projected: <b>{float(summary.get('projected_gpa', 0)):.2f} / 4.00</b>")
    lines.append(
        f"Graded subjects: {summary.get('graded_subjects', 0)} • "
        f"credits: {float(summary.get('graded_credits', 0)):g}"
        f"/{float(summary.get('total_credits', 0)):g}"
    )

    rows = summary.get("rows") or []
    if rows:
        lines.append("")
        lines.append("<b>By subject</b>")
        for row in rows:
            lines.append(
                f"• {esc(row.get('code'))} — <b>{esc(row.get('grade'))}</b> "
                f"({float(row.get('percent', 0)):.1f}%) • {float(row.get('credits', 0)):g} cr "
                f"• {float(row.get('points', 0)):.1f} pts"
            )
    else:
        lines.append("")
        lines.append("Enter at least one score to calculate your GPA.")
    return "\n".join(lines)


def profile_card(profile: Dict[str, Any]) -> str:
    if not profile or not (profile.get("name") or profile.get("first_name")):
        return (
            "<b>👤 Student profile</b>\n\n"
            "No profile yet. Use /start to set up your account."
        )
    name = profile.get("name") or f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    lines = ["<b>👤 Student profile</b>", ""]
    labels = [
        ("student_id", "Student ID"),
        ("course_year", "Course year"),
        ("group", "Group"),
        ("faculty", "Faculty"),
        ("semester", "Semester"),
    ]
    lines.append(f"• Name: <b>{esc(name)}</b>")
    for key, label in labels:
        if profile.get(key):
            lines.append(f"• {label}: <b>{esc(profile[key])}</b>")
    return "\n".join(lines)


def syllabus_card(subject: Dict[str, Any]) -> str:
    lines = [
        f"📖 <b>{esc(subject.get('code'))} — {esc(subject.get('name'))}</b>",
        f"<i>{float(subject.get('credits', 0)):g} credits • "
        f"passing score {float(subject.get('passing_score', 60)):g}/100</i>",
        "",
        "<b>Components</b>",
    ]
    for comp in subject.get("components", []):
        lines.append(f"• {esc(comp.get('name'))} — {float(comp.get('weight', 0)):g} points")
    lines.append("")
    lines.append("<b>Grading scale</b>")
    scale = subject.get("scale") or []
    if scale:
        lines.append(
            " • ".join(
                f"{esc(item.get('grade'))} ≥ {float(item.get('min', 0)):g}" for item in scale
            )
        )
    lines.append("")
    lines.append("Use /grade or the ✏️ button to save scores.")
    return "\n".join(lines)


def scan_preview_card(results: List[Dict[str, Any]]) -> str:
    lines = ["📷 <b>I found these scores</b>", ""]
    for result in results:
        lines.append(f"📘 <b>{esc(result.get('code'))}</b> — {esc(result.get('name'))}")
        for item in result.get("items", []):
            lines.append(
                f"   • {esc(item.get('name'))}: <b>{float(item.get('score', 0)):.1f}</b>"
                f"/{float(item.get('max', 0)):g}"
            )
        lines.append("")
    lines.append("Tap <b>Save scores</b> if this looks right.")
    return "\n".join(lines)
