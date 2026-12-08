import logging
import os
from functools import lru_cache

from dotenv import load_dotenv
from openai import AsyncOpenAI, OpenAIError

from app.models import AnalysisResult
from app.prompts import ANALYSIS_SYSTEM_PROMPT, build_analysis_user_prompt


load_dotenv()

logger = logging.getLogger(__name__)

OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
MAX_LLM_INPUT_CHARS = 12000


class AnalysisError(Exception):
    """The model could not produce an analysis. The message is safe to show users."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


@lru_cache(maxsize=1)
def get_client() -> AsyncOpenAI:
    """Create the OpenAI client on first use, so importing the app needs no API key."""

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "Missing OPENAI_API_KEY. Add it to backend/.env or your deployment environment variables."
        )
    return AsyncOpenAI(api_key=api_key)


async def analyze_with_llm(title: str | None, text: str) -> dict:
    """
    Sends an article to the OpenAI API and returns a validated analysis dict.

    The response is parsed into the AnalysisResult Pydantic model, so the backend
    receives predictable structured data for the frontend dashboard.
    """

    cleaned_text = text.strip()

    if not cleaned_text:
        raise AnalysisError("Cannot analyze empty article text.", 400)

    # Keep the request reasonably small for cost, latency, and context-size safety.
    trimmed_text = cleaned_text[:MAX_LLM_INPUT_CHARS]

    try:
        completion = await get_client().beta.chat.completions.parse(
            model=OPENAI_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": ANALYSIS_SYSTEM_PROMPT,
                },
                {
                    "role": "user",
                    "content": build_analysis_user_prompt(title, trimmed_text),
                },
            ],
            response_format=AnalysisResult,
            temperature=0.2,
        )
    except OpenAIError:
        # Details (which may include account or request info) go to the log only.
        logger.exception("OpenAI request failed")
        raise AnalysisError("The analysis service is unavailable. Please try again later.")

    message = completion.choices[0].message

    if message.refusal:
        logger.warning("OpenAI refused the request: %s", message.refusal)
        raise AnalysisError("The model declined to analyze this article.", 422)

    if not message.parsed:
        logger.error("OpenAI returned an empty or unparseable response")
        raise AnalysisError("The analysis came back incomplete. Please try again.")

    analysis: AnalysisResult = message.parsed

    # Keep the backend's scraped title as source of truth.
    analysis.title = title

    return analysis.model_dump()
