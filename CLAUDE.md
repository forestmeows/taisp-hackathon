# CLAUDE.md — TAISP Deadline Sniper (TAISP Mini Hack, NTU)

Read this whole file before doing anything. It is the single source of truth for this repo.

**Deadline:** product finished by **Mon 30 Nov 2026, 12:30 SGT**. Pitch at 13:30 (5 min demo + 3 min Q&A).
**Team:** 3 beginner developers. Explain things simply, one step at a time.

---

## 1. Project specs (do not change without team agreement)

**User:** TAISP (Turing AI Scholars Programme) scholars at NTU.
**Pain point:** Information overload for opportunities and personal assignments: unopened NHC messages, forwarded announcements, posters, emails, NTULearn pages.

**Product:** A Telegram bot people can "subscribe" to; on subscribing, users join a community. Input = forward or paste anything to the bot: Telegram messages, poster photos, email text, NTULearn assignment pages.

### Feature 1: Private to-do / opportunities list
- Sort and tag every item by source: **TAISP, NHC, NTU, Personal**, for accurate flagging of updates and urgency for reminders.
  - **Daily** due-date reminders (items due within ~3 days).
  - **Weekly** digest: opportunities, exams, graded assignment deadlines.
- Low-confidence extractions get a **"confirm?" tap** instead of guessing.
- Every new item gets a **"same item?" judgment** against existing items. If it matches, show the differences (e.g. deadline 5 Dec → 12 Dec), keep a **change log**, and **notify everyone who saved the item**.

### Feature 2: Public repository of opportunities and deadlines
- Published by TAISP or by members.
- Users can **"Accept"** an item: it is added to their own to-do list and the bot **detects any clash**.
- Detect **crunch weeks** where assignments and opportunity deadlines pile up. Example: "Week 10: 3 submissions + exchange essay due. Start the essay this weekend."

### Feature 3: Events and opportunities tied to each cohort
- Examples: Y3 Berkeley exchange, Y2S1 masterclass, ACI trip.
- Digest split into **"Relevant now"** and **"Start preparing"**.
- At any time a user can **"ping" a senior** for experience/advice on that event or opportunity.
- Show **anonymised counts** (e.g. "9 in your cohort saved this"), never names, to help people deconflict.

**Privacy rule:** personal assignments are private. Never show them to other users or in public/cohort views.

---

## 2. Tech stack

- Python 3.11+
- `python-telegram-bot[job-queue]` v21 (async; the job queue uses APScheduler for daily/weekly digests)
- `google-genai` SDK, model read from `.env`:
  - `GEMINI_MODEL=gemini-3.8-flash` (default)
  - fallback: `gemini-3.5-flash-lite` (use if rate-limited)
  - Do NOT use `gemini-2.5-*` models: access is restricted for new projects.
  - Use structured output: `response_mime_type="application/json"` + `response_schema` so replies always match our contract.
  - Images go in as `types.Part.from_bytes(data=..., mime_type="image/jpeg")`.
  - Rate limits are per Google Cloud project. Each dev uses their own free API key from their own Google account while developing. Handle 429 errors with a short wait + one retry, then a friendly bot message.
- `sqlite3` (built-in). Database file `bot.db` is never committed; `python -m data.seed` recreates it.
- `python-dotenv` for secrets.

**`.env` keys** (copy `.env.example` to `.env`, fill in your own values):
```
TELEGRAM_BOT_TOKEN=   # each dev has their OWN test bot from @BotFather
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.8-flash
DB_PATH=bot.db
```
Two people running the same bot token at once causes a Telegram "Conflict" error. Only the demo laptop uses the real demo bot.

**Run commands (from repo root):**
- Bot: `python -m bot.main`
- Test AI alone: `python -m scripts.try_ai samples/<file>`
- Test data alone: `python -m scripts.try_data`
- Reset demo data: `python -m data.seed`

---

## 3. Folder structure and ownership

```
taisp-bot/
├── CLAUDE.md            SHARED
├── README.md            Dev 3
├── requirements.txt     SHARED
├── .env.example         SHARED (no real keys, ever)
├── .gitignore           SHARED (.env, *.db, __pycache__/, .venv/)
├── shared/
│   ├── __init__.py
│   └── contract.py      SHARED CONTRACT
├── ai/                  Dev 1
│   ├── __init__.py
│   ├── extract.py       screenshot/text -> ExtractedItem (+ confidence, source tag)
│   ├── match.py         "same item?" judgment + field diff
│   └── prompts.py       all Gemini prompts
├── data/                Dev 2
│   ├── __init__.py
│   ├── schema.sql
│   ├── db.py            all database reads/writes
│   ├── seed.py          demo data: cohort events, public items, seniors
│   ├── digests.py       daily (<=3 days) + weekly digest text
│   └── planner.py       clash check + crunch-week detection
├── bot/                 Dev 3
│   ├── __init__.py
│   ├── main.py          starts bot, schedules digests
│   ├── handlers.py      /start, forwards, buttons, accept, ping senior
│   └── messages.py      message text + button layouts
├── samples/             Dev 1 (test screenshots, posters, text)
└── scripts/
    ├── __init__.py      SHARED
    ├── try_ai.py        Dev 1
    └── try_data.py      Dev 2
```

### Role table

