"""Disk cache for extraction results, keyed by file content.

design rules §6 asks for caching from the first line of code, and the reason
is development rather than production: the same certificate is reprocessed dozens
of times while a pattern is being tuned, and each of those is a fresh OCR pass
unless something remembers the answer.

The key is a SHA-256 of the file's bytes, so the same document cached under one
name is found under any other. It also means the cache holds no filename - and
filenames are where student names and registration numbers usually live.

The cache stores extraction results, never the source document. Section 5 requires
source documents to be deleted after processing; keeping a copy here to save a
re-read would quietly defeat that.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from src.extraction import model_read
from src.extraction.schema import (
    SCHEMA_FIELDS,
    DocumentType,
    ExtractedField,
    Extraction,
    ExtractionRoute,
)
from src.schemas import Flag, FlagKind

DEFAULT_CACHE_DIR = Path(os.environ.get("EXTRACTION_CACHE_DIR", ".cache/extraction"))

# The schema the stored results were produced under, as a short digest, and part
# of every cache filename.
#
# Without it the cache is keyed on the document alone, and a document read before
# a field existed is served back for ever afterwards without that field - silently,
# and looking exactly like a document that simply does not carry the value. That
# is not hypothetical: adding ``holder_name`` produced precisely this, and the
# name cross-match saw nothing on two certificates that plainly print one.
#
# A schema change is therefore a clean miss on every entry. Old files are left
# where they are rather than deleted: they cost bytes, and a cache that removes
# things is a cache that can remove the wrong thing.
#
# READING_REVISION is folded in for the other way a cached reading goes stale: a
# field whose *meaning* changed while the field list did not. 2 - duration_months
# stopped holding the week count off "12 week course". 3 - a role read after
# "position of" stopped starting with "of". 4 - generic patterns extended for exam
# forms, applicant names, roll/enrollment IDs, and organizing bodies.
# 6 - admit card vs score card classification refinement.
# 7 - refined role patterns and expanded MOOC certificate classification.
# 8 - an exam's application form is typed application_form, not admit_card.
# 9 - OCR text re-spaced, names read by layout, an enlarged pass for a missing name.
# 10 - a role is never a field's label: "Course Duration: 40 hours" read "Duration".
# 11 - a payment receipt is typed payment_receipt rather than unrecognised.
# 12 - an exam document's title is its exam, session and paper ("GATE 2027 - Data
#      Science and Artificial Intelligence (DA)"), and no title opens mid-sentence.
# 13 - a title keeps the marks titles carry ("C++", "C#", "Node.js", "AI & ML");
#      ligatures a PDF font left unmapped are mended ("certi\x00cate"); dates are read
#      month first as well as day first, and a certificate's completion or issue
#      date is its end date.
# 14 - the label an AI image tool writes into a file is reported and holds every
#      value for checking; a blank picture is said to be blank rather than sent to
#      a person to read; "<Issuer> awards <Name> ... for <Title>" is read.
# 15 - a page titled "Certificate of Participation" (of Merit, of Excellence...) is
#      a certificate even where OCR ran the words together, and the event it was
#      for is its title; a phone photo is turned upright by its EXIF orientation
#      before OCR reads it.
# 16 - that title says it was taking part: "Participation in Algo Arena 2.0".
# 17 - a scan that reads like a watermark is read again with its light ink lifted,
#      a title a line break cut short may be read whole (model_read.cut_short), and
#      "course named" reads the course on the next line, never "named".
READING_REVISION = 17
SCHEMA_DIGEST = hashlib.sha256(
    ("\x1f".join(SCHEMA_FIELDS) + f"\x1e{READING_REVISION}").encode("utf-8")
).hexdigest()[:8]

# How much of the hash is used as the public document id. Long enough that two
# documents will not collide, short enough to read out in a review.
DOCUMENT_ID_LENGTH = 12


def content_hash(data: bytes) -> str:
    """SHA-256 of the file's bytes, hex encoded."""
    return hashlib.sha256(data).hexdigest()


def document_id(data: bytes) -> str:
    """The short, filename-free identifier a document is known by."""
    return content_hash(data)[:DOCUMENT_ID_LENGTH]


def reading_version() -> str:
    """Which reading a page gets now: this schema, with or without the model reader."""
    return f"{SCHEMA_DIGEST}-m" if model_read.enabled() else SCHEMA_DIGEST


def extraction_to_json(extraction: Extraction) -> dict[str, Any]:
    """An extraction as plain JSON, for a store that keeps it beside its page."""
    return _to_json(extraction)


def extraction_from_json(payload: dict[str, Any]) -> Extraction:
    """An extraction kept by ``extraction_to_json``, with the route it was read by."""
    return replace(_from_json(payload), route=ExtractionRoute(payload["route"]))


class ExtractionCache:
    """Content-addressed store of extraction results."""

    def __init__(self, directory: Path | str | None = None) -> None:
        self.directory = Path(directory) if directory else DEFAULT_CACHE_DIR
        self.hits = 0
        self.misses = 0

    def _path(self, digest: str) -> Path:
        """Where one result is stored: this document, under this schema.

        A reading made with the model reader on holds what it filled in, and one
        made with it off does not (src/extraction/model_read.py). Neither is served
        for the other: switching the reader on must re-read a page the rules left
        short, not hand back the short reading.
        """
        return self.directory / f"{digest}-{reading_version()}.json"

    def get(self, data: bytes) -> Extraction | None:
        """Return the stored result for this exact file, or None."""
        path = self._path(content_hash(data))
        if not path.exists():
            self.misses += 1
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            # A corrupt cache entry is a cache miss, never an error the caller
            # has to handle - the document can always simply be read again.
            self.misses += 1
            return None
        self.hits += 1
        return _from_json(payload)

    def put(self, data: bytes, extraction: Extraction) -> None:
        """Store a result against this file's content."""
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = _to_json(extraction)
        self._path(content_hash(data)).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    @property
    def hit_rate(self) -> float:
        """Share of lookups answered from the cache."""
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def summary(self) -> str:
        """One line for the development log."""
        total = self.hits + self.misses
        if not total:
            return "Extraction cache: no lookups."
        return (
            f"Extraction cache: {self.hits} hit(s) of {total} lookup(s) "
            f"({self.hit_rate:.0%}), {self.misses} document(s) actually read."
        )


def _to_json(extraction: Extraction) -> dict[str, Any]:
    """Serialise an extraction for storage."""
    payload = asdict(extraction)
    payload["route"] = extraction.route.value
    payload["document_type"] = extraction.document_type.value
    payload["flags"] = [
        {**asdict(flag), "kind": flag.kind.value} for flag in extraction.flags
    ]
    return payload


def _from_json(payload: dict[str, Any]) -> Extraction:
    """Rebuild an extraction from storage, marking it as having come from cache."""
    return Extraction(
        document_id=payload["document_id"],
        # The stored route records how the document was originally read; the route
        # reported now is CACHE, because that is what this lookup cost.
        route=ExtractionRoute.CACHE,
        document_type=DocumentType(payload.get("document_type", DocumentType.UNRECOGNISED.value)),
        fields=tuple(ExtractedField(**item) for item in payload.get("fields", [])),
        flags=tuple(
            Flag(
                kind=FlagKind(item["kind"]),
                code=item["code"],
                message=item["message"],
                source=item.get("source", ""),
            )
            for item in payload.get("flags", [])
        ),
        page_count=payload.get("page_count", 0),
        # A cache hit costs nothing, whatever the original read cost.
        tokens_used=0,
        source_label=payload.get("source_label", ""),
    )
