# University Assistant — Telegram bot

A Python Telegram bot for university students. Students can monitor their academic
progress subject by subject: entered scores, current grade, remaining points,
target grade, pass probability, GPA and projected GPA. The bot also keeps notes,
reminders and files, and includes weather, USD/UZS and AI helpers.

The interface is in English.

## Academic features

- **Subject catalog** — every subject has a syllabus: credits, passing score and
  weighted components (attendance, assignments, midterm, final, …).
- **Enrollment** — students enroll in the subjects they take.
- **Score tracking** — enter scores one by one or in bulk.
- **Target grades or point goals** — choose `A+`, `A`, `B+`, `B`, `C+`, `C` or
  `D`, or set any custom goal such as `75` points. The bot shows exactly how
  many points are still needed.
- **Pass probability** — a deterministic estimate based on current performance,
  the points still available and the target threshold. It does not need AI.
- **GPA** — credit-weighted GPA and projected GPA on a 4.0 scale.
- **Photo scanning** — send a photo of a grade sheet; an AI vision model extracts
  the scores, the bot shows a preview and saves only after confirmation.
- **Syllabus import** — the owner uploads a JSON file with all subjects at once.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

```env
TELEGRAM_TOKEN=token-from-botfather
TIMEZONE=Asia/Tashkent
DEFAULT_CITY=Tashkent
```

Run:

```bash
.venv/bin/python bot.py
```

## Student commands

| Command | Description |
| --- | --- |
| `/start` | Welcome message and menu |
| `/menu` | Inline menu |
| `/help` | Full help |
| `/student` | Academic dashboard |
| `/profile Full Name \| Group \| Faculty \| ID` | Save student profile |
| `/catalog` | All subjects in the catalog |
| `/subjects` | My subjects, scores and pass chances |
| `/subject <code>` | Subject detail card |
| `/enroll <code>` | Enroll in a subject |
| `/unenroll <code>` | Leave a subject and delete its scores |
| `/grade <code> <component>=<score>` | Save one or more scores |
| `/target <code> <grade or points>` | Set a target grade or point goal (`clear` to remove) |
| `/syllabus <code>` | Show components and grading scale |
| `/gpa` | GPA and projected GPA |
| `/scan` | Read scores from a photo |
| `/cancel` | Cancel a score/photo/syllabus input |

Score entry examples:

```text
/grade CS101 midterm=24
/grade CS101 midterm=24, final=35
```

Or tap **✏️ Enter scores** on a subject card and send:

```text
attendance=10, assignments=18, midterm=27
```

Component names can be short (`mid`, `final`, `attendance`).

## Admin commands

Set `OWNER_ID` in `.env` to use these.

```text
/addsubject CS101 | Introduction to Programming | 6 | 60 | Attendance:10, Assignments:20, Midterm:30, Final:40
/delsubject CS101
/importsyllabus
/backup
```

`/importsyllabus` asks for a JSON document. The format is:

```json
{
  "subjects": [
    {
      "code": "CS101",
      "name": "Introduction to Programming",
      "credits": 6,
      "passing_score": 60,
      "semester": "2026-Fall",
      "components": [
        { "name": "Attendance", "weight": 10 },
        { "name": "Assignments", "weight": 20 },
        { "name": "Midterm", "weight": 30 },
        { "name": "Final", "weight": 40 }
      ]
    }
  ]
}
```

Rules:

- `code` is the unique subject key (spaces are removed, case is ignored).
- `credits` must be greater than 0.
- `passing_score` is on a 100-point scale (default `60`).
- Component `weight` values must add up to exactly **100**.
- An optional `scale` list can override the default grading scale, e.g.
  `"scale": [{"grade": "A+", "min": 90}, {"grade": "F", "min": 0}]`.

A ready-to-edit file is in [`examples/syllabus.example.json`](examples/syllabus.example.json).

The bot currently ships with four Al-Khwarizmi University syllabi loaded from
your downloads (`data/subjects.json`):

- `CS101` — Computer Programming I
- `COMS100` — Information Systems & Digital Technologies
- `HASS101` — Academic and Communication Skills I
- `MATH111-F26` — Calculus - I

