"""What each category is about, in the words the published criteria use.

The text routes need something to compare a document against. This file is that
something: one paragraph per category, assembled from ``criteria.md`` rather than
written fresh, so a match is a match against the published wording and not against
a description invented for the convenience of a retriever.

Two decisions worth recording.

**The vocabulary is the criteria's, not the documents'.** A description built from
the kinds of file students upload would make the text route a second, worse copy
of ``rules.py``. Building it from the criteria means the two routes disagree in
interesting ways, which is what makes comparing them informative.

**Categories with no published criteria get no descriptor.** Social Media
Presence, Co-curricular activities and Earn Extra Credits appear on the portal
with nothing published behind them, and Semester Abroad appears in neither
supplied document. Writing a paragraph for any of them would be inventing the
criteria this project refuses to invent (design rules §13). They stay absent from
the ranking, which is not the same as being unavailable to a student.
"""

from __future__ import annotations

from typing import Final

from src.schemas import Category

CATEGORY_TEXT: Final[dict[Category, str]] = {
    Category.REVENUE_GENERATION: (
        "Income earned from entrepreneurial, professional, technical, creative or "
        "service-based activity while studying. Earn your fee. Freelancing, start-ups, "
        "open projects, client work, invoicing, consultancy. Proof by bank statement, "
        "client conversations, licence, business registration, income tax return, "
        "salary slips. Family-owned business revenue is excluded. Benefits are a "
        "continuous assessment equivalence, grade upgradation, attendance relaxation, "
        "or complete course equivalence in a non-core course, by revenue slab."
    ),
    Category.NPTEL_MOOC: (
        "A massive open online course or proctored certification completed on a "
        "university-recognised platform. NPTEL, SWAYAM, Coursera, edX, AWS, Microsoft, "
        "Cisco, Oracle. Course content and learning outcomes must be relevant to the "
        "mapped course. Complete course equivalence needs a CGPA of 7.0 and proof of "
        "examination registration; partial equivalence in continuous assessment, "
        "mid-term or end-term has no CGPA bar. Certificate of completion, proctored "
        "examination, verification identifier."
    ),
    Category.PROJECTS: (
        "A project taken up outside the curriculum for hands-on experience solving "
        "real problems. Industry and corporate projects, government and national "
        "institutional work with DRDO, ISRO, BARC, CSIR or ICAR, hackathons and "
        "innovation challenges such as Smart India Hackathon or Imagine Cup, academic "
        "field research and surveys, incubation-supported entrepreneurship and "
        "prototype development, technology development. Benefits are course "
        "equivalence in up to two courses by neutral panel, continuous assessment "
        "equivalence in up to three by viva voce, or attendance relaxation or duty leave."
    ),
    Category.INTERNSHIP_BEYOND_CURRICULUM: (
        "A practical work placement taken outside the regular academic requirement, "
        "applying learning in a real organisation. Offer letter, completion "
        "certificate, stipend proof and a report. Benefit depends on the monthly "
        "stipend, the duration in months, and whether the organisation is a local "
        "startup or NGO, a state or national agency, or a premier institute. "
        "Internships during scheduled class hours need prior approval for duty leave."
    ),
    Category.RECOGNITION_OF_PRIOR_LEARNING: (
        "Recognition of knowledge or skill a student already holds, applied for before "
        "a term begins or within two weeks of it starting. Language proficiency such "
        "as IELTS, TOEFL, DELF or JLPT; cloud and security certifications such as AWS, "
        "Azure, GCP, CISSP, CEH, CompTIA, SAP, Cisco or Oracle; teaching qualifications "
        "such as CTET, TET, TEFL, TESOL or Montessori; corporate internships, "
        "apprenticeships and industrial training; advanced workshops. The student must "
        "still sit the RPL examination and score B plus or above for the waiver."
    ),
    Category.GRADE_UPGRADATION: (
        "Improving a grade already earned, through a patent filed, published or "
        "granted; a research publication indexed in Scopus by quartile, a book chapter "
        "or a conference paper; a copyright or design; a placing of first, second or "
        "third in a technical competition or hackathon at a tier one, two or three "
        "host; a completed national or international certification; a proctored "
        "certification; a qualified national recruitment examination; or an industry "
        "grade assessment. Participation alone earns nothing."
    ),
    Category.COMMUNITY_SERVICE: (
        "Voluntary service to a community through an organisation registered under "
        "section 80G or otherwise approved by the university. Tutoring, mentoring, "
        "elder care, support for differently-abled people, outreach; environmental "
        "clean-ups, waste management, tree plantation, community gardens; skill-based "
        "volunteering in digital literacy, translation, health awareness or food "
        "distribution. At least eighty hours within a term, evidenced by geo-tagged "
        "photographs and an NGO certificate. The benefit lands in the Community "
        "Development Project course."
    ),
    Category.ATTENDANCE_BENEFIT_10_PERCENT: (
        "Attendance relaxation of up to ten per cent for a student in the pre-final or "
        "final year with a CGPA of 7.5 and no record of indiscipline. Granted for "
        "appearing in a recruitment or competitive examination such as GATE, CAT, UPSC, "
        "CLAT, SSC, AFCAT, UGC NET or CSIR NET, or for another institutionally approved "
        "academic, research, innovation, entrepreneurship or skill-development "
        "activity. Application form, admit card, result card, travel proof, undertaking."
    ),
    Category.DUTY_LEAVE: (
        "Leave granted for attending an approved activity away from class. Recruitment "
        "and competitive examinations, capped at three days including travel, and not "
        "for first-year students. National and international events hosted by an "
        "NIRF-ranked institution or a leading corporate, attended in formal attire with "
        "the university identity card. LPU NEST recruitment covers the examination day "
        "and the interview day. Requires sixty per cent attendance and no indiscipline."
    ),
}


def described_categories() -> tuple[Category, ...]:
    """The categories a text route can rank, in a stable order."""
    return tuple(sorted(CATEGORY_TEXT, key=lambda category: category.value))


def corpus() -> tuple[tuple[Category, str], ...]:
    """The category descriptions as (category, text) pairs, in a stable order."""
    return tuple((category, CATEGORY_TEXT[category]) for category in described_categories())
