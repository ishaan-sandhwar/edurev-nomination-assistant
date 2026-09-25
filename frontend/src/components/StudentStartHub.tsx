/* StudentStartHub: Welcoming, clear entry point for students.
 * Eliminates confusion by letting students choose where to start:
 * 1. ⚡ Instant AI Auto-Detect (Drop any document to auto-classify category & extract credentials)
 * 2. 🎯 Select Academic Benefit Category (Clear visual cards for 10% Attendance, Grade Upgrade, NPTEL, RPL, Projects, Revenue)
 */

import React, { useRef, useState } from "react";
import type { Identity } from "../api/types";
import { CATEGORY_META_MAP } from "./CategoryGrid";
import "./StudentStartHub.css";

const TOP_START_CATEGORIES = [
  "attendance_benefit_10_percent",
  "grade_upgradation",
  "nptel_mooc",
  "recognition_of_prior_learning",
  "projects",
  "revenue_generation",
];

interface StudentStartHubProps {
  identity?: Identity;
  onSelectCategory: (category: string) => void;
  onUploadDocument: (file: File) => Promise<void>;
  onOpenAllCategories: () => void;
  isUploading?: boolean;
  /* How many categories the server offers - counted, never written in. */
  categoryCount?: number;
}

export function StudentStartHub({
  identity,
  onSelectCategory,
  onUploadDocument,
  onOpenAllCategories,
  isUploading = false,
  categoryCount = 0,
}: StudentStartHubProps) {
  const [isDragOver, setIsDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  function handleDrop(e: React.DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setIsDragOver(false);
    if (isUploading) return;
    const files = e.dataTransfer.files;
    if (files && files.length > 0) {
      onUploadDocument(files[0]);
    }
  }

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const files = e.target.files;
    if (files && files.length > 0) {
      onUploadDocument(files[0]);
    }
    // reset input so same file can be re-selected if needed
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  /* A student who created their own account has no name on record yet, and the
     empty identity's display name is a placeholder ("Not stated"), not a name. */
  const studentName = identity?.full_name || (identity?.is_supplied ? identity.display_name : "");

  return (
    <div className="start-hub">
      {/* 1. Welcoming Hero Banner */}
      <div className="start-hub__hero">
        <div className="start-hub__hero-badge">
          <span className="start-hub__pulse" />
          <span>Academic Policy Cycle 2026–27 Live</span>
        </div>
        <h1 className="start-hub__title">
          <span>{studentName ? `Welcome, ${studentName}` : "Welcome"}</span>
          <span className="start-hub__subtitle">Where would you like to start your academic nomination?</span>
        </h1>
        <p className="start-hub__desc">
          LPU EDU-Revolution recognizes premier national exams, research publications, patents, proctored MOOC certifications, hackathons, and industry projects.
        </p>
      </div>

      {/* 2. Primary Starting Ways: Grid */}
      <div className="start-hub__options-grid">
        {/* Method A: Smart AI Dropzone */}
        <div className="start-hub__card start-hub__card--ai">
          <div className="start-hub__card-header">
            <div className="start-hub__badge start-hub__badge--primary">
              <span>⚡ Quick start</span>
            </div>
            <h2 className="start-hub__card-title">Option 1: Upload a document first</h2>
            <p className="start-hub__card-sub">
              Upload a certificate or other proof. We read it, suggest the category that fits and start your nomination for you.
            </p>
          </div>

          <div
            className={`start-dropzone ${isDragOver ? "start-dropzone--active" : ""} ${
              isUploading ? "start-dropzone--uploading" : ""
            }`}
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragOver(true);
            }}
            onDragLeave={() => setIsDragOver(false)}
            onDrop={handleDrop}
            onClick={() => {
              if (!isUploading && fileInputRef.current) fileInputRef.current.click();
            }}
          >
            <input
              type="file"
              ref={fileInputRef}
              style={{ display: "none" }}
              accept=".pdf,.png,.jpg,.jpeg"
              onChange={handleFileChange}
              disabled={isUploading}
            />

            {isUploading ? (
              <div className="start-dropzone__loading">
                <div className="start-spinner" />
                <strong>Reading your document…</strong>
                <span>Finding your name, photo, signature and details, and the category that fits.</span>
              </div>
            ) : (
              <div className="start-dropzone__content">
                <div className="start-dropzone__icon-wrap">
                  <span className="start-dropzone__icon">📄</span>
                  <span className="start-dropzone__sparkle">⚡</span>
                </div>
                <strong className="start-dropzone__heading">
                  Drag &amp; drop your document here, or <span className="start-dropzone__link">browse</span>
                </strong>
                <span className="start-dropzone__supported">
                  Supports GATE / CAT / UPSC Admit Cards, Scopus Publications, Patents, NPTEL Certs, Hackathon Awards (PDF, JPG, PNG)
                </span>
                <div className="start-dropzone__pill">
                  ✓ No need to search for a category
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Method B: Direct Category Selection */}
        <div className="start-hub__card start-hub__card--categories">
          <div className="start-hub__card-header">
            <div className="start-hub__badge start-hub__badge--neutral">
              <span>🎯 Manual Pick</span>
            </div>
            <h2 className="start-hub__card-title">Option 2: Choose Your Claim Category</h2>
            <p className="start-hub__card-sub">
              Select directly what academic benefit or recognition you are claiming from the university:
            </p>
          </div>

          <div className="start-categories-grid">
            {TOP_START_CATEGORIES.map((catKey) => {
              const meta = CATEGORY_META_MAP[catKey];
              if (!meta) return null;
              return (
                <div
                  key={catKey}
                  className="start-cat-item"
                  onClick={() => onSelectCategory(catKey)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") onSelectCategory(catKey);
                  }}
                >
                  <div className="start-cat-item__top">
                    <span className="start-cat-item__icon">{meta.icon}</span>
                    <span className="start-cat-item__tag">{meta.tag}</span>
                  </div>
                  <strong className="start-cat-item__title">{meta.label}</strong>
                  <p className="start-cat-item__blurb">{meta.blurb}</p>
                  <div className="start-cat-item__benefit">
                    <span>✦ {meta.benefit}</span>
                    <span className="start-cat-item__arrow">→</span>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="start-hub__all-btn-wrap">
            <button
              type="button"
              className="start-hub__all-btn"
              onClick={onOpenAllCategories}
            >
              <span>
                Explore All {categoryCount > 0 ? `${categoryCount} ` : ""}EDU-Revolution Categories
                (Internships, Duty Leave, NGOs…)
              </span>
              <span className="start-hub__all-btn-icon">⊞</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
