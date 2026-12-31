import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from pr_diff_hunk_semantic_slicer import (
    DiffSlicerError,
    classify_blast_radius,
    extract_python_symbol_ranges,
    parse_unified_diff,
    slice_unified_diff,
)
from pr_diff_hunk_semantic_slicer.cli import main


SAMPLE_DIFF = """diff --git a/src/auth/login.py b/src/auth/login.py
--- a/src/auth/login.py
+++ b/src/auth/login.py
@@ -3,3 +3,5 @@ def authenticate(user, token):
-    return True
+    if not token:
+        return False
+    return verify_token(token)
diff --git a/poetry.lock b/poetry.lock
--- a/poetry.lock
+++ b/poetry.lock
@@ -10,2 +10,3 @@
+integrity = "sha256:abc123"
diff --git a/docs/guide.md b/docs/guide.md
--- a/docs/guide.md
+++ b/docs/guide.md
@@ -1,2 +1,2 @@
-Draft
+Published
"""


class TestPrDiffHunkSemanticSlicer(unittest.TestCase):
    def test_parse_unified_diff_extracts_hunks_and_counts(self):
        hunks = parse_unified_diff(SAMPLE_DIFF)
        self.assertEqual(len(hunks), 3)
        self.assertEqual(hunks[0].file_path, "src/auth/login.py")
        self.assertEqual(hunks[0].symbol_name, "authenticate")
        self.assertEqual(hunks[0].added_lines, 3)
        self.assertEqual(hunks[0].removed_lines, 1)

    def test_ast_symbol_alignment_groups_multi_hunk_function(self):
        src = "\n".join([
            "def first_fn():",
            "    a = 1",
            "    b = 2",
            "    c = 3",
            "    return a + b + c",
            "",
            "def second_fn():",
            "    return 42",
        ])
        diff = "\n".join([
            "diff --git a/app/calc.py b/app/calc.py",
            "--- a/app/calc.py",
            "+++ b/app/calc.py",
            "@@ -1,2 +1,2 @@",
            "-    a = 1",
            "+    a = 10",
            "@@ -4,2 +4,2 @@",
            "-    return a + b + c",
            "+    return a + b + c + 1",
        ])
        spans = extract_python_symbol_ranges(src)
        self.assertEqual(spans[0][2], "first_fn")
        plan = slice_unified_diff(diff, max_tokens_per_slice=500, new_source_map={"app/calc.py": src})
        self.assertEqual(plan.total_hunks, 2)
        self.assertEqual(plan.total_clusters, 1)
        self.assertEqual(plan.slices[0].clusters[0].symbol_name, "first_fn")

    def test_blast_radius_tags_and_risk_priority_ordering(self):
        plan = slice_unified_diff(SAMPLE_DIFF, max_tokens_per_slice=100)
        self.assertEqual(plan.highest_risk_tags, ("auth",))
        first_cluster = plan.slices[0].clusters[0]
        self.assertIn("auth", first_cluster.risk.tags)
        self.assertEqual(first_cluster.risk.severity, "critical")

        lock_risk = classify_blast_radius("package-lock.json", ["+sha512-xyz"])
        self.assertIn("lockfile", lock_risk.tags)

    def test_oversized_cluster_flag_and_budget_splitting(self):
        plan = slice_unified_diff(SAMPLE_DIFF, max_tokens_per_slice=45)
        self.assertGreaterEqual(len(plan.slices), 2)
        self.assertTrue(any(s.contains_oversized_cluster for s in plan.slices))

    def test_invalid_inputs_raise_diff_slicer_error(self):
        with self.assertRaises(DiffSlicerError):
            parse_unified_diff("   ")
        with self.assertRaises(DiffSlicerError):
            parse_unified_diff("not a diff at all")
        with self.assertRaises(DiffSlicerError):
            slice_unified_diff(SAMPLE_DIFF, max_tokens_per_slice=5)

    def test_cli_demo_and_input_file(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo", "--json"])
        self.assertEqual(rc, 0)
        demo_out = json.loads(buf.getvalue())
        self.assertTrue(demo_out["demo"])
        self.assertIn("auth", demo_out["plan"]["highest_risk_tags"])

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pr.diff"
            p.write_text(SAMPLE_DIFF, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc2 = main(["--input", str(p), "--max-tokens", "90", "--json"])
            self.assertEqual(rc2, 0)
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed["total_files"], 3)


if __name__ == "__main__":
    unittest.main()
