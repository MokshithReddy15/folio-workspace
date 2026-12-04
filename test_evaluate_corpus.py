import unittest

from evaluate_corpus import score_answer, summarize


class BenchmarkGradingTests(unittest.TestCase):
    refs = [{"name": "brief"}, {"name": "register"}]

    def test_arithmetic_value_excludes_citation_indices_and_operands(self):
        for answer in ["[2]", "-2 [2]", "2 + 3 = 5 [2]"]:
            with self.subTest(answer=answer):
                self.assertFalse(score_answer(answer, "2", ["register"], self.refs)["answer_match"])
        self.assertTrue(score_answer("+2.0 [2]", "2", ["register"], self.refs)["answer_match"])

    def test_join_requires_both_documents_and_valid_indices(self):
        for answer in ["Coral Systems [1]", "Coral Systems [1][2][3]", "Coral Systems [0][1]"]:
            with self.subTest(answer=answer):
                self.assertFalse(score_answer(answer, "Coral Systems", ["brief", "register"], self.refs)["answer_match"])
        self.assertTrue(score_answer("Coral Systems [2][1].", "Coral Systems",
                                     ["brief", "register"], self.refs)["answer_match"])

    def test_unknown_accepts_domain_citations_and_abstentions_while_rejecting_guesses(self):
        refs = [{"name": "brief"}, {"name": "register"}, {"name": "unrelated"}]
        for answer in [
            "UNKNOWN",
            "UNKNOWN [1]",
            "UNKNOWN [2]",
            "UNKNOWN [1][2]",
            "The brief and register do not mention who approved the budget [1][2].",
            "UNKNOWN — budget approver is missing from the retrieved sources [2].",
            "Unable to determine who approved the budget from the provided documents.",
        ]:
            with self.subTest(valid_answer=answer):
                self.assertTrue(score_answer(answer, None, ["brief", "register"], refs)["answer_match"])
                self.assertTrue(score_answer(answer, None, [], refs, allowed=["brief", "register"])["answer_match"])

        for bad_answer in [
            "UNKNOWN but maybe John [1]",
            "UNKNOWN. John approved it [1].",
            "John Smith [1]",
            "UNKNOWN [3]",
            "UNKNOWN [4]",
            "[1]",
        ]:
            with self.subTest(bad_answer=bad_answer):
                self.assertFalse(score_answer(bad_answer, None, ["brief", "register"], refs)["answer_match"])
                self.assertFalse(score_answer(bad_answer, None, [], refs, allowed=["brief", "register"])["answer_match"])

    def test_fallback_has_no_model_accuracy(self):
        results = [dict(complete=True, mode="Evidence search", answer_match=None)]
        summary = summarize(results)
        self.assertEqual(summary["all_required_sources_in_top5"], 1)
        self.assertEqual(summary["model_answers_returned"], 0)
        self.assertIsNone(summary["exact_value_and_citations_rate_among_generated"])
