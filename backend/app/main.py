import logging
import os

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.llm import AnalysisError, analyze_with_llm
from app.models import AnalyzeRequest
from app.rate_limit import RateLimiter
from app.scraper import ScrapeError, scrape_article

logger = logging.getLogger(__name__)

# Comma-separated list of frontend origins allowed to call the API.
ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]

# Each analysis costs an OpenAI call, so limit how often one client can ask.
analyze_rate_limit = RateLimiter(
    max_requests=int(os.getenv("RATE_LIMIT_REQUESTS", "10")),
    window_seconds=float(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60")),
)

app = FastAPI(title="Media Framing Analyzer")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,  # the API uses no cookies or auth headers
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post("/analyze", dependencies=[Depends(analyze_rate_limit)])
async def analyze_article(request: AnalyzeRequest):
    try:
        if request.input_type == "url":
            scraped = await scrape_article(request.content)
            title = scraped["title"]
            text = scraped["text"]
        else:
            title = None
            text = request.content

        if len(text.split()) < 80:
            raise HTTPException(
                status_code=400,
                detail="Article text is too short to analyze.",
            )

        return await analyze_with_llm(title, text)

    except (ScrapeError, AnalysisError) as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    except HTTPException:
        raise
    except Exception:
        # Never echo unexpected errors: they can contain internal details.
        logger.exception("Unexpected error while analyzing article")
        raise HTTPException(
            status_code=500,
            detail="Something went wrong while analyzing the article.",
        )
