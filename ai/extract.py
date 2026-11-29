"""ai/extract.py — screenshot/text -> ExtractedItem. Owner: Dev 1."""

from shared.contract import ExtractedItem


def extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    """Turn a forwarded message, pasted text and/or photo into one ExtractedItem.
    At least one of text / image_bytes is given.
    Tags Source (reads chat header/sender in screenshots), Kind, cohort, and sets confidence."""
    # TODO (Dev 1): first push a FAKE version that returns a hardcoded ExtractedItem,
    # then replace with a real google-genai call using prompts.EXTRACT_PROMPT.
    raise NotImplementedError("TODO: Dev 1")