| Role | Branch | Owns | Never touches |
|---|---|---|---|
| **Dev 1: AI Brain** | `feat/dev1-ai-brain` | `ai/*`, `samples/*`, `scripts/try_ai.py` | `data/`, `bot/`, `README.md`, shared files |
| **Dev 2: Data & Planner** | `feat/dev2-data-planner` | `data/*`, `scripts/try_data.py` | `ai/`, `bot/`, `samples/`, `README.md`, shared files |
| **Dev 3: Bot & Demo** | `feat/dev3-bot-ux` | `bot/*`, `README.md` | `ai/`, `data/`, `samples/`, shared files |

**Shared files** (`shared/contract.py`, `CLAUDE.md`, `requirements.txt`, `.env.example`, `.gitignore`, `scripts/__init__.py`) change only on a separate `chore/...` branch, after all 3 agree in the group chat. Merge that first; everyone then pulls.

---

## 4. The contract (`shared/contract.py`)

Contains only shapes and promised function signatures. No logic, no imports from `ai/`, `data/` or `bot/`.

- Enums:
  - `Source` (TAISP, NHC, NTU, PERSONAL)
  - `Kind` (ASSIGNMENT, EXAM, OPPORTUNITY, EVENT)
  - `Cohort` (Y1, Y2, Y3, Y4)
- Dataclasses:
  - `ExtractedItem`
  - `Item`
  - `MatchResult`
  - `ChangeLogEntry`
  - `User`
- Dev 1 provides:
  - `ai.extract.extract(text: str | None, image_bytes: bytes | None) -> ExtractedItem`
  - `ai.match.find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult`
- Dev 2 provides (in `data.db`, `data.digests`, `data.planner`):
  - `save_item`, `update_item`, `accept_public_item`
  - `check_clash`, `crunch_weeks`
  - `daily_digest`, `weekly_digest`
  - `savers_of`, `save_count`, `seniors_for`
- Low-confidence threshold: `CONFIDENCE_THRESHOLD = 0.7`.

**Fakes first:** each dev pushes fake versions of their functions (hardcoded return values matching the contract) early, so others can build against them. The real versions replace the fakes later without anyone else changing code.

---

## 5. Rules for Claude Code (enforce these)

1. **At the start of every session**, run `git branch --show-current` and tell the user which role that branch belongs to.
   - If they are on `main`, stop and help them switch to their feature branch before any edits.
2. **Only edit files owned by that role.**
   - If a change is needed in another role's file, do NOT edit it. Explain what is needed and draft a short message the user can send to the owner.
   - For shared files, point them to the `chore/...` branch process in section 3.
3. **Never change function names, arguments or return shapes from `shared/contract.py`** in your own code. If the contract seems wrong, say so and suggest a contract change.
4. **Never commit** `.env`, `*.db`, API keys or tokens. Never print keys in chat.
5. **Never** use `git push --force`, `git reset --hard`, or commit directly to `main`.
6. Keep code simple and commented for beginners. Prefer small functions. No new libraries without a team-agreed change to `requirements.txt`.
7. After writing code, run the role's test script (`scripts/try_ai.py`, `scripts/try_data.py`, or the bot) and show the result.
8. Explain every Git command before running it, one command at a time, and wait for the user if anything looks wrong.

---

## 6. Safe Git routine (walk the user through this every time they want to save/share work)

**First-time setup** (once per person):
1. `git clone <repo-url>` then `cd taisp-bot`
2. `python -m venv .venv`, then activate it:
   - Mac: `source .venv/bin/activate`
   - Windows: `.venv\Scripts\activate`
3. `pip install -r requirements.txt`
4. `cp .env.example .env` and fill in your own keys
5. `git checkout -b <your-branch>`, using the exact branch name from the role table

**Every time you save and share work:**
1. `git status`: check that only files you own have changed. If another role's file changed, stop and undo that change first (`git restore <file>`).
2. `git add <your files>`. Add files by name, never `git add .` blindly. Make sure `.env` and `bot.db` are not listed.
3. `git commit -m "dev1: short description"` (use your role prefix).
4. `git fetch origin` then `git merge origin/main`. This brings teammates' merged work into your branch.
5. **If a conflict appears:**
   - Stop and run `git status`, then explain which files conflict.
   - If the conflict is in a file you own, resolve it together line by line.
   - If it's in someone else's file or a shared file, abort with `git merge --abort` and message the owner. A conflict there means a boundary was crossed.
6. Run your test script / the bot to confirm nothing broke.
7. `git push origin <your-branch>`
8. On GitHub, open a **Pull Request** into `main`. Another teammate glances at it and merges. Then everyone runs step 4 again.

---

## 7. Timeline (SGT)

- **Sun 18:00:** fakes merged; bot runs end-to-end on fake data.
- **Sun 23:00:** real AI + real DB merged.
- **Mon 09:00:** feature freeze, bug fixes only.
- **Mon 11:00:** full demo rehearsal on the demo bot.
- **Mon 12:30:** done. Submit GitHub link + README.

## 8. Demo flow (5 min)

1. `/start`: pick cohort and join the community.
2. Forward 3 items: an NHC message, a TAISP masterclass post and an NTULearn assignment. Show auto-tags and the private list.
3. Forward an updated poster with a changed deadline. The diff + change log appear and savers are notified.
4. `/browse` the public repository and Accept an item. A clash warning and crunch-week alert appear.
5. `/digest_now`: daily + weekly digest with "Relevant now" / "Start preparing".
6. Tap "Ask a senior" on the Berkeley exchange; a seeded senior gets the ping. Show the anonymised save count.
