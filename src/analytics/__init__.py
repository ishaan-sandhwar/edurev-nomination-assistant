"""What the oversight desks read about EDU Revolution as a whole.

Three desks read this, asked for on 25 September 2026:

* **a Head of Department** - their own department's students: what they claimed,
  what was accepted and rejected and why, how long it took, what gets accepted most;
* **the Head of School** and **the Coordinator of School** - every department, every
  reviewer's workload, every student, and any report they ask for.

What this package is careful about:

* **It reads and never decides.** Nothing here moves a nomination, and no number
  here feeds back into a decision (design rules §2, rule 1).
* **Reach is decided on the server, per session** (``scope.py``). A Head of
  Department's page cannot widen itself by asking for another department: the
  facts outside their reach are never built for them.
* **Names beside outcomes only for the Head of School and the Coordinator.** A
  Head of Department reviews the same students' next nominations, so their page
  shows who applied most - by count - and never a named tally of rejections
  (design rules §2, rule 8; decided with the author on 25 September 2026).
* **The model never sees a row.** The assistant's model turns a question into a
  request from a fixed list of options; the server computes every number and
  builds every file (``assistant.py``). The rejection summary is written from
  reasons with students' names taken out first (``reasons.py``).
"""
