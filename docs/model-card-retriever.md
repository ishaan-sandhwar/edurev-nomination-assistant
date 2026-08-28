# Model card - stage-c-bi-encoder

**Task.** ranking courses against an achievement description

**Intended use.** Proposing candidate mapped courses for the Head of School, who decides the mapping. Stage C proposes; it does not assign (design rules §2, rule 1).

**Limits.** Fine-tuned on generated achievement-course pairs over a stand-in corpus, so it has learned to bridge a paraphrase barrier over a known topic structure - not to reproduce the committee's academic judgement. The ground truth for that is the UMS mapping table (docs/data_gaps.md item 3). Retrain against the real catalogue before any number from it is quoted.

## Training data

360 (query, positive, hard-negative) triples from 90 training queries over 60 stand-in courses. Negatives mined from the zero-shot retriever's own top-4 errors. Test queries (30) held out entirely.

Provenance: `generated`. **Metrics below are not reportable** - they describe generated data, not the scheme (docs/data_gaps.md).

## Metrics

| metric | value |
|---|---|
| precision_at_1 | 0.6000 |
| mrr | 0.7550 |

## Baselines

| baseline | mrr | p_at_1 |
|---|---|---|
| random | 0.0512 | 0.0000 |
| tfidf | 0.3012 | 0.1333 |
| embedding-zeroshot[all-MiniLM-L6-v2] | 0.6350 | 0.4667 |

## Provenance

- Created: 
- Code: ``
- Seed: 42
- Digest: `3578009f8b054222`
- Run: `20260828T085403_retriever`

## Libraries
