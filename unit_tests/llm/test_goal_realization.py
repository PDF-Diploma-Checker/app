"""Goal realization: the ending of a work about something else never counts as realizing the purpose, and the
answers the model breaks (a stray quote in a citation, a missing brace, a score of 75) still give a score."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

try:
    from analysis.modules.llm import goal_realization as gr  # noqa: E402
except ImportError as e:  # the base variant has no AI libraries
    raise unittest.SkipTest(f"AI libraries are not available: {e}")


class SameSubjectTest(unittest.TestCase):
    def test_another_subject_scores_zero_whatever_the_model_said(self):
        result = gr.normalize_goal_result({"same_subject": False, "score": 100, "label": "zrealizowany"}, "pl")
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["label"], "niezrealizowany")

    def test_same_subject_as_text_false(self):
        self.assertEqual(gr.normalize_goal_result({"same_subject": "false", "score": 100}, "pl")["score"], 0)

    def test_same_subject_keeps_the_score(self):
        self.assertEqual(gr.normalize_goal_result({"same_subject": True, "score": 100}, "pl")["score"], 100)

    def test_an_answer_without_the_field_keeps_the_score(self):
        self.assertEqual(gr.normalize_goal_result({"score": 50}, "en")["score"], 50)


class ScoreTest(unittest.TestCase):
    def test_scores_between_the_allowed_ones_round_down(self):
        for given, expected in ((75, 50), (25, 0), (99, 50), (100, 100), (150, 100), (-5, 0), ("50", 50), ("x", 0)):
            self.assertEqual(gr.normalize_goal_result({"score": given}, "pl")["score"], expected, given)


class BrokenAnswerTest(unittest.TestCase):
    def test_plain_quote_closing_a_citation(self):
        answer = ('```json\n{\n  "same_subject": true,\n  "score": 100,\n  "label": "zrealizowany",\n'
                  '  "reason": "Pojazd zbudowano.",\n  "evidence": "„Virtual Safety Car"..."\n}\n```')
        data = gr.extract_json_from_response(answer, "pl")
        self.assertEqual((data["score"], data["same_subject"], data["reason"]), (100, True, "Pojazd zbudowano."))

    def test_answer_cut_before_the_closing_brace(self):
        answer = '{\n  "same_subject": false,\n  "score": 100,\n  "evidence": "Cel ten udało się zrealizować'
        data = gr.extract_json_from_response(answer, "pl")
        self.assertEqual(gr.normalize_goal_result(data, "pl")["score"], 0)

    def test_answer_without_a_score_is_still_an_error(self):
        with self.assertRaises(ValueError):
            gr.extract_json_from_response('{"reason": "brak oceny', "pl")

    def test_valid_json_is_read_as_before(self):
        self.assertEqual(gr.extract_json_from_response('{"score": 50, "label": "częściowo"}', "pl"),
                         {"score": 50, "label": "częściowo"})


class PromptTest(unittest.TestCase):
    def test_prompt_asks_for_the_subject_check_in_both_languages(self):
        text = "Wstęp. " * 50 + "Podsumowanie. Zbudowano pojazd, który podąża za liderem."
        for language in ("pl", "en"):
            prompt = gr.build_goal_realization_prompt(text, "Zbudowanie pojazdu", language)
            self.assertIn('"same_subject"', prompt)
            self.assertNotIn("regeneracja", prompt)
            self.assertNotIn("tissue", prompt)


if __name__ == "__main__":
    unittest.main()