To add more subjects, use `/addsubject`, or `/importsyllabus` with a JSON file.

## How the numbers work

- **Current score** = sum of entered component scores.
- **Remaining points** = sum of component weights that have no score yet.
- **Pass probability** = normal approximation using the student's current
  performance ratio (with a small prior) over the remaining components.
  - `≥ 80%` — safe 🟢
  - `50–79%` — at risk 🟡
  - `< 50%` — critical 🔴
- **Target need** = target threshold minus current score. If it is larger than
  the remaining points, the target is shown as not achievable.
- **GPA** = credit-weighted average of grade points:
  `A+ 4.0, A 3.7, B+ 3.3, B 3.0, C+ 2.7, C 2.3, D 2.0, F 0.0`.

The calculation is deterministic and works without an AI key. AI is only needed
for photo scanning and free-form answers.

## Notes, reminders and files

| Command | Description |
| --- | --- |
| `/note <text>` | Save a note |
| `/notes` | List notes |
| `/editnote <id> <text>` | Edit a note |
| `/findnote <word>` | Search notes |
| `/delnote <id>` | Delete a note |
| `/remind <when> <text>` | One-off reminder |
| `/repeat <when> <interval> <text>` | Repeating reminder |
| `/reminders` | Pending reminders |
| `/cancelrem <id>` | Cancel a reminder |
| `/files` | Saved files |
| `/file <id>` | Get a file back |
| `/delfile <id>` | Delete a file |

Reminder times:

```text
/remind 10m Take a break
/remind 2h30m Review notes
/remind tomorrow 09:00 Pay bills
/remind 2026-11-28 15:30 Dentist appointment
/repeat tomorrow 09:00 1d Drink water
```

Dates and times use `TIMEZONE` (default `Asia/Tashkent`).

## Photo scanning

1. Enroll in your subjects first (`/catalog`).
2. Send `/scan`, then a clear photo of the grade sheet.
3. The bot shows every score it recognised.
4. Tap **✅ Save scores** to apply them.

Scanning needs a vision-capable model:

```env
AI_API_KEY=sk-...
AI_MODEL=gpt-4o-mini
AI_VISION_MODEL=gpt-4o-mini   # optional; defaults to AI_MODEL
```

If AI is not configured, manual entry with `/grade` works normally.

Privacy note: a photo sent to `/scan` is forwarded to the configured AI provider
(OpenAI or your local endpoint) for extraction. Use a local vision model if the
photos must stay on your server.

## Other features

- `/weather [city]` — free Open-Meteo lookup.
- `/dollar` — free USD/UZS rate.
- `/ai <question>`, `/aion`, `/aioff`, `/clearai` — OpenAI-compatible assistant.
- `/status`, `/health` — diagnostics.
- `/backup` — tar.gz backup in `data/backups/` (owner only).

## Security

```env
ALLOWED_USER_IDS=123456789,987654321
OWNER_ID=123456789
RATE_LIMIT=20
RATE_WINDOW=60
```

- If `ALLOWED_USER_IDS` is empty, anyone can use the bot (testing only).
- `OWNER_ID` gates admin commands and `/backup`.
- Tokens and API keys are never printed to logs.
- Student scores live in `data/storage.json`; the syllabus catalog lives in
  `data/subjects.json`. Both stay on your server.

Save secrets safely:

```bash
.venv/bin/python set_token.py
.venv/bin/python set_ai_key.py
# or from the clipboard:
.venv/bin/python set_token.py --from-clipboard
.venv/bin/python set_ai_key.py --from-clipboard
```

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

The suite covers time parsing, reminders, storage, security, cards, syllabus
validation, score calculation, target feasibility, probability bounds, GPA and
academic storage.

## Deploying

Oracle Cloud Always Free instructions: [DEPLOY_ORACLE.md](DEPLOY_ORACLE.md).

Before deploying, fill in `ALLOWED_USER_IDS` and `OWNER_ID`; otherwise the bot is
open to everyone.
