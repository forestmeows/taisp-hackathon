"""ai/match.py — "same item?" judgment + field diff. Owner: Dev 1."""

from shared.contract import ExtractedItem, Item, MatchResult


def find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult:
    """Decide whether `new` is the same thing as one of `candidates`
    (same assignment/poster/event, possibly with updated details).
    If yes, return its id and the changed fields."""
    # TODO (Dev 1): shortlist by title / org_or_module, then ask Gemini (prompts.MATCH_PROMPT).
    raise NotImplementedError("TODO: Dev 1")
