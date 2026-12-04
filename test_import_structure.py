import json
import unittest

from ingest import extract


class StructuredImportTests(unittest.TestCase):
    def test_markdown_headings_inherit_and_code_is_preserved(self):
        content = b"# Manual\n## Storage\n~~~text\n# Example\n~~~\n## Search\nIndex"
        passages = list(extract("manual.md", content, []))
        self.assertEqual([p[0] for p in passages], [
            "Manual / Lines 1-1", "Manual / Storage / Lines 2-5", "Manual / Search / Lines 6-7"
        ])
        self.assertIn("# Example", passages[1][1])

    def test_notebook_only_indexes_cell_sources(self):
        content = {"cells": [
            {"cell_type": "markdown", "source": "Methods"},
            {"cell_type": "code", "source": ["a = 2\n", "a + 3"], "outputs": [{"text":"hidden output"}]}
        ]}
        self.assertEqual(list(extract("analysis.ipynb", json.dumps(content).encode(), [])), [
            ("Cell 1 (markdown) / Lines 1-1", "Methods"),
            ("Cell 2 (code) / Lines 1-2", "a = 2\na + 3")
        ])
