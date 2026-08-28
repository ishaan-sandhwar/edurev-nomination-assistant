# Stage A1 - document-type classifier

Winner on unseen templates: **hybrid[embedding-logreg[all-MiniLM-L6-v2] -> keyword]**, macro F1 0.916 against the keyword baseline's 0.394.

```
model                                                  split            accuracy  macro P  macro R  macro F1  abstain  n   
-----------------------------------------------------  ---------------  --------  -------  -------  --------  -------  ----
tfidf-logreg                                           random           1.000     1.000    1.000    1.000     0.000    780 
keyword-baseline                                       random           0.381     0.665    0.381    0.410     0.606    780 
hybrid[embedding-logreg[all-MiniLM-L6-v2] -> keyword]  unseen-template  0.912     0.942    0.914    0.916     0.071    1148
hybrid[keyword -> embedding-logreg[all-MiniLM-L6-v2]]  unseen-template  0.912     0.942    0.914    0.916     0.071    1148
embedding-logreg[all-MiniLM-L6-v2]                     unseen-template  0.876     0.935    0.881    0.888     0.107    1148
hybrid[tfidf-logreg -> keyword]                        unseen-template  0.685     0.757    0.683    0.673     0.288    1148
hybrid[keyword -> tfidf-logreg]                        unseen-template  0.685     0.757    0.683    0.673     0.288    1148
tfidf-logreg                                           unseen-template  0.632     0.755    0.635    0.639     0.341    1148
keyword-baseline                                       unseen-template  0.391     0.546    0.385    0.394     0.609    1148

Measured on generated pages (src/models/doctype/dataset.py), not on real packets.
The institutional sample packets have not arrived (docs/data_gaps.md §4, item 3),
so these figures describe the generator. The pipeline, the splits and the
baseline comparison are what carry over when real packets land.
```

## Per class (winner, unseen templates)

```
class                    precision  recall  f1     support
-----------------------  ---------  ------  -----  -------
unrecognised             0.434      0.787   0.560  80     
patent                   1.000      0.490   0.657  96     
publication              0.848      0.990   0.913  96     
internship_completion    1.000      0.900   0.947  80     
admit_card               1.000      0.906   0.951  96     
geotagged_photo          1.000      0.917   0.957  96     
score_card               1.000      0.950   0.974  80     
mooc_certificate         0.967      0.983   0.975  60     
ngo_certificate          1.000      0.969   0.984  96     
undertaking              1.000      0.990   0.995  96     
bank_statement           1.000      1.000   1.000  96     
income_tax_return        1.000      1.000   1.000  96     
internship_offer_letter  1.000      1.000   1.000  80     
```

## Confusion (winner, unseen templates)

```
       ac  bs  gp itr  ic iol  mc  nc  pa  pu  sc  un unr
ac     87   0   0   0   0   0   0   0   0   0   0   0   9
bs      0  96   0   0   0   0   0   0   0   0   0   0   0
gp      0   0  88   0   0   0   0   0   0   0   0   0   8
itr     0   0   0  96   0   0   0   0   0   0   0   0   0
ic      0   0   0   0  72   0   1   0   0   0   0   0   7
iol     0   0   0   0   0  80   0   0   0   0   0   0   0
mc      0   0   0   0   0   0  59   0   0   0   0   0   1
nc      0   0   0   0   0   0   0  93   0   0   0   0   3
pa      0   0   0   0   0   0   0   0  47   1   0   0  48
pu      0   0   0   0   0   0   0   0   0  95   0   0   1
sc      0   0   0   0   0   0   0   0   0   0  76   0   4
un      0   0   0   0   0   0   0   0   0   0   0  95   1
unr     0   0   0   0   0   0   1   0   0  16   0   0  63

legend: ac=admit_card, bs=bank_statement, gp=geotagged_photo, itr=income_tax_return, ic=internship_completion, iol=internship_offer_letter, mc=mooc_certificate, nc=ngo_certificate, pa=patent, pu=publication, sc=score_card, un=undertaking, unr=unrecognised
```

## OCR noise sweep

```
hybrid[embedding-logreg[all-MiniLM-L6-v2] -> keyword]
noise rate  accuracy  macro F1  abstain
----------  --------  --------  -------
0.00        0.912     0.916     0.071  
0.02        0.887     0.896     0.097  
0.05        0.847     0.865     0.131  
0.10        0.720     0.761     0.257  
0.20        0.530     0.591     0.435  

keyword baseline
noise rate  accuracy  macro F1  abstain
----------  --------  --------  -------
0.00        0.391     0.394     0.609  
0.02        0.340     0.346     0.660  
0.05        0.273     0.282     0.727  
0.10        0.201     0.198     0.799  
0.20        0.127     0.099     0.872  
```
