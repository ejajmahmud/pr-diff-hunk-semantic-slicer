"""Core unified diff parser, AST symbol clusterer, and token-budgeted slicer."""
import ast
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


HUNK_HEADER_RE = re.compile(
    r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@(?:\s*(.*))?$"
)
DIFF_GIT_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")

RISK_RULES: Tuple[Tuple[str, int, Tuple[str, ...], Tuple[str, ...]], ...] = (
    (
        "auth",
        95,
        ("auth", "oauth", "jwt", "rbac", "acl", "session", "login", "token", "perm", "crypto", "secret"),
        ("verify_token", "authenticate", "authorize", "check_permission", "sign_jwt", "password"),
    ),
    (
        "migration",
        90,
        ("migration", "migrations", "alembic", "schema", "ddl"),
        ("alter table", "drop table", "drop column", "create index", "upgrade(", "downgrade("),
    ),
    (
        "ci_workflow",
        85,
        (".github/workflows", ".gitlab-ci", "jenkinsfile", "azure-pipelines", "buildkite"),
        ("permissions:", "pull_request_target", "secrets.", "run:"),
    ),
    (
        "lockfile",
        80,
        ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "cargo.lock", "go.sum", "requirements.txt"),
        ("integrity", "resolved", "sha512-", "sha256:"),
    ),
    (
        "secrets_config",
        75,
        (".env", "vault", "kms", "iam", "policy", "terraform", ".tf"),
        ("api_key", "private_key", "aws_secret", "role_arn"),
    ),
    (
        "tests",
        15,
        ("test_", "_test.py", "/tests/", ".spec.", ".test."),
        ("def test_", "assert ", "unittest"),
    ),
)


class DiffSlicerError(ValueError):
    """Raised when diff text or slicing configuration is invalid."""


@dataclass(frozen=True)
class RiskAssessment:
    """Blast-radius classification for a file or semantic cluster."""

    tags: Tuple[str, ...]
    score: int
    severity: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tags": list(self.tags),
            "score": self.score,
            "severity": self.severity,
        }


@dataclass(frozen=True)
class DiffHunk:
    """Single parsed unified diff hunk."""

    file_path: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    context_header: str
    symbol_name: str
    added_lines: int
    removed_lines: int
    estimated_tokens: int
    raw_lines: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "file_path": self.file_path,
            "old_start": self.old_start,
            "old_count": self.old_count,
            "new_start": self.new_start,
            "new_count": self.new_count,
            "context_header": self.context_header,
            "symbol_name": self.symbol_name,
            "added_lines": self.added_lines,
            "removed_lines": self.removed_lines,
            "estimated_tokens": self.estimated_tokens,
        }


@dataclass(frozen=True)
class SemanticCluster:
    """Group of hunks aligned to the same file and AST symbol."""

    cluster_id: str
    file_path: str
    symbol_name: str
    hunks: Tuple[DiffHunk, ...]
    risk: RiskAssessment
    estimated_tokens: int
    oversized: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "file_path": self.file_path,
            "symbol_name": self.symbol_name,
            "hunk_count": len(self.hunks),
            "hunks": [h.to_dict() for h in self.hunks],
            "risk": self.risk.to_dict(),
            "estimated_tokens": self.estimated_tokens,
            "oversized": self.oversized,
        }


@dataclass(frozen=True)
class SlicePacket:
    """Budgeted agent review packet containing one or more semantic clusters."""

    slice_index: int
    clusters: Tuple[SemanticCluster, ...]
    total_tokens: int
    max_risk_score: int
    risk_tags: Tuple[str, ...]
    contains_oversized_cluster: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "slice_index": self.slice_index,
            "cluster_count": len(self.clusters),
            "clusters": [c.to_dict() for c in self.clusters],
            "total_tokens": self.total_tokens,
            "max_risk_score": self.max_risk_score,
            "risk_tags": list(self.risk_tags),
            "contains_oversized_cluster": self.contains_oversized_cluster,
        }


@dataclass(frozen=True)
class SemanticSlicePlan:
    """Complete diff slicing plan ordered by blast-radius priority."""

    total_files: int
    total_hunks: int
    total_clusters: int
    max_tokens_per_slice: int
    highest_risk_tags: Tuple[str, ...]
    slices: Tuple[SlicePacket, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_files": self.total_files,
            "total_hunks": self.total_hunks,
            "total_clusters": self.total_clusters,
            "max_tokens_per_slice": self.max_tokens_per_slice,
            "highest_risk_tags": list(self.highest_risk_tags),
            "slice_count": len(self.slices),
            "slices": [s.to_dict() for s in self.slices],
        }


