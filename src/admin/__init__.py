"""The internal team's benefit catalogue, and the panel that maintains it.

EDU Revolution's benefits are published in the Manual and the Criteria Cheat
Sheet, and they change: a slab is revised, a category is added, a benefit is
withdrawn. Until now that meant editing `src/eligibility/constants.py` and
redeploying, which puts the Division's own catalogue behind a developer.

This package puts it behind a screen instead - add, update, retire - while
keeping the two things that make the catalogue trustworthy: every entry says
where it came from, and every change says who made it and when.
"""

from src.admin.models import (
    Benefit,
    BenefitAudit,
    BenefitProvenance,
    BenefitValidationError,
    validate_benefit,
)

__all__ = [
    "Benefit",
    "BenefitAudit",
    "BenefitProvenance",
    "BenefitValidationError",
    "validate_benefit",
]
