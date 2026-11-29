"""Try the AI with a sample file or run its offline self-test."""

import argparse
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from pprint import pprint
import sys
from types import SimpleNamespace
from unittest.mock import patch

from ai.extract import _cutoff_day as _real_cutoff_day, extract, fake_extract
from ai.gemini import GeminiError
from ai.match import fake_find_match, find_match
from google.genai.errors import APIError
from shared.contract import Cohort, ExtractedItem, Item, Kind, Source


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"}


def _self_test() -> None:
    if not __debug__:
        raise SystemExit("Run --self-test without Python's -O option so assertions are enabled.")

    original = fake_extract(text="demo: berkeley exchange original")
    fields = asdict(original)
    fields.pop("confidence")
    # Add the database metadata to build a stored item entirely in memory.
    timestamp = datetime.fromisoformat("2026-11-29T18:00:00+08:00")
    stored = Item(
        id=42, owner_id=1, is_public=False,
        created_at=timestamp, updated_at=timestamp, **fields,
    )

    def high_confidence() -> None:
        item = fake_extract(text="demo: taisp year 2 masterclass")
        assert item.confidence == 0.95, "Expected confidence 0.95"
        assert item.source is Source.TAISP and item.kind is Kind.EVENT, "Wrong source or kind"
        assert item.cohort_tags == [Cohort.Y2], "Expected Y2 cohort"

    def low_confidence() -> None:
        item = fake_extract(text="demo: cropped nhc announcement")
        assert item.confidence == 0.45, "Expected confidence 0.45"
        assert item.deadline is None, "Expected an unknown deadline"
        assert item.source is Source.NHC, "Expected NHC source"

    def updated_deadline() -> None:
        revised = fake_extract(text="demo: berkeley exchange revised")
        result = fake_find_match(revised, [stored])
        assert result.is_same and result.existing_item_id == stored.id, "Expected the stored match"
        assert result.changes == {
            "deadline": (
                datetime.fromisoformat("2026-12-05T17:00:00+08:00"),
                datetime.fromisoformat("2026-12-12T17:00:00+08:00"),
            ),
        }, "Expected only the December 5 to December 12 deadline change"

    def identical_repost() -> None:
        result = fake_find_match(original, [stored])
        assert result.is_same and result.existing_item_id == stored.id, "Expected the stored match"
        assert result.changes == {}, "Expected no changes"

    def unrelated_item() -> None:
        result = fake_find_match(replace(original, title="Tokyo Exchange"), [stored])
        assert not result.is_same and result.existing_item_id is None, "Expected no match"
        assert result.changes == {}, "Expected no changes"

    def empty_candidates() -> None:
        result = fake_find_match(original, [])
        assert not result.is_same and result.existing_item_id is None, "Expected no match"
        assert result.changes == {}, "Expected no changes"

    def ambiguous_candidates() -> None:
        duplicate = replace(stored, id=43)
        with patch("ai.match._judge", return_value={"candidate_id": None, "reason": "Ambiguous."}):
            assert not find_match(original, [stored, duplicate]).is_same
        with patch("ai.match._judge", return_value={"candidate_id": stored.id, "reason": "Match."}):
            assert not find_match(original, [stored, duplicate]).is_same

    def missing_fields() -> None:
        existing = replace(stored, details="Bring a portfolio.", link="https://example.com/apply")
        revised = replace(original, deadline=None, action_needed="", cohort_tags=[])
        with patch("ai.match._judge", return_value={"candidate_id": stored.id, "reason": "Same exchange."}):
            result = find_match(revised, [existing])
            assert result.is_same and result.changes == {}, "Missing values must preserve existing fields"
            scoped = replace(revised, details="Sign-ups extended for Group Leaders only.",
                             deadline=datetime.fromisoformat("2026-12-12T17:00:00+08:00"))
            diff = find_match(scoped, [existing]).changes
            applied = replace(existing, **{field: new for field, (_, new) in diff.items()})
            assert applied.deadline == existing.deadline
            assert existing.details in applied.details and scoped.details in applied.details

    def invalid_candidate_ids() -> None:
        outside = replace(stored, id=43, kind=Kind.EXAM)
        for invalid_id in (43, 999, "42", True):
            with patch("ai.match._judge", return_value={"candidate_id": invalid_id, "reason": "Match."}) as judge:
                result = find_match(original, [outside, stored])
                assert judge.call_args.args[1] == [stored], "Only plausible candidates should be judged"
                assert not result.is_same and result.existing_item_id is None and result.changes == {}
        with patch("ai.match._judge") as judge:
            assert not find_match(original, [outside]).is_same
            judge.assert_not_called()

    def cached_nhcc_pair() -> None:
        # Identity and content fields from the second evaluation.
        old = replace(
            stored, title="NTU Honours College Club Main Committee Nominations", source=Source.NHC,
            org_or_module="NTU Honours College (NHC) Club Main Committee", cohort_tags=[], deadline=None,
            details=("Nominations are officially open for the inaugural NTU Honours College (NHC) Club Main Committee. "
                     "Available positions include the Top 4 Executive Roles, Sub-Club Representatives, and Directors "
                     "& Representatives. Candidates must submit their nomination via the website provided by Student "
                     "Union Elections, along with a professional photograph and a short introductory write-up. The "
                     "online rally will take place via Zoom from 31 August to 3 September 2026, and the voting period "
                     "is on 4 September 2026. Stated cutoff: Nomination Deadline: 26 August 2026"),
            action_needed=("Submit your nomination via the website provided by Student Union Elections "
                           "and prepare your campaigning materials."),
        )
        revised = ExtractedItem(
            title="NHCC Elections Nomination Extension", kind=Kind.OPPORTUNITY, source=Source.NHC,
            org_or_module="NHC", deadline=datetime.fromisoformat("2026-08-27T23:59:00+08:00"),
            details=("The nomination period for the NTU Honours College Club (NHCC) elections has been extended "
                     "to 27 August 2026, 2359H due to submission issues on the portal. Affected students should "
                     "look out for an email once the issue is resolved."),
            action_needed="Submit nomination for NHCC elections via the portal once the issue is resolved.",
            confidence=0.95,
        )
        other = replace(old, id=43, title="NHC Club Main Committee Nominations 2027",
                        deadline=datetime.fromisoformat("2027-08-26T23:59:00+08:00"),
                        details="The 2027 election edition.")
        with patch("ai.match._judge", return_value={"candidate_id": old.id, "reason": "Same edition."}) as judge:
            result = find_match(revised, [old, other])
            assert {item.id for item in judge.call_args.args[1]} == {old.id, other.id}
        assert result.existing_item_id == old.id
        applied = replace(old, **{field: new for field, (_, new) in result.changes.items()})
        assert (applied.title, applied.org_or_module) == (old.title, old.org_or_module)
        assert old.action_needed in applied.action_needed and revised.action_needed in applied.action_needed
        assert applied.deadline == revised.deadline
        assert old.details in applied.details and revised.details in applied.details
        assert "previous cutoff superseded" in applied.details
        with patch("ai.match._judge", return_value={"candidate_id": None, "reason": "Different edition."}) as judge:
            assert not find_match(revised, [other]).is_same
            judge.assert_called_once()

    def additive_ccds_update() -> None:
        old = replace(
            stored, title="CCDS Top Subcommittee Recruitment", source=Source.NTU, org_or_module="CCDS",
            deadline=None, details="Tech roles include Front-end and Back-end. Job description: https://example.com/roles.",
            action_needed="Sign up via the form by the cutoff.", link="https://example.com/apply",
        )
        revised = ExtractedItem(
            title="TOP'27 Committee Sign-ups", kind=Kind.OPPORTUNITY, source=Source.NTU, org_or_module="CCDS",
            deadline=None, details="Sign-up deadline is 6 Nov at 2359 HRS. GL interviews are during the December holidays.",
            action_needed="Sign up for TOP'27 roles via the provided link.", link=old.link,
        )
        with patch("ai.match._judge", return_value={"candidate_id": old.id, "reason": "Same recruitment."}):
            diff = find_match(revised, [old]).changes
            applied = replace(old, **{field: value for field, (_, value) in diff.items()})
            assert applied.deadline is None and applied.link == old.link
            assert applied.title == old.title and applied.org_or_module == old.org_or_module
            assert old.details in applied.details and revised.details in applied.details
            assert old.action_needed in applied.action_needed and revised.action_needed in applied.action_needed
            assert find_match(revised, [applied]).changes == {}
            assert find_match(ExtractedItem(
                title=old.title, kind=old.kind, source=old.source, org_or_module=old.org_or_module,
                details=old.details, action_needed=old.action_needed, link=old.link,
            ), [applied]).changes == {}

    def shortlist_limit() -> None:
        pool = [replace(stored, id=index, title=f"Exchange options {index}") for index in range(1, 13)]
        with patch("ai.match._judge", return_value={"candidate_id": None, "reason": "Different opportunity."}) as judge:
            assert not find_match(original, [*pool, stored]).is_same
            ranked = judge.call_args.args[1]
            assert len(ranked) == 8 and ranked[0].id == stored.id

    def deadline_and_source_evidence() -> None:
        def simulate(text: str, **overrides) -> ExtractedItem:
            response = dict(
                title="IAS@NTU Workshop", kind="EVENT", source="TAISP", org_or_module="IAS at NTU",
                details="", action_needed="", link="", cohort_tags=[], confidence=0.95,
                deadline="2026-08-27T23:59:59+08:00", cutoff_date="27 August 2026",
                cutoff_time="", cutoff_excerpt=text, source_evidence="IAS at NTU",
            ) | overrides
            with patch("ai.extract.generate_json", side_effect=lambda *args, validate: validate(response)):
                return extract(text)

        # A date without a time is now kept, scheduled for the end of that day.
        partial = "Registration deadline: 27 August 2026."
        result = simulate(partial)
        assert result.deadline.isoformat() == "2026-08-27T23:59:00+08:00", "Date-only cutoff -> 23:59"
        assert "Time not stated" in result.details
        assert result.source is Source.NTU
        unsupported = simulate(partial, cutoff_time="23:59:59",
                               cutoff_excerpt="Registration deadline: 27 August 2026 at 23:59:59.")
        assert unsupported.deadline is None and "23:59:59" not in unsupported.details
        explicit = simulate("Registration deadline: 27 August 2026, 2359H.",
                            cutoff_time="2359H", deadline="2026-08-27T23:59:00+08:00")
        assert explicit.deadline.isoformat() == "2026-08-27T23:59:00+08:00"
        # With no registration cutoff, an EVENT's own date and start time become the deadline.
        schedule = simulate("Workshop starts 27 August 2026 at 5 pm.",
                            cutoff_time="5 pm", deadline="2026-08-27T17:00:00+08:00")
        assert schedule.deadline.isoformat() == "2026-08-27T17:00:00+08:00"
        # The workshop's 5 pm must NOT be borrowed for the registration cutoff.
        mixed = simulate("Registration deadline: 27 August 2026. Workshop starts at 5 pm.",
                         cutoff_time="5 pm", deadline="2026-08-27T17:00:00+08:00")
        assert mixed.deadline.isoformat() == "2026-08-27T23:59:00+08:00"
        extension = simulate("We are extending the nomination period to 27 August 2026, 2359H.",
                             cutoff_time="2359H", deadline="2026-08-27T23:59:00+08:00")
        assert extension.deadline.isoformat() == "2026-08-27T23:59:00+08:00"

    def exam_caption_and_title() -> None:
        # The bug report: NTULearn screenshot + caption "SC1303 Exam on 5 November worth 15%".
        response = dict(
            title="Quiz for Part III", kind="EXAM", source="NTU", org_or_module="",
            details="Online quiz on NTULearn.", action_needed="Revise Part III", link="",
            cohort_tags=[], confidence=0.9, deadline=None, cutoff_date="5 November",
            cutoff_time="", cutoff_excerpt="Exam on 5 November", source_evidence="",
        )
        caption = "SC1303 Exam on 5 November worth 15%"
        with (
            patch("ai.extract.generate_json", side_effect=lambda *args, validate: validate(response)),
            patch("ai.extract._cutoff_day", side_effect=lambda value, today=None, hint=None: _real_cutoff_day(
                value, today=datetime.fromisoformat("2026-10-20").date(), hint=hint)),
        ):
            item = extract(text=caption, image_bytes=b"\x89PNG\r\n\x1a\n" + b"\0" * 4 + b"IHDR" + b"\0" * 17)
        assert item.title == "SC1303 Quiz for Part III (15%)", item.title
        assert item.org_or_module == "SC1303" and "Weightage: 15%" in item.details
        assert item.deadline.isoformat() == "2026-11-05T23:59:00+08:00", item.deadline
        assert item.confidence >= 0.7, "A clear exam date should not need confirming"
        # Missing year: a date long past this year means next year.
        assert _real_cutoff_day("5 Jan", today=datetime.fromisoformat("2026-12-20").date()).year == 2027
        assert _real_cutoff_day("Thu, 5th November", today=datetime.fromisoformat("2026-11-01").date()).isoformat() == "2026-11-05"

    def numeric_dates() -> None:
        # Bug report: "There is a SC1303 Exam on 30/11/2026 9am, weightage is 15%."
        text = "There is a SC1303 Exam on 30/11/2026 9am, weightage is 15%."
        response = dict(
            title="SC1303 Exam", kind="EXAM", source="NTU", org_or_module="SC1303",
            details="Weightage: 15%.", action_needed="Attend the exam", link="", cohort_tags=[],
            confidence=0.9, deadline="2026-11-30T09:00:00+08:00", cutoff_date="30/11/2026",
            cutoff_time="9am", cutoff_excerpt="SC1303 Exam on 30/11/2026 9am", source_evidence="",
        )
        for gemini_deadline in ("2026-11-30T09:00:00+08:00", None):     # with and without Gemini's ISO date
            with patch("ai.extract.generate_json",
                       side_effect=lambda *a, validate: validate(response | {"deadline": gemini_deadline})):
                item = extract(text)
            assert item.deadline is not None and item.deadline.isoformat() == "2026-11-30T09:00:00+08:00", item.deadline
            assert item.confidence >= 0.7 and item.title == "SC1303 Exam (15%)", (item.confidence, item.title)
        day = lambda value, hint=None: _real_cutoff_day(value, hint=hint).isoformat()
        assert day("30-11-26") == day("30.11.2026") == "2026-11-30"
        assert day("11/13/26") == "2026-11-13"                         # unambiguous US portal date
        assert day("05/11/2026") == "2026-11-05"                       # ambiguous -> Singapore day-first
        assert day("05/11/2026", hint=datetime(2026, 5, 11).date()) == "2026-05-11"  # Gemini's context wins
        assert _real_cutoff_day("31/02/2026") is None
        # More real-world formats (reference "today" = Sunday 29 Nov 2026).
        sunday = datetime(2026, 11, 29).date()
        cases = {
            "5/12": "2026-12-05", "Friday 5/12": "2026-12-05", "5-Dec-2026": "2026-12-05",
            "2026/12/05": "2026-12-05", "5 Dec 2026 (Sat)": "2026-12-05", "5-7 Dec 2026": "2026-12-05",
            "Dec 5 2026": "2026-12-05", "today": "2026-11-29", "tonight": "2026-11-29",
            "tomorrow": "2026-11-30", "Friday": "2026-12-04", "this Friday": "2026-12-04",
            "next Friday": "2026-12-11", "Sunday": "2026-11-29",
        }
        for text, expected in cases.items():
            got = _real_cutoff_day(text, today=sunday)
            assert got is not None and got.isoformat() == expected, (text, got)
        assert _real_cutoff_day("next Friday", today=sunday, hint=datetime(2026, 12, 4).date()).isoformat() == "2026-12-04"
        for vague in ("Week 10", "end of the month", "December 2026"):
            assert _real_cutoff_day(vague, today=sunday) is None, vague   # too vague: ask the user
        from ai.extract import _cutoff_clock
        assert _cutoff_clock("2pm-4pm") == "14:00:00" and _cutoff_clock("10:00 am to 1:00 pm") == "10:00:00"

    def telegram_deadlines() -> None:
        from ai.extract import _cutoff_clock

        original = ("From TAISP Office: Year 2 scholars are invited to apply for an AI research workshop. "
                    "Registration closes on 2 December 2026 at 5pm SGT. "
                    "Interested scholars should submit a short statement of interest.")
        revision = ("UPDATE from TAISP Office: The registration deadline for the Year 2 AI research workshop "
                    "has been extended to 4 December 2026 at 6:00 PM SGT. "
                    "All other application requirements remain unchanged.")

        def simulate(text: str, date: str, clock: str, excerpt: str, iso: str | None) -> ExtractedItem:
            response = dict(
                title="AI research workshop", kind="OPPORTUNITY", source="TAISP", org_or_module="TAISP Office",
                details="", action_needed="Submit a short statement of interest.", link="", cohort_tags=["Y2"],
                confidence=0.95, deadline=iso, cutoff_date=date, cutoff_time=clock,
                cutoff_excerpt=excerpt, source_evidence="TAISP Office",
            )
            with patch("ai.extract.generate_json", side_effect=lambda *args, validate: validate(response)):
                return extract(text)

        for form in ("5pm", "5 pm", "5:00 PM", "17:00", "1700H"):
            for clock in (form, f"{form} SGT"):
                assert _cutoff_clock(clock) == "17:00:00", clock
                line = f"Registration closes on 2 December 2026 at {clock}."
                result = simulate("From TAISP Office: " + line, "2 December 2026", clock, line, None)
                assert result.deadline.isoformat() == "2026-12-02T17:00:00+08:00", clock

        first = simulate(original, "2 December 2026", "5pm SGT",
                         "Registration closes on 2 December 2026 at 5pm SGT.",
                         "2026-12-02T23:59:00+00:00")
        assert first.deadline.isoformat() == "2026-12-02T17:00:00+08:00"
        assert "Time not stated" not in first.details
        second = simulate(revision, "4 Dec 2026", "18:00",
                          "The registration deadline has been extended to 4 Dec 2026 at 6:00PM SGT.",
                          None)
        assert second.deadline.isoformat() == "2026-12-04T18:00:00+08:00"
        assert second.confidence >= 0.7

        partial = "Registration closes on 2 December 2026."
        assert simulate(partial, "2 Dec 2026", "", partial, None).deadline.hour == 23
        invalid = "Registration closes on 2 December 2026 at 25:99 SGT."
        for clock in ("25:99 SGT", ""):
            failed = simulate(invalid, "2 December 2026", clock, invalid, None)
            assert failed.deadline is None and failed.confidence < 0.7
            assert "Time not stated" not in failed.details
        with_schedule = original + " Workshop starts on 2 December 2026 at 8pm SGT."
        result = simulate(with_schedule, "2 December 2026", "8pm SGT", with_schedule.split(". ")[-1],
                          "2026-12-02T20:00:00+08:00")
        assert result.deadline.isoformat() == "2026-12-02T17:00:00+08:00"
        missing_year = "Registration closes on 5 January at 5pm SGT."
        with patch("ai.extract._cutoff_day", side_effect=lambda value, today=None, hint=None: _real_cutoff_day(
            value, today=datetime(2026, 12, 20).date(), hint=hint,
        )):
            result = simulate(missing_year, "5 Jan", "5pm", missing_year, None)
        assert result.deadline.isoformat() == "2027-01-05T17:00:00+08:00"

    def superseded_action_cutoff() -> None:
        old = replace(
            stored, title="AI research workshop", deadline=datetime.fromisoformat("2026-12-02T17:00:00+08:00"),
            action_needed=("Apply by 2 December 2026 at 5pm SGT and submit a short statement of interest. "
                           "Portfolio uploads close on 3 December 2026 at 12:00 SGT."),
        )
        new = replace(
            original, title=old.title, deadline=datetime.fromisoformat("2026-12-04T18:00:00+08:00"),
            details="Registration deadline has been extended to 4 December 2026 at 6:00 PM SGT.",
            action_needed="Apply by 4 December 2026 at 18:00 SGT.",
        )
        with patch("ai.match._judge", return_value={"candidate_id": old.id, "reason": "Same workshop."}):
            result = find_match(new, [old])
            applied = replace(old, **{field: value for field, (_, value) in result.changes.items()})
            assert "statement of interest" in applied.action_needed
            assert "3 December 2026 at 12:00 SGT" in applied.action_needed
            assert "4 December 2026 at 18:00 SGT" in applied.action_needed
            assert "2 December 2026 at 5pm" not in applied.action_needed
            assert find_match(new, [applied]).changes == {}

            ambiguous = replace(old, action_needed="Apply by the original deadline and submit a short statement of interest.")
            result = find_match(new, [ambiguous])
            assert "superseded" in result.changes["action_needed"][1]
            assert ambiguous.action_needed in result.changes["action_needed"][1]
            scoped = replace(new, details="Deadline extended for Group Leaders only.")
            assert "deadline" not in find_match(scoped, [old]).changes

    def cross_kind_workshop() -> None:
        old = replace(
            stored, title="AI Research Workshop Application", kind=Kind.OPPORTUNITY,
            cohort_tags=[Cohort.Y2], deadline=datetime.fromisoformat("2026-12-02T17:00:00+08:00"),
            action_needed="Apply by 2 December 2026 at 5pm SGT and submit a short statement of interest.",
        )
        revised = replace(
            original, title="Year 2 AI research workshop registration", kind=Kind.EVENT,
            cohort_tags=[Cohort.Y2], deadline=datetime.fromisoformat("2026-12-04T18:00:00+08:00"),
            details="The registration deadline has been extended to 4 December 2026 at 6:00 PM SGT.",
            action_needed="Apply by 4 December 2026 at 18:00 SGT.",
        )
        with patch("ai.match._judge", return_value={"candidate_id": old.id, "reason": "Same workshop."}) as judge:
            result = find_match(revised, [old])
            judge.assert_called_once_with(revised, [old])
            assert result.is_same and result.existing_item_id == old.id
            applied = replace(old, **{field: value for field, (_, value) in result.changes.items()})
            assert applied.kind is Kind.OPPORTUNITY and applied.deadline == revised.deadline
            assert "submit a short statement of interest" in applied.action_needed
            assert "2 December 2026 at 5pm" not in applied.action_needed
            assert find_match(revised, [applied]).changes == {}

        distinct = replace(old, title="AI Research Workshop Application: January intake",
                           details="This is a separate January workshop intake.")
        with patch("ai.match._judge", return_value={"candidate_id": None, "reason": "Different intake."}) as judge:
            assert not find_match(revised, [distinct]).is_same
            judge.assert_called_once_with(revised, [distinct])

        weak = replace(old, title="Year 2 Workshop Application")
        exam = replace(old, id=50, kind=Kind.EXAM)
        assignment = replace(old, id=51, kind=Kind.ASSIGNMENT)
        with patch("ai.match._judge") as judge:
            assert not find_match(revised, [weak, exam, assignment]).is_same
            assert not find_match(replace(revised, kind=Kind.EXAM), [old, assignment]).is_same
            assert not find_match(replace(revised, kind=Kind.ASSIGNMENT), [old, exam]).is_same
            judge.assert_not_called()

    def safe_diagnostics() -> None:
        private = "private provider message"
        throttled = APIError(429, {"error": {"message": private}})
        with (
            patch("ai.gemini.dotenv_values", return_value={"GEMINI_API_KEY": "fake-key"}),
            patch("ai.gemini.sleep"),
            patch("ai.gemini.genai.Client") as client,
        ):
            client.return_value.__enter__.return_value.models.generate_content.side_effect = [
                throttled, SimpleNamespace(text=private),
            ]
            try:
                extract("private announcement")
            except GeminiError as error:
                assert error.diagnostic == {
                    "category": "invalid_response", "stage": "json_decode",
                    "attempts": [{"model": "gemini-3.8-flash", "http_status": 429},
                                 {"model": "gemini-3.5-flash-lite"}],
                }
                assert "private" not in str(error) and "fake-key" not in repr(error.diagnostic)
            else:
                raise AssertionError("Malformed fallback response was accepted")

    cases = (
        ("High-confidence extraction", high_confidence),
        ("Low-confidence extraction", low_confidence),
        ("Updated deadline detection", updated_deadline),
        ("Identical repost", identical_repost),
        ("Unrelated item", unrelated_item),
        ("Empty candidate list", empty_candidates),
        ("Ambiguous candidates", ambiguous_candidates),
        ("Missing fields and role-specific deadlines", missing_fields),
        ("Invalid candidate IDs and shortlist filtering", invalid_candidate_ids),
        ("Cached NHCC pair, different edition, and applied extension", cached_nhcc_pair),
        ("CCDS preservation and repeated updates", additive_ccds_update),
        ("Ranked shortlist limit", shortlist_limit),
        ("Deadline and source evidence", deadline_and_source_evidence),
        ("Exam caption, date without year/time, and clean title", exam_caption_and_title),
        ("Numeric dates like 30/11/2026 9am", numeric_dates),
        ("Telegram deadline regressions and clock formats", telegram_deadlines),
        ("Superseded action cutoff and repeat matching", superseded_action_cutoff),
        ("Cross-kind workshop revisions and academic exclusions", cross_kind_workshop),
        ("Safe Gemini diagnostics", safe_diagnostics),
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
    except (OSError, ValueError, RuntimeError) as error:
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
