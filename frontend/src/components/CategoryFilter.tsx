/* A dropdown of the categories in a reviewer's queue, any number of them ticked.
 *
 * A Head of Department working through one kind of claim at a time - every
 * Recognition of Prior Learning first, then Grade Upgradation - ticks those, and
 * the queue lists only them (15 October 2026). Nothing ticked lists everything.
 * It narrows what this screen lists and nothing else: the server sends the same
 * queue either way, so a filter hides a row from nobody but the person who chose it.
 *
 * The list floats over the queue rather than opening inside it, so nothing under
 * the button moves. It is fixed to the window and placed against the button when
 * it opens, when anything scrolls and when the window changes size: the table
 * under it scrolls sideways inside its own box on a narrow screen, and a box
 * that scrolls clips anything positioned inside it. It stays in the page's order
 * right after the button, so Tab walks into it and on out of it, and leaving it
 * closes it.
 */

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { FocusEvent, KeyboardEvent } from "react";
import { spokenCategory } from "../plain";
import "./CategoryFilter.css";

export interface CategoryCount {
  category: string;
  /* How many rows of the queue are in this category. */
  count: number;
}

/* How far the list sits from the button, and from the window's edges. */
const GAP = 6;
const EDGE = 8;
/* Wide enough for "Internship Beyond Curriculum" and its count on one line. */
const MIN_WIDTH = 264;
/* Never shorter than a few rows, even with the button low on a small screen. */
const MIN_HEIGHT = 140;

interface Place {
  top: number;
  left: number;
  width: number;
  maxHeight: number;
}

/* What the closed button says: everything, the one category, or how many. */
function summary(chosen: string[]): string {
  if (chosen.length === 0) return "All categories";
  if (chosen.length === 1) return spokenCategory(chosen[0]);
  return `${chosen.length} categories`;
}

export function CategoryFilter({
  counts,
  chosen,
  onChange,
}: {
  counts: CategoryCount[];
  chosen: string[];
  onChange: (next: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState<Place | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const listId = useId();

  /* Placed before the first paint, so the list never shows anywhere else first. */
  useLayoutEffect(() => {
    if (!open) return;
    function measure(): void {
      const anchor = button.current?.getBoundingClientRect();
      const panel = list.current;
      if (!anchor || !panel) return;
      const width = Math.min(Math.max(anchor.width, MIN_WIDTH), window.innerWidth - EDGE * 2);
      const left = Math.min(Math.max(EDGE, anchor.left), window.innerWidth - width - EDGE);
      const below = window.innerHeight - anchor.bottom - GAP - EDGE;
      const above = anchor.top - GAP - EDGE;
      /* The whole list's height, whatever it is cut to now. */
      const wanted = panel.scrollHeight;
      const downward = below >= Math.min(wanted, MIN_HEIGHT) || below >= above;
      const maxHeight = Math.max(MIN_HEIGHT, downward ? below : above);
      const top = downward ? anchor.bottom + GAP : anchor.top - GAP - Math.min(wanted, maxHeight);
      setPlace({ top, left, width, maxHeight });
    }
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [open, counts.length]);

  /* A press anywhere else closes it. A press on the button is the button's own. */
  useEffect(() => {
    if (!open) return;
    function away(event: PointerEvent): void {
      const target = event.target as Node | null;
      if (target && (button.current?.contains(target) || list.current?.contains(target))) return;
      setOpen(false);
    }
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  function toggleOpen(): void {
    if (!open) setPlace(null);
    setOpen(!open);
  }

  function close(returnFocus: boolean): void {
    setOpen(false);
    if (returnFocus) button.current?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>): void {
    if (event.key !== "Escape" || !open) return;
    event.stopPropagation();
    close(true);
  }

  /* Focus moving on past the list closes it. Focus going nowhere - a press on
     nothing in particular - is left to the press handler above. */
  function onBlur(event: FocusEvent<HTMLDivElement>): void {
    const next = event.relatedTarget as Node | null;
    if (open && next && !event.currentTarget.contains(next)) setOpen(false);
  }

  function toggle(category: string): void {
    onChange(
      chosen.includes(category)
        ? chosen.filter((item) => item !== category)
        : [...chosen, category],
    );
  }

  const label = summary(chosen);

  return (
    <div className="category-filter" onKeyDown={onKeyDown} onBlur={onBlur}>
      <button
        ref={button}
        type="button"
        className={`category-filter__button ${chosen.length > 0 ? "category-filter__button--on" : ""}`}
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        title={chosen.length > 1 ? chosen.map(spokenCategory).join(", ") : undefined}
        onClick={toggleOpen}
      >
        <svg className="category-filter__icon" viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
          <path d="M3 5h14M6 10h8M9 15h2" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
        <span className="visually-hidden">Categories shown: </span>
        <span className="category-filter__label">{label}</span>
        <svg className="category-filter__caret" viewBox="0 0 20 20" width="14" height="14" aria-hidden="true">
          <path d="M5.5 8l4.5 4.5L14.5 8" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {open && (
        <div
          ref={list}
          id={listId}
          className="category-filter__list"
          role="group"
          aria-label="Categories to show"
          /* Focusable only by a press, so a press on its padding keeps focus
             inside it rather than closing it. */
          tabIndex={-1}
          style={
            place
              ? { top: place.top, left: place.left, width: place.width, maxHeight: place.maxHeight }
              : { top: 0, left: 0, visibility: "hidden" }
          }
        >
          {counts.map(({ category, count }) => (
            <label key={category} className="category-filter__option">
              <input
                type="checkbox"
                checked={chosen.includes(category)}
                onChange={() => toggle(category)}
              />
              <span className="category-filter__name">{spokenCategory(category)}</span>
              <span className="category-filter__count">
                {count}
                <span className="visually-hidden"> in your queue</span>
              </span>
            </label>
          ))}
          <div className="category-filter__foot">
            <button
              type="button"
              className="linkish"
              onClick={() => onChange([])}
              disabled={chosen.length === 0}
            >
              Show all
            </button>
            <button type="button" className="button button--primary" onClick={() => close(true)}>
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
