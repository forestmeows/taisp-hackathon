"""bot/main.py — starts the bot and schedules digests. Owner: Dev 3.
Run with: python -m bot.main   (from the repo root, with your .venv activated)"""

import logging
import os
import sys
from datetime import time, timedelta, timezone

from dotenv import load_dotenv

# Load .env BEFORE importing our own modules, so they can read settings like USE_FAKE_DATA.
load_dotenv()

from telegram import BotCommand, Update  # noqa: E402
from telegram.ext import (  # noqa: E402
    Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters,
)

from bot import backend, handlers  # noqa: E402

SGT = timezone(timedelta(hours=8), "SGT")

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)   # hide one log line per Telegram request
log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("start", "Join / change cohort"),
    BotCommand("mylist", "Your list, most important first"),
    BotCommand("browse", "Public opportunities & events"),
    BotCommand("publish", "Share an opportunity/event to /browse"),
    BotCommand("reminders_now", "Daily urgent due-date reminder"),
    BotCommand("digest_now", "Weekly digest: relevant now / start preparing"),
    BotCommand("help", "Show the how-to guide"),
    BotCommand("cancel", "Stop what you're doing"),
]


async def _post_init(app: Application) -> None:
    """Runs once after the bot connects: shows the command menu in Telegram."""
    await app.bot.set_my_commands(COMMANDS)
    me = await app.bot.get_me()
    mode = "OFFLINE fake data + fake AI" if backend.USE_FAKE_DATA else "REAL Gemini AI + bot.db"
    log.info("Bot is running as @%s using %s — open Telegram and send /start", me.username, mode)


def main() -> None:
    """Load .env, build the Application, register handlers, schedule
    the daily 08:00 SGT and Sunday weekly digests, then run polling."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is missing. Copy .env.example to .env and paste your bot token from @BotFather.")

    # Generous timeouts so a slow network doesn't make Telegram time out on startup.
    app = (
        Application.builder()
        .token(token)
        .connect_timeout(30)
        .read_timeout(30)
        .post_init(_post_init)
        .build()
    )

    # Commands
    app.add_handler(CommandHandler("start", handlers.start))
    app.add_handler(CommandHandler("mylist", handlers.my_list))
    app.add_handler(CommandHandler("browse", handlers.browse))
    app.add_handler(CommandHandler("publish", handlers.publish))
    app.add_handler(CommandHandler("digest_now", handlers.digest_now))
    app.add_handler(CommandHandler(["reminders_now", "remind_now"], handlers.reminders_now))  # old name still works
    app.add_handler(CommandHandler("help", handlers.help_command))
    app.add_handler(CommandHandler("cancel", handlers.cancel))
    app.add_handler(CommandHandler("demo_setup", handlers.demo_setup))   # demo only, not in the menu
    app.add_handler(CommandHandler("demo_new_year", handlers.demo_new_year))  # demo only, not in the menu
    app.add_handler(CommandHandler("demo_push", handlers.demo_push))          # demo only, not in the menu
    # Button taps
    app.add_handler(CallbackQueryHandler(handlers.on_button))
    # Everything else: text (not commands), photos, and images sent as files — forwarded or not
    app.add_handler(MessageHandler(
        (filters.TEXT & ~filters.COMMAND) | filters.PHOTO | filters.Document.IMAGE, handlers.handle_input,
    ))
    app.add_error_handler(handlers.on_error)

    # Scheduled digests (needs python-telegram-bot[job-queue])
    if app.job_queue is None:
        log.warning("Job queue missing: run  pip install \"python-telegram-bot[job-queue]\"  for scheduled digests")
    else:
        app.job_queue.run_daily(handlers.send_daily_digests, time=time(8, 0, tzinfo=SGT), name="daily")
        # PTB numbers days 0 = Sunday ... 6 = Saturday
        app.job_queue.run_daily(handlers.send_weekly_digests, time=time(18, 0, tzinfo=SGT), days=(0,), name="weekly")
        # Checked daily; promotes everyone only once per academic year (1 August).
        app.job_queue.run_daily(handlers.check_new_academic_year, time=time(9, 0, tzinfo=SGT), name="new_year")

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
