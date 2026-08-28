"""A stand-in course corpus, large enough for a retrieval number to mean something.

The real catalogue has been requested and has not arrived (docs/data_gaps.md §3,
item 2). The fixture that exists holds **eight** courses, and on eight courses
every retriever scores P@1 = 1.000 - including the random one, near enough. That
is not a weak result, it is an absent one: the task is too small to separate any
two methods, so Stage C has baselines that cannot be compared and a fine-tune that
has nothing to learn.

This module generates a larger stand-in so the machinery can be exercised and
compared. Three decisions make it a stand-in rather than a pretence:

**Every record is `CourseProvenance.SYNTHETIC`.** The corpus gate
(`CorpusCoverage.is_metric_grade`) therefore stays closed and every number
measured here is reported as not reportable, exactly as it is on the eight-course
fixture. Making the corpus bigger does not make it real, and nothing here pretends
otherwise. Codes are `SYN-*` so no record can be mistaken for a catalogue entry.

**Query and document vocabulary are deliberately disjoint.** A course lists a
topic by its canonical name; an achievement describing the same topic uses a
paraphrase (`backpropagation` against `training neural networks by gradient
descent`). Without this the task collapses into string matching, TF-IDF wins by
construction, and the comparison measures nothing. With it, lexical and semantic
retrieval can actually differ - which is the comparison design rules §3 asks for.

**The label structure is stated, not hidden.** An achievement is generated from
one course's topic set, so that course is its graded-2 positive, and other courses
in the same subject area sharing topics are graded 1. This means the evaluation
measures whether a retriever can recover a known structure through a paraphrase
barrier. It does **not** measure whether the mapping is academically right - that
is the Head of School's judgement, and the ground truth for it is the UMS mapping
table that has been requested. Anyone reading a number off this corpus should read
that sentence with it.

When the real catalogue lands, it is a file drop at `data/processed/courses.json`
and this module stops being used for anything but tests.
"""

from __future__ import annotations

import json
import logging
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.mapping.achievements import AchievementDescriptor, DescriptorProvenance
from src.mapping.corpus import Course, CourseCorpus, CourseProvenance, SyllabusUnit
from src.mapping.labels import LabelProvenance, MappingLabel, Relevance
from src.schemas import Category

logger = logging.getLogger(__name__)

# A topic is the pair that makes the paraphrase barrier possible: the wording a
# syllabus uses, and the wording somebody describing the same learning uses. The
# second is never a substring of the first, which is what stops the task being a
# lookup.
Topic = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class SubjectArea:
    """One coherent area of study, and the topics courses in it are built from."""

    name: str
    school: str
    topics: tuple[Topic, ...]
    course_titles: tuple[str, ...]
    achievement_titles: tuple[str, ...]
    category: Category


