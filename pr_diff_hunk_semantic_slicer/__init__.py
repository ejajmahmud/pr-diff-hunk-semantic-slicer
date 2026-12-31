"""AST-aligned semantic diff slicer and blast-radius risk tagger."""
from .core import (
    DiffHunk,
    DiffSlicerError,
    RiskAssessment,
    SemanticCluster,
    SemanticSlicePlan,
    SlicePacket,
    classify_blast_radius,
    extract_python_symbol_ranges,
    parse_unified_diff,
    slice_unified_diff,
)

__version__ = "0.1.0"
__all__ = [
    "DiffHunk",
    "DiffSlicerError",
    "RiskAssessment",
    "SemanticCluster",
    "SemanticSlicePlan",
    "SlicePacket",
    "classify_blast_radius",
    "extract_python_symbol_ranges",
    "parse_unified_diff",
    "slice_unified_diff",
]
