"""Check fixture labels offline, or evaluate approved samples with --live."""

import argparse
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from ai.extract import extract
from ai.gemini import GeminiError
from ai.match import find_match
from shared.contract import Cohort, ExtractedItem, Item, Kind, Source


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
CACHE = ROOT / ".venv" / "ai-evaluation.json"
FIELDS = ("kind", "source", "deadline", "cohort_tags")


def _deadline(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Fixture deadline must include a UTC offset.")
    return parsed


def _item(fields: dict) -> ExtractedItem:
    return ExtractedItem(**(fields | {
        "kind": Kind(fields["kind"]),
        "source": Source(fields["source"]),
        "deadline": _deadline(fields["deadline"]),
        "cohort_tags": [Cohort(tag) for tag in fields["cohort_tags"]],
    }))


def _save(cache: dict) -> None:
    CACHE.parent.mkdir(exist_ok=True)
    pending = CACHE.with_suffix(".tmp")
    pending.write_text(json.dumps(cache, default=datetime.isoformat, indent=2), encoding="utf-8")
    pending.replace(CACHE)


def _report(label: str, expected: object, actual: object) -> bool:
    passed = expected == actual
    print(f"  {'PASS' if passed else 'FAIL'} {label} | expected {expected!s} | actual {actual!s}")
    return passed


def _evaluate_sample(name: str, expected: ExtractedItem, cache: dict, live: bool) -> bool | None:
    print(name)
    data = (SAMPLES / name).read_bytes()
    digest = sha256(data).hexdigest()
    entries = cache["samples"]
    if name not in entries and live:
        entry = {"sha256": digest}
        try:
            item = extract(text=data.decode("utf-8-sig")) if name.endswith(".txt") else extract(image_bytes=data)
            entry["actual"] = asdict(item)
            entry["actual"]["deadline"] = item.deadline.isoformat() if item.deadline else None
        except Exception as error:
            # Keep raw provider errors and announcement contents out of the console.
            entry["error"] = type(error).__name__
            if isinstance(error, GeminiError):
                entry["diagnostic"] = error.diagnostic
        entries[name] = entry
        _save(cache)

    entry = entries.get(name)
    if entry is None:
        print("  Pending approved live extraction.")
        return None
    if entry["sha256"] != digest:
        print("  ERROR sample has changed since the cached attempt.")
        return False
    if "error" in entry:
        print(f"  ERROR extraction failed ({entry['error']}).")
        if "diagnostic" in entry:
            print(f"  {json.dumps(entry['diagnostic'])}")
        return False
    actual = _item(entry["actual"])
    checks = []
    for field in FIELDS:
        left, right = getattr(expected, field), getattr(actual, field)
        if field == "cohort_tags":
            left, right = (sorted({tag.value for tag in tags}) for tags in (left, right))
        checks.append(_report(field, left, right))
    print("  MANUAL title, details and action_needed (see local cache and fixture flags).")
    return all(checks)


def _evaluate_pair(pair: dict, labels: dict, cache: dict, live: bool) -> bool | None:
    original, revised = pair["original"], pair["revised"]
    print(f"{original} -> {revised}")
    key = f"{original} -> {revised}"
    entries = [cache["samples"].get(name, {}) for name in (original, revised)]
    if any(
        "actual" not in entry or entry["sha256"] != sha256((SAMPLES / name).read_bytes()).hexdigest()
        for name, entry in zip((original, revised), entries)
    ):
        print("  Pending two successful, current extractions.")
        return False if live else None

    first, update = (_item(entry["actual"]) for entry in entries)
    fields = asdict(first)
    fields.pop("confidence")
    stamp = datetime.fromisoformat("2026-11-29T00:00:00+08:00")
    stored = Item(id=1, owner_id=0, is_public=False, created_at=stamp, updated_at=stamp, **fields)
    if key not in cache["pairs"] and live:
        try:
            cache["pairs"][key] = asdict(find_match(update, [stored]))
        except Exception as error:
            cache["pairs"][key] = {"error": type(error).__name__}
            if isinstance(error, GeminiError):
                cache["pairs"][key]["diagnostic"] = error.diagnostic
        _save(cache)
    result = cache["pairs"].get(key)
    if result is None:
        print("  Pending approved live matching.")
        return None
    if "error" in result:
        print(f"  ERROR matching failed ({result['error']}).")
        if "diagnostic" in result:
            print(f"  {json.dumps(result['diagnostic'])}")
        return False
    changes = result["changes"]
    checks = [
        _report("identity", pair["expected_is_same"], result["is_same"]),
        _report("preserved candidate ID", stored.id, result["existing_item_id"]),
    ]
    if original.startswith("02a_"):
        checks.append(_report("general deadline untouched", False, "deadline" in changes))
        print("  MANUAL check Group Leader-only scope and original cutoff for other roles.")
    else:
        target = [_deadline(labels[name]["expected"]["deadline"]) for name in (original, revised)]
        deadline_change = changes.get("deadline")
        observed = [
            value if isinstance(value, datetime) else _deadline(value) for value in deadline_change
        ] if deadline_change is not None else None
        checks.append(_report("nomination deadline change", target, observed))
        print("  MANUAL apply the cached diff and check that nomination requirements, campaign, rally and voting details survive.")
    cleared = sorted(field for field, (old, new) in changes.items()
                     if old and not new and field != "deadline")
    checks.append(_report("known fields cleared", [], cleared))
    return all(checks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send selected fixtures to Gemini")
    parser.add_argument("--sample", action="append", help="Select a fixture by filename (repeatable)")
    args = parser.parse_args()

    manifest = json.loads((SAMPLES / "expected_outputs.json").read_text(encoding="utf-8"))
    labels = manifest["samples"]
    files = {path.name for path in SAMPLES.iterdir() if path.is_file() and path.name not in {
        ".gitkeep", "expected_outputs.json",
    }}
    print(f"{len(files)} sample files, {len(labels)} labels")
    if files != labels.keys():
        parser.error(f"Unlabelled files: {sorted(files - labels.keys())}. Missing files: {sorted(labels.keys() - files)}.")
    selected = set(args.sample or labels)
    if selected - files:
        parser.error(f"Unknown samples: {sorted(selected - files)}.")
    expected = {name: _item(label["expected"]) for name, label in labels.items()}
    print("Privacy preflight: CCDS texts contain personal contact details. The academic images contain private course information.")
    print("The NHCC notices contain internal election information and the revision shows email metadata.")
    print("Check the redacted recruitment screenshot and approval to share all selected files before using --live.")
    print(f"Local results and manual-review fields: {CACHE}")
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {"samples": {}, "pairs": {}}
    checks = [_evaluate_sample(name, expected[name], cache, args.live) for name in sorted(selected)]
    for pair in manifest["match_pairs"]:
        if {pair["original"], pair["revised"]} <= selected:
            checks.append(_evaluate_pair(pair, labels, cache, args.live))
    failed = checks.count(False)
    print(f"{checks.count(True)} passed, {failed} failed or blocked, {checks.count(None)} pending.")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
