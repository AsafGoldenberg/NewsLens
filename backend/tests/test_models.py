import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from app.models import AnalysisResult
from app.prompts import ANALYSIS_SYSTEM_PROMPT


def make_result(lean: str, score: int, confidence: float = 0.75) -> AnalysisResult:
    return AnalysisResult(
        political_lean=lean,
        political_lean_score=score,
        emotional_language_score=5,
        confidence=confidence,
        flagged_terms=[],
        framing_analysis={
            "quoted_sources": [],
            "centered_perspective": "x",
            "missing_perspectives": [],
        },
        missing_context=[],
        headline_body_consistency={"score": 5, "explanation": "x"},
        summary="s",
        caveat="c",
    )


# Canonical scale: -4 = Left, 0 = Center, +4 = Right.
# (band for the label, allowed scores) must agree with the frontend slider.
BANDS = {
    "Left": (-4, -3),
    "Center-Left": (-2, -1),
    "Center": (0, 0),
    "Center-Right": (1, 2),
    "Right": (3, 4),
    "Unclear": (0, 0),
}


class LeanScoreConsistencyTests(unittest.TestCase):
    def test_opposite_sign_scores_are_flipped_to_the_label_side(self):
        cases = [
            ("Left", 4, -4),
            ("Left", 3, -3),
            ("Center-Left", 3, -2),
            ("Right", -4, 4),
            ("Right", -3, 3),
            ("Center-Right", -2, 2),
        ]
        for lean, score, expected in cases:
            with self.subTest(lean=lean, score=score):
                self.assertEqual(make_result(lean, score).political_lean_score, expected)

    def test_zero_score_gets_the_nearest_score_in_the_label_band(self):
        cases = [("Left", -3), ("Center-Left", -1), ("Center-Right", 1), ("Right", 3)]
        for lean, expected in cases:
            with self.subTest(lean=lean):
                self.assertEqual(make_result(lean, 0).political_lean_score, expected)

    def test_center_and_unclear_are_centered(self):
        for lean in ("Center", "Unclear"):
            for score in (-4, -1, 2, 4):
                with self.subTest(lean=lean, score=score):
                    self.assertEqual(make_result(lean, score).political_lean_score, 0)

    def test_consistent_scores_are_preserved(self):
        for lean, (low, high) in BANDS.items():
            for score in range(low, high + 1):
                with self.subTest(lean=lean, score=score):
                    self.assertEqual(make_result(lean, score).political_lean_score, score)

    def test_every_label_lands_in_its_band_for_every_raw_score(self):
        for lean, (low, high) in BANDS.items():
            for raw in range(-4, 5):
                with self.subTest(lean=lean, raw=raw):
                    result = make_result(lean, raw).political_lean_score
                    self.assertTrue(low <= result <= high)

    def test_prompt_defines_the_score_direction(self):
        self.assertIn("-4", ANALYSIS_SYSTEM_PROMPT)
        self.assertIn("+4", ANALYSIS_SYSTEM_PROMPT)
        self.assertIn("Left", ANALYSIS_SYSTEM_PROMPT)
        self.assertIn("Right", ANALYSIS_SYSTEM_PROMPT)


class ConfidenceTests(unittest.TestCase):
    def test_confidence_in_range_is_preserved(self):
        for value in (0, 0.25, 0.75, 1):
            with self.subTest(confidence=value):
                self.assertEqual(make_result("Center", 0, value).confidence, value)

    def test_confidence_defaults_to_neutral(self):
        result = AnalysisResult(
            political_lean="Center",
            political_lean_score=0,
            emotional_language_score=5,
            flagged_terms=[],
            framing_analysis={
                "quoted_sources": [],
                "centered_perspective": "x",
                "missing_perspectives": [],
            },
            missing_context=[],
            headline_body_consistency={"score": 5, "explanation": "x"},
            summary="s",
            caveat="c",
        )
        self.assertEqual(result.confidence, 0.5)

    def test_confidence_out_of_range_is_rejected(self):
        for value in (-0.01, 1.01, 2):
            with self.subTest(confidence=value), self.assertRaises(ValidationError):
                make_result("Center", 0, value)

    def test_prompt_defines_the_confidence_scale(self):
        self.assertIn("confidence", ANALYSIS_SYSTEM_PROMPT)
        self.assertIn("0 to 1", ANALYSIS_SYSTEM_PROMPT)
        self.assertIn("Unclear", ANALYSIS_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
