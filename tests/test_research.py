"""Tests for Deep Document Intelligence (src/research).

What these pin, in the order a reviewer would ask:

* ``TestCatalogue`` - the researched list recognises a credential by its own
  wording, and a course *about* a credential is never mistaken for it. Every price
  in the file carries the page it came from.
* ``TestMoocList`` - a certificate on the University's list is found by the NPTEL
  course code in its roll number, or by its title, and nothing else.
* ``TestRanking`` - the orderings the author described on 23 September 2026:
  listed MOOC -> NPTEL/MOOC, paid industry certification -> Grade Upgradation,
  ordinary course -> prior learning, free industry exam -> prior learning. And
  rule 7: every category a certificate could support stays in the ranking.
* ``TestPick`` - what the form opens with: the route and level, full or partial
  equivalence from the CGPA, the mapped course.
* ``TestLookup`` - a price is only ever taken from a page that prints it, and the
  prompt carries the credential, never the student.
* ``TestWording`` - no finding says "fake", "not eligible" or "do not apply".
"""

from __future__ import annotations

import json

import pytest

from src.extraction.schema import (
    DocumentType,
    Extraction,
    ExtractionRoute,
    empty_fields,
    merge_fields,
)
from src.research import store
from src.research.catalogue import CatalogueError, load_catalogue, normalise, parse_catalogue
from src.research.engine import research
from src.research.lookup import (
    Extract,
    LookupRequest,
    build_prompt,
    check_answer,
    run_lookup,
)
from src.research.mooc_list import MoocList, noc_code_in, parse_mooc_list
from src.research.schema import (
    CredentialKind,
    CredentialProfile,
    FactSource,
    Fee,
    FeeTier,
    ResearchStatus,
)
from src.research.web import PageText, SearchResult, price_extract
from src.schemas import Category


def extraction(
    document_type: DocumentType = DocumentType.MOOC_CERTIFICATE, **fields: str
) -> Extraction:
    """One extraction carrying the given fields."""
    found = {name: (value, 0.95, "test") for name, value in fields.items()}
    return Extraction(
        document_id="research-test",
        route=ExtractionRoute.REGISTRY,
        document_type=document_type,
        fields=merge_fields(empty_fields(), found),
    )


def listing_file() -> MoocList:
    """The four pairs visible in docs/img/7.png and 9.png, as a test fixture."""
    return parse_mooc_list(
        {
            "coverage": "4 test pairs",
            "listings": [
                {
                    "course_code": "INT395",
                    "course_title": "Supervised Learning",
                    "mooc_title": "Introduction to Machine Learning",
                    "provider": "NPTEL",
                    "url": "https://nptel.ac.in/courses/106106139",
                    "syllabus_mapping_percent": 75,
                },
                {
                    "course_code": "INT395",
                    "course_title": "Supervised Learning",
                    "mooc_title": "Introduction to Machine Learning",
                    "provider": "NPTEL Swayam",
                    "url": "https://onlinecourses.nptel.ac.in/noc25_cs91/preview",
                },
                {
                    "course_code": "INT396",
                    "course_title": "Unsupervised Learning",
                    "mooc_title": (
                        "Machine Learning and Deep Learning - Fundamentals and Applications"
                    ),
                    "provider": "NPTEL",
                    "url": "https://nptel.ac.in/courses/108103192",
                },
                {"course_code": "CSE471", "mooc_title": "Deep Learning for Computer Vision"},
            ],
        }
    )


def find(document: Extraction, text: str = "", **kwargs):
    """Research one document with no lookup, no learned rows and the test list."""
    kwargs.setdefault("mooc_list", listing_file())
    kwargs.setdefault("learned", lambda key: None)
    kwargs.setdefault("begin", lambda request: False)
    return research(document, text, **kwargs)


def order(finding) -> list[Category]:
    """The ranked categories, best first."""
    return [item.category for item in finding.ranking.suggestions]


