import unittest

from qualification.grounded_questions import build_question, grounded_300k_plan, score_answer


class GroundedQuestionTests(unittest.TestCase):
    def test_qualification_plan_covers_all_distances_without_targeting_queries(self):
        plan, categories = grounded_300k_plan()
        self.assertEqual(len(plan), 90)
        actions = {action for action, _ in plan}
        self.assertEqual(len(actions), 90)
        self.assertTrue(all(1 <= action <= 300000 for action in actions))
        self.assertLess(min(actions), 60000)
        self.assertGreater(max(actions), 299000)
        distances = (2, 1000, 4000, 8000, 16000, 32000, 64000, 100000, 200000, 299000)
        expected_categories = {"exact", "paraphrased", "multi-fact", "relationship", "date",
                               "distractor", "updated-fact", "conflicting-fact", "negative-control"}
        for distance in distances:
            self.assertEqual({category for (_, d), category in zip(plan, categories) if d == distance},
                             expected_categories)
        for (action, distance), category in zip(plan, categories):
            target = action - distance
            self.assertGreater(target, 0)
            self.assertNotIn(target, actions)
            if category in {"multi-fact", "distractor", "updated-fact", "conflicting-fact"}:
                self.assertNotIn(target + 1, actions)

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
