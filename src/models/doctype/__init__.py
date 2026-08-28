"""Stage A1 - deciding what kind of document a page is.

A nomination arrives as one merged PDF (design rules §1): offer letters,
certificates, stipend proofs, bank statements, ITRs, NGO certificates,
geo-tagged photographs and undertakings, in whatever order the student
assembled them. Everything downstream - which fields to read, which checklist
entry a page satisfies, which issuer to build a verification address for -
depends on knowing which page is which.
"""

from src.models.doctype.baseline import KeywordBaseline
from src.models.doctype.dataset import (
    CLASSES,
    LabelledPage,
    PageDataset,
    add_ocr_noise,
    generate_dataset,
)
from src.models.doctype.evaluate import ClassifierMetrics, evaluate_classifier, render_comparison
from src.models.doctype.train import TfidfDocTypeClassifier, train_doctype

__all__ = [
    "CLASSES",
    "ClassifierMetrics",
    "KeywordBaseline",
    "LabelledPage",
    "PageDataset",
    "TfidfDocTypeClassifier",
    "add_ocr_noise",
    "evaluate_classifier",
    "generate_dataset",
    "render_comparison",
    "train_doctype",
]