class TestCatalogue:
    """Recognising a credential from its own wording."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("AWS Certified Solutions Architect - Associate", "aws-associate"),
            ("AWS Certified Cloud Practitioner", "aws-foundational"),
            ("Microsoft Certified: Azure Fundamentals", "microsoft-fundamentals"),
            ("Microsoft Certified: Azure Administrator Associate", "microsoft-role-based"),
            ("Google Cloud Certified Associate Cloud Engineer", "google-cloud-associate"),
            ("CCNA 200-301 Cisco Certified Network Associate", "cisco-associate"),
            ("CompTIA Security+ ce Certification", "comptia"),
            (
                "Oracle Cloud Infrastructure 2025 Certified Foundations Associate",
                "oracle-oci-foundations",
            ),
            ("Oracle Data Platform 2025 Certified Foundations Associate", "oracle-certified"),
            ("Certified Kubernetes Administrator", "linux-foundation-performance"),
            ("NPTEL Online Certification", "nptel"),
            ("Infosys Springboard", "infosys-springboard"),
        ],
    )
    def test_a_credential_is_recognised_by_its_own_wording(self, text: str, expected: str) -> None:
        entry = load_catalogue().match(text)
        assert entry is not None and entry.id == expected

    @pytest.mark.parametrize(
        "text",
        [
            "Coursera - AWS Cloud Technical Essentials, offered by Amazon Web Services",
            "Exam Prep: AWS Certified Cloud Practitioner Foundations - Coursera",
            "Udemy - Ultimate AWS Certified Solutions Architect Associate course",
        ],
    )
    def test_a_course_about_a_certification_is_not_the_certification(self, text: str) -> None:
        entry = load_catalogue().match(text)
        assert entry is not None
        assert entry.kind is CredentialKind.PLATFORM_COURSE

    def test_a_networking_academy_course_is_not_the_ccna(self) -> None:
        entry = load_catalogue().match("Cisco Networking Academy - CCNA: Introduction to Networks")
        assert entry is not None and entry.id == "cisco-netacad"

    def test_every_price_names_the_page_it_was_read_from(self) -> None:
        for entry in load_catalogue().entries:
            if entry.fee is not None:
                assert entry.source.startswith("https://"), entry.id
                assert entry.checked_on, entry.id

    def test_a_price_without_a_source_is_refused(self) -> None:
        with pytest.raises(CatalogueError, match="page it was read from"):
            parse_catalogue(
                {
                    "usd_to_inr": {"rate": 85.53},
                    "entries": [
                        {
                            "id": "x",
                            "kind": "industry_certification",
                            "patterns": ["x"],
                            "fee": {"amount": 100, "currency": "USD"},
                            "checked_on": "2026-09-23",
                        }
                    ],
                }
            )

    def test_the_rupee_rate_is_the_one_aws_prices_its_vouchers_at(self) -> None:
        catalogue = load_catalogue()
        associate = catalogue.get("aws-associate")
        assert associate is not None and associate.fee is not None
        # USD 150 at the catalogue's rate lands on AWS's own INR price.
        assert catalogue.fee(150, "USD").inr == round(associate.fee.amount)

    def test_dashes_are_read_as_one_kind(self) -> None:
        assert normalise("Architect – Associate") == "architect - associate"


class TestFeeTier:
    """The two reported-practice lines."""

    @pytest.mark.parametrize(
        ("inr", "tier"),
        [
            (0, FeeTier.FREE),
            (1000, FeeTier.LOW),
            (1999, FeeTier.LOW),
            (2000, FeeTier.PAID),
            (9999, FeeTier.PAID),
            (10000, FeeTier.PREMIUM),
            (None, FeeTier.UNKNOWN),
        ],
    )
    def test_tiers(self, inr: int | None, tier: FeeTier) -> None:
        assert Fee(amount=inr or 0, currency="INR", inr=inr).tier is tier


class TestMoocList:
    """Finding a certificate on the University's list."""

    def test_the_roll_number_carries_the_course_code(self) -> None:
        assert noc_code_in("Roll No: NPTEL25CS91S645100123") == "noc25_cs91"
        assert noc_code_in("NPTEL24CS101S1234567") == "noc24_cs101"
        assert noc_code_in("no roll number here") == ""

    def test_matched_on_the_roll_number(self) -> None:
        match = listing_file().match("NPTEL25CS91S645100123 Some course title")
        assert match is not None
        assert match.listing.course_code == "INT395"
        assert "roll number" in match.matched_on

    def test_matched_on_the_title(self) -> None:
        match = listing_file().match(
            "This certificate is awarded for Machine Learning and Deep Learning - "
            "Fundamentals and Applications"
        )
        assert match is not None and match.listing.course_code == "INT396"

    def test_a_partial_title_does_not_match(self) -> None:
        assert listing_file().match("A certificate in Deep Learning") is None

    def test_an_empty_list_matches_nothing(self) -> None:
        assert MoocList().match("Introduction to Machine Learning") is None


