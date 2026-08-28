"""Tests for Stage E: the tool registry, the loop's refusals, and task-level scoring.

``TestLoopRefusals`` is the group that makes a small local planner safe to run. The
loop never trusts a planner's choice: an invented tool, a tool called before its
inputs exist, and a repeated tool are all refused and reported back, so the worst a
bad choice can do is spend one of eight steps.

``TestHardRules`` asserts what the agent structurally cannot do. There is no tool
that submits, approves or records anything, and the only exit from the loop hands
the draft to a person.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.agent.evaluate import (
    PlannerReport,
    Scenario,
    compare,
    evaluate_planner,
    render_comparison,
    score,
)
from src.agent.loop import ready_tools, run
from src.agent.planner import DeterministicPlanner, match_tool_name
from src.agent.state import AgentState, step_cap
from src.agent.tools import BY_NAME, TOOLS, describe_tools
from src.documents.checklist import CHECKLISTS
from src.extraction.cache import ExtractionCache
from src.mapping.corpus import load_corpus
from src.mapping.retrieval import TfidfRetriever
from src.schemas import Achievement, Category, StudentProfile
from tests.pdf_builder import NPTEL_CERTIFICATE_TEXT, OFFER_LETTER_TEXT, make_pdf

FIXTURE_CORPUS = Path(__file__).parent / "fixtures" / "courses_synthetic.json"

STRONG_PROFILE = StudentProfile(
    student_id="anon-0417",
    cgpa=8.42,
    attendance_excluding_bonus=88.0,
    attendance_excluding_bonus_and_duty_leave=84.0,
    year_of_study=3,
    current_term_number=6,
    active_backlogs=0,
    has_indiscipline_record=False,
)


@pytest.fixture(scope="module")
def retriever() -> TfidfRetriever:
    return TfidfRetriever(load_corpus(FIXTURE_CORPUS))


@pytest.fixture
def state(retriever: TfidfRetriever, tmp_path: Path) -> AgentState:
    """A run with one NPTEL certificate uploaded."""
    return AgentState(
        goal="Find the best available benefit for this achievement",
        profile=STRONG_PROFILE,
        achievement=Achievement(
            category=Category.NPTEL_MOOC,
            title="Introduction to Machine Learning",
            description="12 week NPTEL course on supervised learning and clustering",
            seeks_full_course_equivalence=True,
        ),
        uploads=[("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT))],
        retriever=retriever,
        cache=ExtractionCache(tmp_path / "cache"),
    )


class ScriptedPlanner:
    """Returns a fixed sequence, so the loop's own behaviour can be tested."""

    def __init__(self, choices: list[str | None], name: str = "scripted") -> None:
        self.choices = list(choices)
        self.name = name

    def choose(self, state: AgentState, available) -> str | None:
        """Pop the next scripted choice, or None once exhausted."""
        return self.choices.pop(0) if self.choices else None


class TestDeterministicRun:
    def test_a_run_reaches_a_draft_and_hands_over(self, state: AgentState) -> None:
        result = run(state)
        assert result.completed is True
        assert result.state.awaiting_confirmation is True
        assert result.state.draft is not None

    def test_it_finishes_inside_the_step_cap(self, state: AgentState) -> None:
        result = run(state)
        assert result.step_count <= step_cap()
        assert result.refused_calls == 0

    def test_the_draft_leads_with_the_category_the_student_claimed(
        self, state: AgentState
    ) -> None:
        """Leading with a category nobody asked about reads as overruling the claim."""
        result = run(state)
        assert result.state.draft["best_available_benefit"] == "NPTEL / Proctored MOOC"

    def test_other_eligible_categories_are_offered_but_not_promoted(
        self, state: AgentState
    ) -> None:
        result = run(state)
        also = result.state.draft["also_available"]
        assert also
        assert "NPTEL / Proctored MOOC" not in also

    def test_the_uploaded_certificate_reaches_the_checklist(self, state: AgentState) -> None:
        """Stage A's output has to actually close the loop with the packet."""
        result = run(state)
        assert result.state.packet.completeness_count >= 1

    def test_a_run_with_no_uploads_still_completes(
        self, retriever: TfidfRetriever, tmp_path: Path
    ) -> None:
        bare = AgentState(
            goal="Find the best available benefit",
            profile=STRONG_PROFILE,
            achievement=Achievement(category=Category.NPTEL_MOOC, title="A course"),
            retriever=retriever,
            cache=ExtractionCache(tmp_path / "cache"),
        )
        result = run(bare)
        assert result.completed is True
        assert "read_evidence" not in result.state.succeeded

    def test_every_step_records_which_planner_chose_it(self, state: AgentState) -> None:
        result = run(state)
        assert all(step.chosen_by == "deterministic" for step in result.steps)


