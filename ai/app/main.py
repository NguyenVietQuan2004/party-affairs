"""
Entry point của ứng dụng FastAPI.
Chỉ chứa: khởi tạo app, middleware CORS, include routers.
"""
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from app.routes import extract, meeting, report, syll

load_dotenv()

app = FastAPI(
    title="PDF / DOCX / Text → Markdown + Deadline + Summary API",
    description="Hỗ trợ PDF (OCR + layout), DOCX (text extract), TXT/MD → tóm tắt + deadline",
    version="0.3.0",
)

# CORS
origins_env = os.getenv("ORIGINS", "")
origins     = [o.strip() for o in origins_env.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers
app.include_router(extract.router)
app.include_router(meeting.router)
app.include_router(report.router)
app.include_router(syll.router)