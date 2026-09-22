/* CategoryGrid: Compact Active Category Banner + Modal Dialog for Big Boxes (Inspired by 2.png)
 * Eliminates excessive vertical page scrolling while keeping rich visual discovery.
 */

import { useEffect, useMemo, useState } from "react";
import type { CategoryOption } from "../api/types";
import "./CategoryGrid.css";

interface CategoryMeta {
  label: string;
  icon: string;
  tag: string;
  blurb: string;
  benefit: string;
}

export const CATEGORY_META_MAP: Record<string, CategoryMeta> = {
  attendance_benefit_10_percent: {
    label: "10% Attendance Benefit",
    icon: "🎯",
    tag: "Attendance Relief",
    blurb: "Attendance relaxation for appearing in premier exams like GATE, CAT, UPSC, GRE, or GMAT.",
    benefit: "10% Attendance Relaxation",
  },
  nptel_mooc: {
    label: "NPTEL / MOOC Courses",
    icon: "📜",
    tag: "Course Credit",
    blurb: "Proctored certifications from NPTEL, Swayam, or top global universities offering credit transfer.",
    benefit: "Course Equivalence & Grade Upgrade",
  },
  grade_upgradation: {
    label: "Grade Upgradation",
    icon: "📈",
    tag: "Academic CGPA",
    blurb: "Improve previously earned course grades through technical achievements, research, or patents.",
    benefit: "Grade Upgrade (Up to O/A+)",
  },
  recognition_of_prior_learning: {
    label: "Recognition of Prior Learning (RPL)",
    icon: "🎓",
    tag: "Course Exemption",
    blurb: "Full course exemption based on verified prior certified mastery and industry competency.",
    benefit: "Course Exemption / Credit Waiver",
  },
  revenue_generation: {
    label: "Revenue Generation",
    icon: "💰",
    tag: "Entrepreneurship",
    blurb: "Recognizes verified commercial income earned during studies via freelancing, open projects, or startups.",
    benefit: "Duty Leave & Academic Benefits",
  },
  projects: {
    label: "Projects & Open Innovation",
    icon: "🛠️",
    tag: "Practical Innovation",
    blurb: "Hands-on projects from standardized industry sources, open-source repositories, or labs.",
    benefit: "Course Equivalence & Evaluation Bonus",
  },
  internship_beyond_curriculum: {
    label: "Internship Beyond Curriculum",
    icon: "💼",
    tag: "Industry Work",
    blurb: "Practical industrial internships completed outside regular mandatory curriculum coursework.",
    benefit: "Duty Leave & Course Credit",
  },
  community_service: {
    label: "Community Service",
    icon: "🏆",
    tag: "Social Impact",
    blurb: "Socially meaningful outreach with 80G registered NGOs, community aid, or public welfare.",
    benefit: "Attendance Bonus & Service Credits",
  },
  duty_leave: {
    label: "Duty Leave",
    icon: "🗓️",
    tag: "Attendance Exemption",
    blurb: "Official academic duty leaves for representing LPU in national hackathons, sports, or conferences.",
    benefit: "Duty Leave Attendance Waiver",
  },
  semester_abroad: {
    label: "Semester Abroad",
    icon: "✈️",
    tag: "Global Exchange",
    blurb: "Formal international student exchange programs, overseas research, and study abroad semesters.",
    benefit: "Credit Transfer & Global Waiver",
  },
  pending_social_media_presence: {
    label: "Social Media Presence",
    icon: "📱",
    tag: "Academic Visibility",
    blurb: "Strategic public learning portfolios, technical content creation, and academic community visibility.",
    benefit: "Special Recommendation",
  },
  pending_co_curricular: {
    label: "Co-Curricular & Sports",
    icon: "🤝",
    tag: "Holistic Development",
    blurb: "High-level accomplishments in university sports, cultural activities, and student leadership.",
    benefit: "Activity Credit Bonus",
  },
  pending_earn_extra_credits: {
    label: "Earn Extra Credits",
    icon: "⭐",
    tag: "Credit Acceleration",
    blurb: "Accelerate your degree completion through additional honors, minors, or advanced credit modules.",
    benefit: "Extra Transcript Credits",
  },
};

const DEFAULT_META: CategoryMeta = {
  label: "Academic Nomination",
  icon: "📄",
  tag: "General Benefit",
  blurb: "University approved academic merit nomination category.",
  benefit: "Academic Benefit",
};

const QUICK_CATEGORIES = [
  "nptel_mooc",
  "attendance_benefit_10_percent",
  "grade_upgradation",
  "recognition_of_prior_learning",
  "projects",
  "revenue_generation",
];

interface CategoryGridProps {
  categories: CategoryOption[];
  selectedCategory: string;
  onSelectCategory: (category: string) => void;
  onResetCategory?: () => void;
  autoDetectedCategory?: string;
  isModalOpen: boolean;
  onOpenModal: () => void;
  onCloseModal: () => void;
}