class TestLoopRefusals:
    """The loop never trusts the planner's choice."""

    def test_an_invented_tool_is_refused_and_named(self, state: AgentState) -> None:
        result = run(state, planner=ScriptedPlanner(["grant_the_benefit"]))
        assert result.steps[0].ok is False
        assert "no tool called" in result.steps[0].observation.lower()
        assert result.completed is False

    def test_a_real_tool_that_is_not_ready_is_told_what_is_missing(
        self, state: AgentState
    ) -> None:
        """The case that used to end a run silently.

        A planner naming a real tool whose inputs do not exist is making a
        reasonable mistake. Matching only against ready tools made that
        indistinguishable from inventing one, so the loop could not say what was
        missing and the run simply stopped.
        """
        result = run(
            state,
            planner=ScriptedPlanner(
                ["stop_and_confirm", "check_eligibility", "list_missing_documents"]
            ),
        )
        first = result.steps[0]
        assert first.ok is False
        assert "stop_and_confirm" in first.observation
        assert "draft" in first.observation

    def test_a_planner_recovers_after_being_told_why(self, state: AgentState) -> None:
        """A refusal is feedback, not the end of the run.

        The script reaches every applicable tool, because the loop will not hand
        over while one is outstanding. That is the point of the rule and not an
        inconvenience to the test: a script that skipped a step and still completed
        would be asserting the behaviour this suite exists to prevent.
        """
        result = run(
            state,
            planner=ScriptedPlanner(
                [
                    "assemble_draft",  # refused: needs eligibility and packet
                    "check_eligibility",
                    "list_missing_documents",
                    "read_evidence",
                    "verify_evidence",
                    "suggest_courses",
                    "build_review_worklist",
                    "assemble_draft",
                    "stop_and_confirm",
                ]
            ),
        )
        assert result.completed is True
        assert result.refused_calls == 1
        assert "stop_and_confirm" in result.state.succeeded

    def test_handing_over_with_work_outstanding_is_refused(self, state: AgentState) -> None:
        """The failure a 3B planner actually produced, as a test.

        On 28 August a local model reached a draft in five steps by never calling
        read_evidence, and handed over a nomination assembled without reading the
        student's documents. Completion rate scored it a success. The loop now
        refuses the handover and names what is missing.
        """
        result = run(
            state,
            planner=ScriptedPlanner(
                [
                    "check_eligibility",
                    "list_missing_documents",
                    "suggest_courses",
                    "assemble_draft",
                    "stop_and_confirm",  # refused: read_evidence never ran
                    "read_evidence",
                ]
            ),
        )
        refusal = next(step for step in result.steps if step.tool == "stop_and_confirm")
        assert refusal.ok is False
        assert "read_evidence" in refusal.observation
        assert "stop_and_confirm" not in result.state.succeeded

    def test_a_run_with_no_uploads_may_still_finish(self, state: AgentState) -> None:
        """read_evidence is not outstanding when there is nothing to read.

        The distinction between "can run" and "has work to do". Without it the
        sufficiency rule would refuse to finish a perfectly correct nomination
        that simply carries no documents - which is most Revenue Generation cases.
        """
        state.uploads = []
        result = run(
            state,
            planner=ScriptedPlanner(
                [
                    "check_eligibility",
                    "list_missing_documents",
                    "suggest_courses",
                    "build_review_worklist",
                    "assemble_draft",
                    "stop_and_confirm",
                ]
            ),
        )
        assert result.completed is True
        assert "read_evidence" not in result.state.succeeded

    def test_a_draft_overtaken_by_later_work_is_rebuilt(self, state: AgentState) -> None:
        """A draft assembled before verification states something false.

        `_assemble_draft` reads state.verifications, so a draft built first
        reports "no documents checked against an issuing authority" on a packet
        that was in fact checked. The tool is offered again, the handover waits
        for it, and the student is not shown the earlier claim.
        """
        result = run(
            state,
            planner=ScriptedPlanner(
                [
                    "check_eligibility",
                    "list_missing_documents",
                    "suggest_courses",
                    "assemble_draft",       # built before the evidence was read
                    "read_evidence",
                    "verify_evidence",
                    "build_review_worklist",
                    "assemble_draft",       # rebuilt, now that verification exists
                    "stop_and_confirm",
                ]
            ),
        )
        assert result.completed is True
        drafts = [step for step in result.steps if step.tool == "assemble_draft" and step.ok]
        assert len(drafts) == 2
        assert "no documents checked" not in result.state.draft["provenance"]

    def test_a_stale_draft_blocks_the_handover(self, state: AgentState) -> None:
        """Without the rebuild the run must not be allowed to finish."""
        result = run(
            state,
            planner=ScriptedPlanner(
                [
                    "check_eligibility",
                    "list_missing_documents",
                    "suggest_courses",
                    "assemble_draft",
                    "read_evidence",
                    "verify_evidence",
                    "build_review_worklist",
                    "stop_and_confirm",  # refused: the draft predates all of that
                ]
            ),
        )
        refusal = next(step for step in result.steps if step.tool == "stop_and_confirm")
        assert refusal.ok is False
        assert "assemble_draft" in refusal.observation

    def test_a_tool_called_before_its_inputs_is_refused(self, state: AgentState) -> None:
        """assemble_draft needs eligibility and packet; neither exists yet."""
        available = ready_tools(state)
        assert "assemble_draft" not in {tool.name for tool in available}

    def test_a_repeated_tool_is_refused(self, state: AgentState) -> None:
        result = run(
            state, planner=ScriptedPlanner(["check_eligibility", "check_eligibility"])
        )
        assert result.steps[0].ok is True
        assert result.steps[1].ok is False
        assert "already run" in result.steps[1].observation

    def test_one_unreadable_reply_does_not_end_the_run(self, state: AgentState) -> None:
        """A single misread is worth a second chance; the loop lists the options."""
        result = run(state, planner=ScriptedPlanner([None, "check_eligibility"]))
        assert result.steps[0].ok is False
        assert "No tool name in that reply" in result.steps[0].observation
        assert "check_eligibility" in result.state.succeeded

    def test_two_unreadable_replies_running_stop_the_run(self, state: AgentState) -> None:
        """Two in a row means the planner will not recover; the budget is not burnt."""
        result = run(state, planner=ScriptedPlanner([None, None, "check_eligibility"]))
        assert result.completed is False
        assert result.step_count == 2
        assert "2 times running" in result.stopped_reason

    def test_a_looping_planner_stops_at_the_refusal_guard_not_the_cap(
        self, state: AgentState
    ) -> None:
        """A planner repeating a call it cannot make is stopped well inside the budget.

        The step cap is the outer bound, not the mechanism. Relying on the cap meant
        a planner that kept naming one unrunnable tool spent every remaining step on
        the identical refusal, which teaches nothing and reads as a hang.
        """
        result = run(state, planner=ScriptedPlanner(["nonsense"] * 20), max_steps=12)
        assert result.completed is False
        assert result.step_count == 2
        assert "2 times running" in result.stopped_reason

    def test_the_step_cap_is_still_an_upper_bound(self, state: AgentState) -> None:
        """Whatever stops a run, it never exceeds the budget it was given."""
        result = run(state, planner=ScriptedPlanner(["nonsense"] * 20), max_steps=4)
        assert result.step_count <= 4
        assert result.completed is False

    def test_a_refused_call_still_costs_a_step(self, state: AgentState) -> None:
        """A refusal has to be visible in the count, or the metric flatters a bad planner."""
        result = run(state, planner=ScriptedPlanner(["nope", "check_eligibility"]))
        assert result.steps[0].ok is False
        assert result.steps[1].ok is True
        assert result.refused_calls >= 1

    def test_a_successful_call_resets_the_failure_count(self, state: AgentState) -> None:
        """Otherwise one early misread would poison the rest of an otherwise good run."""
        result = run(
            state,
            planner=ScriptedPlanner(
                [None, "check_eligibility", None, "list_missing_documents"]
            ),
        )
        assert "check_eligibility" in result.state.succeeded
        assert "list_missing_documents" in result.state.succeeded


