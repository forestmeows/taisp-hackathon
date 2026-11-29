# 🎯 TAISP Deadline Sniper

A Telegram bot for **NTU Turing AI Scholars Programme (TAISP)** scholars, who drown in unopened NHC chats, forwarded announcements, posters, emails and NTULearn pages.

**Forward or paste anything** to the bot (a Telegram message, a poster photo, an email, an NTULearn assignment page). Gemini reads it, tags it **🎓 TAISP / 🏠 NHC / 🏛 NTU / 👤 PERSONAL**, and keeps one private, prioritised list with reminders.

## Features

| | What it does |
|---|---|
| 📥 **One inbox** | Forward or paste any message, email, or screenshot/poster. Gemini vision extracts title, deadline, action, cohort and source. It reads captions, text and images automatically, so a caption like *SC1303 Exam on 5 December worth 15%* is used alongside the screenshot. |
| 🧠 **Smart extraction** | Clean titles with module code + weightage (*"SC1303 Quiz for Part III (15%)"*). Exam/quiz/event dates become the deadline. A date with no time is set to 11:59 PM that day (noted in details). A date with no year uses this year, or next year if that date is more than 30 days ago. |
| 🤔 **Confirm?** | If the AI is under 70% sure, you get ✅ Confirm / ✏️ Fix / 🗑 Discard instead of a guess. |
| 🔁 **Same item?** | New posts are matched against what's already tracked. You see the diff (e.g. deadline 2 Dec → 9 Dec), a change log is kept, and **everyone who saved it gets a Telegram update**. |
| 📋 **/mylist** | Your upcoming items, sorted 🔴 High → 🟡 Medium → 🟢 Low, then by deadline. Each item has **🔼 Priority**, **✏️ Edit**, **📎 Original Message** and **✅ Done / Delete** buttons. Expired items are hidden automatically. |
| 📎 **Original Message** | Every save remembers the Telegram message it came from (forward, pasted text or screenshot). Tap 📎 Original Message and the bot replies to that exact message so you can see the source again. If you deleted it, the bot says so and hides the button. |
| ✏️ **Edit** | Tap ✏️ Edit, then reply `Title \| 2026-12-05 14:00 \| Details` or just what changes (`date: 5 Dec 2pm`, `time: 4pm`, `title: ...`, `details: ...`, `action: ...`, `date: none`). Saved to SQLite with a change log. |
| 🔒 **Publisher-only edits** | A public item can only be changed by **its publisher** (enforced in `data/db.py`, so important details can't be overwritten). If anyone else forwards a newer version, they get **📨 Send to publisher** (the publisher receives the diff) or **➕ Save my own copy**. |
| 📢 **/browse** | Public TAISP repository, most popular in your cohort first, with anonymised counts ("9 in your cohort saved this"), **✅ Accept** (with clash and crunch-week check) and **🙋 Ask a senior**. Items freshly shared by members appear first (🆕). |
| 📢 **/publish** | **Any member can publish in one step.** Send `/publish`, then forward, paste or screenshot the opportunity/event, and it goes straight to `/browse` for every TAISP scholar. Shortcuts: `/publish <pasted text>`, or a photo captioned `/publish`. It does **not** go on your /mylist (count starts at 0); ✅ Accept it like anyone else. If you'd already saved it, that item is published and stays on your list (no duplicate). You stay the publisher, with ✏️ Edit / 🎯 Set Quota / 🗑️ Unpublish under it in `/browse`. Assignments, exams, 👤 PERSONAL and expired items can't be published (they're saved privately instead, with the reason). Normal forwards just save to /mylist, with a **📢 Share to Public /browse** button on opportunities/events if you decide later. |
| 🎯 **Quota & demand** | Publishers can tap **🎯 Set Quota** in `/browse` (or `quota: 3` in ✏️ Edit). Every item shows its anonymised cohort count, plus **⚠️ Oversubscribed (12 saved · 3 slots)** when saves exceed the quota, or **🔥 High demand** at 10+ saves with no quota. **✅ Accept is never blocked**: each scholar decides. |
| 🗑️ **Unpublish** | The publisher sees **🗑️ Unpublish** in `/browse`. It removes the item from `/browse` for everyone (it stays on the publisher's `/mylist` only if they had accepted it). Anyone who had saved it keeps a private copy and gets a message. |
| ⌛ **Expired items** | Past-deadline items disappear from `/browse` and `/mylist` automatically, but stay in the database so a late "deadline extended" post can still update them. |
| 🎓 **New academic year** | **Y1s are never asked to be mentors** at `/start` (they haven't done exchanges or internships yet). Every **1 August** (start of NTU's academic year) everyone moves up a year automatically (Y1→Y2→Y3→Y4; Y4 stays). Each scholar gets a "🎓 You're now Y2" message, and anyone who isn't a mentor yet is invited with **🙋 Yes, I'll mentor / Not now**. It never promotes twice, and catches up if the bot was off that day. The date is `NEW_YEAR_MONTH/DAY` in `bot/academic_year.py`. |
| 🔥 **Crunch weeks** | Warns when 4+ deadlines land in the same week. |
| ☀️ **/reminders_now** (daily) | The urgent list: due within 3 days (plus your 🔴 High items this week), sorted by priority. Pushed automatically every day at 08:00 SGT. |
| 📅 **/digest_now** (weekly) | The big picture: one month ahead, split into **Relevant now / Start preparing** for your cohort, with crunch-week warnings. Pushed automatically every Sunday. Private items never appear in anyone else's views. |

**Default priority:** 🔴 High if due within 3 days, an exam, or from TAISP. 🟡 Medium if due within 7 days, an assignment or an opportunity. 🟢 Low otherwise. Tap 🔼 to override it (Low → Medium → High → Low). Overrides are saved in `bot/priority_prefs.json`.

## Setup (once per laptop)

You need **Python 3.11+**. Run every command from the repo folder (`taisp-hackathon`).

**Windows (PowerShell)**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
copy .env.example .env
notepad .env
```

**Mac**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
open -e .env
```

### `.env` keys

| Key | What to put |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Your **own** test bot token from [@BotFather](https://t.me/BotFather) (`/newbot`). Two laptops running the same token causes a "Conflict" error. |
| `GEMINI_API_KEY` | A free key from [Google AI Studio](https://aistudio.google.com/apikey). |
| `GEMINI_MODEL` | `gemini-3.8-flash` (the bot falls back to `gemini-3.5-flash-lite` automatically). |
| `DB_PATH` | `bot.db` |
| `USE_FAKE_DATA` | *(optional)* Leave it out or set `0` for the real bot. Set `1` for an **offline backup**: in-memory fake data plus fake AI, with no Gemini needed (resets on restart). |

`.env`, `bot.db`, `bot/priority_prefs.json` and `bot/academic_year.json` hold private/runtime data. **Never commit them.**

## Run

```bash
python -m data.seed      # (re)create bot.db with demo data. WIPES all users. Stop the bot first.
python -m bot.main       # start the bot; Ctrl+C to stop
```
When the terminal says `Bot is running as @yourbot`, open the bot in Telegram and send `/start`.

After re-seeding, delete `bot/priority_prefs.json` and run `/start` again in Telegram, because the seed removes every user.

### Bot commands

| Command | What it does |
|---|---|
| `/start` | Join, or change cohort / senior setting. Ends with the How-to guide. |
| `/help` | Shows the same How-to guide again |
| `/mylist` | Your list, most important first (🔼 Priority · ✏️ Edit · 📎 Original Message · ✅ Done) |
| `/browse` | Public TAISP opportunities & events (✅ Accept · 🙋 Ask a senior; on items you published: 🎯 Set Quota · ✏️ Edit · 🗑️ Unpublish) |
| `/publish` | Share an opportunity/event to `/browse`: send it next, or `/publish <text>`, or a photo captioned `/publish` (expires after 10 min) |
| `/reminders_now` | ☀️ Daily urgent reminder now (due within 3 days, by priority). `/remind_now` also works. |
| `/digest_now` | 📅 Weekly digest now (Relevant now / Start preparing) |
| `/cancel` | Stop an Edit / Fix / Ask in progress |
| `/demo_push` | Demo only: fires the **real** automatic jobs (8:00 AM daily reminder + Sunday weekly digest) in 20 s for every subscribed scholar. Optional delay: `/demo_push 60` |
| `/demo_new_year` | Demo only: moves just **you** up one year, as 1 August would, and shows the mentor invitation |
| `/demo_setup` | Demo only: copies the seeded demo coursework onto your list; if you're a senior, links you to every public item so you receive "Ask a senior" pings |

**Database upgrades are automatic.** When a new column is added (like the 📎 Original Message columns or `items.quota`), `data/db.py` adds it to your existing `bot.db` the next time the bot starts. You don't need to re-seed.

### Editing tips

| Reply after ✏️ Edit | Changes |
|---|---|
| `SC1303 Quiz 2 (15%) \| 2026-12-05 14:00 \| LT2A, closed book` | title, deadline, details |
| `- \| 5 Dec 2pm` | only the deadline |
| `5 Dec` | only the deadline (11:59 PM) |
| `time: 4pm` | only the time |
| `title: ...` / `details: ...` / `action: ...` (one per line, any mix) | those fields |
| `date: none` | removes the deadline |
| `quota: 3` / `quota: none` | sets / removes the slots (items you published) |

The same formats work after **✏️ Fix** on a low-confidence item.

### Tests (no Telegram needed)

```bash
python -m scripts.try_data              # Dev 2: database, planner and digest checks (uses a throwaway DB)
python -m scripts.try_ai --self-test    # Dev 1: offline AI checks
python -m scripts.try_ai samples/06_taisp_information_session.txt   # real Gemini call on one sample (uses your quota)
```

## 🎬 5-minute live demo

### Before the pitch (15 min before)

1. `python -m scripts.try_data` should say "checks passed".
2. Stop the bot, then `python -m data.seed` and delete `bot/priority_prefs.json`.
3. `python -m bot.main` should say "using REAL Gemini AI + bot.db". **Only one laptop may run the bot.**
4. **Clear both Telegram chats** with the bot (old buttons point at old, re-seeded items).
5. **Presenter phone (A):** `/start` → **Y2** → **No**, then `/demo_setup`.
6. **Second phone (B, "senior"):** `/start` → **Y4** → **Yes**, then `/demo_setup`, then `/browse` → **✅ Accept** on *[DEMO] Y3 Berkeley exchange*.
7. Put both phones on screen-mirror or a visualiser so judges can see **B buzz**.
8. Have these two texts ready to paste (in Notes):

```
From TAISP Office: TAISP Y2 Research Showcase. We are looking for 4 student presenters to share their research projects on Saturday, 12 December 2026, 2:00 pm to 5:00 pm at LT2A. Sign-up deadline: 7 December 2026, 11:59 PM via the Google Form.
```
```
UPDATE from TAISP Office: The sign-up deadline for the TAISP Y2 Research Showcase has been extended to 10 December 2026, 11:59 PM. All other details are unchanged.
```

9. Rehearse once, from steps 0:20 to 1:40 below, since Gemini decides the match. Then `/browse` → 🗑️ Unpublish the Showcase on A to reset.

### Script

| Time | Do this (A = presenter, B = second phone) | Judges see |
|---|---|---|
| 0:00 | "TAISP scholars get 40+ unread TAISP / NHC / NTU messages a week. This bot is one inbox." | — |
| 0:20 | **A:** send `/publish`, then paste the **Showcase** text | Gemini → 🎓 TAISP · Opportunity · deadline Mon 7 Dec → **"Published to /browse for all TAISP scholars!"** with **0 saved** |
| 0:40 | Point out: it's *not* in A's /mylist (publishers ✅ Accept like everyone), and only A sees 🎯 Set Quota / ✏️ Edit / 🗑️ Unpublish | Community repository, publisher-protected |
| 0:55 | **B:** `/browse` → top item is **🆕 Newly shared…** → **✅ Accept** | Community repository; anonymised counts |
| 1:10 | **A:** tap **🎯 Set Quota** → `4` | "🎯 1 saved · 4 slots". Over quota it shows ⚠️ Oversubscribed, but ✅ Accept is never blocked |
| 1:25 | **A:** paste the **UPDATE** text (with or without `/publish`) → **✅ Yes, update it** | Diff 7 Dec → 10 Dec, change log, **B buzzes 🔔 Update** |
| 1:50 | *(optional)* **B:** paste the same UPDATE | 🔒 "Only its publisher can change it" → 📨 Send to publisher → **A gets the suggestion** |
| 2:10 | **A:** `/browse` → **✅ Accept** on *Y3 Berkeley exchange* | "9 in your cohort saved this" + **🔥 High demand** · **⚠️ Clash** with SC1005/SC2001 · **🔥 Crunch week** |
| 2:40 | **A:** **🙋 Ask a senior** on Berkeley → "How hard was the essay?" | **B buzzes** with the question |
| 3:00 | **A:** send a **real NTULearn screenshot** of an upcoming assignment/quiz | Clean title with module code + weightage (add a caption if they're not visible), 🏛 NTU tag, deadline |
| 3:30 | **A:** `/mylist` → **🔼 Priority** on it → **✏️ Edit** → `time: 2pm` → **📎 Original Message** → **✅ Done** on the quiz | Sorted High → Low; edits in place; bot replies to the exact screenshot |
| 4:10 | **A:** `/demo_push`, then put the phone down. "Normally this arrives at 8 AM and on Sundays, so I've brought it forward" | ~20 s later **both phones buzz on their own**: ☀️ daily urgent list (priority-sorted), then 📅 weekly **Relevant now / Start preparing** + crunch warning. Fallback: `/reminders_now`, `/digest_now` |
| 4:40 | "Sem 2 ready: one Python process + SQLite, runs on any small server; the TAISP Office can publish to /browse today." | — |

**On-stage tips**
- Send **one** item at a time and wait for the reply (Gemini takes 3–10 s). Don't send photo albums.
- If you tapped ✏️ Edit and then paste a new announcement by mistake, the bot notices and treats it as a new item.
- The bundled `samples/` are real but **past-dated** (e.g. sample 06's sign-up closed 16 Nov 2026). The bot correctly says they've passed and hides them from /mylist and /browse, so use the Showcase texts above for anything live.
- Telegram's `/` menu can take a minute to refresh. Typing commands always works.

**If wifi or Gemini dies:** Ctrl+C, add `USE_FAKE_DATA=1` to `.env`, run `python -m bot.main` (everything is in memory and resets on restart). Then:
- `/start`, then `/publish`, then paste `demo: taisp year 2 masterclass` → `/browse`
- `demo: cropped nhc announcement` → Confirm? / ✏️ Fix
- `demo: berkeley exchange revised` → 🔒 publisher-only update → 📨 Send to publisher
- `/mylist`, `/reminders_now`, `/digest_now`

Remove the line again afterwards.

## Project structure

```
ai/       Dev 1: Gemini extraction (extract.py) + "same item?" matching (match.py)
data/     Dev 2: SQLite storage (db.py), clash/crunch planner, digests, demo seed
bot/      Dev 3: Telegram bot
  main.py        starts the bot, schedules digests
  handlers.py    every command, message and button
  messages.py    message text + button layouts
  backend.py     the ONE switch between real ai/+data/ and the offline fakes
  priority.py    priority rules + bot/priority_prefs.json
  fakes.py       offline in-memory backup (USE_FAKE_DATA=1)
shared/contract.py   the agreed data shapes + function signatures
samples/             real announcement screenshots/texts for testing
```

Team rules (roles, branches, safe Git routine) are in `CLAUDE.md` / `AGENTS.md`.