class TestRanking:
    """The orderings the author described, and rule 7."""

    def test_a_listed_mooc_leads_with_nptel(self) -> None:
        finding = find(
            extraction(
                role="Introduction to Machine Learning",
                organization="NPTEL",
                verification_id="NPTEL25CS91S645100123",
            ),
        )
        assert finding.kind == CredentialKind.LISTED_MOOC.value
        assert order(finding)[0] is Category.NPTEL_MOOC

    def test_a_premium_industry_certification_leads_with_grade_upgradation(self) -> None:
        finding = find(extraction(role="AWS Certified Solutions Architect - Associate"))
        assert order(finding)[0] is Category.GRADE_UPGRADATION
        fee = next(fact for fact in finding.facts if fact.label == "Fee tier")
        assert fee.value == FeeTier.PREMIUM.label
        assert fee.source is FactSource.PRACTICE

    def test_a_paid_industry_certification_leads_with_grade_upgradation(self) -> None:
        finding = find(extraction(role="Microsoft Certified: Azure Fundamentals"))
        assert order(finding)[0] is Category.GRADE_UPGRADATION

    def test_a_free_industry_exam_leads_with_prior_learning(self) -> None:
        finding = find(
            extraction(role="Oracle Cloud Infrastructure 2025 Certified Foundations Associate")
        )
        assert order(finding)[0] is Category.RECOGNITION_OF_PRIOR_LEARNING

    def test_an_ordinary_course_leads_with_prior_learning(self) -> None:
        finding = find(
            extraction(role="Machine Learning Specialization", organization="Coursera"), "Coursera"
        )
        assert order(finding)[0] is Category.RECOGNITION_OF_PRIOR_LEARNING

    def test_an_unlisted_nptel_course_still_leads_with_nptel(self) -> None:
        """The list this system holds is partial, so "not found" is not "not listed"."""
        finding = find(extraction(role="Cloud Computing", organization="NPTEL"), "NPTEL")
        assert order(finding)[0] is Category.NPTEL_MOOC
        listed = next(fact for fact in finding.facts if fact.label == "UMS MOOC list")
        assert "check your UMS" in listed.value

    @pytest.mark.parametrize(
        "role",
        [
            "AWS Certified Solutions Architect - Associate",
            "Oracle Cloud Infrastructure 2025 Certified Foundations Associate",
            "Introduction to Machine Learning",
            "Full Stack Web Development",
        ],
    )
    def test_every_certificate_route_stays_open(self, role: str) -> None:
        """Rule 7: ranked lower is not removed."""
        categories = set(order(find(extraction(role=role, organization="NPTEL"))))
        assert {
            Category.NPTEL_MOOC,
            Category.RECOGNITION_OF_PRIOR_LEARNING,
            Category.GRADE_UPGRADATION,
        } <= categories

    def test_an_admit_card_follows_the_cgpa(self) -> None:
        below = find(extraction(DocumentType.ADMIT_CARD), "GATE admit card", standing={"cgpa": 7.0})
        above = find(extraction(DocumentType.ADMIT_CARD), "GATE admit card", standing={"cgpa": 8.1})
        assert order(below)[0] is Category.DUTY_LEAVE
        assert order(above)[0] is Category.ATTENDANCE_BENEFIT_10_PERCENT
        assert set(order(below)) == set(order(above))