class TestReadyTools:
    def test_dependent_tools_appear_only_once_their_inputs_exist(
        self, state: AgentState
    ) -> None:
        before = {tool.name for tool in ready_tools(state)}
        assert "build_review_worklist" not in before

        state.apply(BY_NAME["check_eligibility"].run(state).updates)
        state.apply(BY_NAME["list_missing_documents"].run(state).updates)
        after = {tool.name for tool in ready_tools(state)}
        assert "build_review_worklist" in after

    def test_a_completed_tool_is_not_offered_again(self, state: AgentState) -> None:
        run(state, planner=ScriptedPlanner(["check_eligibility"]))
        assert "check_eligibility" not in {tool.name for tool in ready_tools(state)}


class TestPlannerParsing:
    @pytest.mark.parametrize(
        "reply",
        [
            "check_eligibility",
            "check_eligibility.",
            "  CHECK_ELIGIBILITY  ",
            "I would call check_eligibility next.",
            "- check_eligibility",
        ],
    )
    def test_a_name_is_found_however_it_is_wrapped(self, reply: str) -> None:
        assert match_tool_name(reply, ["check_eligibility", "assemble_draft"]) == (
            "check_eligibility"
        )

    def test_a_hallucinated_tool_becomes_none(self) -> None:
        assert match_tool_name("grant_the_benefit", ["check_eligibility"]) is None

    def test_an_empty_reply_becomes_none(self) -> None:
        assert match_tool_name("   ", ["check_eligibility"]) is None

    def test_the_first_named_tool_wins(self) -> None:
        reply = "first check_eligibility, then assemble_draft"
        assert match_tool_name(reply, ["check_eligibility", "assemble_draft"]) == (
            "check_eligibility"
        )


