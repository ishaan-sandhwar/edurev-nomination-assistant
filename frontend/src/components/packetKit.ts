/* How far a packet's uploads have got, read the same way wherever it is shown:
 * the checklist panel (Panels.tsx) and the line in the column on the reviewer's
 * desk.
 */

import type { DocumentRequirement, Packet } from "../api/types";

/* A packet saved with a nomination is whatever the build of the day wrote, and
 * the reviewer portal renders it verbatim months later. A draft saved before the
 * upload meter existed carries `supplied` and `missing` and none of the fields
 * below, so reading them directly is how the reviewer's screen goes blank on an
 * old nomination.
 *
 * Everything is therefore recomputed from what such a payload does have. The
 * fallback is the honest one: before the student could mark a requirement, every
 * supplied entry was a document the system read, so `stated` is empty and the
 * meter counts the uploads among them.
 */
export function readMeter(packet: Packet) {
  const stored = packet as Partial<Packet>;
  const uploads = (items: DocumentRequirement[]) => items.filter((item) => item.is_upload);
  const required =
    stored.upload_required ?? uploads([...packet.supplied, ...packet.missing]);
  const supplied = stored.upload_supplied ?? uploads(packet.supplied);
  return {
    read: stored.read ?? packet.supplied,
    stated: stored.stated ?? [],
    required,
    supplied,
    /* 1.0 with nothing to upload, never 0.0: a packet decided on the academic
       record alone is complete, not empty. */
    ratio: stored.upload_ratio ?? (required.length ? supplied.length / required.length : 1),
  };
}