class TestPick:
    """What the form opens with."""

    def test_full_equivalence_from_a_cgpa_that_meets_the_bar(self) -> None:
        finding = find(
            extraction(
                role="Introduction to Machine Learning", verification_id="NPTEL25CS91S6451001"
            ),
            "NPTEL",
            standing={"cgpa": 8.4},
        )
        assert finding.pick is not None
        assert finding.pick.seeks_full_course_equivalence is True
        assert finding.pick.claimed_course_code == "INT395"

    def test_partial_equivalence_below_the_bar_with_the_way_up_named(self) -> None:
        finding = find(
            extraction(
                role="Introduction to Machine Learning", verification_id="NPTEL25CS91S6451001"
            ),
            "NPTEL",
            standing={"cgpa": 6.5},
        )
        assert finding.pick is not None
        assert finding.pick.seeks_full_course_equivalence is False
        assert "Partial equivalence" in finding.pick.benefit
        assert any("7" in line and "open" in line for line in finding.raises)

    def test_an_industry_certification_opens_on_the_certification_row(self) -> None:
        finding = find(extraction(role="AWS Certified Solutions Architect - Associate"))
        assert finding.pick is not None
        assert finding.pick.grade_up_route == "certification"
        assert finding.pick.grade_up_level == "International, completed"
        assert "Rs 10,000" in finding.pick.practice

    def test_a_patent_level_is_read_off_the_page(self) -> None:
        finding = find(extraction(DocumentType.PATENT), "patent office date of publication 2026")
        assert finding.pick is not None
        assert (finding.pick.grade_up_route, finding.pick.grade_up_level) == ("patent", "Published")
        assert "2 grades" in finding.pick.benefit

    def test_a_certificate_for_a_course_named_patent_law_is_a_certificate(self) -> None:
        finding = find(
            extraction(role="Patent Law for Engineers and Scientists", organization="NPTEL"),
            "nptel patent law",
        )
        assert finding.pick is not None
        assert finding.pick.category is Category.NPTEL_MOOC


class TestResearchStatus:
    """What happens for a credential nothing knows yet."""

    def test_research_off_says_so(self) -> None:
        finding = find(extraction(role="Full Stack Web Development", organization="Some Academy"))
        assert finding.status is ResearchStatus.OFF

    def test_a_lookup_that_starts_says_researching(self, monkeypatch) -> None:
        monkeypatch.setenv("CREDENTIAL_RESEARCH", "1")
        started: list[LookupRequest] = []

        def begin(request: LookupRequest) -> bool:
            started.append(request)
            return True

        finding = find(
            extraction(
                role="Full Stack Web Development",
                organization="Some Academy",
                holder_name="Asha Verma",
            ),
            begin=begin,
        )
        assert finding.status is ResearchStatus.RESEARCHING
        assert started and started[0].credential == "Full Stack Web Development"
        # The lookup carries the credential and never the person.
        assert "Asha" not in json.dumps(started[0].__dict__)

    def test_a_title_that_ran_onto_the_holders_name_is_not_searched(self, monkeypatch) -> None:
        """Found live on 23 Sep: CompTIA's layout read "CompTIA Meera Krishnan" as the title."""
        monkeypatch.setenv("CREDENTIAL_RESEARCH", "1")
        started: list[LookupRequest] = []

        def begin(request: LookupRequest) -> bool:
            started.append(request)
            return True

        finding = find(
            extraction(role="CompTIA Meera Krishnan", organization="CompTIA"),
            "CompTIA\nMeera Krishnan\nhas earned the CompTIA Security+ ce Certification",
            names=("Meera Krishnan",),
            begin=begin,
        )
        assert started, "a CompTIA certificate has no fee in the catalogue, so it is looked up"
        assert started[0].credential == "CompTIA Security+"
        assert "meera" not in json.dumps(started[0].__dict__).lower()
        assert "Meera" not in finding.headline
        fee = next(fact for fact in finding.facts if fact.label == "Exam fee")
        assert fee.value == "Being looked up now"

    def test_a_fee_the_lookup_did_not_find_says_so(self) -> None:
        key = store.credential_key("CompTIA", "CompTIA Security+")
        store.forget(key)
        assert store.claim(key, "CompTIA", "CompTIA Security+")
        store.finish(
            key,
            CredentialProfile(
                issuer="CompTIA",
                credential="CompTIA Security+",
                kind=CredentialKind.INDUSTRY_CERTIFICATION,
                source=FactSource.CATALOGUE,
            ),
        )
        try:
            finding = research(
                extraction(role="CompTIA Security+ ce Certification", organization="CompTIA"),
                mooc_list=listing_file(),
                begin=lambda request: False,
            )
            fee = next(fact for fact in finding.facts if fact.label == "Exam fee")
            assert fee.value == "Not found on the pages the lookup read"
            kind = next(fact for fact in finding.facts if fact.label == "What it is")
            # The catalogue said what it is; the lookup only looked for a price.
            assert kind.source is FactSource.CATALOGUE
        finally:
            store.forget(key)

    def test_a_learned_answer_is_used_at_once(self) -> None:
        key = store.credential_key("Some Academy", "Full Stack Web Development")
        store.forget(key)
        assert store.claim(key, "Some Academy", "Full Stack Web Development")
        from src.research.schema import CredentialProfile

        store.finish(
            key,
            CredentialProfile(
                issuer="Some Academy",
                credential="Full Stack Web Development",
                kind=CredentialKind.PLATFORM_COURSE,
                fee=Fee(
                    amount=15000,
                    currency="INR",
                    inr=15000,
                    source=FactSource.RESEARCHED,
                    url="https://someacademy.example/fees",
                    source_kind="issuer",
                    checked_on="2026-09-23",
                ),
                source=FactSource.RESEARCHED,
                source_url="https://someacademy.example/fees",
                source_kind="issuer",
                checked_on="2026-09-23",
            ),
            sources=("https://someacademy.example/fees",),
        )
        try:
            finding = research(
                extraction(role="Full Stack Web Development", organization="Some Academy"),
                mooc_list=listing_file(),
                begin=lambda request: False,
            )
            assert finding.status is ResearchStatus.COMPLETE
            # A Rs 15,000 platform programme is past the Rs 10,000 line.
            assert order(finding)[0] is Category.GRADE_UPGRADATION
            fee = next(fact for fact in finding.facts if fact.label == "Exam fee")
            assert fee.source is FactSource.RESEARCHED
        finally:
            store.forget(key)


