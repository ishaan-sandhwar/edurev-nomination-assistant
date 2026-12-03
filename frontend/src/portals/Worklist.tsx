/* A reviewer's list of nominations - the whole page until one is opened.
 *
 * The Standing Committee already works from a list in UMS: one row a student,
 * with their number, name and CGPA, how long the application has waited, and a
 * button to open it. That list is easy because everything needed to pick a row
 * is on the row. So this is the same list, with what that one makes a reviewer
 * go and find: what is claimed, and - for the Category Incharge - what the
 * Committee granted (10 November 2026).
 *
 * Three piles and all of them together: what waits for this desk, what waits
 * for a student, and what this desk has finished with. It opens on the first,
 * oldest first, because that is the work.
 *
 * Nothing here decides anything, and a row says nothing about a document: where
 * a file needs a second look is said on the opened nomination, beside the file
 * (design rules §2, rule 8).
 */

import type { CSSProperties, ReactNode } from "react";
import type { NominationSummary } from "../api/types";
import { STAGE_SIGN } from "../components/chartKit";
import { InfoButton } from "../components/InfoButton";
import { spokenCategory } from "../plain";
import type { ReviewRole } from "./decisionKit";
import { PILE_LABEL, cgpaText, pileOf, routeLabel, standingOf } from "./worklistKit";
import type { WorklistView } from "./worklistKit";
import "./Worklist.css";

const VIEWS: WorklistView[] = ["todo", "hold", "done", "all"];

/* How many placeholder rows stand in for a list that has not arrived yet. */
const WAITING_ROWS = 3;

/* Rows after this many arrive together with it: the stagger never runs long. */
const STAGGERED_ROWS = 8;

interface WorklistProps {
  role: ReviewRole;
  /* What the table draws: one pile in its order, narrowed by the search. */
  rows: NominationSummary[];
  /* How many are in each pile, before the search. */
  counts: Record<WorklistView, number>;
  /* False until the first list has arrived, so an empty desk is not announced
     while the list is still on its way. */
  loaded: boolean;
  view: WorklistView;
  onView: (next: WorklistView) => void;
  query: string;
  onQuery: (next: string) => void;
  /* A row names its category only when the list holds more than one. */
  mixedCategories: boolean;
  /* Which nominations reach this desk, in the server's words. */
  about: string;
  /* The Committee's category filter, and the Incharge's decision sheet. */
  filter?: ReactNode;
  tools?: ReactNode;
  /* True when the category filter is hiding rows, so an empty list can say so. */
  narrowed: boolean;
  onShowEveryCategory: () => void;
  onOpen: (id: string) => void;
}

