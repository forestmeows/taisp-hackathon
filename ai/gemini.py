"""Shared Gemini transport and safe errors for the synchronous AI entry points."""

import json
import re
from time import sleep
from typing import Callable, TypeVar

from dotenv import dotenv_values
from google import genai
from google.genai import errors, types
from httpx import TransportError


DEFAULT_MODEL = "gemini-3.8-flash"
FALLBACK_MODEL = "gemini-3.5-flash-lite"
TEMPORARY_STATUS_CODES = {429, 500, 503, 504}
Result = TypeVar("Result")


class GeminiError(RuntimeError):
    """An AI failure with a message safe to show to a Telegram user."""

    def __init__(self, message: str, *, category: str, stage: str) -> None:
        super().__init__(message)
        self.diagnostic = {"category": category, "stage": stage, "attempts": []}


def generate_json(
    contents: str | list[types.Part],
    prompt: str,
    schema: dict,
    *,
    validate: Callable[[dict], Result],
) -> Result:
    settings = dotenv_values(".env", encoding="utf-8-sig")
    key = settings.get("GEMINI_API_KEY")
    if not key:
        raise GeminiError("Gemini is not configured. Please contact the bot maintainer.",
                          category="configuration", stage="credentials")

    primary = (settings.get("GEMINI_MODEL") or DEFAULT_MODEL).removeprefix("models/")
    models = [primary] if primary == FALLBACK_MODEL else [primary, FALLBACK_MODEL]
    config = types.GenerateContentConfig(
        system_instruction=prompt,
        response_mime_type="application/json",
        response_schema=schema,
    )
    # Disable SDK retries so the application owns the total attempt count.
    options = types.HttpOptions(timeout=45000, retry_options=types.HttpRetryOptions(attempts=1))
    attempts = []
    with genai.Client(api_key=key, http_options=options) as client:
        for attempt, model in enumerate(models):
            safe_model = model if key not in model and re.fullmatch(r"gemini-[a-z0-9.-]{1,64}", model) else "redacted"
            info = {"model": safe_model}
            attempts.append(info)
            try:
                response = client.models.generate_content(model=model, contents=contents, config=config)
            except errors.APIError as error:
                info["http_status"] = error.code
                if error.code in (401, 403):
                    failure = GeminiError("Gemini access was denied. Please contact the bot maintainer.",
                                          category="access_denied", stage="request")
                    failure.diagnostic["attempts"] = attempts
                    raise failure from None
                if error.code not in TEMPORARY_STATUS_CODES:
                    failure = GeminiError(f"Gemini could not complete the request (HTTP {error.code}).",
                                          category="http_error", stage="request")
                    failure.diagnostic["attempts"] = attempts
                    raise failure from None
            except TransportError:
                info["failure"] = "transport"
            except ValueError:
                failure = GeminiError("Gemini returned an invalid response. Please try again.",
                                      category="invalid_response", stage="sdk_response")
                failure.diagnostic["attempts"] = attempts
                raise failure from None
            else:
                try:
                    return validate(_decode_object(response.text))
                except GeminiError as failure:
                    failure.diagnostic["attempts"] = attempts
                    raise

            if attempt == 0 and len(models) > 1:
                sleep(1)

    failure = GeminiError("Gemini is temporarily unavailable. Please try again shortly.",
                          category="temporary_failure", stage="request")
    failure.diagnostic["attempts"] = attempts
    raise failure


def _decode_object(text: str | None) -> dict:
    try:
        data = json.loads(text or "")
    except (ValueError, RecursionError):
        raise GeminiError("Gemini returned an invalid response. Please try again.",
                          category="invalid_response", stage="json_decode") from None
    if not isinstance(data, dict):
        raise GeminiError("Gemini returned an invalid response. Please try again.",
                          category="invalid_response", stage="json_object")
    return data