AREAS: tuple[SubjectArea, ...] = (
    SubjectArea(
        name="machine learning",
        school="School of Computer Science and Engineering",
        category=Category.NPTEL_MOOC,
        topics=(
            ("supervised learning", ("learning from labelled examples", "predictive modelling")),
            ("linear regression", ("fitting a straight line to data", "least squares estimation")),
            ("logistic regression", ("binary outcome prediction", "log odds classification")),
            ("bias variance tradeoff", ("underfitting and overfitting", "model complexity")),
            ("regularisation", ("penalising large weights", "shrinkage methods")),
            ("cross validation", ("holdout resampling", "k fold evaluation")),
            ("decision trees", ("recursive partitioning", "rule based splits")),
            ("ensemble methods", ("combining weak learners", "bagging and boosting")),
            ("support vector machines", ("maximum margin classifiers", "kernel methods")),
            ("clustering", ("unsupervised grouping", "partitioning unlabelled data")),
            ("dimensionality reduction", ("feature compression", "projecting to fewer axes")),
            ("model evaluation", ("precision and recall", "confusion analysis")),
        ),
        course_titles=(
            "Introduction to Machine Learning", "Statistical Learning",
            "Applied Predictive Modelling", "Pattern Recognition",
            "Data Mining and Analytics", "Machine Learning Laboratory",
        ),
        achievement_titles=(
            "Machine Learning Specialisation", "Applied Machine Learning",
            "Predictive Analytics Professional Certificate", "Introduction to Data Science",
        ),
    ),
    SubjectArea(
        name="deep learning",
        school="School of Computer Science and Engineering",
        category=Category.NPTEL_MOOC,
        topics=(
            ("artificial neural networks", ("layered perceptron models", "connectionist models")),
            ("backpropagation", ("training by gradient descent", "error signal propagation")),
            ("activation functions", ("nonlinearities in a network", "squashing functions")),
            ("convolutional networks", ("image feature extractors", "spatial weight sharing")),
            ("recurrent networks", ("sequence models with memory", "temporal state models")),
            ("attention mechanisms", ("transformer architectures", "weighted context selection")),
            ("optimisation algorithms", ("adaptive learning rates", "momentum and Adam")),
            ("dropout", ("stochastic unit removal", "co-adaptation control")),
            ("batch normalisation", ("stabilising layer inputs", "internal covariate shift")),
            ("transfer learning", ("reusing pretrained weights", "fine tuning a base model")),
            ("generative models", ("synthesising new samples", "adversarial training")),
        ),
        course_titles=(
            "Deep Learning", "Neural Networks and Deep Learning",
            "Computer Vision with Deep Learning", "Natural Language Processing",
            "Generative Artificial Intelligence", "Deep Learning Laboratory",
        ),
        achievement_titles=(
            "Deep Learning Specialisation", "Neural Networks Certification",
            "Generative AI Fundamentals", "Computer Vision Professional Certificate",
        ),
    ),
    SubjectArea(
        name="databases",
        school="School of Computer Science and Engineering",
        category=Category.NPTEL_MOOC,
        topics=(
            ("relational model", ("tables keys and tuples", "set based data organisation")),
            ("entity relationship modelling", ("conceptual schema design", "cardinality diagrams")),
            ("structured query language", ("declarative data retrieval", "joins and aggregates")),
            ("normalisation", ("removing redundancy from schemas", "dependency decomposition")),
            ("transactions", ("atomic units of work", "commit and rollback")),
            ("concurrency control", ("locking protocols", "serialisable schedules")),
            ("indexing", ("access path structures", "b tree lookups")),
            ("query optimisation", ("execution plan selection", "cost based rewriting")),
            ("recovery", ("write ahead logging", "crash consistency")),
            ("distributed databases", ("sharding and replication", "partitioned storage")),
        ),
        course_titles=(
            "Database Management Systems", "Advanced Database Systems",
            "Data Warehousing", "Distributed Databases",
            "Database Laboratory", "Big Data Storage Systems",
        ),
        achievement_titles=(
            "SQL for Data Science", "Database Administration Certificate",
            "Oracle Database Foundations", "Data Engineering Professional Certificate",
        ),
    ),
    SubjectArea(
        name="computer networks",
        school="School of Computer Science and Engineering",
        category=Category.NPTEL_MOOC,
        topics=(
            ("layered architecture", ("protocol stacks", "separation of concerns in networking")),
            ("addressing", ("host identification schemes", "subnet allocation")),
            ("routing algorithms", ("shortest path forwarding", "distance vector exchange")),
            ("transport protocols", ("reliable byte streams", "connectionless datagrams")),
            ("congestion control", ("window based rate adaptation", "avoiding network collapse")),
            ("error detection", ("checksums and cyclic codes", "corruption discovery")),
            ("flow control", ("sliding window protocols", "sender pacing")),
            ("name resolution", ("hierarchical directory lookup", "hostname translation")),
            ("network security", ("encrypted channels", "authentication handshakes")),
            ("wireless networks", ("shared medium access", "mobility management")),
        ),
        course_titles=(
            "Computer Networks", "Network Protocols and Architecture",
            "Wireless and Mobile Communication", "Network Security",
            "Networking Laboratory", "Internet Technologies",
        ),
        achievement_titles=(
            "Cisco Certified Network Associate", "Networking Essentials",
            "Network Security Fundamentals", "Introduction to Cybersecurity",
        ),
    ),
    SubjectArea(
        name="operating systems",
        school="School of Computer Science and Engineering",
        category=Category.NPTEL_MOOC,
        topics=(
            ("process management", ("execution contexts", "program instances in memory")),
            ("cpu scheduling", ("time slicing policies", "choosing what runs next")),
            ("synchronisation", ("mutual exclusion", "coordinating concurrent access")),
            ("deadlock", ("circular resource waiting", "hold and wait conditions")),
            ("memory management", ("address translation", "allocation strategies")),
            ("virtual memory", ("demand paging", "backing store extension")),
            ("page replacement", ("eviction policies", "choosing a victim frame")),
            ("file systems", ("persistent namespace organisation", "directory structures")),
            ("device management", ("interrupt driven io", "driver abstraction")),
            ("interprocess communication", ("message passing", "shared memory channels")),
        ),
        course_titles=(
            "Operating Systems", "Systems Programming", "Concurrent Programming",
            "Operating Systems Laboratory", "Real Time Systems", "Virtualisation",
        ),
        achievement_titles=(
            "Linux System Administration", "Operating Systems Fundamentals",
            "Red Hat Certified System Administrator", "Systems Programming Certificate",
        ),
    ),
    SubjectArea(
        name="algorithms",
        school="School of Computer Science and Engineering",
        category=Category.NPTEL_MOOC,
        topics=(
            ("asymptotic analysis", ("growth rate of running time", "order notation")),
            ("divide and conquer", ("recursive subdivision", "merge based strategies")),
            ("greedy algorithms", ("locally optimal choices", "exchange argument proofs")),
            ("dynamic programming", ("overlapping subproblem reuse", "memoised recurrences")),
            ("graph traversal", ("breadth and depth exploration", "visiting connected nodes")),
            ("shortest paths", ("minimum cost routes", "relaxation based search")),
            ("minimum spanning trees", ("least weight connectors", "cut property algorithms")),
            ("sorting", ("ordering a sequence", "comparison based arrangement")),
            ("hashing", ("constant time lookup", "key to bucket mapping")),
            ("np completeness", ("intractability classes", "polynomial time reductions")),
        ),
        course_titles=(
            "Design and Analysis of Algorithms", "Data Structures",
            "Advanced Algorithms", "Graph Theory and Applications",
            "Competitive Programming", "Algorithms Laboratory",
        ),
        achievement_titles=(
            "Algorithmic Toolbox", "Data Structures and Algorithms Certification",
            "Competitive Programming Certificate", "Problem Solving with Algorithms",
        ),
    ),
    SubjectArea(
        name="cloud computing",
        school="School of Computer Science and Engineering",
        category=Category.NPTEL_MOOC,
        topics=(
            ("service models", ("infrastructure and platform offerings", "as a service layers")),
            ("virtual machines", ("hardware emulation", "hypervisor managed guests")),
            ("containers", ("process level isolation", "image based packaging")),
            ("orchestration", ("declarative workload scheduling", "cluster management")),
            ("object storage", ("bucket based blob stores", "durable unstructured storage")),
            ("identity and access management", ("permission policies", "role based authorisation")),
            ("autoscaling", ("elastic capacity adjustment", "demand driven provisioning")),
            ("serverless computing", ("event triggered functions", "managed execution")),
            ("cost optimisation", ("resource rightsizing", "spend governance")),
            ("high availability", ("fault tolerant deployment", "multi zone redundancy")),
        ),
        course_titles=(
            "Cloud Computing", "Cloud Architecture and Deployment",
            "Containerisation and Orchestration", "DevOps Practices",
            "Distributed Systems", "Cloud Laboratory",
        ),
        achievement_titles=(
            "AWS Certified Cloud Practitioner", "Azure Fundamentals",
            "Google Cloud Digital Leader", "Docker and Kubernetes Certificate",
        ),
    ),
    SubjectArea(
        name="software engineering",
        school="School of Computer Science and Engineering",
        category=Category.INTERNSHIP_BEYOND_CURRICULUM,
        topics=(
            ("requirements engineering", ("eliciting stakeholder needs", "specification capture")),
            ("software architecture", ("component decomposition", "structural design choices")),
            ("design patterns", ("reusable solution templates", "recurring structure idioms")),
            ("version control", ("change history management", "branching workflows")),
            ("testing strategies", ("defect detection methods", "unit and integration checks")),
            ("continuous integration", ("automated build pipelines", "merge time verification")),
            ("code review", ("peer inspection of changes", "collaborative quality control")),
            ("agile methods", ("iterative delivery", "incremental planning cycles")),
            ("technical debt", ("deferred design cost", "accumulated shortcuts")),
            ("deployment", ("release to production", "rollout strategies")),
        ),
        course_titles=(
            "Software Engineering", "Software Design and Architecture",
            "Software Testing and Quality Assurance", "Web Application Development",
            "Mobile Application Development", "Software Project Management",
        ),
        achievement_titles=(
            "Backend Engineering Internship", "Full Stack Development Internship",
            "Software Development Intern", "Quality Assurance Internship",
        ),
    ),
    SubjectArea(
        name="mathematics",
        school="School of Chemical Engineering and Physical Sciences",
        category=Category.NPTEL_MOOC,
        topics=(
            ("linear algebra", ("vector spaces and matrices", "systems of linear equations")),
            ("eigenvalues", ("characteristic directions", "invariant scaling factors")),
            ("calculus", ("rates of change", "differentiation and integration")),
            ("multivariable optimisation", ("gradients of scalar fields", "constrained extrema")),
            ("probability", ("uncertainty quantification", "chance and likelihood")),
            ("random variables", ("distributions over outcomes", "stochastic quantities")),
            ("hypothesis testing", ("statistical significance", "null and alternative claims")),
            ("regression analysis", ("relationship estimation", "explanatory modelling")),
            ("discrete structures", ("sets relations and logic", "combinatorial counting")),
            ("numerical methods", ("approximate computation", "iterative solvers")),
        ),
        course_titles=(
            "Linear Algebra", "Probability and Statistics",
            "Discrete Mathematics", "Optimisation Techniques",
            "Numerical Methods", "Mathematics for Machine Learning",
        ),
        achievement_titles=(
            "Mathematics for Machine Learning Specialisation", "Statistics with Python",
            "Linear Algebra Certificate", "Probability Foundations",
        ),
    ),
    SubjectArea(
        name="entrepreneurship",
        school="Mittal School of Business",
        category=Category.REVENUE_GENERATION,
        topics=(
            ("business model design",
             ("value proposition definition", "revenue structure planning")),
            ("market research", ("customer segment discovery", "demand validation")),
            ("financial planning", ("cash flow projection", "budgeting and runway")),
            ("pricing strategy", ("willingness to pay analysis", "monetisation choices")),
            ("digital marketing", ("online audience acquisition", "campaign measurement")),
            ("client management", ("account relationships", "delivery expectations")),
            ("intellectual property", ("protecting original work", "rights and licensing")),
            ("regulatory compliance", ("statutory registration", "filing obligations")),
            ("scaling operations", ("growth capacity planning", "process standardisation")),
            ("pitching", ("investor communication", "presenting a venture")),
        ),
        course_titles=(
            "Entrepreneurship and Innovation", "Business Analytics",
            "Financial Management", "Marketing Management",
            "Startup Incubation", "Product Management",
        ),
        achievement_titles=(
            "Freelance Development Practice", "Independent Consulting Revenue",
            "Digital Marketing Services", "Student Startup Venture",
        ),
    ),
)


