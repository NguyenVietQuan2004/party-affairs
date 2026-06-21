import os
from dotenv import load_dotenv
from langchain_groq import ChatGroq

load_dotenv()

# ── Poppler / OCR ──────────────────────────────────────────
POPPLER_PATH = r"C:\Users\ADMIN\Downloads\Release-25.12.0-0\poppler-25.12.0\Library\bin"
DPI = 200
MIN_CONFIDENCE = 0.40
DEFAULT_PADDING = 15

# ── Model names ────────────────────────────────────────────
GROQ_API_KEY  = os.getenv("GROQ_API_KEY")
VLM_MODEL     = "meta-llama/llama-4-scout-17b-16e-instruct"
FINAL_LLM_MODEL = "llama-3.3-70b-versatile"

# ── Shared LLM instance ────────────────────────────────────
llm = ChatGroq(
    model=FINAL_LLM_MODEL,
    temperature=0.0,
    groq_api_key=GROQ_API_KEY,
)