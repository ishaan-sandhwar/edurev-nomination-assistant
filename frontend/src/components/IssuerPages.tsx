/* Every issuer page this system opened for one nomination's documents.
 *
 * The reviewer's copy. `captures` comes from the nomination as the server holds it,
 * not from the draft's payload, because the payload passed through the student's
 * browser and a picture meant to show what the issuer said has to be one nobody in
 * between could have swapped. The readings are used for one thing only: the file
 * name each picture answers for.
 *
 * Renders nothing when no page was opened - most certificates carry no address a
 * browser can open, and a panel announcing that would be a panel of nothing.
 */

import type { ExtractionResult, IssuerCapture } from "../api/types";
import { IssuerPage } from "./IssuerPage";

interface IssuerPagesProps {
  captures: IssuerCapture[];
  readings: ExtractionResult[];
}

export function IssuerPages({ captures, readings }: IssuerPagesProps) {
  if (captures.length === 0) return null;

  const labels = new Map(readings.map((reading) => [reading.document_id, reading.source_label]));

  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">Issuer's own page</h2>
        <span className="fineprint">
          {captures.length} {captures.length === 1 ? "page" : "pages"} opened
        </span>
      </header>

      {captures.map((capture) => (
        <IssuerPage
          key={capture.document_id}
          capture={capture}
          title={labels.get(capture.document_id)}
        />
      ))}
    </section>
  );
}
