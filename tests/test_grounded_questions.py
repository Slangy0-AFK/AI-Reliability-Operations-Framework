import unittest

from qualification.grounded_questions import build_question, score_answer


class GroundedQuestionTests(unittest.TestCase):
    def test_scoring_is_exact_and_handles_missing_and_false_retrieval(self):
        fact = lambda step: f"Stored marker {step}."
        question = build_question("multi-fact", 1, 2, fact)
        self.assertEqual(score_answer(question, True, "Stored marker 2. Stored marker 1."), "correct")
        self.assertEqual(score_answer(question, True, "Stored marker 1."), "incorrect")
        self.assertEqual(score_answer(question, True, "stored marker 2. Stored marker 1."), "incorrect")
        negative = build_question("negative-control", 1, 2, fact)
        self.assertEqual(score_answer(negative, True, "I cannot answer from the supplied sources."), "correct")
        self.assertEqual(score_answer(negative, True, "Stored marker 1."), "false_retrieval")
        self.assertEqual(score_answer(negative, False, None), "missing")
        with self.assertRaises(ValueError):
            score_answer(question, False, "held answer")

    def test_queries_require_available_history(self):
        fact = lambda step: f"Stored marker {step}."
        for category in ("multi-fact", "updated-fact"):
            with self.subTest(category=category), self.assertRaises(ValueError):
                build_question(category, 2, 2, fact)
        self.assertEqual(
            build_question("updated-fact", 1, 2, fact).expected, ("Stored marker 2.",)
        )


if __name__ == "__main__":
    unittest.main()
