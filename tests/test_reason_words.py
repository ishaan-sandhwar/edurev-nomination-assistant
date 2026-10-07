"""The words of the reasons word cloud (6 October 2026).

Counted on reasons already redacted, once per reason, and shown only when two or
more reasons used a word - so nothing particular to one student reaches the page.
"""

from __future__ import annotations

from src.analytics.reasons import Reason, count_words, name_patterns, redact


def reason(text: str) -> Reason:
    """One reason as the analytics hold it."""
    return Reason(text=text, category_label="NPTEL", outcome="rejected", desk="Committee")


class TestTheWordsCounted:
    def test_a_word_used_in_two_reasons_is_shown_and_one_used_once_is_not(self) -> None:
        words = count_words(
            [
                reason("Undertaking missing"),
                reason("Undertaking unclear, upload again"),
                reason("Fee receipt from Zorawar Academy"),
            ]
        )
        shown = {item["word"]: item["count"] for item in words}
        assert shown["undertaking"] == 2
        assert "zorawar" not in shown
        assert "receipt" not in shown

    def test_a_word_repeated_in_one_reason_counts_once(self) -> None:
        words = count_words([reason("missing missing missing"), reason("syllabus missing")])
        assert {item["word"]: item["count"] for item in words}["missing"] == 2

    def test_grammar_and_placeholders_are_left_out(self) -> None:
        words = count_words(
            [reason("The student has not attached the proof"), reason("The student: no proof")]
        )
        shown = {item["word"] for item in words}
        assert shown == {"proof"}

    def test_a_redacted_name_never_reaches_the_cloud(self) -> None:
        names = name_patterns(["Meera Krishnan"])
        texts = [
            redact("Meera Krishnan did not attach the syllabus", names),
            redact("Syllabus missing for Meera", names),
        ]
        shown = {item["word"] for item in count_words([reason(text) for text in texts])}
        assert "meera" not in shown and "krishnan" not in shown
        assert "syllabus" in shown

    def test_the_most_used_come_first(self) -> None:
        words = count_words(
            [reason("proof missing"), reason("proof missing"), reason("proof unclear")]
        )
        assert [item["word"] for item in words] == ["proof", "missing"]
