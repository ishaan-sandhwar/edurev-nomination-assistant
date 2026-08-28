/* The document packet, the course suggestions, and the committee worklist.
 *
 * Each panel carries the honesty the domain modules already enforce: a checklist
 * entry shows where its requirement came from, and a course suggestion says
 * whether the number behind it may be reported at all. Neither is decoration —
 * hiding either would misrepresent how much the system actually knows.
 *
 * `ReviewWorklist` used to live here and is gone. It listed every document the
 * student had not attached yet, which the packet meter above already counts and
 * which is the student's to act on rather than a reviewer's to confirm. What a
 * reviewer confirms is now `portals/Checks.tsx`, which is tickable and whose ticks
 * are recorded so the Head of School reads them instead of repeating the work.
 */

import type { Mapping, Packet } from "../api/types";
import "./Panels.css";

export function DocumentPacket({ packet }: { packet: Packet }) {
  const applicable = packet.supplied.length + packet.missing.length;
  const percent = Math.round(packet.completeness_ratio * 100);

  return (
    <>
      {/* No lede. The paragraph that stood here explained what the provenance
          tags mean, which the tags themselves already say in one word each -
          PUBLISHED, DERIVED, PROVISIONAL. Three lines of prose to gloss three
          labels is the criteria sheet leaking back onto the screen. */}
      <div className="card">
        <div className="meter">
          <div className="meter__line">
            <span className="meter__count">
              {packet.completeness_count} of {applicable} supplied
            </span>
            <span className="meter__percent">{percent}% complete</span>
          </div>
          <div className="meter__track">
            <i className="meter__fill" style={{ width: `${percent}%` }} />
          </div>
        </div>

        <ul className="docs">
          {[...packet.supplied, ...packet.missing].map((document) => (
            <li key={document.code} className="doc" data-have={packet.supplied.includes(document)}>
              <span className="doc__prov" data-prov={document.provenance}>
                {document.provenance}
              </span>
              {/* The document's name and whether it is published, and no more.
                  The explanation of why an item is provisional belongs in the
                  criteria sheet the University issues, not restated beside every
                  row; the provenance tag already says which kind it is. */}
              <span className="doc__body">
                <span className="doc__name">{document.label}</span>
                {document.condition && (
                  <span className="doc__note">Applies when {document.condition}</span>
                )}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </>
  );
}

export function CourseMapping({ mapping }: { mapping: Mapping | null }) {
  if (!mapping) return null;

  return (
    <>
      <p className="lede">
        Courses ranked by how much of their syllabus the achievement covers. These are
        suggestions for the Head of School, who decides the mapping.
      </p>

      {/* One line carrying both facts a reader needs about these numbers: which
          method produced them, and whether the corpus behind them is real yet.

          It used to be a full-width notice quoting every blocking reason, which
          made a caveat louder than the suggestions it qualified. The caveat is
          not dropped - presenting scores measured on eight fixture courses as a
          result would be the misreporting design rules §13 exists to prevent -
          but it is a footnote now, with the detail on hover. */}
      <p className="method">
        {mapping.retriever && (
          <>
            Ranked by <b>{mapping.retriever}</b>
          </>
        )}
        {!mapping.reportable && (
          <span className="method__caveat" title={mapping.blocking_reasons.join(" · ")}>
            not a result yet — the course catalogue is still a fixture
          </span>
        )}
      </p>

      <div className="card">

        {mapping.matches.length === 0 ? (
          <p className="empty">
            Add a title or description to the achievement and suggestions appear here.
          </p>
        ) : (
          mapping.matches.map((match) => (
            <div className="match" key={`${match.rank}-${match.course_code}`}>
              <div className="match__line">
                <span className="match__code">{match.course_code}</span>
                <span className="match__title">{match.title}</span>
                <span className="match__score">{match.score.toFixed(2)}</span>
              </div>
              <div className="match__bar">
                <i style={{ width: `${Math.min(match.score * 100, 100)}%` }} />
              </div>
            </div>
          ))
        )}
      </div>
    </>
  );
}
