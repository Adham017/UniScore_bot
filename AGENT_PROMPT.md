# Prompt for an OpenAI coding agent

Copy everything below this line into the agent.

---

You are a coding agent. Work in this folder:

`/home/mradham/Documents/Open Code/Telegram Assistant`

Build and verify a Python Telegram assistant bot. Use `python-telegram-bot[job-queue]>=21,<23`, `python-dotenv`, and `openai`. Create a virtual environment `.venv`, install `requirements.txt` into it, and use `.venv/bin/python` for all checks.

## Version 2 additions already implemented

Also include: `security.py`, `services.py`, `ui.py`, `tests/test_core.py`,
`deploy/upload_to_server.sh`, `deploy/setup_server.sh`, `DEPLOY_ORACLE.md`
and `set_ai_key.py`.

Extra requirements:
- `ALLOWED_USER_IDS`, `OWNER_ID`, `RATE_LIMIT`, `RATE_WINDOW`, `DEFAULT_CITY`.
- Access control + per-user rate limiting in `security.py`.
- Free keyless `/weather` (Open-Meteo) and `/dollar` (ExchangeRate-API)
  in `services.py`, cached 10 min / 1 hour.
- HTML cards + inline keyboards/pagination in `ui.py`.
- Notes: `/editnote`, `/findnote`; files: `/delfile`; AI: `/clearai`.
- Recurring reminders via `/repeat <when> <interval> <message>`.
- `/menu`, `/student`, `/health`, `/backup` (owner only).
- Rotating file logs, `/backup` tar.gz, and 14 unit tests.

## Version 3 additions (academic monitoring)

Also include `academics.py`, `examples/syllabus.example.json` and
`tests/test_academics.py`.

Extra requirements:
- English UI for the academic module.
- Shared subject catalog in `data/subjects.json` with code, name, credits,
  passing score and weighted components that total 100.
- Student enrollment, per-component scores, target grade or custom point goal,
  current grade, remaining points, pass probability, GPA and projected GPA.
- Commands: `/student`, `/profile`, `/catalog`, `/subjects`, `/subject`,
  `/enroll`, `/unenroll`, `/grade`, `/target`, `/syllabus`, `/gpa`, `/scan`,
  `/cancel`.
- Owner commands: `/addsubject`, `/delsubject`, `/importsyllabus` (JSON upload).
- `/scan` uses an OpenAI-compatible vision model and shows a confirmation
  preview before saving. Manual entry must work without AI.
- Do not require an AI key for score, target or probability calculations.

## Required files

- `bot.py` — entry point and all Telegram handlers
- `storage.py` — JSON-backed persistence
- `ai.py` — OpenAI-compatible chat client
- `requirements.txt`
- `.env.example` and `.env` (never overwrite an existing token in `.env`)
- `.gitignore`
- `README.md`
- `set_token.py` — safely saves the Telegram bot token to `.env`
- `set_ai_key.py` — safely saves the OpenAI key to `.env`

## Features

Basic commands: `/start`, `/help`, `/status`, `/echo`.

Notes: `/note <text>`, `/notes`, `/delnote <id>`.

Reminders: `/remind <when> <message>`, `/reminders`, `/cancelrem <id>`.
- Support relative times: `10m`, `90s`, `2h30m`, `1d`, `1w`, `in 45m`.
- Support named/bare times: `today 18:30`, `tomorrow 09:00`, `at 21:00`.
- Support absolute dates: `2026-11-27 15:30`.
- Use a configurable `TIMEZONE` (IANA name, default `UTC`).
- Parse the time as the longest valid prefix of the command text; the rest is the reminder message.
- Also accept an explicit pipe separator: `/remind tomorrow 09:00 | Pay bills`.
- Reject past times.
- Schedule with PTB `job_queue.run_once`, store reminders in JSON, and restore pending reminders on startup.
- Mark reminders done before sending so they do not repeat.

Files/media:
- Save documents, photos, videos, audio, voice notes, video notes, and stickers under `data/files/<user_id>/`.
- Metadata goes into JSON with an incrementing id, original name, media type, size, caption, and timestamp.
- Commands: `/files`, `/file <id>`.
- Send the file back with the correct Telegram method. `send_video_note` and `send_sticker` do not take captions.

AI:
- `/ai <question>` plus `/aion` and `/aioff` to toggle AI replies for normal text messages.
- Use OpenAI-compatible chat completions.
- Keep a short in-memory conversation per user (about 10 turns). Do not persist conversations.
- `AI_BASE_URL` is optional. Leave empty for OpenAI. If set, use that endpoint and allow an empty `AI_API_KEY` by using a placeholder key, because local servers such as Ollama/LM Studio ignore it.
- `AI_MODEL` defaults to `gpt-4o-mini`.

## Security and configuration

- Load `.env` with `python-dotenv` from the project folder.
- Never print the Telegram token or AI API key in code output, logs, or README examples.
- Set `logging.getLogger("httpx").setLevel(logging.WARNING)` so request URLs do not leak the token.
- Never ask the user to paste secrets into the chat. Ask them to run `set_token.py` or `set_ai_key.py` locally.
- Both helper scripts must accept `--from-clipboard` using `tkinter.clipboard_get()` for users who cannot paste into the terminal.
- `set_ai_key.py` must strip surrounding quotes/spaces and remove a duplicated pasted key (for example, two `sk-proj-` prefixes in one string).
- On `telegram.error.Conflict`, log a friendly message saying another process is already using the token.
- Start polling with `drop_pending_updates=True` so an old webhook is cleared.
- Use PTB 22-compatible filters: `filters.Sticker.ALL`, not `filters.STICKER`.

## Verification

Before reporting completion:

1. Run `python -m py_compile` on all Python files.
2. Import `bot.py` with a dummy token to catch import-time errors.
3. Build an `Application` with `ApplicationBuilder().token(...).job_queue(JobQueue()).post_init(restore_reminders).build()`.
4. Test reminder parsing for: `10m`, `2h30m`, `in 45m`, `today 18:30`, `tomorrow 09:00`, `at 21:00`, `2026-11-27 15:30`.
5. Test that the greedy split produces the correct message text, e.g. `tomorrow 09:00 Pay bills` -> time `tomorrow 09:00`, text `Pay bills`.
6. Test storage add/list/delete for notes and add/cancel for reminders.
7. Run the bot briefly with `timeout` and confirm `Application started` appears and no token appears in logs.
8. Remove temporary test data and `__pycache__`.

## Deliverable

When finished, report:
- the files created/changed,
- the exact commands to set the token and start the bot,
- which Telegram commands to test first (`/start`, `/note`, `/notes`, `/remind 1m test`, `/files`, `/help`, `/ai hello`).

Do not invent a token. If one is required, tell me to run `.venv/bin/python set_token.py` locally.
