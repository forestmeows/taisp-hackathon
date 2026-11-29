"""ai/match.py — "same item?" judgment + field diff. Owner: Dev 1."""

from difflib import SequenceMatcher
from datetime import datetime
import json
import re

from ai.gemini import GeminiError, generate_json
from ai.prompts import MATCH_PROMPT
from shared.contract import ExtractedItem, Item, Kind, MatchResult


MATCH_FIELDS = ("title", "kind", "source", "org_or_module", "deadline", "details",
                "action_needed", "link", "cohort_tags")
GENERIC_WORDS = {"the", "for", "and", "of", "to", "a", "an", "by", "deadline",
                 "extended", "extension", "announcement", "recruitment", "signups"}
TERM_ALIASES = {"nominations": "nomination", "elections": "election", "applications": "application"}
SHORTLIST_LIMIT = 8
SMALL_SOURCE_POOL = 3
CROSS_KIND_LABELS = {"event", "opportunity", "workshop", "session", "talk", "year",
                     "registration", "register", "application", "apply", "update"}


def _normalise(text: str) -> str:
    return " ".join(text.casefold().split())


def find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult:
    """Identify a supplied candidate, then compare the two items locally."""
    shortlist = {item.id: item for item in _shortlist(new, candidates)}
    if not shortlist:
        return MatchResult(is_same=False, reason="No plausible candidate.")

    decision = _judge(new, list(shortlist.values()))
    candidate_id = decision.get("candidate_id")
    reason = decision.get("reason")
    if not isinstance(reason, str) or not reason.strip() or "candidate_id" not in decision:
        raise GeminiError("Gemini returned an invalid matching response. Please try again.",
                          category="invalid_response", stage="matching_fields")
    if candidate_id is None:
        return MatchResult(is_same=False, reason=reason)
    if type(candidate_id) is not int or candidate_id not in shortlist:
        return MatchResult(is_same=False, reason="Gemini returned an ID outside the shortlist.")

    candidate = shortlist[candidate_id]
    if any(
        item.id != candidate_id
        and all(getattr(item, field) == getattr(candidate, field) for field in MATCH_FIELDS)
        for item in candidates
    ):
        return MatchResult(is_same=False, reason="Multiple indistinguishable candidates.")
    return MatchResult(True, candidate.id, _changes(new, candidate), reason)


def _shortlist(new: ExtractedItem, candidates: list[Item]) -> list[Item]:
    pool = {item.id: item for item in candidates}
    same_source_count = sum(item.kind == new.kind and item.source == new.source for item in pool.values())
    ranked = []
    for item in pool.values():
        same_kind = item.kind == new.kind
        if not same_kind and not _related_event_or_opportunity(new, item):
            continue
        similarity = _similarity(new, item)
        same_source = item.source == new.source
        if not same_kind or similarity >= 2 or (same_source and same_source_count <= SMALL_SOURCE_POOL):
            ranked.append((similarity + same_source, item))
    ranked.sort(key=lambda entry: (-entry[0], entry[1].id))
    return [item for _, item in ranked[:SHORTLIST_LIMIT]]


def _related_event_or_opportunity(new: ExtractedItem, candidate: Item) -> bool:
    if {new.kind, candidate.kind} != {Kind.EVENT, Kind.OPPORTUNITY} or new.source != candidate.source:
        return False
    if new.cohort_tags and candidate.cohort_tags and set(new.cohort_tags).isdisjoint(candidate.cohort_tags):
        return False
    shared_terms = _title_terms(new.title) & _title_terms(candidate.title)
    shared_terms -= CROSS_KIND_LABELS | {"y1", "y2", "y3", "y4"}
    shared_terms = {term for term in shared_terms if not term.isdecimal()}
    shared_link = bool(new.link and new.link == candidate.link)
    # These signals admit a candidate to Gemini. They do not establish identity.
    return len(shared_terms) >= 2 or (bool(shared_terms) and shared_link)