class TestEvaluation:
    def scenarios(self, retriever: TfidfRetriever, tmp_path: Path) -> list[Scenario]:
        """Two held-out cases with different shapes."""
        mooc = AgentState(
            goal="Find the best available benefit",
            profile=STRONG_PROFILE,
            achievement=Achievement(
                category=Category.NPTEL_MOOC,
                title="Introduction to Machine Learning",
                description="supervised learning, evaluation, clustering",
            ),
            uploads=[("nptel.pdf", make_pdf(NPTEL_CERTIFICATE_TEXT))],
            retriever=retriever,
            cache=ExtractionCache(tmp_path / "a"),
        )
        internship = AgentState(
            goal="Find the best available benefit",
            profile=STRONG_PROFILE,
            achievement=Achievement(
                category=Category.INTERNSHIP_BEYOND_CURRICULUM,
                title="Backend Engineering Internship",
                description="relational schema design, SQL, indexing",
                stipend_amount_inr=18000.0,
                duration_months=6.0,
            ),
            uploads=[("offer.pdf", make_pdf(OFFER_LETTER_TEXT))],
            retriever=retriever,
            cache=ExtractionCache(tmp_path / "b"),
        )
        required = frozenset(
            {
                "read_evidence",
                "check_eligibility",
                "list_missing_documents",
                "assemble_draft",
                "stop_and_confirm",
            }
        )
        return [
            Scenario(name="mooc", state=mooc, must_call=required),
            Scenario(name="internship", state=internship, must_call=required),
        ]

    def test_the_deterministic_planner_scores_perfectly(
        self, retriever: TfidfRetriever, tmp_path: Path
    ) -> None:
        report = evaluate_planner(
            DeterministicPlanner(), self.scenarios(retriever, tmp_path)
        )
        assert report.completion_rate == 1.0
        assert report.correctness_rate == 1.0
        assert report.tool_call_precision == 1.0

    def test_a_scenario_is_deep_copied_between_planners(
        self, retriever: TfidfRetriever, tmp_path: Path
    ) -> None:
        """One planner's run must not leave state behind for the next."""
        scenarios = self.scenarios(retriever, tmp_path)
        first = evaluate_planner(DeterministicPlanner(), scenarios)
        second = evaluate_planner(DeterministicPlanner(), scenarios)
        assert first.mean_steps == second.mean_steps

    def test_a_failing_planner_scores_zero_completion(
        self, retriever: TfidfRetriever, tmp_path: Path
    ) -> None:
        broken = ScriptedPlanner(["nonsense"] * 20, name="broken")
        scenarios = self.scenarios(retriever, tmp_path)
        report = evaluate_planner(broken, scenarios[:1])
        assert report.completion_rate == 0.0
        assert report.tool_call_precision == 0.0

    def test_missing_required_tools_are_named(
        self, retriever: TfidfRetriever, tmp_path: Path
    ) -> None:
        scenario = self.scenarios(retriever, tmp_path)[0]
        result = run(scenario.fresh(), planner=ScriptedPlanner(["check_eligibility"]))
        outcome = score(scenario, result)
        assert "stop_and_confirm" in outcome.missing_tools
        assert outcome.correct is False

    def test_the_comparison_names_the_deterministic_floor(
        self, retriever: TfidfRetriever, tmp_path: Path
    ) -> None:
        reports = compare(
            [DeterministicPlanner(), ScriptedPlanner(["nonsense"] * 20, name="broken")],
            self.scenarios(retriever, tmp_path)[:1],
        )
        rendered = render_comparison(reports)
        assert "deterministic" in rendered
        assert "floor" in rendered

    def test_an_empty_report_does_not_divide_by_zero(self) -> None:
        empty = PlannerReport(planner="none")
        assert empty.completion_rate == 0.0
        assert empty.tool_call_precision == 0.0
        assert render_comparison([]) == "No planners evaluated."


