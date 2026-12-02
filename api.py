
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from urllib.parse import quote_plus


load_dotenv()

BACKEND_PORT = 8000


app = FastAPI(title="Ecommerce product research tool")

@app.get("/")
def health_check() -> dict[str, str]:
    return {"status": "ok"}

# Allow CORS for Streamlit
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Pydantic model for requests
class HuntRequest(BaseModel):
    niche: str


def build_source_urls(niche: str) -> list[dict]:
    """Build discovery source URLs for Google, Amazon, Reddit, TikTok Shop, and YouTube."""
    google_queries = [
        f"viral {niche} products",
        f"problem solving {niche} products",
        f"TikTok {niche} gadgets",
        f"Amazon best selling {niche} under $50",
        f"lightweight {niche} products easy to ship",
        f"{niche} accessories under $50",
    ]
    
    sources = []
    
    # Google searches
    for idx, query in enumerate(google_queries, 1):
        sources.append({
            "source": f"Google Search {idx}",
            "payload": {
                "target": "google_search",
                "query": query,
                "headless": "html",
                "parse": True,
                "page_count": 1,
                "google_results_language": "en",
            },
        })
    
    # Amazon search
    sources.append({
        "source": "Amazon Search",
        "payload": {
            "target": "amazon_search",
            "query": f"{niche} under $50",
            "page_from": "1",
            "parse": True,
        },
    })
    
    # Reddit search
    first_google_query = google_queries[0]
    sources.append({
        "source": "Reddit Search",
        "payload": {
            # Dedicated Reddit targets accept posts/subreddits, not global search.
            # The JSON endpoint avoids Reddit's logged-out navigation shell.
            "target": "universal",
            "url": (
                "https://www.reddit.com/search.json?"
                f"q={quote_plus(first_google_query)}&sort=relevance&t=year&limit=25"
            ),
        },
    })
    
    # TikTok Shop search
    sources.append({
        "source": "TikTok Shop Search",
        "payload": {
            "target": "tiktok_shop_search",
            "query": niche,
            "parse": True,
        },
    })
    
    # YouTube search
    sources.append({
        "source": "YouTube Search",
        "payload": {
            "target": "youtube_search",
            "query": f"viral {niche} products TikTok",
        },
    })
    
    return sources



@app.post("/hunt")
def hunt_products(request: HuntRequest):
    discovery_data=build_source_urls(request.niche)
    return discovery_data
    # return {
    #     "niche": "the submitted niche",
    #     "message": "Viral product hunt placeholder",
    #     "initial_products": [],
    #     "final_products": [],
    #     "supplier_summary": {},
    #     "supplier_data": [],
    #     "discovery_summary": [],
    #     "discovery_data": [],
    #     "ranking_warnings": []
    # }


if __name__ == "__main__":
    uvicorn.run("api:app", host="127.0.0.1", port=BACKEND_PORT, reload=True)