def _title_terms(title: str) -> set[str]:
    return {TERM_ALIASES.get(word, word) for word in re.findall(r"\w+", _normalise(title))} - GENERIC_WORDS


def _similarity(new: ExtractedItem, candidate: Item) -> float:
    title = _normalise(new.title)
    other = _normalise(candidate.title)
    organisation = re.findall(r"\w+", _normalise(new.org_or_module))
    other_org = re.findall(r"\w+", _normalise(candidate.org_or_module))
    left_org, right_org = "".join(organisation), "".join(other_org)
    same_org = bool(left_org and right_org) and (
        left_org == right_org
        or left_org in _initials(other_org)
        or right_org in _initials(organisation)
    )
    same_org |= _mentions_organisation(candidate.details, organisation) or _mentions_organisation(
        new.details, other_org,
    )
    words = _title_terms(title)
    other_words = _title_terms(other)
    title_similarity = SequenceMatcher(None, title, other).ratio() if title and other else 0
    org_similarity = SequenceMatcher(None, left_org, right_org).ratio() if left_org and right_org else 0
    return (
        4 * bool(new.link and new.link == candidate.link)
        + 3 * bool(title and title == other)
        + min(len(words & other_words), 3)
        + title_similarity
        + (2 if same_org else org_similarity)
    )


def _mentions_organisation(details: str, words: list[str]) -> bool:
    # Generic initials like NTU or NHC alone are weak evidence in a description.
    return len(words) >= 2 and bool(re.search(
        r"\b" + re.escape(" ".join(words)) + r"\b",
        " ".join(re.findall(r"\w+", _normalise(details))),
    ))


def _initials(words: list[str]) -> set[str]:
    aliases = {"".join(word[0] for word in words)}
    if len(words) >= 3 and words[0] == "ntu":
        aliases.add("".join(word[0] for word in words[1:]))
    return aliases


def _judge(new: ExtractedItem, shortlist: list[Item]) -> dict:
    # Send matching fields only. Storage ownership and user IDs stay local.
    def payload(item: ExtractedItem | Item) -> dict:
        return {field: getattr(item, field) for field in MATCH_FIELDS}

    contents = json.dumps({
        "announcement": payload(new),
        "candidates": [{"id": item.id, **payload(item)} for item in shortlist],
    }, default=str, ensure_ascii=False)
    return generate_json(
        contents,
        MATCH_PROMPT,
        {
            "type": "OBJECT",
            "properties": {
                "candidate_id": {"type": "INTEGER", "nullable": True},
                "reason": {"type": "STRING"},
            },
            "required": ["candidate_id", "reason"],
        },
        validate=_validate_decision,
    )


def _validate_decision(data: dict) -> dict:
    if "candidate_id" not in data or not isinstance(data.get("reason"), str) or not data["reason"].strip():
        raise GeminiError("Gemini returned an invalid matching response. Please try again.",
                          category="invalid_response", stage="matching_fields")
    return data


def _changes(new: ExtractedItem, candidate: Item) -> dict[str, tuple[object, object]]:
    update = _normalise(f"{new.title} {new.details} {new.action_needed}")
    correction = bool(re.search(
        r"\b(extended|extending|extension|corrected|correction|rescheduled|"
        r"new deadline|updated deadline|deadline (?:has been |was )?(?:moved|changed))\b", update,
    ))
    scoped = bool(re.search(r"\b(only|role-specific|group leaders?|gls?)\b", update))
    deadline_withdrawn = re.search(
        r"\b(?:the )?(?:(?:registration|application|submission|sign-up) )?"
        r"deadline (?:has been|is) (?:withdrawn|removed|cancelled)\b|"
        r"\bthere is no longer a (?:registration |application |submission )?deadline\b",
        update,
    )
    deadline = candidate.deadline
    if not scoped:
        if deadline_withdrawn and new.deadline is None:
            deadline = None
        elif new.deadline and (deadline is None or correction):
            deadline = new.deadline

    details = candidate.details
    if details and deadline != candidate.deadline and (correction or deadline_withdrawn):
        label = "withdrawn" if deadline is None else "superseded by the new deadline"
        details = f"Original announcement (previous cutoff {label}):\n{details}"
    details = _append_update(details, new.details, "Announcement update")
    if candidate.link and new.link and candidate.link != new.link:
        details = _append_update(details, new.link, "Additional link")

    action = candidate.action_needed
    if candidate.deadline and deadline and deadline != candidate.deadline:
        action = _reconcile_action_cutoff(action, candidate.deadline, deadline)

    updated = {
        "title": candidate.title or new.title,
        "org_or_module": candidate.org_or_module or new.org_or_module,
        "deadline": deadline,
        "details": details,
        "action_needed": _append_update(action, new.action_needed, "Follow-up instructions"),
        "link": candidate.link or new.link,
        "cohort_tags": candidate.cohort_tags or new.cohort_tags,
    }
    return {
        field: (getattr(candidate, field), value)
        for field, value in updated.items()
        if getattr(candidate, field) != value
    }


