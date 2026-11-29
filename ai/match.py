"""ai/match.py — "same item?" judgment + field diff. Owner: Dev 1."""

from shared.contract import ExtractedItem, Item, MatchResult


def _normalise(text: str) -> str:
    return " ".join(text.casefold().split())


def find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult:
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
