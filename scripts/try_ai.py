"""Try the AI with a sample file or run its offline self-test."""

import argparse
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from pprint import pprint
import sys

from ai.extract import extract
from ai.match import find_match
from shared.contract import Cohort, Item, Kind, Source


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"}


def _self_test() -> None:
    if not __debug__:
        raise SystemExit("Run --self-test without Python's -O option so assertions are enabled.")

    original = extract(text="demo: berkeley exchange original")
    fields = asdict(original)
    fields.pop("confidence")
    # Add the database metadata to build a stored item entirely in memory.
    timestamp = datetime.fromisoformat("2026-11-29T18:00:00+08:00")
    stored = Item(
        id=42, owner_id=1, is_public=False,
        created_at=timestamp, updated_at=timestamp, **fields,
    )

    def high_confidence() -> None:
        item = extract(text="demo: taisp year 2 masterclass")
        assert item.confidence == 0.95, "Expected confidence 0.95"
        assert item.source is Source.TAISP and item.kind is Kind.EVENT, "Wrong source or kind"
        assert item.cohort_tags == [Cohort.Y2], "Expected Y2 cohort"

    def low_confidence() -> None:
        item = extract(text="demo: cropped nhc announcement")
        assert item.confidence == 0.45, "Expected confidence 0.45"
        assert item.deadline is None, "Expected an unknown deadline"
        assert item.source is Source.NHC, "Expected NHC source"

    def updated_deadline() -> None:
        revised = extract(text="demo: berkeley exchange revised")
        result = find_match(revised, [stored])
        assert result.is_same and result.existing_item_id == stored.id, "Expected the stored match"
        assert result.changes == {
            "deadline": (
                datetime.fromisoformat("2026-12-05T17:00:00+08:00"),
                datetime.fromisoformat("2026-12-12T17:00:00+08:00"),
            ),
        }, "Expected only the December 5 to December 12 deadline change"

    def identical_repost() -> None:
        result = find_match(original, [stored])
        assert result.is_same and result.existing_item_id == stored.id, "Expected the stored match"
        assert result.changes == {}, "Expected no changes"

    def unrelated_item() -> None:
        result = find_match(replace(original, title="Tokyo Exchange"), [stored])
        assert not result.is_same and result.existing_item_id is None, "Expected no match"
        assert result.changes == {}, "Expected no changes"

    def empty_candidates() -> None:
        result = find_match(original, [])
        assert not result.is_same and result.existing_item_id is None, "Expected no match"
        assert result.changes == {}, "Expected no changes"

    cases = (
        ("High-confidence extraction", high_confidence),
        ("Low-confidence extraction", low_confidence),
        ("Updated deadline detection", updated_deadline),
        ("Identical repost", identical_repost),
        ("Unrelated item", unrelated_item),
        ("Empty candidate list", empty_candidates),
    )
    failures = 0
    for label, check in cases:
        try:
            check()
        except AssertionError as error:
            failures += 1
            print(f"FAIL {label}: {error}")
        else:
            print(f"PASS {label}")
    print(f"{len(cases) - failures} passed, {failures} failed")
    if failures:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("file", nargs="?", type=Path, help="Text or image sample")
    mode.add_argument("--self-test", action="store_true", help="Run offline checks")
    args = parser.parse_args()
    if args.self_test:
        _self_test()
        return

    path = args.file
    suffix = path.suffix.lower()
    try:
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        if suffix == ".txt":
            item = extract(text=path.read_text(encoding="utf-8-sig"))
        elif suffix in IMAGE_SUFFIXES:
            item = extract(image_bytes=path.read_bytes())
        else:
            raise ValueError(f"Unsupported file type: {suffix or '(no extension)'}")
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from None

    fields = asdict(item)
    fields["kind"] = item.kind.value
    fields["source"] = item.source.value
    fields["deadline"] = item.deadline.isoformat() if item.deadline else None
    fields["cohort_tags"] = [cohort.value for cohort in item.cohort_tags]
    pprint(fields, sort_dicts=False)


if __name__ == "__main__":
    main()
