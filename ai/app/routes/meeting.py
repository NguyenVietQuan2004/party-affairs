"""
Routes:
  POST /classify-meeting  → phân loại đoạn văn theo heading
  POST /create-docx       → tạo file biên bản cuộc họp
"""
import json
import os

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from groq import Groq

from app.models import RequestData, CreateDocRequest
from app.services.docx_service import build_meeting_docx

router = APIRouter()

_groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))


@router.post("/classify-meeting")
def classify_meeting(data: RequestData):
    prompt = f"""
Bạn là hệ thống phân tích biên bản cuộc họp.

Nhiệm vụ:
1. Nhận danh sách các đoạn văn của cuộc họp.
2. Dựa vào cấu trúc heading.
3. Xác định mỗi đoạn văn thuộc heading nào.

QUY TẮC:
- Mỗi đoạn văn chỉ thuộc 1 heading.
- Không tạo heading mới.
- Kết quả trả về JSON.
- Giữ thứ tự các heading
- Giữ nguyên format của heading và các metadata của nó

CẤU TRÚC HEADING:
{data.structure}

DANH SÁCH ĐOẠN VĂN:
{data.fullString}

OUTPUT JSON FORMAT:

[
  {{
    "text": "...",
    "heading": {{
        "id": "...",
        "title": "...",
        "type": "...",
        "level": "..."
    }}
  }}
]

Chỉ trả JSON.
"""

    completion = _groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {"role": "system", "content": "Bạn là chuyên gia xử lý văn bản hành chính."},
            {"role": "user",   "content": prompt},
        ],
        temperature=0,
    )

    result = completion.choices[0].message.content
    try:
        return json.loads(result)
    except Exception:
        return {"raw_output": result}


@router.post("/create-docx")
async def create_docx(data: CreateDocRequest):
    buf = build_meeting_docx(data)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": "attachment; filename=BienBan.docx"},
    )