/* Where a student starts: from a document they already hold, or from what they
 * are claiming. Two ways in, given equal room side by side.
 */

import React, { useRef, useState } from "react";
import type { Identity, SubmissionGate } from "../api/types";
import { GateLine, START_CATEGORIES, categoryMeta } from "./CategoryGrid";
import "./StudentStartHub.css";

interface StudentStartHubProps {
  identity?: Identity;
  onSelectCategory: (category: string) => void;
  onUploadDocument: (file: File) => Promise<void>;
  onOpenAllCategories: () => void;
  isUploading?: boolean;
  /* How many categories the server offers - counted, never written in. */
  categoryCount?: number;
  /* Which categories the student's standing can apply under, by category. */
  gates?: Record<string, SubmissionGate>;
}

export function StudentStartHub({
  identity,
  onSelectCategory,
  onUploadDocument,
  onOpenAllCategories,
  isUploading = false,
  categoryCount = 0,
  gates,
}: StudentStartHubProps) {
  const [isDragOver, setIsDragOver] = useState(false);
  const fileInput = useRef<HTMLInputElement | null>(null);

  function handleDrop(event: React.DragEvent<HTMLElement>) {
    event.preventDefault();
    setIsDragOver(false);
    if (isUploading) return;
    const file = event.dataTransfer.files?.[0];
    if (file) void onUploadDocument(file);
  }

  function handleFileChange(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (file) void onUploadDocument(file);
    // Cleared so the same file can be chosen again.
    if (fileInput.current) fileInput.current.value = "";
  }

  /* A student who created their own account has no name on record yet, and the
     empty identity's display name is a placeholder ("Not stated"), not a name. */
  const studentName = identity?.full_name || (identity?.is_supplied ? identity.display_name : "");
  const firstName = studentName.split(/\s+/)[0] ?? "";

  return (
    <div className="home">
      <header className="home__head">
        <h1 className="home__title">
          {firstName ? `Hello, ${firstName.charAt(0)}${firstName.slice(1).toLowerCase()}` : "Start a nomination"}
        </h1>
        <p className="home__lede">
          Start from a document you already have, or choose what you are claiming.
        </p>
      </header>

      <div className="home__grid">
        <section className="home__side" aria-labelledby="home-document">
          <h2 className="home__heading" id="home-document">
            Start from a document
          </h2>
          <p className="home__note">
            A certificate, admit card, offer letter or result. It is read on this
            computer, and the category that fits is suggested for you.
          </p>
          <label
            className={`drop ${isDragOver ? "drop--over" : ""} ${isUploading ? "drop--busy" : ""}`}
            onDragOver={(event) => {
              event.preventDefault();
              setIsDragOver(true);
            }}
            onDragLeave={() => setIsDragOver(false)}
            onDrop={handleDrop}
          >
            <input
              ref={fileInput}
              className="visually-hidden"
              type="file"
              accept=".pdf,.png,.jpg,.jpeg"
              onChange={handleFileChange}
              disabled={isUploading}
            />
            {isUploading ? (
              <>
                <span className="drop__spinner" aria-hidden="true" />
                <strong className="drop__title">Reading your document…</strong>
                <span className="drop__hint">
                  Finding your name, the issuer and the details, and the category that fits.
                </span>
              </>
            ) : (
              <>
                <svg className="drop__icon" viewBox="0 0 48 48" width="44" height="44" aria-hidden="true">
                  <path
                    d="M14 6h14l10 10v24a2 2 0 0 1-2 2H14a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinejoin="round"
                  />
                  <path d="M28 6v10h10" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
                  <path d="M24 34V22m-5 5l5-5 5 5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                <strong className="drop__title">
                  Drop a file here, or <span className="drop__link">choose one</span>
                </strong>
                <span className="drop__hint">PDF, JPG or PNG</span>
              </>
            )}
          </label>
        </section>

        <section className="home__side" aria-labelledby="home-category">
          <div className="home__row">
            <h2 className="home__heading" id="home-category">
              Choose what you are claiming
            </h2>
            <button className="linkish" type="button" onClick={onOpenAllCategories}>
              All {categoryCount > 0 ? `${categoryCount} ` : ""}categories
            </button>
          </div>
          <p className="home__note">The six most students start with.</p>
          <div className="home__cats">
            {START_CATEGORIES.map((value) => {
              const meta = categoryMeta(value);
              const gate = gates?.[value];
              const closed = Boolean(gate?.is_closed);
              return (
                <button
                  key={value}
                  type="button"
                  className={`cat-tile ${closed ? "cat-tile--closed" : ""}`}
                  disabled={closed}
                  onClick={() => onSelectCategory(value)}
                >
                  <span className="cat-tile__icon" aria-hidden="true">
                    {meta.icon}
                  </span>
                  <span className="cat-tile__name">{meta.label}</span>
                  {!closed && <span className="cat-tile__benefit">{meta.benefit}</span>}
                  <GateLine gate={gate} />
                </button>
              );
            })}
          </div>
        </section>
      </div>
    </div>
  );
}
