

import json
import os
import re
import math
import logging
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

DEFAULT_AI_MODEL_API_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
DEFAULT_AI_MODEL_NAME = "gemini-3.8-flash"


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

def stringify_decodo_content(content):
    """Convert Decodo content to a string."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return json.dumps(content)


def parse_decodo_content(content):
    """Parse JSON content returned as text while preserving normal page text."""
    if not isinstance(content, str):
        return content
    try:
        return json.loads(content)
    except ValueError:
        return content


def get_parsed_results(content):
    """Return the listing section from old and current Decodo parser envelopes."""
    content = parse_decodo_content(content)
    if not isinstance(content, dict):
        return content

    parsed = content.get("results", content)
    if not isinstance(parsed, dict):
        return parsed

    # Current templates put parser metadata and the actual listings in a second
    # results object. Older responses put listings in the first one.
    nested = parsed.get("results")
    if isinstance(nested, dict):
        return nested
    return parsed

def compact_parsed_content(source_name: str, content: dict) -> dict:
    """Compact parsed content for Amazon and Google results."""
    content = parse_decodo_content(content)
    if not isinstance(content, dict):
        return content
    
    parser_envelope = content.get("results", {})
    parse_status_code = parser_envelope.get("parse_status_code") if isinstance(parser_envelope, dict) else None
    parsed = get_parsed_results(content)
    if not isinstance(parsed, dict):
        return content
    
    # Amazon results
    if source_name == "Amazon Search" and "organic" in parsed:
        compact_organic = []
        for product in parsed.get("organic", [])[:25]:  # Keep up to 25 products
            compact_product = {
                "pos": product.get("pos"),
                "title": product.get("title"),
                "price": product.get("price"),
                "currency": product.get("currency"),
                "rating": product.get("rating"),
                "reviews_count": product.get("reviews_count"),
                "sales_volume": product.get("sales_volume"),
                "best_seller": product.get("best_seller"),
                "is_amazons_choice": product.get("is_amazons_choice"),
                "asin": product.get("asin"),
                "url": f"https://www.amazon.com{product.get('url')}" if product.get("url", "").startswith("/") else product.get("url"),
                "image_url": product.get("image_url"),
            }
            compact_organic.append(compact_product)
        
        return {
            "query": parsed.get("query"),
            "url": parsed.get("url"),
            "total_result_count": parsed.get("total_result_count"),
            "page": parsed.get("page"),
            "organic": compact_organic,
            "parse_status_code": parse_status_code or parsed.get("parse_status_code"),
        }
    
    # Google results
    elif source_name.startswith("Google Search"):
        compacted = {
            "query": parsed.get("query"),
            "page": parsed.get("page"),
            "parse_status_code": parse_status_code or parsed.get("parse_status_code"),
        }
        section_limits = {
            "ai_overviews": 3,
            "organic": 10,
            "related_questions": 10,
            "pla": 25,
            "shopping": 25,
            "shopping_results": 25,
            "products": 25,
            "product_results": 25,
            "popular_products": 25,
        }
        for section, limit in section_limits.items():
            always_include = section in {"ai_overviews", "organic", "related_questions"}
            section_data = parsed.get(section, [] if always_include else None)
            if always_include or section_data:
                compacted[section] = section_data[:limit] if isinstance(section_data, list) else section_data
        return compacted
    
    # Other sources (Reddit, TikTok, YouTube)
    return content


def trim_decodo_result(result: dict, max_content_chars: int = 3500) -> dict:
    """Trim Decodo result to reduce size."""
    # Deep copy to avoid modifying the original
    trimmed = json.loads(json.dumps(result))
    
    if "data" not in trimmed or "results" not in trimmed["data"]:
        return trimmed
    
    for item in trimmed["data"]["results"]:
        if "content" in item:
            # Keep parsed records structured; only raw page text needs truncating.
            compacted = compact_parsed_content(trimmed.get("source", ""), item["content"])
            if isinstance(compacted, str):
                compacted = compacted[:max_content_chars]
            item["content"] = compacted
    
    return trimmed

def summarize_decodo_result(result: dict) -> dict:
    """Summarize key metrics from a Decodo result."""
    if "data" not in result or "results" not in result["data"]:
        return {
            "result_count": 0,
            "status_code": result.get("data", {}).get("status_code", "N/A"),
            "content_chars": 0,
            "prices_found": 0,
            "urls_found": 0,
            "images_found": 0,
            "captcha_or_robot_detected": False,
            "preview": "",
        }
    
    content_text = "".join(
        stringify_decodo_content(item.get("content", ""))
        for item in result["data"]["results"]
    )
    
    # Regex patterns
    price_pattern = re.compile(r"\$\d+\.\d{2}|\d+\s*(USD|EUR|GBP|\$|€|£)")
    url_pattern = re.compile(r"https?://[^\s]+|www\.[^\s]+|amazon\.com/[^\s]+")
    image_pattern = re.compile(r"https?://[^\s]+\.(jpg|jpeg|png|gif|webp)")
    captcha_pattern = re.compile(
        r"captcha|verify you are human|unusual traffic|access denied",
        re.IGNORECASE,
    )
    products = extract_products([result])
    result_items = result["data"]["results"]
    parse_status_code = next(
        (
            record.get("parse_status_code")
            for item in result_items
            for record in _walk_records(parse_decodo_content(item.get("content")))
            if record.get("parse_status_code") is not None
        ),
        "N/A",
    )
    status_code = result.get("data", {}).get("status_code")
    if status_code is None:
        status_code = next(
            (item.get("status_code") for item in result_items if item.get("status_code") is not None),
            "N/A",
        )
    
    return {
        "result_count": len(products),
        "response_count": len(result_items),
        "status_code": status_code,
        "parse_status_code": parse_status_code,
        "content_chars": len(content_text),
        "prices_found": len(price_pattern.findall(content_text)),
        "urls_found": len(url_pattern.findall(content_text)),
        "images_found": len(image_pattern.findall(content_text)),
        "captcha_or_robot_detected": bool(captcha_pattern.search(content_text)),
        "preview": ", ".join(product["product"] for product in products[:5]) or content_text[:200],
    }

def _number(value):
    """Return the first numeric value from common scraper field formats."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        value = value.get("value") or value.get("current") or value.get("amount")
    if not isinstance(value, str):
        return None
    match = re.search(r"\d[\d,]*(?:\.\d+)?", value)
    return float(match.group().replace(",", "")) if match else None


