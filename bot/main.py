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

from bot import handlers  # noqa: E402

SGT = timezone(timedelta(hours=8), "SGT")

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)   # hide one log line per Telegram request
log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("start", "Join / change cohort"),
    BotCommand("mylist", "Your sorted list"),
    BotCommand("browse", "Public opportunities & events"),
    BotCommand("digest_now", "Get your digest now"),
    BotCommand("help", "How to use the bot"),
    BotCommand("cancel", "Stop what you're doing"),
]


async def _post_init(app: Application) -> None:
    """Runs once after the bot connects: shows the command menu in Telegram."""
    await app.bot.set_my_commands(COMMANDS)
    me = await app.bot.get_me()
    log.info("Bot is running as @%s — open Telegram and send /start", me.username)


def main() -> None:
    """Load .env, build the Application, register handlers, schedule
    the daily 08:00 SGT and Sunday weekly digests, then run polling."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is missing. Copy .env.example to .env and paste your bot token from @BotFather.")

    app = Application.builder().token(token).post_init(_post_init).build()

    # Commands
    app.add_handler(CommandHandler("start", handlers.start))
    app.add_handler(CommandHandler("mylist", handlers.my_list))
    app.add_handler(CommandHandler("browse", handlers.browse))
    app.add_handler(CommandHandler("digest_now", handlers.digest_now))
    app.add_handler(CommandHandler("help", handlers.help_command))
    app.add_handler(CommandHandler("cancel", handlers.cancel))
    # Button taps
    app.add_handler(CallbackQueryHandler(handlers.on_button))
    # Everything else: text (not commands) and photos, forwarded or not
    app.add_handler(MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.PHOTO, handlers.handle_input))
    app.add_error_handler(handlers.on_error)

    # Scheduled digests (needs python-telegram-bot[job-queue])
    if app.job_queue is None:
        log.warning("Job queue missing: run  pip install \"python-telegram-bot[job-queue]\"  for scheduled digests")
    else:
        app.job_queue.run_daily(handlers.send_daily_digests, time=time(8, 0, tzinfo=SGT), name="daily")
        # PTB numbers days 0 = Sunday ... 6 = Saturday
        app.job_queue.run_daily(handlers.send_weekly_digests, time=time(18, 0, tzinfo=SGT), days=(0,), name="weekly")

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