class TestUnnamedCredentials:
    """Found on 23 Sep: an LPU CoLab certificate's title read as "Duration"."""

    def test_a_field_label_is_never_looked_up(self, monkeypatch) -> None:
        monkeypatch.setenv("CREDENTIAL_RESEARCH", "1")
        started: list[LookupRequest] = []

        def begin(request: LookupRequest) -> bool:
            started.append(request)
            return True

        finding = find(
            extraction(role="Duration", organization="Lovely Professional University"),
            "Course Duration: 40 hours",
            begin=begin,
        )
        assert not started
        assert "Duration" not in finding.headline
        fee = next(fact for fact in finding.facts if fact.label == "Exam fee")
        assert (
            fee.value == "Not printed on the certificate; its issuer and title were not both read"
        )

    def test_a_title_without_an_issuer_is_never_looked_up(self, monkeypatch) -> None:
        monkeypatch.setenv("CREDENTIAL_RESEARCH", "1")
        started: list[LookupRequest] = []

        def begin(request: LookupRequest) -> bool:
            started.append(request)
            return True

        finding = find(extraction(role="Full Stack Web Development"), begin=begin)
        assert not started
        assert finding.status is ResearchStatus.COMPLETE

    def test_start_refuses_an_unnamed_request_too(self, monkeypatch) -> None:
        from src.research.lookup import start

        monkeypatch.setenv("CREDENTIAL_RESEARCH", "1")
        assert not start(LookupRequest(key="|duration", issuer="", credential="Duration"))
        assert not start(LookupRequest(key="x|duration", issuer="X Academy", credential="Duration"))
        assert store.get("|duration") is None

    def test_a_search_result_about_another_exam_is_not_read(self) -> None:
        from src.research.lookup import names_the_credential

        request = LookupRequest(
            key="k", issuer="Infosys Springboard", credential="Programming Using C++"
        )
        assert not names_the_credential("CCNA exam fee Rs 490 at Cisco.", request)
        assert names_the_credential(
            "Infosys Springboard: Programming Using C++ is free, Rs 0.", request
        )
        model = _Model(
            {
                "kind": "platform_course",
                "price_amount": 490,
                "price_currency": "INR",
                "price_source": 1,
            }
        )
        result = run_lookup(
            request,
            searcher=lambda query, limit=6: [
                SearchResult(url="https://collegedunia.example/ccna", title="CCNA")
            ],
            fetcher=lambda url: PageText(url=url, text="CCNA exam fee Rs 490 at Cisco."),
            model=model,
        )
        assert result.profile is None or result.profile.fee is None


class _Model:
    """A local model that answers from a script."""

    def __init__(self, payload: dict | None) -> None:
        self.payload = payload
        self.prompts: list[str] = []

    def fast_model(self) -> str:
        return "test-model"

    def respond(self, system, prompt, schema, model, instruction=None):
        from src.extraction.providers import ProviderReply

        self.prompts.append(prompt)
        return ProviderReply(payload=self.payload, tokens=10)


