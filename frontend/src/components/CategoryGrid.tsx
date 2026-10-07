/* The categories a student can claim under: what each is called, what it gives,
 * the header a chosen category shows, and the box that lists all of them.
 *
 * Once a category is chosen the list goes away. It used to stay on screen as a
 * strip of six more categories above the form, which read as a question still
 * being asked; a way back is all the form needs.
 */

import { useMemo, useState, type ReactNode } from "react";
import type { CategoryOption, SubmissionGate } from "../api/types";
import { Overlay } from "./Overlay";
import "./CategoryGrid.css";

interface CategoryMeta {
  label: string;
  icon: string;
  tag: string;
  blurb: string;
  benefit: string;
}

/* The benefit lines follow docs/criteria.md (the Manual as transcribed). A card
   is the first thing a student reads about a category, so a benefit it names
   that the Manual does not - or a category it describes that has no criteria -
   is a promise nobody made. */
export const CATEGORY_META_MAP: Record<string, CategoryMeta> = {
  attendance_benefit_10_percent: {
    label: "10% Attendance Benefit",
    icon: "🎯",
    tag: "Attendance Relief",
    blurb: "Attendance relaxation for appearing in exams like GATE, CAT, UPSC or GMAT, or for another approved activity.",
    benefit: "Up to 10% attendance relaxation",
  },
  nptel_mooc: {
    label: "NPTEL / MOOC Courses",
    icon: "📜",
    tag: "Course Credit",
    blurb: "Proctored certifications from NPTEL, Swayam, or top global universities offering credit transfer.",
    benefit: "Complete or partial course equivalence",
  },
  grade_upgradation: {
    label: "Grade Upgradation",
    icon: "📈",
    tag: "Academic CGPA",
    blurb: "Improve previously earned course grades through technical achievements, research, or patents.",
    benefit: "Grade upgrade, up to O grade",
  },
  recognition_of_prior_learning: {
    label: "Recognition of Prior Learning (RPL)",
    icon: "🎓",
    tag: "Course Exemption",
    blurb: "Course waiver for learning done before the course, shown by certificates or earlier marks.",
    benefit: "Course waiver, after an RPL exam at B+ or above",
  },
  revenue_generation: {
    label: "Revenue Generation",
    icon: "💰",
    tag: "Entrepreneurship",
    blurb: "Recognizes verified commercial income earned during studies via freelancing, open projects, or startups.",
    benefit: "Course equivalence, attendance, grade or CA benefits",
  },
  projects: {
    label: "Projects & Open Innovation",
    icon: "🛠️",
    tag: "Practical Innovation",
    blurb: "Hands-on projects from standardized industry sources, open-source repositories, or labs.",
    benefit: "Course or CA equivalence, attendance or Duty Leave",
  },
  internship_beyond_curriculum: {
    label: "Internship Beyond Curriculum",
    icon: "💼",
    tag: "Industry Work",
    blurb: "Practical industrial internships completed outside regular mandatory curriculum coursework.",
    benefit: "CA marks or grade upgrade; Duty Leave with prior approval",
  },
  community_service: {
    label: "Community Service",
    icon: "🏆",
    tag: "Social Impact",
    blurb: "At least 80 hours of service in a term with an 80G-registered or university-approved organisation.",
    benefit: "CDP course equivalence or one grade up",
  },
  duty_leave: {
    label: "Duty Leave",
    icon: "🗓️",
    tag: "Attendance Exemption",
    blurb: "Leave for recruitment exams, national or international events, and LPU NEST recruitment.",
    benefit: "Duty Leave for approved days",
  },
  semester_abroad: {
    label: "Semester Abroad",
    icon: "✈️",
    tag: "Global Exchange",
    blurb: "Listed on the portal, but not described in the EDU Revolution Manual.",
    benefit: "Criteria not published",
  },
  pending_social_media_presence: {
    label: "Social Media Presence",
    icon: "📱",
    tag: "Academic Visibility",
    blurb: "Listed on the portal; no criteria sheet has been published for it yet.",
    benefit: "Criteria not published",
  },
  pending_co_curricular: {
    label: "Co-Curricular & Sports",
    icon: "🤝",
    tag: "Holistic Development",
    blurb: "Listed on the portal; no criteria sheet has been published for it yet.",
    benefit: "Criteria not published",
  },
  pending_earn_extra_credits: {
    label: "Earn Extra Credits",
    icon: "⭐",
    tag: "Credit Acceleration",
    blurb: "Listed on the portal; no criteria sheet has been published for it yet.",
    benefit: "Criteria not published",
  },
};

const DEFAULT_META: CategoryMeta = {
  label: "Academic Nomination",
  icon: "📄",
  tag: "General Benefit",
  blurb: "University approved academic merit nomination category.",
  benefit: "Academic Benefit",
};

/* The six most students start from, in the order the home screen shows them. */
export const START_CATEGORIES = [
  "attendance_benefit_10_percent",
  "grade_upgradation",
  "nptel_mooc",
  "recognition_of_prior_learning",
  "projects",
  "revenue_generation",
];

