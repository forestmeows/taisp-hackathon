"""bot/handlers.py — Telegram command and message handlers. Owner: Dev 3."""

from telegram import Update
from telegram.ext import ContextTypes


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/start — subscribe: pick cohort, opt in as senior, join the community."""
    # TODO (Dev 3)
    raise NotImplementedError("TODO: Dev 3")


async def handle_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Any forwarded/pasted text or photo -> extract() -> confirm / find_match() -> save or update."""
    # TODO (Dev 3)
    raise NotImplementedError("TODO: Dev 3")


async def browse(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/browse — public repository with Accept buttons and anonymised save counts."""
    # TODO (Dev 3)
    raise NotImplementedError("TODO: Dev 3")


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Button taps: confirm, fix, accept (-> check_clash), ask a senior."""
    # TODO (Dev 3)
    raise NotImplementedError("TODO: Dev 3")


async def digest_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/digest_now — send daily + weekly digest immediately (for the live demo)."""
    # TODO (Dev 3)
    raise NotImplementedError("TODO: Dev 3")
