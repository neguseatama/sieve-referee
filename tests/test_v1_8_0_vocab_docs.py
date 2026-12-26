"""The document vocabularies: the package exports and the README tables.

The closed vocabularies (DOC_SKIPPED_KINDS, DOC_ERROR_WORDS) must be
importable from the package and listed word for word in both README
files, so the tables, the constants and these tests stay in agreement.
"""
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

from sieve_referee import DOC_ERROR_WORDS, DOC_SKIPPED_KINDS  # noqa: E402


class TestDocumentVocabularies(unittest.TestCase):

    def test_vocabularies_are_exported_from_the_package(self):  # RF-T50
        self.assertEqual(DOC_SKIPPED_KINDS, (
            "images", "math", "headers_footers", "footnotes",
            "comments", "tracked_deletions"))
        self.assertEqual(DOC_ERROR_WORDS, (
            "not_zip", "no_body_xml", "bad_xml", "too_large"))

    def test_readme_tables_list_the_vocabularies(self):  # RF-T51
        for name in ("README.md", "README.ja.md"):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            for kind in DOC_SKIPPED_KINDS:
                self.assertIn("`%s`" % kind, text, (name, kind))
            for word in DOC_ERROR_WORDS:
                self.assertIn("`%s`" % word, text, (name, word))


if __name__ == "__main__":
    unittest.main(verbosity=2)
