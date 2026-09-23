"""Which Head of Department a submitted nomination goes to.

The Standing Committee's work is done by Heads of Department, not the Head of
School (confirmed by the supervising faculty, 23 September 2026). Each Head of
Department keeps a profile - the subject domains they cover, the courses they
teach, and in their own words what an achievement is worth in those courses - and
a submitted nomination is routed to one of them:

* an administrative document (an admit card, a score card) goes to the student's
  own Head of Department, and only to them;
* anything else is read for its subject domain and goes to a Head of Department who
  covers that domain - the student's own when they do, always; otherwise the best
  match with room, at most ``PORTAL_HOD_CAPACITY`` (10) open forms each, and a queue
  that moves on its own when nobody in the domain has room.

Routing decides who looks first. It decides nothing about the claim
(design rules §2, rule 1).
"""