class TestLookup:
    """A price is taken only from a page that prints it."""

    request = LookupRequest(
        key="comptia|security+", issuer="CompTIA", credential="CompTIA Security+"
    )

    def extracts(self) -> list[Extract]:
        return [
            Extract(
                number=1, url="https://www.comptia.org/prices", text="Security+ voucher USD 425"
            )
        ]

    def test_a_price_the_page_prints_is_kept(self) -> None:
        answer = check_answer(
            {
                "kind": "industry_certification",
                "price_amount": 425,
                "price_currency": "USD",
                "price_source": 1,
            },
            self.extracts(),
            85.53,
        )
        assert answer.fee is not None and answer.fee.inr == round(425 * 85.53)

    def test_a_price_the_page_does_not_print_is_dropped(self) -> None:
        answer = check_answer(
            {
                "kind": "industry_certification",
                "price_amount": 399,
                "price_currency": "USD",
                "price_source": 1,
            },
            self.extracts(),
            85.53,
        )
        assert answer.fee is None
        assert any("does not appear" in note for note in answer.notes)

    def test_a_price_citing_no_extract_is_dropped(self) -> None:
        answer = check_answer(
            {
                "kind": "industry_certification",
                "price_amount": 425,
                "price_currency": "USD",
                "price_source": None,
            },
            self.extracts(),
            85.53,
        )
        assert answer.fee is None

    def test_the_lookup_runs_end_to_end_without_a_network(self) -> None:
        model = _Model(
            {
                "kind": "industry_certification",
                "proctored_exam": True,
                "price_amount": 425,
                "price_currency": "USD",
                "price_source": 1,
                "origin": "international",
                "confidence": 0.8,
            }
        )
        result = run_lookup(
            self.request,
            searcher=lambda query, limit=6: [
                SearchResult(url="https://www.comptia.org/prices", title="p")
            ],
            fetcher=lambda url: PageText(
                url=url, text="CompTIA Security+ exam voucher price USD 425."
            ),
            model=model,
        )
        assert result.profile is not None
        assert result.profile.kind is CredentialKind.INDUSTRY_CERTIFICATION
        assert result.profile.fee is not None and result.profile.fee.amount == 425
        # The model read the kind off real pages, and the fee carries its own page.
        assert result.profile.source is FactSource.RESEARCHED
        assert result.profile.fee.source is FactSource.RESEARCHED
        assert result.profile.fee.source_kind == "issuer"
        assert result.profile.fee.url == "https://www.comptia.org/prices"

    def test_nothing_readable_means_no_price(self) -> None:
        model = _Model(
            {
                "kind": "industry_certification",
                "price_amount": 425,
                "price_currency": "USD",
                "price_source": 1,
            }
        )
        result = run_lookup(
            self.request,
            searcher=lambda query, limit=6: [],
            fetcher=lambda url: PageText(url=url, error="down"),
            model=model,
        )
        assert result.profile is not None and result.profile.fee is None
        assert result.profile.source is FactSource.MODEL

    def test_the_prompt_carries_the_credential_only(self) -> None:
        prompt = build_prompt(self.request, self.extracts())
        assert "CompTIA Security+" in prompt
        assert "[1] https://www.comptia.org/prices" in prompt

    def test_price_windows_prefer_the_credentials_own_words(self) -> None:
        page = ("Network+ voucher USD 369. " * 3) + "Security+ voucher USD 425."
        extract = price_extract(page, ("Security+",), limit=300)
        assert "425" in extract


class TestWording:
    """Rules 2 and 7, on everything a finding can say."""

    FORBIDDEN = (
        "fake",
        "fraud",
        "forged",
        "not eligible",
        "ineligible",
        "do not apply",
        "don't apply",
    )

    @pytest.mark.parametrize(
        ("document", "text"),
        [
            (extraction(role="AWS Certified Solutions Architect - Associate"), ""),
            (
                extraction(
                    role="Introduction to Machine Learning", verification_id="NPTEL25CS91S1"
                ),
                "nptel",
            ),
            (extraction(role="Machine Learning", organization="Coursera"), "coursera"),
            (extraction(DocumentType.ADMIT_CARD), "gate"),
            (extraction(DocumentType.PATENT), "patent granted"),
        ],
    )
    def test_no_verdict_and_no_discouragement(self, document: Extraction, text: str) -> None:
        finding = find(document, text, standing={"cgpa": 5.2})
        from src.api.serialize import research_to_json

        said = json.dumps(research_to_json(finding)).lower()
        for word in self.FORBIDDEN:
            assert word not in said, word
