# Model card - doctype-hybrid[embedding-logreg[all-MiniLM-L6-v2] -> keyword]

**Task.** 13-way classification of one page of a merged evidence packet

**Intended use.** Routing a page to the right field extractor and to the right checklist entry inside this project. It reports what a page appears to be. It is never evidence about a document's authenticity, and never about a person (design rules §2, rules 2 and 8).

**Limits.** Trained on generated pages, so an unseen real layout is the untested case. Abstains rather than guessing when its margin is thin, returning 'unrecognised': a wrong type silently removes a checklist requirement a student never sees, while an abstention leaves the requirement standing and costs one glance. Not calibrated - the probabilities order predictions, they are not frequencies. Degrades steadily under OCR damage; the sweep in outputs/reports/doctype.md gives the shape.

## Training data

1972 generated pages across 13 classes from 46 templates, OCR noise at 0.03. Held-out set is 1148 pages from 26 templates the model never saw.

Provenance: `generated`. **Metrics below are not reportable** - they describe generated data, not the scheme (docs/data_gaps.md).

## Classes

`admit_card`, `bank_statement`, `geotagged_photo`, `income_tax_return`, `internship_completion`, `internship_offer_letter`, `mooc_certificate`, `ngo_certificate`, `patent`, `publication`, `score_card`, `undertaking`, `unrecognised`

## Metrics

| metric | value |
|---|---|
| accuracy | 0.9120 |
| macro_f1 | 0.9165 |
| macro_precision | 0.9423 |
| macro_recall | 0.9139 |
| abstention_rate | 0.0714 |

## Baselines

| baseline | abstention_rate | accuracy | macro_f1 | macro_precision | macro_recall |
|---|---|---|---|---|---|
| keyword-baseline | 0.6089 | 0.3911 | 0.3940 | 0.5464 | 0.3854 |

## Provenance

- Created: 2026-08-28T08:25:43+00:00
- Code: `6711980` (working tree dirty)
- Seed: 42
- Digest: `03216cc237933e83`
- Run: `20260828T082506_doctype`

## Libraries

- numpy 2.5.2
- python 3.13.7
- sentence_transformers 6.0.0
- torch 2.13.0+cu130
- transformers 5.15.1
