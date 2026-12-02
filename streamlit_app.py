
import os
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

API_URL = os.getenv("BACKEND_API_URL") or "http://127.0.0.1:8000"
REQUEST_TIMEOUT = (10, int(os.getenv("BACKEND_READ_TIMEOUT") or "600"))


st.set_page_config(page_title="Viral Product Hunter AI", layout="wide")
st.title("Viral Product Hunter AI")

niche = st.text_input("Enter a product niche:", value="pet gadgets")

if st.button("Hunt Products", type="primary"):
    try:
        with st.status("Discovering products...", expanded=True) as status:
            hunt_response = requests.post(
                    f"{API_URL}/hunt", json={"niche": niche}, timeout=REQUEST_TIMEOUT
            )
            hunt_response.raise_for_status()
            results = hunt_response.json()
            st.json(results)
            status.update(label="Discovery, sourcing, and final ranking complete", state="complete")

    except requests.exceptions.RequestException as error:
        st.error(f"Failed to connect to the backend: {error}")
        st.info(f"Make sure the FastAPI backend is running at {API_URL}")
        