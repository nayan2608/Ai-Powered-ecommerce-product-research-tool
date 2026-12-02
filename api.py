

import json
import os
import uvicorn
import requests
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from concurrent.futures import ThreadPoolExecutor
from pydantic import BaseModel
from urllib.parse import quote_plus


load_dotenv()

BACKEND_PORT = 8000
DECODO_API_URL = os.getenv("DECODO_API_URL") or "https://data.decodo.com/v1/scrape"
DECODO_AUTH_TOKEN = os.getenv("DECODO_AUTH_TOKEN")
DECODO_REQUEST_TIMEOUT = int(os.getenv("DECODO_REQUEST_TIMEOUT") or "120")
DECODO_MAX_WORKERS = int(os.getenv("DECODO_MAX_WORKERS") or "5")


if not DECODO_AUTH_TOKEN:
    raise ValueError("Missing DECODO_AUTH_TOKEN in .env")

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
    # first_google_query = google_queries[0]
    # sources.append({
    #     "source": "Reddit Search",
    #     "payload": {
    #         # Dedicated Reddit targets accept posts/subreddits, not global search.
    #         # The JSON endpoint avoids Reddit's logged-out navigation shell.
    #         "target": "universal",
    #         "url": (
    #             "https://www.reddit.com/search.json?"
    #             f"q={quote_plus(first_google_query)}&sort=relevance&t=year&limit=25"
    #         ),
    #     },
    # })
    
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

def scrape_with_decodo_payload(source_name: str, payload: dict) -> dict:
    """Scrape a single source using Decodo."""
    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "authorization": f"Bearer {DECODO_AUTH_TOKEN}",
    }
    
    try:
        response = requests.post(
            DECODO_API_URL,
            headers=headers,
            json=payload,  # Send payload directly, not nested
            timeout=(10, DECODO_REQUEST_TIMEOUT),
        )
        if not response.ok:
            try:
                detail = response.json().get("message") or response.text
            except (ValueError, AttributeError):
                detail = response.text
            detail = str(detail).strip()[:500]
            raise requests.HTTPError(
                f"Decodo returned HTTP {response.status_code}: {detail or response.reason}",
                response=response,
            )
        result = {
            "source": source_name,
            "request": payload,
            "data": response.json(),
        }
        # if source_name in {"Alibaba Search", "AliExpress Search"}:
        #     return result
        # return trim_decodo_result(result, max_content_chars=12000)
        return result
    except requests.Timeout:
        return {
            "source": source_name,
            "request": payload,
            "error": f"Decodo timed out after {DECODO_REQUEST_TIMEOUT} seconds",
        }
    except (requests.RequestException, ValueError) as error:
        return {
            "source": source_name,
            "request": payload,
            "error": str(error),
        }

def scrape_with_decodo(niche: str, logger=None) -> str:
    """Scrape all discovery sources for a niche using Decodo."""
    sources = build_source_urls(niche)
    def scrape_source(source: dict) -> dict:
        source_name = source.get("source", "Untitled Source")
        payload = source.get("payload", {})
        
        if logger:
            logger.info(f"discovery:start:{source_name}:{json.dumps(payload)}")
        
        result = scrape_with_decodo_payload(source_name, payload)

        # if logger:
        #     if "error" in result:
        #         logger.error(f"discovery:fail:{source_name}:{json.dumps(payload)}")
        #     else:
        #         summary = summarize_decodo_result(result)
        #         logger.info(f"discovery:ok:{source_name}:{json.dumps(summary)}")

        return result
        print(result)
        
    # Sources are independent. Running a small batch concurrently prevents one
    # slow target from making the entire frontend request time out.
    worker_count = min(max(1, DECODO_MAX_WORKERS), len(sources))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        results = list(executor.map(scrape_source, sources))

    return json.dumps(results, indent=2)


@app.post("/hunt")
def hunt_products(request: HuntRequest):
    discovery_data = json.loads(scrape_with_decodo(request.niche))
    print(discovery_data)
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