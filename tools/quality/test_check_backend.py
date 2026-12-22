import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from .check_backend import check, diagnostics


class BackendDiagnosticsTest(unittest.TestCase):
    @staticmethod
    def output(root, lines, *, name="label"):
        rows = [
            {
                "filename": str(root / "tests/test_store.py"),
                "code": "F821",
                "location": {"row": line},
                "message": f"Undefined name {name}",
            }
            for line in lines
        ]
        return subprocess.CompletedProcess("ruff", int(bool(rows)), json.dumps(rows))

    @patch("builtins.print")
    def test_shifted_lines_are_not_new_but_duplicates_and_replacements_are(self, _):
        base, head = Path("/base"), Path("/head")
        prior = self.output(base, [3])
        for result, success in [
            (self.output(head, []), True),
            (self.output(head, [99]), True),
            (self.output(head, [5, 6]), False),
            (self.output(head, [3], name="another"), False),
        ]:
            with patch(
                "subprocess.run",
                side_effect=[prior, result]
                + [subprocess.CompletedProcess("mypy", 0, "")] * 2,
            ):
                self.assertEqual(check(base, head), success)

    @patch("subprocess.run")
    def test_clean_mypy_can_emit_a_blank_line(self, run):
        run.return_value = subprocess.CompletedProcess("mypy", 0, "\n")
        self.assertFalse(diagnostics("mypy", Path("/a")))

    @patch("subprocess.run")
    def test_notes_are_not_errors(self, run):
        note = {"severity": "note"}
        error = {
            "severity": "error",
            "file": "src/a.py",
            "message": "Type error",
            "code": "assignment",
        }
        run.return_value = subprocess.CompletedProcess(
            "mypy", 1, "\n".join(map(json.dumps, [note, error]))
        )
        self.assertEqual(
            diagnostics("mypy", Path("/a")),
            {("src/a.py", "assignment", "Type error"): 1},
        )

    @patch("subprocess.run")
    def test_fail_closed_if_tool_did_not_return_diagnostics(self, run):
        run.return_value = subprocess.CompletedProcess("mypy", 1, "")
        with self.assertRaises(RuntimeError):
            diagnostics("mypy", Path("/a"))
        run.return_value = subprocess.CompletedProcess("ruff", 2, "[]")
        with self.assertRaises(subprocess.CalledProcessError):
            diagnostics("ruff", Path("/a"))
