
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel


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


@app.post("/hunt")
def hunt_products(request: HuntRequest):
    return {
        "niche": "the submitted niche",
        "message": "Viral product hunt placeholder",
        "initial_products": [],
        "final_products": [],
        "supplier_summary": {},
        "supplier_data": [],
        "discovery_summary": [],
        "discovery_data": [],
        "ranking_warnings": []
    }


if __name__ == "__main__":
    uvicorn.run("api:app", host="127.0.0.1", port=BACKEND_PORT, reload=True)