export function CategoryGrid({
  categories,
  selectedCategory,
  onSelectCategory,
  onResetCategory,
  autoDetectedCategory,
  isModalOpen,
  onOpenModal,
  onCloseModal,
}: CategoryGridProps) {
  const [filterQuery, setFilterQuery] = useState("");

  // Use API categories if loaded, otherwise standard 13 list
  const effectiveCategories: CategoryOption[] = useMemo(() => {
    if (categories && categories.length > 0) return categories;
    return Object.entries(CATEGORY_META_MAP).map(([val, meta]) => ({
      value: val,
      label: meta.label,
    }));
  }, [categories]);

  const currentOption = useMemo(
    () => effectiveCategories.find((c) => c.value === selectedCategory),
    [effectiveCategories, selectedCategory],
  );

  const currentMeta = CATEGORY_META_MAP[selectedCategory] || DEFAULT_META;

  const filteredCategories = useMemo(() => {
    if (!filterQuery.trim()) return effectiveCategories;
    const q = filterQuery.toLowerCase();
    return effectiveCategories.filter((item) => {
      const meta = CATEGORY_META_MAP[item.value] || DEFAULT_META;
      return (
        item.label.toLowerCase().includes(q) ||
        meta.blurb.toLowerCase().includes(q) ||
        meta.tag.toLowerCase().includes(q) ||
        meta.benefit.toLowerCase().includes(q)
      );
    });
  }, [effectiveCategories, filterQuery]);

  // Close modal on Escape key press
  useEffect(() => {
    if (!isModalOpen) return;
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onCloseModal();
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isModalOpen, onCloseModal]);

  return (
    <>
      {/* Sleek Compact Banner at top of page (takes <80px height - ZERO excessive scrolling!) */}
      {selectedCategory && (
        <div className="cat-banner">
          <div className="cat-banner__left" onClick={onOpenModal} title="Click to change category">
            <span className="cat-banner__icon">{currentMeta.icon}</span>
            <div className="cat-banner__info">
              <div className="cat-banner__topline">
                <span className="cat-banner__tag">{currentMeta.tag}</span>
                <span className="cat-banner__benefit">✦ {currentMeta.benefit}</span>
              </div>
              <strong className="cat-banner__name">
                {currentOption?.label ?? currentMeta.label}
              </strong>
            </div>
          </div>

          {/* Quick 1-click popular category switcher */}
          <div className="cat-banner__chips" aria-label="Quick Category Switcher">
            {QUICK_CATEGORIES.map((catKey) => {
              const meta = CATEGORY_META_MAP[catKey];
              if (!meta) return null;
              const isSelected = selectedCategory === catKey;
              return (
                <button
                  key={catKey}
                  type="button"
                  className={`cat-quick-chip ${isSelected ? "cat-quick-chip--active" : ""}`}
                  onClick={() => onSelectCategory(catKey)}
                  title={`Switch to ${meta.label}`}
                >
                  <span>{meta.icon}</span>
                  <span>{meta.label.split(" (")[0]}</span>
                </button>
              );
            })}
          </div>

          {/* Actions: Change Category and Browse Modal */}
          <div className="cat-banner__right">
            {onResetCategory && (
              <button
                type="button"
                className="cat-reset-btn"
                onClick={onResetCategory}
                title="Return to category selection screen"
              >
                ← Change Category
              </button>
            )}
            <button
              type="button"
              className="cat-browse-btn"
              onClick={onOpenModal}
            >
              Browse All (13) ⊞
            </button>
          </div>
        </div>
      )}

      {/* Modal Dialog: Big Category Boxes (Inspired by 2.png) */}
      {isModalOpen && (
        <div
          className="cat-modal-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) onCloseModal();
          }}
        >
          <div className="cat-modal" role="dialog" aria-modal="true">
            {/* Modal Header */}
            <div className="cat-modal__header">
              <div className="cat-modal__header-content">
                <div className="cat-modal__title-group">
                  <h2 className="cat-modal__title">
                    Explore EDU-Revolution <span>Categories</span>
                  </h2>
                  <p className="cat-modal__subtitle">
                    Select the category for which you want to fill your nomination.
                  </p>
                </div>
                <button
                  type="button"
                  className="cat-modal__close-btn"
                  onClick={onCloseModal}
                  aria-label="Close categories modal"
                >
                  ✕
                </button>
              </div>

              {/* Quick Search Filter */}
              <div className="cat-modal__search-row">
                <span className="cat-modal__search-icon">🔍</span>
                <input
                  type="text"
                  className="cat-modal__search-input"
                  placeholder="Search category or benefit (e.g. attendance, GATE, mooc, grade, startup)..."
                  value={filterQuery}
                  onChange={(e) => setFilterQuery(e.target.value)}
                  autoFocus
                />
                {filterQuery && (
                  <button
                    type="button"
                    className="cat-filter-clear"
                    onClick={() => setFilterQuery("")}
                  >
                    Clear
                  </button>
                )}
              </div>
            </div>

            {/* Modal Body: Big Boxes Grid */}
            <div className="cat-modal__body">
              <div className="cat-grid">
                {filteredCategories.map((item) => {
                  const meta = CATEGORY_META_MAP[item.value] || DEFAULT_META;
                  const isSelected = selectedCategory === item.value;
                  const isAutoDetected = autoDetectedCategory === item.value;

                  return (
                    <button
                      type="button"
                      key={item.value}
                      className={`cat-box ${isSelected ? "cat-box--selected" : ""}`}
                      onClick={() => {
                        onSelectCategory(item.value);
                        onCloseModal();
                      }}
                    >
                      <div className="cat-box__top">
                        <div className="cat-box__icon-wrap">
                          <span className="cat-box__icon">{meta.icon}</span>
                        </div>
                        <span className="cat-box__tag">{meta.tag}</span>
                      </div>

                      <h3 className="cat-box__name">{item.label}</h3>
                      <p className="cat-box__blurb">{meta.blurb}</p>

                      <div className="cat-box__benefit">
                        <span className="cat-box__benefit-label">Benefit:</span>
                        <span className="cat-box__benefit-val">{meta.benefit}</span>
                      </div>

                      {isAutoDetected && (
                        <div className="cat-box__detected-badge">
                          ⚡ Auto-Detected from Document
                        </div>
                      )}

                      <div className="cat-box__footer">
                        {isSelected ? (
                          <span className="cat-box__status cat-box__status--active">
                            ✓ Active Category
                          </span>
                        ) : (
                          <span className="cat-box__status">
                            Select Category →
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
