import unittest

from .check_commits import valid


class ConventionalCommitsTest(unittest.TestCase):
    def test_valid(self):
        for message in (
            "feat: add a source",
            "fix(setup): Übernahme prüfen",
            "refactor(api)!: remove a field\n\nBREAKING CHANGE: use id",
            "ci!: update runners",
            "chore(deps): update dependencies (#12)",
        ):
            with self.subTest(message=message):
                self.assertTrue(valid(message))

    def test_invalid(self):
        for message in (
            "",
            "updates",
            "change: stuff",
            "feat(): add",
            "fix:    ",
            "docs:no space",
            "fix: update\nno blank line",
            "Merge fake",
        ):
            with self.subTest(message=message):
                self.assertFalse(valid(message))