def estimate_tokens(text: str) -> int:
    """Approximate LLM token count deterministically (~3.5 chars/token)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 3.5))


def extract_python_symbol_ranges(source: str) -> List[Tuple[int, int, str]]:
    """Return sorted (start_line, end_line, qualified_name) spans via Python AST."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    spans: List[Tuple[int, int, str]] = []

    def visit(node: ast.AST, prefix: str = "") -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = f"{prefix}.{child.name}" if prefix else child.name
                start = getattr(child, "lineno", 1)
                end = getattr(child, "end_lineno", start) or start
                spans.append((start, end, qual))
                visit(child, qual)
            else:
                visit(child, prefix)

    visit(tree)
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    return spans


def _resolve_symbol_name(
    file_path: str,
    new_start: int,
    new_count: int,
    context_header: str,
    symbol_spans: Optional[List[Tuple[int, int, str]]],
) -> str:
    if symbol_spans:
        hunk_end = new_start + max(1, new_count) - 1
        matches = [
            (end - start, name)
            for start, end, name in symbol_spans
            if start <= hunk_end and end >= new_start
        ]
        if matches:
            matches.sort(key=lambda x: x[0])
            return matches[0][1]

    header = context_header.strip()
    if header:
        def_match = re.search(r"\b(?:async\s+def|def|class|func|function)\s+([A-Za-z_][A-Za-z0-9_]*)", header)
        if def_match:
            return def_match.group(1)
        return header[:48]
    return f"module:{file_path.rsplit('/', 1)[-1]}"


def classify_blast_radius(file_path: str, content_lines: Sequence[str]) -> RiskAssessment:
    """Tag blast-radius categories and compute deterministic severity."""
    lower_path = file_path.lower()
    lower_body = "\n".join(content_lines).lower()
    matched_tags: List[str] = []
    max_score = 20

    for tag, weight, path_markers, body_markers in RISK_RULES:
        path_hit = any(marker in lower_path for marker in path_markers)
        body_hit = any(marker in lower_body for marker in body_markers)
        if path_hit or body_hit:
            matched_tags.append(tag)
            if weight > max_score:
                max_score = weight

    if not matched_tags:
        matched_tags.append("logic")

    if max_score >= 85:
        severity = "critical"
    elif max_score >= 70:
        severity = "high"
    elif max_score >= 40:
        severity = "medium"
    else:
        severity = "low"

    return RiskAssessment(tags=tuple(matched_tags), score=max_score, severity=severity)


def parse_unified_diff(
    diff_text: str,
    new_source_map: Optional[Dict[str, str]] = None,
) -> List[DiffHunk]:
    """Parse unified git diff text into structured DiffHunk objects."""
    if not isinstance(diff_text, str) or not diff_text.strip():
        raise DiffSlicerError("diff_text must be a non-empty string")

    source_spans: Dict[str, List[Tuple[int, int, str]]] = {}
    if new_source_map:
        for path, src in new_source_map.items():
            source_spans[path] = extract_python_symbol_ranges(src)

    lines = diff_text.splitlines()
    current_file: Optional[str] = None
    hunks: List[DiffHunk] = []
    idx = 0

    while idx < len(lines):
        line = lines[idx]
        git_match = DIFF_GIT_RE.match(line)
        if git_match:
            current_file = git_match.group(2)
            idx += 1
            continue

        if line.startswith("+++ "):
            candidate = line[4:].strip()
            if candidate != "/dev/null":
                current_file = candidate[2:] if candidate.startswith("b/") else candidate
            idx += 1
            continue

        hunk_match = HUNK_HEADER_RE.match(line)
        if hunk_match:
            if current_file is None:
                raise DiffSlicerError(f"Hunk header found before file path at line {idx + 1}")
            old_start = int(hunk_match.group(1))
            old_count = int(hunk_match.group(2) or "1")
            new_start = int(hunk_match.group(3))
            new_count = int(hunk_match.group(4) or "1")
            context_header = (hunk_match.group(5) or "").strip()

            raw_lines: List[str] = [line]
            added = 0
            removed = 0
            idx += 1
            while idx < len(lines):
                body_line = lines[idx]
                if (
                    DIFF_GIT_RE.match(body_line)
                    or HUNK_HEADER_RE.match(body_line)
                    or body_line.startswith("--- ")
                    or body_line.startswith("+++ ")
                ):
                    break
                if body_line.startswith("+") and not body_line.startswith("+++"):
                    added += 1
                elif body_line.startswith("-") and not body_line.startswith("---"):
                    removed += 1
                raw_lines.append(body_line)
                idx += 1

            symbol_name = _resolve_symbol_name(
                current_file,
                new_start,
                new_count,
                context_header,
                source_spans.get(current_file),
            )
            tokens = estimate_tokens("\n".join(raw_lines)) + 8
            hunks.append(
                DiffHunk(
                    file_path=current_file,
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    context_header=context_header,
                    symbol_name=symbol_name,
                    added_lines=added,
                    removed_lines=removed,
                    estimated_tokens=tokens,
                    raw_lines=tuple(raw_lines),
                )
            )
            continue

        idx += 1

    if not hunks:
        raise DiffSlicerError("No valid unified diff hunks found in input")
    return hunks


