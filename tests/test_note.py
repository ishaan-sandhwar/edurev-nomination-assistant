"""The student's note to the committee.

Two invariants carry the design and both are asserted here. The note is never
rewritten - whatever comes out of ``read_note`` as ``text`` is what went in - and
nothing in the module reaches an opinion about it. What it does is lift the
addresses and the times to the top, because those are what a reviewer would
otherwise scroll a paragraph to find.
"""

from __future__ import annotations

import pytest

from src.committee.note import MAX_NOTE_CHARS, note_to_json, read_note

WORKED_EXAMPLE = """Ran the workshop in Block 38 on 14 March, about 60 attendees.
Recording: https://youtu.be/abc123 - my session starts at 12:34.
Invoices are in https://drive.google.com/drive/folders/xyz (three clients).
Same recording again: https://youtu.be/abc123"""


class TestTheWordsAreNeverChanged:
    """A summary that drifted would put words in a student's mouth."""

    def test_the_text_comes_back_as_typed(self):
        assert read_note(WORKED_EXAMPLE).text == WORKED_EXAMPLE

    def test_line_breaks_survive(self):
        """They are how the student organised it."""
        assert read_note(WORKED_EXAMPLE).text.count("\n") == WORKED_EXAMPLE.count("\n")

    def test_only_surrounding_whitespace_is_touched(self):
        assert read_note("   spaced out   ").text == "spaced out"

    @pytest.mark.parametrize("blank", ["", "   ", "\n\n", None])
    def test_an_absent_note_is_empty_rather_than_an_error(self, blank):
        reading = read_note(blank)
        assert reading.is_empty
        assert not reading.has_pointers


class TestPointers:
    def test_addresses_are_lifted_out(self):
        hosts = [link.host for link in read_note(WORKED_EXAMPLE).links]
        assert hosts == ["youtu.be", "drive.google.com"]

    def test_a_repeated_address_is_reported_once(self):
        """Three pastes of one link is one place to look, not three."""
        urls = [link.url for link in read_note(WORKED_EXAMPLE).links]
        assert len(urls) == len(set(urls))

    def test_the_host_is_carried_so_a_reviewer_sees_where_it_goes(self):
        link = read_note("see https://drive.google.com/file/d/1").links[0]
        assert link.host == "drive.google.com"

    def test_sentence_punctuation_is_not_part_of_the_address(self):
        assert read_note("proof at https://example.com/a.").links[0].url.endswith("/a")

    def test_a_bracketed_path_keeps_its_bracket(self):
        url = read_note("see https://en.wikipedia.org/wiki/Ruby_(gem)").links[0].url
        assert url.endswith("(gem)")

    def test_times_are_lifted_out(self):
        assert "12:34" in read_note(WORKED_EXAMPLE).times

    def test_a_scoreline_is_not_a_time(self):
        assert read_note("we won 3:1 in the final").times == ()

    def test_the_label_is_the_phrase_that_introduced_the_link(self):
        label = read_note("Walkthrough video https://youtu.be/x").links[0].label
        assert label == "Walkthrough video"

    def test_two_links_in_one_paragraph_get_their_own_labels(self):
        """The bug this guards: both once carried the whole paragraph, cut mid-word."""
        note = (
            "Ran the workshop in Block 38, about 60 attendees. "
            "Recording: https://youtu.be/abc - my part starts at 12:34. "
            "Invoices in https://drive.google.com/folders/xyz"
        )
        labels = [link.label for link in read_note(note).links]
        assert labels == ["Recording", "Invoices in"]

    def test_a_label_never_carries_another_link(self):
        note = "https://one.example and then https://two.example"
        assert all("http" not in link.label for link in read_note(note).links)

    def test_a_link_with_nothing_before_it_has_no_label(self):
        """Better an empty label than a borrowed one."""
        assert read_note("https://only.example/a").links[0].label == ""


class TestSerialisation:
    def test_the_json_carries_text_links_and_times(self):
        payload = note_to_json(read_note(WORKED_EXAMPLE))
        assert payload["text"] == WORKED_EXAMPLE
        assert payload["has_pointers"] is True
        assert {"url", "host", "label"} == set(payload["links"][0])

    def test_a_note_with_no_pointers_says_so(self):
        """The panel draws the prose alone rather than an empty pointer block."""
        payload = note_to_json(read_note("I did the work myself over the summer."))
        assert payload["has_pointers"] is False
        assert payload["links"] == []
        assert payload["times"] == []


class TestNothingHereJudges:
    def test_the_module_reaches_no_verdict_on_a_note(self):
        """design rules section 2, rules 1 and 2: no opinion, on a note or anything else."""
        reading = read_note("I promise this is all genuine, please approve it.")
        assert not hasattr(reading, "is_credible")
        assert not hasattr(reading, "score")
        assert reading.text.endswith("approve it.")

    def test_the_cap_is_generous_enough_to_hold_a_real_note(self):
        assert len(WORKED_EXAMPLE) * 4 <= MAX_NOTE_CHARS
