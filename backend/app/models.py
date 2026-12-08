from typing import List, Literal, Optional
from pydantic import BaseModel, Field, model_validator

PoliticalLean = Literal[
    "Left",
    "Center-Left",
    "Center",
    "Center-Right",
    "Right",
    "Unclear",
]

# Canonical political_lean_score scale: -4 = Left, 0 = Center, +4 = Right.
# Each label owns one band of the scale; the frontend slider uses the same bands.
_LEAN_SCORE_BANDS: dict[str, tuple[int, int]] = {
    "Left": (-4, -3),
    "Center-Left": (-2, -1),
    "Center": (0, 0),
    "Center-Right": (1, 2),
    "Right": (3, 4),
    "Unclear": (0, 0),
}


# Generous for any real article; only text up to MAX_LLM_INPUT_CHARS is sent to
# the model, but rejecting huge bodies early keeps abuse cheap to handle.
MAX_CONTENT_CHARS = 50_000
MAX_URL_CHARS = 2048


class AnalyzeRequest(BaseModel):
    input_type: Literal["url", "text"]
    content: str = Field(min_length=1, max_length=MAX_CONTENT_CHARS)

    @model_validator(mode="after")
    def _limit_url_length(self) -> "AnalyzeRequest":
        if self.input_type == "url" and len(self.content) > MAX_URL_CHARS:
            raise ValueError(f"URLs may be at most {MAX_URL_CHARS} characters.")
        return self


class FlaggedTerm(BaseModel):
    term: str
    reason: str
    intensity: int = Field(ge=1, le=10)

class HeadlineBodyConsistency(BaseModel):
    score: int = Field(ge=0, le=10)
    explanation: str

class FramingAnalysis(BaseModel):
    quoted_sources: List[str]
    centered_perspective: str
    missing_perspectives: List[str]

class AnalysisResult(BaseModel):
    title: Optional[str] = None
    political_lean: PoliticalLean
    political_lean_score: int = Field(
        ge=-4, le=4,
        description=(
            "Position on a -4 to +4 scale: -4 = strongly Left, -3 = Left, "
            "-2/-1 = Center-Left, 0 = Center, +1/+2 = Center-Right, "
            "+3 = Right, +4 = strongly Right. The sign and band must agree "
            "with political_lean; use 0 for Center or Unclear."
        ),
    )
    emotional_language_score: int = Field(ge=0, le=10)
    confidence: float = Field(
        default=0.5,
        ge=0,
        le=1,
        description=(
            "Self-assessed confidence in this analysis on a 0 to 1 scale: "
            "0 = no confidence, 1 = fully confident. Base it only on the "
            "provided article: raise it when the text is long enough, the "
            "framing signals are clear and internally consistent, quoted "
            "sources and perspectives are identifiable, and the headline "
            "matches the body; lower it when the text is short, ambiguous, "
            "mixed, or contradictory, when political_lean is 'Unclear', or "
            "when key evidence is missing. This rates confidence in the "
            "analysis itself, not the truth or bias of the article."
        ),
    )
    flagged_terms: List[FlaggedTerm]
    framing_analysis: FramingAnalysis
    missing_context: List[str]
    headline_body_consistency: HeadlineBodyConsistency
    summary: str
    caveat: str

    @model_validator(mode="after")
    def _reconcile_lean_and_score(self) -> "AnalysisResult":
        """Force the numeric score onto the same side as the categorical lean.

        The LLM label is the judgement it reasoned about, so an opposite-sign
        score (e.g. Left with +4) keeps its magnitude but is moved into the
        label's band, instead of rendering on the wrong side of the slider.
        """
        low, high = _LEAN_SCORE_BANDS[self.political_lean]
        if low == high == 0:
            self.political_lean_score = 0
        elif not low <= self.political_lean_score <= high:
            magnitude = min(
                max(abs(self.political_lean_score), min(abs(low), abs(high))),
                max(abs(low), abs(high)),
            )
            self.political_lean_score = magnitude if low > 0 else -magnitude
        return self
