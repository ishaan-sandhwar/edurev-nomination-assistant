/* Deep Document Intelligence: what one uploaded file is, what the credential on it
 * is worth, and the category the form opened in because of it.
 *
 * It replaces the plain "Could support" list, which could only say what kind of
 * document a file was - so an AWS Associate, a free online course and an NPTEL
 * course on the student's own UMS list all read the same. Three things this panel
 * is careful about.
 *
 * **Every fact shows its source.** A fee read off the issuer's own pricing page, a
 * mapping from the University's MOOC list and a line of reported practice are
 * different kinds of statement. Each carries a chip naming where it came from, and
 * practice is always labelled "not in the Manual".
 *
 * **It offers, it does not decide.** The best fit is preselected and every other
 * category is one click away; the selector above still holds every category on
 * the portal (design rules §2, rules 6 and 7).
 *
 * **"Researching" is said plainly.** A credential the server did not know is looked
 * up on its own machine after the upload returns; the panel says so, and the form
 * updates when the lookup finishes.
 */

import type { ResearchFinding, ResearchSource, SuggestionSet } from "../api/types";
import { safeHref } from "../api/links";
import "./DocumentIntelligence.css";

const STATUS_LINES: Record<ResearchFinding["status"], string> = {
  complete: "",
  researching:
    "Looking this credential up on the server's own machine - its issuer's page, its " +
    "exam fee. The form updates by itself when that finishes.",
  off:
    "This credential is not in the researched list yet. Until it is looked up, it is " +
    "read as an ordinary course certificate.",
  unavailable:
    "Nothing usable was found about this credential online, so the ranking rests on " +
    "what the file itself says.",
};

const STATUS_CHIPS: Record<ResearchFinding["status"], string> = {
  complete: "Active",
  researching: "Researching",
  off: "Active",
  unavailable: "Active",
};

/* Sources that are facts about the document or the credential, as against the
   model's unsourced reading or reported practice. Drives the chip's colour only;
   the words on the chip come from the server. */
const FIRM_SOURCES = new Set<ResearchSource>([
  "document",
  "ums_list",
  "catalogue",
  "researched",
  "record",
  "manual",
]);

interface DocumentIntelligenceProps {
  /* Null for a reading saved by an older build, or when the research layer could
     not run; the plain ranking is shown on its own then. */
  research: ResearchFinding | null | undefined;
  ranking: SuggestionSet;
  /* The category currently selected on the form. */
  current: string;
  onChoose: (category: string, research: ResearchFinding | null) => void;
}

export function DocumentIntelligence({ research, ranking, current, onChoose }: DocumentIntelligenceProps) {
  if (!research) {
    return <PlainRanking ranking={ranking} current={current} onChoose={onChoose} />;
  }
  const pick = research.pick;
  const others = ranking.suggestions
    .filter((item) => item.category !== pick?.category)
    .slice(0, 3);
  const statusLine = STATUS_LINES[research.status];

  return (
    <div className="ddi" aria-live="polite">
      <p className="ddi__head">
        <span className="ddi__title">Deep Document Intelligence</span>
        <span className={`ddi__status ddi__status--${research.status}`}>
          {STATUS_CHIPS[research.status]}
        </span>
      </p>

      <p className="ddi__headline">{research.headline}</p>
      {statusLine && <p className="ddi__line">{statusLine}</p>}

      {research.facts.length > 0 && (
        <dl className="ddi__facts">
          {research.facts.map((fact) => (
            <div key={`${fact.label}:${fact.value}`} className="ddi__fact">
              <dt>{fact.label}</dt>
              <dd>
                <span className="ddi__value">
                  {fact.link ? (
                    <a href={safeHref(fact.link)} target="_blank" rel="noreferrer noopener">
                      {fact.value}
                    </a>
                  ) : (
                    fact.value
                  )}
                </span>
                <span
                  className={`ddi__source ${
                    FIRM_SOURCES.has(fact.source) ? "ddi__source--firm" : `ddi__source--${fact.source}`
                  }`}
                >
                  {fact.source_label}
                </span>
              </dd>
            </div>
          ))}
        </dl>
      )}

      {pick && (
        <section className="ddi__pick">
          <div className="ddi__row">
            <span className="ddi__label">
              <span className="ddi__eyebrow">Best fit</span>
              {pick.label}
            </span>
            <button
              type="button"
              className={`ddi__use ${current === pick.category ? "ddi__use--on" : ""}`}
              onClick={() => onChoose(pick.category, research)}
              disabled={current === pick.category}
            >
              {current === pick.category ? "Selected" : "Use this"}
            </button>
          </div>
          {pick.benefit && <p className="ddi__benefit">{pick.benefit}</p>}
          {pick.practice && (
            <p className="ddi__practice">
              <span className="ddi__practice-tag">Reported practice, not in the Manual</span>
              {pick.practice} The school decides.
            </p>
          )}
        </section>
      )}

      {others.length > 0 && (
        <ul className="ddi__others">
          {others.map((item) => (
            <li key={item.category} className="ddi__other">
              <div className="ddi__row">
                <span className="ddi__other-label">{item.label}</span>
                <button
                  type="button"
                  className={`ddi__use ${current === item.category ? "ddi__use--on" : ""}`}
                  onClick={() => onChoose(item.category, research)}
                  disabled={current === item.category}
                >
                  {current === item.category ? "Selected" : "Use this"}
                </button>
              </div>
              <p className="ddi__why">{item.why}</p>
            </li>
          ))}
        </ul>
      )}

      {research.raises.length > 0 && (
        <div className="ddi__raises">
          <p className="ddi__eyebrow">What would strengthen it</p>
          <ul>
            {research.raises.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      )}

      <p className="ddi__note">{research.note}</p>
    </div>
  );
}

/* The ranking alone, for a file the research layer did not reach. Says so, rather
   than rendering an empty panel that looks like nothing was found. */
function PlainRanking({
  ranking,
  current,
  onChoose,
}: {
  ranking: SuggestionSet;
  current: string;
  onChoose: (category: string, research: ResearchFinding | null) => void;
}) {
  return (
    <div className="ddi">
      <p className="ddi__head">
        <span className="ddi__title">Could support</span>
      </p>
      {ranking.suggestions.length === 0 ? (
        ranking.notes.map((note) => (
          <p key={note} className="ddi__line">
            {note}
          </p>
        ))
      ) : (
        <ul className="ddi__others">
          {ranking.suggestions.slice(0, 3).map((item) => (
            <li key={item.category} className="ddi__other">
              <div className="ddi__row">
                <span className="ddi__other-label">{item.label}</span>
                <button
                  type="button"
                  className={`ddi__use ${current === item.category ? "ddi__use--on" : ""}`}
                  onClick={() => onChoose(item.category, null)}
                  disabled={current === item.category}
                >
                  {current === item.category ? "Selected" : "Use this"}
                </button>
              </div>
              <p className="ddi__why">{item.why}</p>
            </li>
          ))}
        </ul>
      )}
      <p className="ddi__note">
        Suggestions only. Every category stays open in the selector above.
      </p>
    </div>
  );
}
