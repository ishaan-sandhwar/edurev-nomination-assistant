# Stage C - course mapping

Corpus: 60 courses (stand-in). Queries: 30 held out of 120.

```
retriever                                   P@1       MRR       R@1       R@3       R@5      R@10    nDCG@1    nDCG@3    nDCG@5   nDCG@10
-------------------------------------  --------  --------  --------  --------  --------  --------  --------  --------  --------  --------
random                                    0.000     0.051     0.000     0.050     0.067     0.183     0.000     0.026     0.036     0.066
tfidf                                     0.133     0.301     0.100     0.311     0.478     0.733     0.089     0.213     0.286     0.368
embedding-zeroshot[all-MiniLM-L6-v2]      0.467     0.635     0.356     0.650     0.817     1.000     0.422     0.581     0.639     0.704
embedding-finetuned[all-MiniLM-L6-v2]     0.600     0.755     0.439     0.839     0.950     1.000     0.511     0.727     0.772     0.788

Scored on 30 achievement(s); 0 skipped for having no positive label.
Unjudged courses count as irrelevant, so every figure is a floor.
Reportable: NO. These are wiring checks, not results.
  - corpus: 60 synthetic record(s) present - fixtures, not data
  - descriptors: 30 synthetic descriptor(s) present - fixtures, not data
  - labels: all 180 label(s) are generated fixtures from src/mapping/stand_in.py, not judgements about any real achievement
```
