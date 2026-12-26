"""
sieve_referee
~~~~~~~~~~~~~
Deterministic, zero-dependency plagiarism and text structure screening engine.
"""
from .referee import SieveReferee
from .evaluator import batch_evaluate
from .models import EvaluationResult, SignalColor
from .diff_engine import ALL_TAGS as ALL_TAGS
from .diff_engine import VersionDiffResult as VersionDiffResult
from .diff_engine import diff_documents as diff_documents
from .doc_input import DOC_ERROR_WORDS as DOC_ERROR_WORDS
from .doc_input import DOC_SKIPPED_KINDS as DOC_SKIPPED_KINDS
from .quantifier_audit import (
    DEFAULT_MODIFIER_VOCAB,
    DEFAULT_MODIFIER_VOCAB_EN,
    DEFAULT_VOCAB,
    DEFAULT_VOCAB_EN,
    EXCLUSION_PHRASES_EN,
    QuantifierAuditReport,
    audit_documents,
    load_tags_file,
    load_tags_from_text,
    load_vocab_file,
)

__version__ = "1.7.0"
__all__ = [
    "SieveReferee",
    "batch_evaluate",
    "ALL_TAGS",
    "VersionDiffResult",
    "diff_documents",
    "DOC_SKIPPED_KINDS",
    "DOC_ERROR_WORDS",
    "EvaluationResult",
    "SignalColor",
    "DEFAULT_VOCAB",
    "DEFAULT_MODIFIER_VOCAB",
    "DEFAULT_VOCAB_EN",
    "DEFAULT_MODIFIER_VOCAB_EN",
    "EXCLUSION_PHRASES_EN",
    "QuantifierAuditReport",
    "audit_documents",
    "load_tags_file",
    "load_tags_from_text",
    "load_vocab_file",
    "__version__",
]
