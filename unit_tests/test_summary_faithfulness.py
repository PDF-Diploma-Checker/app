"""A summary the model made up does not decide whether a section is on topic."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

try:
    from analysis.modules.llm import similarity
except ImportError as e:     # the build of the CI has no AI libraries
    raise unittest.SkipTest(f"AI libraries are not available: {e}")

VECTORS = {"gesty": [1.0, 0.0], "opis gestów": [0.9, 0.44], "percepcja społeczna": [0.1, 1.0]}


class FakeModel:
    def encode(self, texts, **kwargs):
        vectors = np.array([VECTORS[text] for text in texts], dtype=float)
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def section(summary, content="gesty"):
    return {"display": "1.3 Założenia pracy", "summary": summary, "content": content, "has_content": True}


class Faithfulness(unittest.TestCase):
    def test_a_faithful_summary_stays(self):
        items = [section("opis gestów")]
        self.assertEqual(similarity.drop_unfaithful_summaries(FakeModel(), items, [0]), [0])
        self.assertTrue(items[0]["has_content"])

    def test_a_made_up_summary_is_left_out_and_marked(self):
        items = [section("opis gestów"), section("percepcja społeczna")]
        self.assertEqual(similarity.drop_unfaithful_summaries(FakeModel(), items, [0, 1]), [0])
        self.assertFalse(items[1]["has_content"])
        self.assertTrue(items[1]["summary_unfaithful"])

    def test_a_section_without_its_text_is_not_judged(self):
        items = [section("percepcja społeczna", content="")]
        self.assertEqual(similarity.drop_unfaithful_summaries(FakeModel(), items, [0]), [0])


if __name__ == "__main__":
    unittest.main()