def _reconcile_action_cutoff(action: str, previous: datetime, current: datetime) -> str:
    """Replace a single explicit reference to the old cutoff, retaining the rest."""
    date = rf"0?{previous.day}\s+(?:{previous:%B}|{previous:%b})\.?\s+{previous.year}"
    period = "am" if previous.hour < 12 else "pm"
    minutes = f":{previous.minute:02d}"
    if previous.minute == 0:
        minutes = rf"(?:{minutes})?"
    twelve_hour = rf"{previous.hour % 12 or 12}{minutes}\s*{period}"
    clock = rf"(?:{previous:%H:%M}|{previous:%H%M}\s*h|{twelve_hour})"
    reference = re.compile(
        rf"(?P<label>\b(?:by|before|until|deadline\s*(?:is|:))\s*)"
        rf"{date}(?:\s+at|,)\s*{clock}(?:\s+SGT)?"
        r"(?=\s*(?:[.,;!?)]|$|\b(?:and|to|via|on|through|for)\b))", re.IGNORECASE,
    )
    matches = list(reference.finditer(action))
    formatted = f"{current.day} {current:%B %Y at %H:%M} SGT"
    if len(matches) == 1 and previous.second == 0 and current.second == 0:
        return reference.sub(lambda match: match["label"] + formatted, action)
    if action.strip() and re.search(r"\b(?:by|before|until|deadline|cutoff)\b", action, re.IGNORECASE):
        old_label = f"{previous.day} {previous:%B %Y at %H:%M} SGT"
        return (
            f"Current cutoff: {formatted}. The former general cutoff ({old_label}) is superseded. "
            f"Original instructions (other requirements still apply): {action}"
        )
    return action


def _append_update(original: str, addition: str, label: str) -> str:
    addition = addition.strip()
    if not addition or _normalise(addition) in _normalise(original):
        return original
    return f"{original}\n\n{label}: {addition}" if original else addition


def fake_find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult:
    """Decide whether `new` is the same thing as one of `candidates`
    (same assignment/poster/event, possibly with updated details).
    If yes, return its id and the changed fields."""
    title = _normalise(new.title)
    organisation = _normalise(new.org_or_module)
    for candidate in candidates:
        if (
            candidate.kind != new.kind
            or _normalise(candidate.title) != title
            or _normalise(candidate.org_or_module) != organisation
        ):
            continue

        # Title and organisation already match after normalisation.
        # Compare only fields that can represent a substantive update.
        changes = {}
        for field in ("source", "deadline", "details", "action_needed", "link", "cohort_tags"):
            old_value = getattr(candidate, field)
            new_value = getattr(new, field)
            if old_value != new_value:
                changes[field] = (old_value, new_value)

        return MatchResult(
            is_same=True,
            existing_item_id=candidate.id,
            changes=changes,
            reason="Same title, organisation or module, and item kind.",
        )

    return MatchResult(is_same=False, reason="No candidate matched.")