def _walk_records(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_records(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_records(child)


def _image_url(value):
    """Extract one image URL from common scalar and nested thumbnail formats."""
    if isinstance(value, str):
        return value if value.startswith(("http://", "https://", "//", "data:image/")) else None
    if isinstance(value, list):
        for item in value:
            image = _image_url(item)
            if image:
                return image
        return None
    if isinstance(value, dict):
        direct = value.get("url") or value.get("src")
        return direct or _image_url(value.get("thumbnails") or value.get("images"))
    return None


def _product_score(product):
    evidence = product["evidence"]
    score = 35
    price = product.get("price")
    if price is not None and 5 <= price <= 50:
        score += 12
    rating = evidence.get("rating")
    if rating:
        score += min(15, round(rating * 3))
    reviews = evidence.get("reviews") or evidence.get("sales") or 0
    if reviews:
        score += min(18, round(math.log10(max(1, reviews)) * 5))
    if product.get("image"):
        score += 5
    if product.get("url"):
        score += 5
    if evidence.get("best_seller") or evidence.get("amazons_choice"):
        score += 10
    return min(100, score)



def extract_products(discovery_results: list[dict], limit: int = 25) -> list[dict]:
    """Normalize product-like records from parsed Decodo responses."""
    products = {}
    title_keys = ("product_title", "product_name", "title", "name")
    price_keys = (
        "price", "current_price", "sale_price", "original_price", "price_lower", "price_min"
    )

    for result in discovery_results:
        source = result.get("source", "Unknown")
        for item in result.get("data", {}).get("results", []):
            content = parse_decodo_content(item.get("content"))
            for record in _walk_records(content):
                title = next((record.get(key) for key in title_keys if record.get(key)), None)
                price = next((_number(record.get(key)) for key in price_keys if _number(record.get(key)) is not None), None)
                rating = _number(record.get("rating") or record.get("product_rating"))
                reviews = _number(
                    record.get("reviews_count") or record.get("review_count") or record.get("reviews")
                )
                sales = _number(
                    record.get("sales_volume") or record.get("sold_count")
                    or record.get("sales") or record.get("sold")
                )
                url = (
                    record.get("product_url") or record.get("product_link")
                    or record.get("url") or record.get("link")
                )
                image = (
                    record.get("image_url") or record.get("product_image")
                    or record.get("image") or record.get("thumbnail")
                    or record.get("images") or record.get("thumbnails")
                )

                # Navigation and article links often have titles but no product evidence.
                if not isinstance(title, str) or not title.strip():
                    continue
                image = _image_url(image)
                if price is None and not any((rating, reviews, sales, image)):
                    continue
                if isinstance(url, str) and url.startswith("/") and source == "Amazon Search":
                    url = f"https://www.amazon.com{url}"

                key = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
                if not key:
                    continue
                evidence = {
                    name: value
                    for name, value in {
                        "rating": rating,
                        "reviews": reviews,
                        "sales": sales,
                        "best_seller": record.get("best_seller"),
                        "amazons_choice": record.get("is_amazons_choice"),
                    }.items()
                    if value not in (None, False, "")
                }
                candidate = {
                    "product": title.strip(),
                    "source": source,
                    "price": price,
                    "currency": record.get("currency") or ("USD" if price is not None else None),
                    "url": url,
                    "image": image,
                    "evidence": evidence,
                }
                existing = products.get(key)
                if existing:
                    existing["source"] = ", ".join(dict.fromkeys((existing["source"] + ", " + source).split(", ")))
                    existing["evidence"].update(evidence)
                    for field in ("price", "currency", "url", "image"):
                        existing[field] = existing.get(field) or candidate.get(field)
                else:
                    products[key] = candidate

    ranked = list(products.values())
    for product in ranked:
        product["viral_score"] = _product_score(product)
    return sorted(ranked, key=lambda product: product["viral_score"], reverse=True)[:limit]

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
        if source_name in {"Alibaba Search", "AliExpress Search"}:
            return result
        return trim_decodo_result(result, max_content_chars=12000)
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

def get_ai_providers():
    """Return configured AI providers in fallback order."""
    providers = []
    generic_key = os.getenv("DEFAULT_AI_MODEL_API_KEY")

    if generic_key and not generic_key.startswith("your_"):
        providers.append({
            "name": "Custom AI",
            "api_key": generic_key,
            "api_url": os.getenv("AI_MODEL_API_URL") or DEFAULT_AI_MODEL_API_URL,
            "model": os.getenv("AI_MODEL_NAME") or DEFAULT_AI_MODEL_NAME,
        })
    return providers

def get_ai_temperature(api_url: str, temperature: float = 0.7) -> float:
    """Get AI temperature based on API URL."""
    return 1.0 if "kimi.com" in api_url else temperature

def get_ai_timeout(api_url: str) -> int:
    """Get AI timeout based on API URL."""
    return 240 if "kimi.com" in api_url or "moonshot.ai" in api_url else 60

def build_ai_payload(api_url: str, model: str, prompt: str, temperature: float = 0.7) -> dict:
    """Build AI payload for chat completions."""
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }

    if model in ("k3", "k3-256k", "kimi-k3"):
        payload["reasoning_effort"] = "low"
        payload["max_completion_tokens"] = 4096
    else:
        payload["temperature"] = get_ai_temperature(api_url, temperature)

    if "moonshot.ai" in api_url or "googleapis.com" in api_url:
        payload["response_format"] = {"type": "json_object"}

    return payload

def analyze_with_ai_model(niche: str, products: list[dict]) -> tuple[list[dict], str | None]:
    """Optionally refine product scores, falling back to local evidence scores."""
    if not products:
        return [], None

    prompt = f"""
        Rank these extracted products for dropshipping without inventing information.

        Niche: {niche}
        Candidates, indexed from zero:
        {json.dumps(products, indent=2)}

        Consider problem solving, video demonstration, emotional appeal, shipping ease,
        competition, bundling, supplier evidence, and year-round demand. Reject unsafe,
        restricted, fragile, edible, medicinal, branded-risk, or difficult-to-ship items.

        Return JSON only in this shape:
        {{"ranked": [{{"candidate_index": 0, "viral_score": 0, "reason": "short reason"}}]}}
        Use only supplied candidate indexes, integer scores from 0-100, and at most 10 items.
    """

    errors = []
    for ai_settings in get_ai_providers():
        payload = build_ai_payload(
            ai_settings["api_url"], ai_settings["model"], prompt, temperature=0.2
        )
        headers = {
            "accept": "application/json",
            "content-type": "application/json",
            "authorization": f"Bearer {ai_settings['api_key']}",
        }
        try:
            response = requests.post(
                ai_settings["api_url"],
                headers=headers,
                json=payload,
                timeout=get_ai_timeout(ai_settings["api_url"]),
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"].strip()
            if content.startswith("```"):
                content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content)
            ranked_data = json.loads(content).get("ranked", [])
            ranked = []
            for item in ranked_data:
                index = item.get("candidate_index")
                if not isinstance(index, int) or not 0 <= index < len(products):
                    continue
                product = dict(products[index])
                product["viral_score"] = max(0, min(100, int(item.get("viral_score", product["viral_score"]))))
                product["reason"] = str(item.get("reason", ""))[:200]
                ranked.append(product)
            if ranked:
                return sorted(ranked, key=lambda item: item["viral_score"], reverse=True)[:10], None
            raise ValueError("AI returned no valid ranked candidates")
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            status = getattr(getattr(error, "response", None), "status_code", None)
            if status == 401 or "401" in str(error):
                errors.append(f"{ai_settings['name']} authentication failed (401)")
            elif status == 429 or "429" in str(error):
                errors.append(f"{ai_settings['name']} quota or balance is unavailable (429)")
            else:
                errors.append(f"{ai_settings['name']} ranking failed")

    if errors:
        warning = f"{'; '.join(errors)}. Showing evidence-based scores."
    else:
        warning = "No AI provider is configured. Showing evidence-based scores."
    if errors:
        logging.warning("AI ranking unavailable: %s", "; ".join(errors))
    return products[:10], warning


def scrape_with_decodo(niche: str, logger=None) -> str:
    """Scrape all discovery sources for a niche using Decodo."""
    sources = build_source_urls(niche)
    def scrape_source(source: dict) -> dict:
        source_name = source.get("source", "Untitled Source")
        payload = source.get("payload", {})
        
        if logger:
            logger.info(f"discovery:start:{source_name}:{json.dumps(payload)}")
        
        result = scrape_with_decodo_payload(source_name, payload)

        if logger:
            if "error" in result:
                logger.error(f"discovery:fail:{source_name}:{json.dumps(payload)}")
            else:
                summary = summarize_decodo_result(result)
                logger.info(f"discovery:ok:{source_name}:{json.dumps(summary)}")

        return result
        
    # Sources are independent. Running a small batch concurrently prevents one
    # slow target from making the entire frontend request time out.
    worker_count = min(max(1, DECODO_MAX_WORKERS), len(sources))
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        results = list(executor.map(scrape_source, sources))

    return json.dumps(results, indent=2)

def run_discovery(niche: str) -> dict:
    """Run discovery and the unchanged initial ranking stage."""
    discovery_data = scrape_with_decodo(niche)
    discovery_results = json.loads(discovery_data)
    candidates = extract_products(discovery_results)
    ranked_products, ai_warning = analyze_with_ai_model(niche, candidates)
    initial_products = ranked_products[:10]
    discovery_summary = []
    for result in discovery_results:
        summary = summarize_decodo_result(result)
        summary["source"] = result.get("source", "Unknown")
        summary["error"] = result.get("error")
        discovery_summary.append(summary)
    return {
        "niche": niche,
        "initial_products": initial_products,
        "discovery_summary": discovery_summary,
        "discovery_data": discovery_results,
        "ranking_warnings": [ai_warning] if ai_warning else [],
    }


@app.post("/hunt")
def hunt_products(request: HuntRequest):
    """Run discovery, initial ranking, supplier sourcing, and final ranking."""
    discovery = run_discovery(request.niche)
    return {
        "niche": request.niche,
        "message": "Viral product hunt placeholder",
        "initial_products": discovery["initial_products"],
        "final_products": [],
        "supplier_summary": {},
        "supplier_data": [],
        "discovery_summary": discovery["discovery_summary"],
        "discovery_data": discovery["discovery_data"],
        "ranking_warnings": discovery["ranking_warnings"],
    }


if __name__ == "__main__":
    uvicorn.run("api:app", host="127.0.0.1", port=BACKEND_PORT, reload=True)