def _units_from_topics(topics: list[Topic], units_per_course: int = 4) -> tuple[SyllabusUnit, ...]:
    """Split a course's topics into numbered syllabus units."""
    if not topics:
        return ()
    per_unit = max(1, len(topics) // units_per_course)
    units: list[SyllabusUnit] = []
    for index in range(units_per_course):
        chunk = topics[index * per_unit : (index + 1) * per_unit]
        if not chunk:
            break
        units.append(
            SyllabusUnit(
                number=index + 1,
                title=chunk[0][0].title(),
                topics=tuple(name for name, _ in chunk),
            )
        )
    return tuple(units)


def build_corpus(
    courses_per_area: int = 6,
    topics_per_course: int = 6,
    seed: int = 42,
) -> CourseCorpus:
    """Generate the stand-in corpus. Every record is SYNTHETIC, by construction.

    Courses within an area overlap in topics on purpose. That overlap is what
    produces semantically adjacent but incorrect candidates - the hard negatives
    design rules §3 names as the failure mode that matters - and a corpus of
    mutually unrelated courses would make retrieval trivially easy.
    """
    rng = random.Random(seed)
    courses: list[Course] = []

    for area_index, area in enumerate(AREAS):
        available = list(area.topics)
        titles = list(area.course_titles)
        for course_index in range(min(courses_per_area, len(titles))):
            # Sampled without replacement inside one course, but overlapping across
            # courses in the same area - which is the point.
            chosen = rng.sample(available, min(topics_per_course, len(available)))
            code = f"SYN-{area_index + 1:02d}{course_index + 1:02d}"
            courses.append(
                Course(
                    code=code,
                    title=titles[course_index],
                    credits=float(rng.choice([2, 3, 4])),
                    is_core=course_index < 3,
                    school=area.school,
                    units=_units_from_topics(chosen),
                    learning_outcomes=tuple(
                        f"{verb} {name}"
                        for verb, (name, _) in zip(
                            ["explain", "apply", "analyse", "evaluate", "design", "implement"],
                            chosen,
                            strict=False,
                        )
                    ),
                    provenance=CourseProvenance.SYNTHETIC,
                    source_note=(
                        f"Stand-in record for the {area.name} area, generated by "
                        f"src/mapping/stand_in.py. Not a catalogue entry."
                    ),
                )
            )

    return CourseCorpus(
        courses=tuple(courses),
        corpus_version="stand-in-1.0",
        source=(
            "Generated by src/mapping/stand_in.py because the LPU catalogue has not "
            "arrived (docs/data_gaps.md item 2). Every record is provenance "
            "'synthetic', so CorpusCoverage.is_metric_grade is False and no number "
            "measured against this corpus is reportable. Codes are SYN-* so no entry "
            "can be mistaken for a real course."
        ),
    )


def build_descriptors_and_labels(
    corpus: CourseCorpus,
    per_course: int = 2,
    seed: int = 42,
) -> tuple[list[AchievementDescriptor], list[MappingLabel]]:
    """Generate achievements that paraphrase a course, and the labels linking them.

    The paraphrase barrier is the whole design. An achievement describes its source
    course's topics using the *other* side of each topic pair, so a retriever cannot
    succeed by matching strings and has to match meaning. Anything that scores well
    here has bridged a vocabulary gap, which is the gap a real MOOC certificate has
    against a real syllabus page.

    Graded relevance, not binary:

    * **2** - the course the achievement was generated from.
    * **1** - another course in the same area sharing at least three topics. Partial
      equivalence is a real outcome in this scheme, so a retriever that surfaces a
      near-miss above an unrelated course is doing something useful and the metric
      should say so.
    """
    rng = random.Random(seed)
    by_code = {course.code: course for course in corpus}
    descriptors: list[AchievementDescriptor] = []
    labels: list[MappingLabel] = []

    # Topic canonical name -> its paraphrases, across every area.
    paraphrases = {name: alternatives for area in AREAS for name, alternatives in area.topics}
    # Which area each course came from, recovered from its code prefix.
    area_of = {}
    for course in corpus:
        area_index = int(course.code.split("-")[1][:2]) - 1
        area_of[course.code] = AREAS[area_index]

    counter = 0
    for course in corpus:
        area = area_of[course.code]
        course_topics = {topic for unit in course.units for topic in unit.topics}

        for _ in range(per_course):
            counter += 1
            achievement_id = f"ach-standin-{counter:04d}"
            # Describe the course's topics in the achievement's own words only.
            spoken = [
                rng.choice(paraphrases[topic])
                for topic in sorted(course_topics)
                if topic in paraphrases
            ]
            title = rng.choice(area.achievement_titles)
            descriptors.append(
                AchievementDescriptor(
                    achievement_id=achievement_id,
                    title=title,
                    category=area.category,
                    provider=rng.choice(
                        ["NPTEL", "Coursera", "AWS", "Microsoft", "Cisco", "Oracle", "edX"]
                    ),
                    description=(
                        f"Covered {', '.join(spoken[:3])} and related work in {area.name}."
                    ),
                    syllabus_topics=tuple(spoken),
                    learning_outcomes=tuple(f"able to work with {item}" for item in spoken[:4]),
                    provenance=DescriptorProvenance.SYNTHETIC,
                    source_note=(
                        f"Stand-in descriptor paraphrasing {course.code}, generated by "
                        f"src/mapping/stand_in.py. Not a real achievement."
                    ),
                )
            )

            labels.append(
                MappingLabel(
                    achievement_id=achievement_id,
                    course_code=course.code,
                    relevance=Relevance.EXACT,
                    provenance=LabelProvenance.GENERATED,
                    labeller="stand_in",
                    note="Generated from this course's own topic set, paraphrased.",
                )
            )

            # Partial credit for siblings that share enough of the same material.
            for other in corpus:
                if other.code == course.code or area_of[other.code] is not area:
                    continue
                other_topics = {topic for unit in other.units for topic in unit.topics}
                if len(course_topics & other_topics) >= 3:
                    labels.append(
                        MappingLabel(
                            achievement_id=achievement_id,
                            course_code=other.code,
                            relevance=Relevance.PARTIAL,
                            provenance=LabelProvenance.GENERATED,
                            labeller="stand_in",
                            note=(
                                f"Shares {len(course_topics & other_topics)} topics with "
                                f"{course.code}."
                            ),
                        )
                    )

    logger.info(
        "Generated %d descriptors and %d labels over %d courses",
        len(descriptors),
        len(labels),
        len(by_code),
    )
    return descriptors, labels


def corpus_to_json(corpus: CourseCorpus) -> dict[str, Any]:
    """The corpus in the on-disk format `load_corpus` reads."""
    return {
        "corpus_version": corpus.corpus_version,
        "source": corpus.source,
        "courses": [
            {
                "code": course.code,
                "title": course.title,
                "credits": course.credits,
                "is_core": course.is_core,
                "school": course.school,
                "provenance": course.provenance.value,
                "source_note": course.source_note,
                "units": [
                    {"number": unit.number, "title": unit.title, "topics": list(unit.topics)}
                    for unit in course.units
                ],
                "learning_outcomes": list(course.learning_outcomes),
            }
            for course in corpus
        ],
    }


def descriptors_to_json(descriptors: list[AchievementDescriptor]) -> dict[str, Any]:
    """Descriptors in the on-disk format the achievement loader reads."""
    return {
        "source": (
            "Generated by src/mapping/stand_in.py. Paraphrases of stand-in courses, "
            "not real achievements. No student identity appears here."
        ),
        "achievements": [
            {
                "achievement_id": item.achievement_id,
                "title": item.title,
                "category": item.category.value,
                "provider": item.provider,
                "description": item.description,
                "syllabus_topics": list(item.syllabus_topics),
                "learning_outcomes": list(item.learning_outcomes),
                "provenance": item.provenance.value,
                "source_note": item.source_note,
            }
            for item in descriptors
        ],
    }


def write_stand_in(
    directory: Path,
    courses_per_area: int = 6,
    per_course: int = 2,
    seed: int = 42,
) -> tuple[Path, Path, Path]:
    """Write corpus, descriptors and labels. Returns the three paths written."""
    directory.mkdir(parents=True, exist_ok=True)
    corpus = build_corpus(courses_per_area=courses_per_area, seed=seed)
    descriptors, labels = build_descriptors_and_labels(corpus, per_course=per_course, seed=seed)

    corpus_path = directory / "courses_stand_in.json"
    descriptor_path = directory / "achievements_stand_in.json"
    label_path = directory / "labels_stand_in.jsonl"

    corpus_path.write_text(json.dumps(corpus_to_json(corpus), indent=1), encoding="utf-8")
    descriptor_path.write_text(
        json.dumps(descriptors_to_json(descriptors), indent=1), encoding="utf-8"
    )
    label_path.write_text(
        "# Generated by src/mapping/stand_in.py. Provenance is synthetic, so nothing\n"
        "# measured against these labels is reportable. See the module docstring for\n"
        "# what the label structure does and does not measure.\n"
        + "\n".join(json.dumps(label.to_json()) for label in labels)
        + "\n",
        encoding="utf-8",
    )
    return corpus_path, descriptor_path, label_path


__all__ = [
    "AREAS",
    "SubjectArea",
    "build_corpus",
    "build_descriptors_and_labels",
    "corpus_to_json",
    "descriptors_to_json",
    "write_stand_in",
]
