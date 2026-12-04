import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from math_display import format_math

class MathDisplayTests(unittest.TestCase):
    def test_transcription(self):
        pairs = [
            ("y = (x+1)/2", r"\(y = \frac{x+1}{2}\)"),
            ("Answer: x = √(a² + b²)", r"Answer: \(x = \sqrt{a^{2} + b^{2}}\)"),
            ("Use x² here.", r"Use \(x^{2}\) here."),
            (r"\frac{a}{b}", r"\(\frac{a}{b}\)"),
        ]
        for raw, expected in pairs:
            with self.subTest(raw=raw):
                self.assertEqual(format_math(raw), expected)
                self.assertEqual(format_math(expected), expected)
        for raw in ["21. Explain paging.", "Visit https://example.org/x^2", "12/05/2026", "`x^2`", "```c\ny = x^2;\n```"]:
            self.assertEqual(format_math(raw),raw)
        self.assertEqual(format_math("a = b^2","main.c"), "a = b^2")

    def test_pipeline_and_old_passages(self):
        raw = "y = (x+1)/2"
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DB",Path(tmp)/"test.sqlite"):
            app.init()
            with app.db() as conn:
                sid = conn.execute("insert into source(w,name,status) values(1,'formulas.pdf','Ready')").lastrowid
                pid = app.insert_passage(conn,dict(id=sid,name="formulas.pdf"),"Page 3",raw,None,[])
                stored = conn.execute("select body,display_math from span where id=?", (pid,)).fetchone()
                self.assertEqual(tuple(stored),(raw,format_math(raw)))
                self.assertEqual(conn.execute("select body from idx where rowid=?", (pid,)).fetchone()[0],raw)
            client=app.app.test_client()
            for old in [False, True]:
                if old:
                    with app.db() as conn:
                        conn.execute("update span set display_math=null where id=?", (pid,))
                passage=client.get(f"/api/w/1/evidence/{pid}").get_json()
                self.assertEqual(passage["body"],raw)
                self.assertEqual(passage["display_body"],format_math(raw))
                hits=client.get(f"/api/w/1/source/{sid}/passages?q=x").get_json()
                self.assertEqual(hits["items"][0]["display_preview"],format_math(raw))
