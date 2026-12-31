"""CLI entrypoint for pr-diff-hunk-semantic-slicer."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import DiffSlicerError, slice_unified_diff


def _demo_diff() -> str:
    return "\n".join([
        "diff --git a/src/auth/session.py b/src/auth/session.py",
        "--- a/src/auth/session.py",
        "+++ b/src/auth/session.py",
        "@@ -12,4 +12,6 @@ def validate_jwt(token):",
        "-    return decode(token, verify=False)",
        "+    if not token:",
        "+        raise ValueError('missing token')",
        "+    return decode(token, verify=True)",
        "diff --git a/db/migrations/004_users.sql b/db/migrations/004_users.sql",
        "--- a/db/migrations/004_users.sql",
        "+++ b/db/migrations/004_users.sql",
        "@@ -1,2 +1,3 @@",
        " ALTER TABLE users ADD COLUMN mfa_enabled BOOLEAN;",
        "+CREATE INDEX idx_users_mfa ON users(mfa_enabled);",
        "diff --git a/tests/test_session.py b/tests/test_session.py",
        "--- a/tests/test_session.py",
        "+++ b/tests/test_session.py",
        "@@ -5,3 +5,4 @@ def test_validate_jwt():",
        "     assert validate_jwt('abc') is not None",
        "+    assert validate_jwt('xyz') is not None",
    ])


def _load_input(path: Path) -> Dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        if not isinstance(data, dict) or "diff" not in data:
            raise DiffSlicerError("JSON input must be an object containing a 'diff' string")
        return data
    return {"diff": raw}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pr-diff-hunk-semantic-slicer",
        description="Slice unified PR diffs into AST-aligned, risk-prioritized agent review packets.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in PR diff slicing demo")
    parser.add_argument("--input", type=str, help="Path to .diff/.patch file or JSON payload")
    parser.add_argument("--max-tokens", type=int, default=140, help="Token budget per review slice")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    if args.demo:
        plan = slice_unified_diff(_demo_diff(), max_tokens_per_slice=args.max_tokens)
        if args.json:
            print(json.dumps({"demo": True, "plan": plan.to_dict()}, indent=2))
        else:
            print(
                f"demo slices={len(plan.slices)} clusters={plan.total_clusters} "
                f"highest_risk={list(plan.highest_risk_tags)}"
            )
        return 0

    if not args.input:
        parser.error("Provide --input <path> or --demo")

    try:
        payload = _load_input(Path(args.input))
        max_tokens = int(payload.get("max_tokens_per_slice", args.max_tokens))
        plan = slice_unified_diff(
            payload["diff"],
            max_tokens_per_slice=max_tokens,
            new_source_map=payload.get("new_source_map"),
        )
    except (OSError, json.JSONDecodeError, TypeError, ValueError, DiffSlicerError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(plan.to_dict(), indent=2))
    else:
        print(
            f"files={plan.total_files} hunks={plan.total_hunks} "
            f"slices={len(plan.slices)} highest_risk={list(plan.highest_risk_tags)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
