"""
Xử lý LLM: tạo prompt theo chunk, gọi LLM, merge kết quả.
"""
import json
from app.config import llm


def _build_chunk_prompt(chunk: str) -> str:
    return f"""
Bạn là trợ lý phân tích tài liệu tiếng Việt.

Nhiệm vụ:
1. Nếu trong đoạn này có nhắc đến deadline/hạn chót → trích ra chính xác.
   - Format về dạng: "ngày dd tháng mm năm yyyy"
   - Nếu không có → trả "null"
   - Không suy đoán, chỉ lấy thông tin có trong đoạn
2. Tóm tắt nội dung đoạn này ngắn gọn, mạch lạc.
    - Giữ lại các thông tin quan trọng: mục đích văn bản, hoạt động chính, thời gian, địa điểm, đối tượng tham gia (nếu có).
    - Không thêm thông tin ngoài văn bản.

Trả về JSON:
{{
    "deadline": "... hoặc null",
    "summary": "..."
}}

Đoạn văn:
\"\"\"{chunk}\"\"\"
"""


def process_chunks_with_llm(chunks: list) -> list:
    results = []
    for chunk in chunks:
        try:
            resp = llm.invoke(_build_chunk_prompt(chunk))
            content = resp.content.strip()
            try:
                data = json.loads(content)
            except Exception:
                data = {"deadline": "null", "summary": content}
            results.append(data)
        except Exception:
            results.append({"deadline": "null", "summary": ""})
    return results


def merge_chunk_results(results: list) -> dict:
    final_deadline = None
    summaries = []

    for r in results:
        dl = r.get("deadline")
        if dl and dl.lower() != "null" and not final_deadline:
            final_deadline = dl
        summaries.append(r.get("summary", "").strip())

    return {
        "deadline": final_deadline or "null",
        "summary": ". ".join(s for s in summaries if s).strip(),
    }