export function Worklist({
  role,
  rows,
  counts,
  loaded,
  view,
  onView,
  query,
  onQuery,
  mixedCategories,
  about,
  filter,
  tools,
  narrowed,
  onShowEveryCategory,
  onOpen,
}: WorklistProps) {
  const searching = query.trim().length > 0;

  return (
    <section className="worklist" aria-label="Nominations">
      <div className="worklist__bar">
        <div className="worklist__views">
          {/* The piles in a box of their own: on a narrow phone it is this box
              that scrolls, and the "i" beside it stays where it is. */}
          <div className="worklist__piles" role="group" aria-label="Which nominations to list">
            {VIEWS.map((key) => (
              <button
                key={key}
                type="button"
                className={`worklist__view ${view === key ? "worklist__view--on" : ""}`}
                aria-pressed={view === key}
                onClick={() => onView(key)}
              >
                {PILE_LABEL[key]}
                <span className="worklist__count">{counts[key]}</span>
              </button>
            ))}
          </div>
          <InfoButton title="Which nominations are here" text={about} label="Which nominations are here" />
        </div>

        <div className="worklist__tools">
          <label className="worklist__search">
            <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
              <circle cx="9" cy="9" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
              <path d="M13.2 13.2L17 17" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
            <input
              type="search"
              value={query}
              placeholder="Search name, number or claim"
              aria-label="Search nominations"
              maxLength={80}
              onChange={(event) => onQuery(event.target.value)}
            />
          </label>
          {filter}
          {tools}
        </div>
      </div>

      {!loaded ? (
        <WaitingRows />
      ) : rows.length === 0 ? (
        <Nothing
          role={role}
          counts={counts}
          view={view}
          searching={searching}
          query={query}
          narrowed={narrowed}
          onView={onView}
          onClearSearch={() => onQuery("")}
          onShowEveryCategory={onShowEveryCategory}
        />
      ) : (
        <div className="worklist__scroll">
          <table className="worklist__table">
            <thead>
              <tr>
                <th scope="col">Reference</th>
                <th scope="col">Student</th>
                <th scope="col" className="worklist__figure">
                  <abbr title="As the student stated it on the nomination">CGPA</abbr>
                </th>
                <th scope="col">Claim</th>
                <th scope="col">Status</th>
                <th scope="col">
                  <span className="visually-hidden">Open</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((item, index) => (
                <Row
                  key={item.id}
                  order={Math.min(index, STAGGERED_ROWS)}
                  item={item}
                  role={role}
                  mixedCategories={mixedCategories}
                  onOpen={onOpen}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Row({
  order,
  item,
  role,
  mixedCategories,
  onOpen,
}: {
  /* Its place in the stagger the pile arrives in. */
  order: number;
  item: NominationSummary;
  role: ReviewRole;
  mixedCategories: boolean;
  onOpen: (id: string) => void;
}) {
  const identity = item.identity;
  const named = identity?.is_supplied ?? false;
  const standing = standingOf(item);
  const cgpa = cgpaText(item.stated_cgpa);
  const waiting = pileOf(item) === "todo";

  /* Under the claim: its category when the list mixes them; why it is on this
     Head of Department's desk; and, for the Incharge, what the Committee granted -
     the line they act on. */
  const under = [
    mixedCategories ? spokenCategory(item.category) : "",
    role === "committee" ? (routeLabel(item.routing) ?? "") : "",
  ].filter(Boolean);
  const granted = role === "incharge" ? item.granted?.text : undefined;

  return (
    <tr
      className={`worklist__row ${waiting ? "worklist__row--todo" : ""}`}
      style={{ "--row": order } as CSSProperties}
      onClick={() => onOpen(item.id)}
    >
      <td className="worklist__ref" data-label="Reference">
        {item.id}
      </td>
      <td className="worklist__who">
        <span className={named ? "worklist__name" : "worklist__name worklist__name--none"}>
          {named ? identity.display_name : "Name not given"}
        </span>
        <span className="worklist__sub">
          {[identity?.registration_number, identity?.programme].filter(Boolean).join(" · ")}
        </span>
      </td>
      <td className="worklist__figure" data-label="CGPA">
        {cgpa || <span className="worklist__none">-</span>}
      </td>
      <td className="worklist__what">
        <span className="worklist__claim">{item.title || spokenCategory(item.category)}</span>
        {under.length > 0 && <span className="worklist__sub">{under.join(" · ")}</span>}
        {granted && (
          <span className="worklist__granted">
            Granted: {granted}
            {item.passed_by?.person?.name ? ` · ${item.passed_by.person.name}` : ""}
          </span>
        )}
      </td>
      <td className="worklist__standing">
        <span className={`worklist__state ${standing.tone === "late" ? "worklist__state--late" : ""}`}>
          <span className="worklist__sign" aria-hidden="true">
            {STAGE_SIGN[item.stage]}
          </span>
          {standing.text}
        </span>
        {standing.detail && <span className="worklist__sub">{standing.detail}</span>}
      </td>
      <td className="worklist__open">
        <button
          type="button"
          className="button"
          onClick={(event) => {
            /* The row opens it too; one click must not open it twice. */
            event.stopPropagation();
            onOpen(item.id);
          }}
          aria-label={`Open ${named ? identity.display_name : "nomination"}: ${item.title}`}
        >
          Open
        </button>
      </td>
    </tr>
  );
}

/* Rows the shape of the real ones while the first list is on its way. */
function WaitingRows() {
  return (
    <div className="worklist__waiting" role="status" aria-label="Loading your nominations">
      {Array.from({ length: WAITING_ROWS }, (_, index) => (
        <div className="worklist__ghost" key={index}>
          <span />
          <span />
          <span />
        </div>
      ))}
    </div>
  );
}

/* An empty list always says why it is empty and what to press next. */
function Nothing({
  role,
  counts,
  view,
  searching,
  query,
  narrowed,
  onView,
  onClearSearch,
  onShowEveryCategory,
}: {
  role: ReviewRole;
  counts: Record<WorklistView, number>;
  view: WorklistView;
  searching: boolean;
  query: string;
  narrowed: boolean;
  onView: (next: WorklistView) => void;
  onClearSearch: () => void;
  onShowEveryCategory: () => void;
}) {
  if (searching && counts[view] > 0) {
    return (
      <div className="worklist__nothing">
        <p className="worklist__nothing-title">Nothing matches “{query.trim()}”.</p>
        <p className="fineprint">
          The search looks at names, registration numbers, references and claims in this list.
        </p>
        <button type="button" className="button" onClick={onClearSearch}>
          Clear the search
        </button>
      </div>
    );
  }

  if (counts.all === 0) {
    return (
      <div className="worklist__nothing">
        <p className="worklist__nothing-title">
          {narrowed ? "Nothing in the categories you picked." : "Nothing has reached you yet."}
        </p>
        {narrowed ? (
          <button type="button" className="button" onClick={onShowEveryCategory}>
            Show every category
          </button>
        ) : (
          <p className="fineprint">
            {role === "incharge"
              ? "A nomination appears here once the Standing Committee recommends it in your category."
              : "A nomination appears here when a student sends one to the Standing Committee."}
          </p>
        )}
      </div>
    );
  }

  /* This pile is empty and another is not: say where the rest are. */
  const elsewhere = (["todo", "hold", "done"] as const).filter(
    (pile) => pile !== view && counts[pile] > 0,
  );
  return (
    <div className="worklist__nothing">
      <p className="worklist__nothing-title">
        {view === "todo"
          ? "Nothing is waiting for you."
          : view === "hold"
            ? "Nothing is on hold."
            : "Nothing is finished yet."}
      </p>
      <div className="worklist__nothing-next">
        {elsewhere.map((pile) => (
          <button key={pile} type="button" className="button" onClick={() => onView(pile)}>
            {PILE_LABEL[pile]} ({counts[pile]})
          </button>
        ))}
      </div>
    </div>
  );
}
