"""
Routes:
  POST /syll        → trích xuất lý lịch từ PDF / DOCX / ảnh
  POST /extract-img → OCR ảnh + LLM clean (trả text thô + cleaned)
"""
import os
import shutil
import tempfile

from fastapi import APIRouter, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
from PIL import Image

from app.config import POPPLER_PATH, llm
from app.models import ExtractImgResult
from app.services.syll_service import (
    extract_syll_from_docx, clean_result,
    pdf_to_word, text_to_docx, ocr_image_to_text,
    _SYLL_SECTIONS_SUFFIX,
)
from ocr.helpers.pdf_ocr_processor import PDFOCRProcessor

router = APIRouter()


@router.post("/syll")
async def extract_syll(file: UploadFile = File(...)):
    filename = file.filename.lower()
    if not filename.endswith((".pdf", ".docx", ".png", ".jpg", ".jpeg")):
        raise HTTPException(400, detail="Chỉ hỗ trợ file PDF, DOCX hoặc ảnh")

    suffix = os.path.splitext(filename)[1]

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        input_path = tmp.name

    docx_path = None
    try:
        if suffix in (".png", ".jpg", ".jpeg"):
            ocr_text = ocr_image_to_text(input_path)
            with tempfile.NamedTemporaryFile(delete=False, suffix=".docx") as td:
                docx_path = td.name
            text_to_docx(ocr_text, docx_path)

        elif suffix == ".pdf":
            with tempfile.NamedTemporaryFile(delete=False, suffix=".docx") as td:
                docx_path = td.name
            pdf_to_word(input_path, docx_path)

        else:
            docx_path = input_path

        result = extract_syll_from_docx(docx_path)
        result = clean_result(result)
        return JSONResponse(content=result)

    finally:
        for p in [input_path, docx_path]:
            if p and os.path.exists(p):
                try:
                    os.unlink(p)
                except Exception:
                    pass


@router.post("/extract-img", response_model=ExtractImgResult)
async def extract_img(file: UploadFile = File(...)):
    filename = file.filename.lower()
    if not filename.endswith((".png", ".jpg", ".jpeg")):
        raise HTTPException(400, detail="Route /extract-img chỉ hỗ trợ .png, .jpg, .jpeg")

    with tempfile.NamedTemporaryFile(delete=False, suffix=".img") as tmp:
        shutil.copyfileobj(file.file, tmp)
        temp_path = tmp.name

    try:
        image = Image.open(temp_path).convert("RGB")
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as pdf_tmp:
            image.save(pdf_tmp.name, "PDF")
            pdf_path = pdf_tmp.name

        ocr_processor = PDFOCRProcessor(
            pdf_path=pdf_path,
            poppler_path=POPPLER_PATH,
            lang="vi",
            use_angle_cls=False,
            show_log=False,
        )
        ocr_results  = ocr_processor.run()
        raw_ocr_text = ""
        for _, regions in enumerate(ocr_results.get("per_page", []), 1):
            page_text = "\n".join(r.text.strip() for r in regions if r.text.strip())
            if page_text:
                raw_ocr_text += page_text

        try:
            os.unlink(pdf_path)
        except Exception:
            pass

        if not raw_ocr_text.strip():
            raise Exception("OCR không trích xuất được text nào từ ảnh")

        clean_prompt = f"""
Bạn là chuyên gia chỉnh sửa văn bản OCR tiếng Việt.

Văn bản OCR thô từ mẫu lý lịch — có thể có lỗi OCR, ký tự lạ, xuống dòng sai, thiếu dấu.

Nhiệm vụ:
1. Sửa lỗi, không lược bỏ nội dung
2. Loại bỏ ký tự xuống dòng \\n
3. Thêm dấu câu tiếng Việt
4. Không thêm câu giải thích

Định dạng kết quả đúng theo 14 mục:
01. Họ và tên đang dùng:
02. Nam, Nữ:
03. Họ và tên khai sinh:
04. Các bí danh:
05. Sinh ngày
06. Nơi sinh:
07. Quê quán:
08. Nơi ở hiện nay
09. Dân tộc:
10. Tôn giáo:
11. Nghề nghiệp bản thân hiện nay:
12. Trình độ hiện nay:
13. Ngày và nơi vào Đoàn TNCSHCM:
14. Đối với người xin được kết nạp lại vào Đảng:

Văn bản OCR thô:
\"\"\"{raw_ocr_text}\"\"\"

Văn bản đã làm sạch:
"""
        try:
            response     = llm.invoke(clean_prompt)
            cleaned_text = response.content.strip()
        except Exception as e:
            cleaned_text = raw_ocr_text
            print(f"LLM clean error: {e}")

        return {
            "text":         raw_ocr_text.strip(),
            "cleaned_text": cleaned_text + _SYLL_SECTIONS_SUFFIX,
            "status":       "success",
            "error":        None,
        }

    except Exception as e:
        return {"text": "", "cleaned_text": "", "status": "error", "error": str(e)}

    finally:
        try:
            os.unlink(temp_path)
        except Exception:
            pass