def slice_unified_diff(
    diff_text: str,
    max_tokens_per_slice: int = 800,
    new_source_map: Optional[Dict[str, str]] = None,
) -> SemanticSlicePlan:
    """Cluster diff hunks by AST symbol and slice into risk-prioritized packets."""
    if max_tokens_per_slice < 20:
        raise DiffSlicerError("max_tokens_per_slice must be >= 20")

    hunks = parse_unified_diff(diff_text, new_source_map=new_source_map)

    grouped: Dict[Tuple[str, str], List[DiffHunk]] = {}
    for hunk in hunks:
        grouped.setdefault((hunk.file_path, hunk.symbol_name), []).append(hunk)

    clusters: List[SemanticCluster] = []
    for idx, ((file_path, symbol_name), group_hunks) in enumerate(grouped.items(), start=1):
        combined_lines = [line for h in group_hunks for line in h.raw_lines]
        risk = classify_blast_radius(file_path, combined_lines)
        total_tokens = sum(h.estimated_tokens for h in group_hunks)
        clusters.append(
            SemanticCluster(
                cluster_id=f"cluster-{idx:03d}",
                file_path=file_path,
                symbol_name=symbol_name,
                hunks=tuple(group_hunks),
                risk=risk,
                estimated_tokens=total_tokens,
                oversized=total_tokens > max_tokens_per_slice,
            )
        )

    clusters.sort(key=lambda c: (-c.risk.score, c.file_path, c.symbol_name))

    packets: List[SlicePacket] = []
    current_batch: List[SemanticCluster] = []
    current_tokens = 0

    def flush_batch() -> None:
        nonlocal current_batch, current_tokens
        if not current_batch:
            return
        tags_ordered: List[str] = []
        for cluster in current_batch:
            for tag in cluster.risk.tags:
                if tag not in tags_ordered:
                    tags_ordered.append(tag)
        packets.append(
            SlicePacket(
                slice_index=len(packets) + 1,
                clusters=tuple(current_batch),
                total_tokens=current_tokens,
                max_risk_score=max(c.risk.score for c in current_batch),
                risk_tags=tuple(tags_ordered),
                contains_oversized_cluster=any(c.oversized for c in current_batch),
            )
        )
        current_batch = []
        current_tokens = 0

    for cluster in clusters:
        if current_batch and (current_tokens + cluster.estimated_tokens > max_tokens_per_slice):
            flush_batch()
        current_batch.append(cluster)
        current_tokens += cluster.estimated_tokens
        if cluster.oversized:
            flush_batch()
    flush_batch()

    highest_score = max(c.risk.score for c in clusters)
    top_tags: List[str] = []
    for cluster in clusters:
        if cluster.risk.score == highest_score:
            for tag in cluster.risk.tags:
                if tag not in top_tags:
                    top_tags.append(tag)

    return SemanticSlicePlan(
        total_files=len({h.file_path for h in hunks}),
        total_hunks=len(hunks),
        total_clusters=len(clusters),
        max_tokens_per_slice=max_tokens_per_slice,
        highest_risk_tags=tuple(top_tags),
        slices=tuple(packets),
    )