class TestHardRules:
    """design rules §2. What the agent structurally cannot do."""

    FORBIDDEN_IN_NAMES = ("submit", "approve", "reject", "grant", "decide", "sign", "write")

    def test_no_tool_is_named_for_a_terminal_action(self) -> None:
        for tool in TOOLS:
            assert not any(word in tool.name for word in self.FORBIDDEN_IN_NAMES), tool.name

    def test_exactly_one_tool_ends_the_run_and_it_hands_over(self) -> None:
        terminal = [tool for tool in TOOLS if tool.terminal]
        assert len(terminal) == 1
        assert terminal[0].name == "stop_and_confirm"

    def test_the_terminal_tool_says_nothing_was_submitted(self, state: AgentState) -> None:
        result = run(state)
        final = result.steps[-1].observation
        assert "Nothing has been submitted" in final
        assert "submit it yourself" in final

    def test_no_tool_description_promises_a_decision(self) -> None:
        text = describe_tools().lower()
        for word in ("approve", "reject", "grant the", "decides for"):
            assert word not in text

    def test_completion_means_handed_over_not_finished(self, state: AgentState) -> None:
        """A completed run is one awaiting a person, never one that acted."""
        result = run(state)
        assert result.completed is True
        assert result.state.awaiting_confirmation is True


class TestDocumentCodeMapping:
    """A guessed checklist code fails silently, which is the worst kind of failure."""

    def test_every_mapped_code_exists_on_a_real_checklist(self) -> None:
        from src.extraction.pipeline import DOCUMENT_TYPE_TO_CHECKLIST_CODES

        published = {
            document.code for documents in CHECKLISTS.values() for document in documents
        }
        mapped = {
            code for codes in DOCUMENT_TYPE_TO_CHECKLIST_CODES.values() for code in codes
        }
        unknown = mapped - published
        assert unknown == set(), f"these codes are on no checklist: {sorted(unknown)}"