export function categoryMeta(value: string): CategoryMeta {
  return CATEGORY_META_MAP[value] ?? DEFAULT_META;
}

/* What stands between a category and the student, on its tile: the bar their
   standing misses, or the figure their profile still needs. Nothing when the
   category is open to them.

   A tile whose gate `is_closed` - the standing misses a published bar, a CGPA
   below the floor, say - cannot be opened. A figure the profile has not given yet
   does not close it: it may well clear the bar once filled in. */
export function GateLine({ gate }: { gate: SubmissionGate | undefined }) {
  if (!gate || gate.can_apply) return null;
  const missed = gate.reasons.find((reason) => !reason.missing);
  if (missed) {
    return (
      <span className="cat-tile__closed">
        <strong>You can&rsquo;t apply.</strong> {missed.short}
      </span>
    );
  }
  const needed = gate.reasons[0];
  return needed ? <span className="cat-tile__needs">{needed.short}</span> : null;
}

/* The chosen category, with the way back to choosing. */
export function CategoryHeader({
  categories,
  selectedCategory,
  onBack,
  children,
}: {
  categories: CategoryOption[];
  selectedCategory: string;
  onBack: () => void;
  /* Shown at the right-hand end of the header: where the claim stands. */
  children?: ReactNode;
}) {
  const meta = categoryMeta(selectedCategory);
  const label =
    categories.find((item) => item.value === selectedCategory)?.label ?? meta.label;
  return (
    <div className="cat-header">
      <button className="cat-header__back" type="button" onClick={onBack}>
        <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
          <path
            d="M12.5 4.5L7 10l5.5 5.5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span>All categories</span>
      </button>
      <span className="cat-header__icon" aria-hidden="true">
        {meta.icon}
      </span>
      <div className="cat-header__text">
        <h1 className="cat-header__name">{label}</h1>
        <p className="cat-header__benefit">{meta.benefit}</p>
      </div>
      {children && <div className="cat-header__aside">{children}</div>}
    </div>
  );
}

/* Every category, in a box over the page, with a search across names and what
   each gives. */
export function CategoryPicker({
  categories,
  selectedCategory,
  suggestedCategory,
  gates,
  open,
  onClose,
  onSelectCategory,
  read,
}: {
  categories: CategoryOption[];
  selectedCategory: string;
  /* The category a student's first document pointed to, marked in the list. */
  suggestedCategory?: string;
  /* What a document dropped on the start page was read as, when nothing on it said
     which category it is for: the box opens for that choice and says so. */
  read?: string;
  /* Which categories the student's standing can apply under, by category. */
  gates?: Record<string, SubmissionGate>;
  open: boolean;
  onClose: () => void;
  onSelectCategory: (category: string) => void;
}) {
  const [query, setQuery] = useState("");

  const options: CategoryOption[] = useMemo(() => {
    if (categories.length > 0) return categories;
    return Object.entries(CATEGORY_META_MAP).map(([value, meta]) => ({
      value,
      label: meta.label,
    }));
  }, [categories]);

  const shown = useMemo(() => {
    const wanted = query.trim().toLowerCase();
    if (!wanted) return options;
    return options.filter((item) => {
      const meta = categoryMeta(item.value);
      return [item.label, meta.blurb, meta.tag, meta.benefit].some((text) =>
        text.toLowerCase().includes(wanted),
      );
    });
  }, [options, query]);

  return (
    <Overlay
      open={open}
      onClose={onClose}
      title="All categories"
      subtitle={
        read
          ? `${read} Choose the category to claim it under.`
          : "Choose what you are claiming. You can come back and change it."
      }
      size="xl"
    >
      <label className="cat-search">
        <span className="visually-hidden">Search categories</span>
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search: attendance, GATE, internship, grade, startup"
        />
      </label>
      {shown.length === 0 && (
        <p className="fineprint">No category matches that. Try a shorter word.</p>
      )}
      <div className="cat-list">
        {shown.map((item) => {
          const meta = categoryMeta(item.value);
          const chosen = item.value === selectedCategory;
          const gate = gates?.[item.value];
          const closed = Boolean(gate?.is_closed);
          return (
            <button
              key={item.value}
              type="button"
              className={`cat-tile ${chosen ? "cat-tile--on" : ""} ${closed ? "cat-tile--closed" : ""}`}
              aria-pressed={chosen}
              disabled={closed}
              onClick={() => {
                onSelectCategory(item.value);
                onClose();
              }}
            >
              <span className="cat-tile__icon" aria-hidden="true">
                {meta.icon}
              </span>
              <span className="cat-tile__name">{item.label}</span>
              <span className="cat-tile__blurb">{meta.blurb}</span>
              {closed ? (
                <GateLine gate={gate} />
              ) : (
                <>
                  <span className="cat-tile__benefit">{meta.benefit}</span>
                  <GateLine gate={gate} />
                </>
              )}
              {suggestedCategory === item.value && (
                <span className="cat-tile__flag">Suggested from your document</span>
              )}
            </button>
          );
        })}
      </div>
    </Overlay>
  );
}
