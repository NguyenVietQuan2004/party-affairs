"""
Route POST /extract
Nhận file PDF / DOCX / TXT / MD / ảnh → trả markdown + deadline + summary.
"""
import os
import shutil
import tempfile

from fastapi import APIRouter, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
from PIL import Image

from app.services.pdf_service import process_pdf_to_markdown
from app.services.docx_service import extract_text_from_docx
from app.services.llm_service import process_chunks_with_llm, merge_chunk_results
from app.services.utils import chunk_text

router = APIRouter()

SUPPORTED = (".pdf", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg")


@router.post("/extract")
async def extract_document(file: UploadFile = File(...)):
    filename = file.filename.lower()

    if not any(filename.endswith(ext) for ext in SUPPORTED):
        raise HTTPException(400, detail="Chỉ hỗ trợ .pdf, .docx, .txt, .md, .png, .jpg")

    suffix = (
        ".pdf"  if filename.endswith(".pdf")  else
        ".docx" if filename.endswith(".docx") else
        ".txt"  if filename.endswith((".txt", ".md")) else
        ".img"
    )

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
        temp_path = tmp.name

    try:
        pages = tables = figures = None

        if filename.endswith(".pdf"):
            result         = process_pdf_to_markdown(temp_path)
            text_to_process = result["clean_text_for_llm"]
            md_content     = result["markdown"]
            pages, tables, figures = (
                result["pages_processed"], result["tables_found"], result["figures_found"]
            )

        elif filename.endswith((".png", ".jpg", ".jpeg")):
            image = Image.open(temp_path).convert("RGB")
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as pdf_tmp:
                image.save(pdf_tmp.name, "PDF")
                pdf_path = pdf_tmp.name
            result         = process_pdf_to_markdown(pdf_path)
            text_to_process = result["clean_text_for_llm"]
            md_content     = result["markdown"]
            pages, tables, figures = (
                result["pages_processed"], result["tables_found"], result["figures_found"]
            )
            os.unlink(pdf_path)

        elif filename.endswith(".docx"):
            text_to_process = extract_text_from_docx(temp_path)
            md_content      = f"# Nội dung trích xuất từ DOCX\n\n```\n{text_to_process}\n```"

        else:  # txt / md
            with open(temp_path, encoding="utf-8") as f:
                text_to_process = f.read().strip()
            md_content = text_to_process

        chunks       = chunk_text(text_to_process)
        chunk_results = process_chunks_with_llm(chunks)
        final        = merge_chunk_results(chunk_results)

        return JSONResponse(content={
            "markdown":       md_content,
            "deadline":       final["deadline"],
            "summary":        final["summary"],
            "status":         "success",
            "pages_processed": pages,
            "tables_found":   tables,
            "figures_found":  figures,
        })

    except Exception as e:
        return JSONResponse(status_code=500, content={
            "markdown": None, "deadline": "null", "summary": "",
            "status": "error", "error": str(e),
            "pages_processed": None, "tables_found": None, "figures_found": None,
        })

    finally:
        try:
            os.unlink(temp_path)
        except Exception:
            pass