
from fastapi import FastAPI, HTTPException, Query
import tempfile
import shutil
from typing import Optional
from groq import Groq
import os
import json
from datetime import datetime
from docx.enum.text import WD_LINE_SPACING
from collections import defaultdict
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
from ai.ocr.helpers.vlm_analyzer import VLMAnalyzer  
from ai.ocr.helpers.layout_region_cropper import LayoutRegionCropper
from ai.ocr.helpers.pdf_ocr_processor import PDFOCRProcessor
from pdf2image import convert_from_path
from ai.ocr.helpers.pdf_layout_processor import PDFLayoutProcessor
from ocr.helpers.reading_order import LayoutReaderOrdering
from fastapi.middleware.cors import CORSMiddleware
from langchain_groq import ChatGroq
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List
from io import BytesIO
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from dotenv import load_dotenv
# trich xuat

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
import tempfile
import os

# ====================== THƯ VIỆN MỚI ======================
from pdf2docx import Converter
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
import re
# ────────────────────────────────────────────────
# Import phần LLM + python-docx
# ────────────────────────────────────────────────


# ────────────────────────────────────────────────
# CONFIG
# ────────────────────────────────────────────────
load_dotenv()

POPPLER_PATH = r"C:\Users\ADMIN\Downloads\Release-25.12.0-0\poppler-25.12.0\Library\bin"
DPI = 200
MIN_CONFIDENCE = 0.40
DEFAULT_PADDING = 15
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
VLM_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"
FINAL_LLM_MODEL = "llama-3.3-70b-versatile"

llm = ChatGroq(
    model=FINAL_LLM_MODEL,
    temperature=0.0,
    groq_api_key=GROQ_API_KEY
)

app = FastAPI(
    title="PDF / DOCX / Text → Markdown + Deadline + Summary API",
    description="Hỗ trợ PDF (OCR + layout), DOCX (text extract), TXT/MD → tóm tắt + deadline",
    version="0.3.0"
)

# Nạp file .env

# Lấy biến ORIGINS
origins_env = os.getenv("ORIGINS", "")  # mặc định là rỗng nếu không có
origins = [origin.strip() for origin in origins_env.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,  # Hoặc ["*"] để tạm cho tất cả origin
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
class ExtractionResult(BaseModel):
    markdown: Optional[str] = None
    deadline: str
    summary: str
    status: str
    pages_processed: Optional[int] = None
    tables_found: Optional[int] = None
    figures_found: Optional[int] = None
    error: Optional[str] = None

# ────────────────────────────────────────────────
# Hàm hỗ trợ (giữ nguyên)
# ────────────────────────────────────────────────

def format_ordered_text(ordered_text): 
    return "\n".join(item['text'].strip() for item in ordered_text if item['text'].strip())

def table_to_markdown(table_data):
    if not table_data or "column_headers" not in table_data:
        return "[Bảng không hợp lệ]\n"
    headers = table_data.get("column_headers", [])
    rows = table_data.get("rows", [])
    if not headers:
        return "[Không có header]\n"
    
    md = "| " + " | ".join(str(h) for h in headers) + " |\n"
    md += "| " + ("--- | " * len(headers)) + "\n"
    for row in rows:
        values = [str(row.get("row_label", ""))] if row.get("row_label") else []
        values += [str(v) if v is not None else "-" for v in row.get("values", [])]
        while len(values) < len(headers):
            values.append("-")
        md += "| " + " | ".join(values) + " |\n"
    return md

# def overlaps(box1, box2):
#     x1, y1, x2, y2 = box1
#     bx1, by1, bx2, by2 = box2
#     return not (x2 < bx1 or x1 > bx2 or y2 < by1 or y1 > by2)

def filter_non_table_text(ordered_text_all, regions_per_page, table_keys, figure_keys, page_num=None):
    filtered = []
    table_bboxes = []
    figure_bboxes = []

    # Thu thập bbox của table và figure cùng trang nếu page_num được truyền
    for p_num, regions in regions_per_page.items():
        if page_num is not None and p_num != page_num:
            continue
        for region in regions:
            key = f"page{p_num}_region{region.region_id}"
            if key in table_keys:
                x1, y1, x2, y2 = region.bbox
                table_bboxes.append((x1, y1, x2, y2))
            elif key in figure_keys:
                x1, y1, x2, y2 = region.bbox
                figure_bboxes.append((x1, y1, x2, y2))

    def overlaps(box1, box2):
        x1, y1, x2, y2 = box1
        bx1, by1, bx2, by2 = box2
        return not (x2 < bx1 or x1 > bx2 or y2 < by1 or y1 > by2)

    for item in ordered_text_all:
        if page_num is not None and item.get('page') != page_num:
            continue
        item_bbox = item['bbox']
        if not any(overlaps(item_bbox, b) for b in table_bboxes + figure_bboxes):
            filtered.append(item)

    print(f"Lọc bỏ {len(ordered_text_all) - len(filtered)} dòng text thuộc table/figure")
    return filtered



def chunk_text(text, chunk_size=5000, overlap=300):
    lines = text.split("\n")
    chunks, curr_chunk, curr_len = [], [], 0
    for line in lines:
        curr_chunk.append(line)
        curr_len += len(line)
        if curr_len >= chunk_size:
            chunks.append("\n".join(curr_chunk))
            curr_chunk = curr_chunk[- (overlap // max(1, len(line))):] if overlap > 0 else []
            curr_len = sum(len(l) for l in curr_chunk)
    if curr_chunk:
        chunks.append("\n".join(curr_chunk))
    return chunks

def build_chunk_prompt(chunk_text: str) -> str:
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
\"\"\"{chunk_text}\"\"\"
"""

def process_chunks_with_llm(chunks):
    results = []
    for chunk in chunks:
        try:
            resp = llm.invoke(build_chunk_prompt(chunk))
            content = resp.content.strip()
            try:
                data = json.loads(content)
            except:
                data = {"deadline": "null", "summary": content}
            results.append(data)
        except:
            results.append({"deadline": "null", "summary": ""})
    return results

def merge_chunk_results(results):
    final_deadline = None
    summaries = []
    for r in results:
        dl = r.get("deadline")
        if dl and dl.lower() != "null" and not final_deadline:
            final_deadline = dl
        summaries.append(r.get("summary", "").strip())
    return {
        "deadline": final_deadline or "null",
        "summary": ". ".join(s for s in summaries if s).strip()
    }

# ────────────────────────────────────────────────
# Hàm xử lý PDF (giữ nguyên logic cũ)
# ────────────────────────────────────────────────

def process_pdf_to_markdown(pdf_path: str) -> dict:
    ocr_processor = PDFOCRProcessor(
        pdf_path=pdf_path,
        poppler_path=POPPLER_PATH,
        lang="en",  # đổi "vie" nếu cần OCR tiếng Việt
        use_angle_cls=False,
        show_log=False
    )
    ocr_results = ocr_processor.run()
    print(ocr_results,'ocr_results')
    layout_reader = LayoutReaderOrdering()
    ordered_text_all = []
    pages = convert_from_path(pdf_path, dpi=DPI, poppler_path=POPPLER_PATH)

    for page_num, page_regions in enumerate(ocr_results["per_page"], 1):
        if not page_regions:
            continue
        reading_order = layout_reader.get_reading_order(page_regions)
        ordered_text = layout_reader.get_ordered_text(page_regions, reading_order)
        for item in ordered_text:
            item['page'] = page_num
        ordered_text_all.extend(ordered_text)
    print(ordered_text_all,'ordered_text_all')

    layout_processor = PDFLayoutProcessor(
        pdf_path=pdf_path,
        poppler_path=POPPLER_PATH,
        model_name="PP-DocLayout-L",
        dpi=DPI,
        min_confidence=MIN_CONFIDENCE
    )
    layout_processor.run()
    regions_per_page = {page: data['regions'] for page, data in layout_processor.all_layout_results.items()}
    print(layout_processor.all_layout_results,'layout_processorall_layout_results')

    cropper = LayoutRegionCropper(
        pdf_path=pdf_path,
        poppler_path=POPPLER_PATH,
        layout_regions_per_page=regions_per_page,
        dpi=DPI,
        default_padding=DEFAULT_PADDING
    )

    analyzer = VLMAnalyzer(
        model_name=VLM_MODEL,
        temperature=0.0,
        groq_api_key=GROQ_API_KEY
    )

    all_cropped = {}
    global_offset = 0

    for page in sorted(regions_per_page.keys()):
        cropper.process_page(page, padding=DEFAULT_PADDING)
        page_cropped = cropper.get_cropped_dict(page)
        
        normalized = {}
        for k, v in page_cropped.items():
            try:
                rid_int = int(k)           # thử convert
                normalized[rid_int] = v
            except (ValueError, TypeError):
                print(f"[SKIP] Bỏ qua key không convert được sang int: {k!r} (trang {page})")
                # Không thêm vào normalized nếu không phải rid số
                # hoặc: normalized[k] = v   # nếu bạn muốn giữ key lạ

        for rid, data in normalized.items():
            try:
                rid_int = int(rid)         # đảm bảo rid là số
                global_rid = global_offset + rid_int
                all_cropped[global_rid] = data.copy()
                all_cropped[global_rid]['page'] = page
                all_cropped[global_rid]['original_type'] = data.get('type', 'unknown')
            except (ValueError, TypeError):
                print(f"[SKIP] Bỏ qua rid không phải số: {rid!r} (trang {page})")

        global_offset += 1000

    analyzer.set_cropped_regions(all_cropped)

    extracted_data = {"text": "", "tables": {}, "figures": {}, "pages": {}}
    global_offset = 0

    for page_num, regions in regions_per_page.items():
        page_info = {"tables": [], "figures": []}
        extracted_data["pages"][page_num] = page_info

        for region in regions:
            rid = region.region_id
            rtype = region.region_type.lower()
            if rtype not in ["table", "chart", "figure", "image", "text_block", "logo", "stamp"]:
                continue

            try:
                global_rid = global_offset + rid
                raw = analyzer.auto_analyze(global_rid)
                parsed = analyzer.parse_json_safe(raw)
                key = f"page{page_num}_region{rid}"

                if rtype == "table":
                    extracted_data["tables"][key] = {
                        "page": page_num, "type": rtype, "conf": round(region.confidence, 3), "data": parsed
                    }
                    page_info["tables"].append(rid)
                else:
                    extracted_data["figures"][key] = {
                        "page": page_num, "type": rtype, "conf": round(region.confidence, 3), "data": parsed
                    }
                    page_info["figures"].append(rid)
            except:
                pass
        global_offset += 1000

    table_keys = list(extracted_data["tables"].keys())
    figure_keys = list(extracted_data["figures"].keys())
    filtered_text_all = []
    for page_num in sorted(regions_per_page):
        page_filtered = filter_non_table_text(ordered_text_all, regions_per_page, table_keys, figure_keys,page_num)
        filtered_text_all.extend(page_filtered)

    clean_text = format_ordered_text(filtered_text_all)
    extracted_data["text"] = clean_text

    # Build Markdown (giữ nguyên format)
    md_lines = ["# Nội dung trích xuất từ PDF\n", "## Văn bản chính\n", "```\n" + clean_text + "\n```\n"]

    if extracted_data["tables"]:
        md_lines.append("## Các bảng\n")
        for k, tbl in extracted_data["tables"].items():
            md_lines.extend([
                f"### Bảng {k} (trang {tbl.get('page','?')}, conf {tbl.get('conf','?')})\n",
                table_to_markdown(tbl.get("data", {})),
                "\n"
            ])

    if extracted_data["figures"]:
        md_lines.append("## Hình ảnh / Logo / Dấu / Chữ ký\n")
        for k, fig in extracted_data["figures"].items():
            d = fig.get("data", {})
            line = f"- **{k}** (trang {fig.get('page','?')}, type: {fig.get('type','?')}, conf {fig.get('conf','?')}): "
            if "error" in d:
                line += f"[Lỗi] {d['error']}"
            else:
                line += f"**Mô tả**: {d.get('description', 'Không mô tả')}"
                txt = d.get("extracted_text", "")[:400]
                if txt.strip():
                    line += f"  **Văn bản**: {txt}{'...' if len(d.get('extracted_text','')) > 400 else ''}"
            md_lines.extend([line, ""])

    markdown = "\n".join(md_lines)

    return {
        "markdown": markdown,
        "clean_text_for_llm": clean_text,
        "pages_processed": len(regions_per_page),
        "tables_found": len(extracted_data["tables"]),
        "figures_found": len(extracted_data["figures"])
    }

# ────────────────────────────────────────────────
# Hàm mới: Xử lý DOCX → trích text sạch (giữ cấu trúc cơ bản)
# ────────────────────────────────────────────────

def extract_text_from_docx(docx_path: str) -> str:
    doc = Document(docx_path)
    full_text = []

    # Trích đoạn văn bản (paragraphs)
    for para in doc.paragraphs:
        if para.text.strip():
            full_text.append(para.text.strip())

    # Trích text từ bảng (nếu có)
    for table in doc.tables:
        for row in table.rows:
            row_text = []
            for cell in row.cells:
                cell_text = cell.text.strip().replace('\n', ' ').replace('\r', ' ')
                if cell_text:
                    row_text.append(cell_text)
            if row_text:
                full_text.append(" | ".join(row_text))

    return "\n\n".join(full_text)



from PIL import Image
@app.post("/extract", response_model=ExtractionResult)
async def extract_document(file: UploadFile = File(...)):
    filename = file.filename.lower()

    supported = (".pdf", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg")

    if not any(filename.endswith(ext) for ext in supported):
        raise HTTPException(400, detail="Chỉ hỗ trợ .pdf, .docx, .txt, .md, .png, .jpg")

    # xác định suffix
    if filename.endswith(".pdf"):
        suffix = ".pdf"
    elif filename.endswith(".docx"):
        suffix = ".docx"
    elif filename.endswith(".txt") or filename.endswith(".md"):
        suffix = ".txt"
    else:
        suffix = ".img"

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
        temp_path = tmp.name

    try:

        # =========================
        # PDF
        # =========================
        if filename.endswith(".pdf"):
            pdf_result = process_pdf_to_markdown(temp_path)

            text_to_process = pdf_result["clean_text_for_llm"]
            md_content = pdf_result["markdown"]
            pages = pdf_result["pages_processed"]
            tables = pdf_result["tables_found"]
            figures = pdf_result["figures_found"]

        # =========================
        # IMAGE → convert to PDF
        # =========================
        elif filename.endswith((".png", ".jpg", ".jpeg")):

            image = Image.open(temp_path).convert("RGB")

            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as pdf_tmp:
                image.save(pdf_tmp.name, "PDF")
                pdf_path = pdf_tmp.name

            pdf_result = process_pdf_to_markdown(pdf_path)

            text_to_process = pdf_result["clean_text_for_llm"]
            md_content = pdf_result["markdown"]
            pages = pdf_result["pages_processed"]
            tables = pdf_result["tables_found"]
            figures = pdf_result["figures_found"]

            os.unlink(pdf_path)

        # =========================
        # DOCX
        # =========================
        elif filename.endswith(".docx"):

            text_to_process = extract_text_from_docx(temp_path)

            md_content = f"# Nội dung trích xuất từ DOCX\n\n```\n{text_to_process}\n```"

            pages = tables = figures = None

        # =========================
        # TXT / MD
        # =========================
        else:

            with open(temp_path, encoding="utf-8") as f:
                text_to_process = f.read().strip()

            md_content = text_to_process
            pages = tables = figures = None


        # =========================
        # LLM xử lý
        # =========================

        chunks = chunk_text(text_to_process)
        chunk_results = process_chunks_with_llm(chunks)
        final = merge_chunk_results(chunk_results)

        return JSONResponse(content={
            "markdown": md_content,
            "deadline": final["deadline"],
            "summary": final["summary"],
            "status": "success",
            "pages_processed": pages,
            "tables_found": tables,
            "figures_found": figures,
        })

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "markdown": None,
                "deadline": "null",
                "summary": "",
                "status": "error",
                "error": str(e),
                "pages_processed": None,
                "tables_found": None,
                "figures_found": None,
            }
        )

    finally:
        try:
            os.unlink(temp_path)
        except:
            pass






# set API KEY
client = Groq(api_key=(os.getenv("GROQ_API_KEY")))

class RequestData(BaseModel):
    fullString: str
    structure: str 


@app.post("/classify-meeting")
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

    completion = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {"role": "system", "content": "Bạn là chuyên gia xử lý văn bản hành chính."},
            {"role": "user", "content": prompt}
        ],
        temperature=0
    )

    result = completion.choices[0].message.content

    try:
        return json.loads(result)
    except:
        return {"raw_output": result}
        # meta-llama/llama-4-scout-17b-16e-instruct




















class HeadingItem(BaseModel):
    id: str
    title: str
    type: str
    level: int

class ClassifiedItem(BaseModel):
    text: str
    heading: HeadingItem

class CreateDocRequest(BaseModel):
    coQuanChuQuan: str
    coQuanToChuc: str
    so: str
    tenCuocHop: str
    thoiGianBatDau: str
    diaDiem: str
    thanhPhanThamDu: str
    chuTri: str
    thuKy: str
    ketThucNgayGio: str
    classified: List[ClassifiedItem]

@app.post("/create-docx")
async def create_docx(data: CreateDocRequest):
    doc = Document()

    # Lề chuẩn hành chính
    section = doc.sections[0]
    section.top_margin = Cm(2)
    section.bottom_margin = Cm(2)
    section.left_margin = Cm(3)
    section.right_margin = Cm(1.5)

    style = doc.styles['Normal']
    font = style.font
    font.name = 'Times New Roman'
    font.size = Pt(12)
    doc.styles['Normal']._element.rPr.rFonts.set(qn('w:eastAsia'), 'Times New Roman')

    # HEADER TABLE 2 CỘT
    # HEADER TABLE 2 CỘT - chỉ chứa tên cơ quan + quốc hiệu + gạch chân
    header_table = doc.add_table(rows=1, cols=2)
    header_table.autofit = False

    left_cell = header_table.cell(0, 0)
    right_cell = header_table.cell(0, 1)

    # Set chiều rộng cột (tổng ≈ 15 cm để vừa lề)
    left_cell.width = Cm(6)   # 4 phần
    right_cell.width = Cm(10)  # 6 phần

    # Bên trái: Tên cơ quan chủ quản + cơ quan tổ chức + gạch chân ngắn dưới cơ quan tổ chức
    p_left = left_cell.paragraphs[0]
    p_left.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run1 = p_left.add_run(f"{data.coQuanChuQuan.upper()}\n")
    # run1.bold = True

    run2 = p_left.add_run(data.coQuanToChuc.upper())
    run2.bold = True

    # Bên phải: Quốc hiệu + khẩu hiệu + gạch chân ngắn
    p_right = right_cell.paragraphs[0]
    p_right.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run_qh = p_right.add_run("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\n")
    run_qh.bold = True

    run_kh = p_right.add_run("Độc lập – Tự do – Hạnh phúc")
    run_kh.bold = True

    # Tạo table 1 hàng 1 cột cho Số + Ngày
    header_table = doc.add_table(rows=1, cols=2)
    header_table.autofit = False

    left_cell = header_table.cell(0, 0)
    right_cell = header_table.cell(0, 1)

    # Set chiều rộng cột (tổng ≈ 15 cm để vừa lề)
    left_cell.width = Cm(6)   # 4 phần
    right_cell.width = Cm(10)  # 6 phần

    # Bên trái: Tên cơ quan chủ quản + cơ quan tổ chức + gạch chân ngắn dưới cơ quan tổ chức
    p_left = left_cell.paragraphs[0]
    p_left.alignment = WD_ALIGN_PARAGRAPH.LEFT

    p_left.add_run(f"Số: {data.so}")

    p_right = right_cell.paragraphs[0]
    p_right.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    # Lấy ngày hiện tại
    now = datetime.now()

    # Format kiểu "ngày 13 tháng 3 năm 2026"
    ngay_thang_nam = f"... ....... ,ngày {now.day} tháng {now.month} năm {now.year}"

    # Thêm vào doc
    run_ngay = p_right.add_run(f"{ngay_thang_nam}")
    run_ngay.italic = True
    doc.add_paragraph()

    # TIÊU ĐỀ BIÊN BẢN
    p_bb = doc.add_paragraph("BIÊN BẢN")
    p_bb.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_bb.runs[0].bold = True
    p_bb.runs[0].font.size = Pt(14)

    p_ten = doc.add_paragraph(data.tenCuocHop.upper())
    p_ten.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_ten.runs[0].bold = True


    # PHẦN THÔNG TIN (sát mẫu: label + giá trị, không chấm lửng dài)
    doc.add_paragraph(f"Thời gian bắt đầu: {data.thoiGianBatDau}")
    doc.add_paragraph(f"Địa điểm: {data.diaDiem}")
    doc.add_paragraph(f"Thành phần tham dự: {data.thanhPhanThamDu}")
    doc.add_paragraph(f"Chủ trì (chủ tọa): {data.chuTri}")
    doc.add_paragraph(f"Thư ký (người ghi biên bản): {data.thuKy}")

    doc.add_paragraph("Nội dung (theo diễn biến cuộc họp/hội nghị/hội thảo):")


    # Hàm parse id "2.9" -> [2,9] để sort đúng số học
    def parse_id(id_str):
        return [int(x) for x in id_str.split(".")]

    # Step 1: sắp xếp tất cả item theo id tăng dần
    sorted_items = sorted(data.classified, key=lambda x: parse_id(x.heading.id))

    # Step 2: gom text theo heading, vẫn giữ thứ tự id
    grouped = defaultdict(list)
    for item in sorted_items:
        key = (item.heading.level, item.heading.title)
        grouped[key].append(item.text.strip())

    # Step 3: khởi tạo counters cho số thứ tự phân cấp
    level_counters = {}

    # Step 4: duyệt sorted_items để in theo thứ tự id
    used_keys = set()  # để không lặp heading
    for item in sorted_items:
        level = item.heading.level
        title = item.heading.title
        # type = item.heading.type
        key = (level, title)

        if key in used_keys:
            # chỉ in text tiếp theo, không in heading nữa
            t = item.text.strip()
            if t:
                t = t[0].upper() + t[1:]
            p_text = doc.add_paragraph(t)
            p_text.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p_text.runs[0].font.size = Pt(12)
            continue

        used_keys.add(key)

        # cập nhật counters
        if level not in level_counters:
            level_counters[level] = 0
        level_counters[level] += 1
        # reset các level con
        for l in range(level + 1, max(level_counters.keys()) + 1):
            level_counters[l] = 0

        numbering = ".".join(str(level_counters[l]) for l in range(1, level + 1) if l in level_counters)

        # in heading
        p_h = doc.add_paragraph(f"{numbering}. {title}")
        p_h.runs[0].bold = True
        p_h.runs[0].font.size = Pt(13 if level == 1 else 12)
        p_h.alignment = WD_ALIGN_PARAGRAPH.LEFT

        # in tất cả text cùng heading
        for t in grouped[key]:
            if t:
                t = t[0].upper() + t[1:]
            p_text = doc.add_paragraph(t)
            p_text.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p_text.runs[0].font.size = Pt(12)
    # KẾT THÚC
    doc.add_paragraph(f"Cuộc họp (hội nghị, hội thảo) kết thúc vào {data.ketThucNgayGio}.")

    doc.add_paragraph()

        # ===== Bảng ký tên =====
    sign_table = doc.add_table(rows=1, cols=2)
    sign_table.autofit = False

    # --- Bên trái: Thư ký ---
    left_sign = sign_table.cell(0, 0)
    p_left_sign = left_sign.paragraphs[0]
    p_left_sign.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run_left = p_left_sign.add_run("THƯ KÝ\n")   # viết hoa
    run_left.bold = True
    run_left.font.size = Pt(12)

    run_left2 = p_left_sign.add_run("(Chữ ký)\n\n")  # giữ chữ thường
    run_left2.font.size = Pt(12)
    run_left2.italic = True
    doc.add_paragraph()

    run_left3 = p_left_sign.add_run("HỌ VÀ TÊN\n")  # viết hoa
    run_left3.bold = True
    run_left3.font.size = Pt(12)

    # Tên người
    run_left_name = p_left_sign.add_run(data.thuKy.upper())
    run_left_name.font.size = Pt(12)
    run_left_name.bold = False  # tên người in thường đậm hay không tùy bạn

    # --- Bên phải: Chủ tọa ---
    right_sign = sign_table.cell(0, 1)
    p_right_sign = right_sign.paragraphs[0]
    p_right_sign.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run_right = p_right_sign.add_run("CHỦ TỌA\n")   # viết hoa
    run_right.bold = True
    run_right.font.size = Pt(12)

    run_right2 = p_right_sign.add_run("(Chữ ký, dấu nếu có)\n\n")  # giữ chữ thường
    run_right2.font.size = Pt(12)
    run_right2.italic = True

    doc.add_paragraph()

    run_right3 = p_right_sign.add_run("HỌ VÀ TÊN\n")  # viết hoa
    run_right3.bold = True
    run_right3.font.size = Pt(12)

    # Tên người
    run_right_name = p_right_sign.add_run(data.chuTri.upper())
    run_right_name.font.size = Pt(12)
    run_right_name.bold = False

    # NƠI NHẬN
    p_nr = doc.add_paragraph("Nơi nhận:")
    p_nr.runs[0].bold = True
    doc.add_paragraph("...")


    for para in doc.paragraphs:
        para.paragraph_format.space_before = Pt(6)
        para.paragraph_format.space_after = Pt(6)
        para.paragraph_format.line_spacing = 1.2
        para.paragraph_format.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    # Xuất file
    f = BytesIO()
    doc.save(f)
    f.seek(0)

    return StreamingResponse(
        f,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": "attachment; filename=BienBan.docx"}
    )



class ReportData(BaseModel):
    code_id: str
    so: int
    type_id:str
    danh_sach_de_muc: Optional[str] = None

@app.post("/api/reports/codes/template")
async def get_report_template(data:ReportData):
    try:

        # report_code = code_id.strip() if code_id else "XX/XX"
        # report_type = type_id.strip().upper() if type_id else "BIÊN BẢN"

        # full_so = f"{so}/{report_code}"   # Ví dụ: 5/01/BC-UBND
        report_code = data.code_id.strip() if data.code_id else "XX/XX"
        report_type = data.type_id.strip().upper() if data.type_id else "BIÊN BẢN"
        print(data)
        full_so = f"{data.so}/{report_code}"

        co_quan_chu_quan = "ĐẢNG BỘ TRƯỜNG CNTT&TT"
        co_quan_to_chuc   = "CHI BỘ xỌC MÁY TÍNH"


        doc = Document()

        # Lề + Font
        section = doc.sections[0]
        section.top_margin = Cm(2)
        section.bottom_margin = Cm(2)
        section.left_margin = Cm(3)
        section.right_margin = Cm(1.5)

        style = doc.styles['Normal']
        font = style.font
        font.name = 'Cambria'
        font.size = Pt(13)
        doc.styles['Normal']._element.rPr.rFonts.set(qn('w:eastAsia'), 'Times New Roman')

        # Header bảng
        header_table = doc.add_table(rows=1, cols=2)
        header_table.autofit = False
        left_cell = header_table.cell(0, 0)
        right_cell = header_table.cell(0, 1)
        left_cell.width = Cm(8)
        right_cell.width = Cm(8)

        p_left = left_cell.paragraphs[0]
        p_left.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_left.add_run(f"{co_quan_chu_quan.upper()}\n")
        run2 = p_left.add_run(co_quan_to_chuc.upper())
        run2.bold = True
        p_left.add_run(f"\n*")
        

        p_right = right_cell.paragraphs[0]
        p_right.alignment = WD_ALIGN_PARAGRAPH.CENTER
        # p_right.add_run("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\n").bold = True
        # p_right.add_run("Độc lập – Tự do – Hạnh phúc").bold = True
        # p_right.add_run("ĐẢNG CỘNG SẢN VIỆT NAM\n").bold = True
        run = p_right.add_run("ĐẢNG CỘNG SẢN VIỆT NAM")
        run.bold = True
        run.underline = True
        # p_right.add_run("Độc lập – Tự do – Hạnh phúc").bold = True

        # Số + Ngày
        num_table = doc.add_table(rows=1, cols=2)
        num_table.autofit = False
        left_n = num_table.cell(0, 0)
        right_n = num_table.cell(0, 1)
        left_n.width = Cm(6)
        right_n.width = Cm(10)

        left_n.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT
        left_n.paragraphs[0].add_run(f"Số: {full_so}")

        right_n.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
        now = datetime.now()
        ngay_str = f"... ....... ,ngày {now.day} tháng {now.month} năm {now.year}"
        right_n.paragraphs[0].add_run(ngay_str).italic = True

        doc.add_paragraph()
        for cell in [left_cell, right_cell]:
            # Xóa tất cả paragraph thừa (chỉ giữ lại 1 paragraph)
            while len(cell.paragraphs) > 1:
                last_para = cell.paragraphs[-1]
                # Chỉ xóa nếu paragraph đó rỗng hoặc chỉ chứa khoảng trắng
                if not last_para.text.strip() or last_para.text.strip() == "*":
                    cell._element.remove(last_para._element)
        # Tiêu đề
        title_p = doc.add_paragraph(report_type)
        title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        title_p.runs[0].bold = True

        doc.add_paragraph()
        if data.danh_sach_de_muc and data.danh_sach_de_muc.strip():
                # Tách theo dấu ; và loại bỏ khoảng trắng thừa
                raw_items = [item.strip() for item in data.danh_sach_de_muc.split(';') if item.strip()]
                
                for item in raw_items:
                    if not item:
                        continue
                        
                    # Kiểm tra xem có phải là đề mục lớn (có I., II., III... không)
                    # if item[0].isdigit() or item.startswith(('I.', 'II.', 'III.', 'IV.', 'V.', 'VI.')):
                        # Đề mục cấp 1 - In đậm, to hơn
                    p = doc.add_paragraph(item)
                    p.runs[0].bold = True
                    p.runs[0].font.size = Pt(13)
                    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                        
                    # else:
                    #     # Đề mục cấp 2 trở xuống - In bình thường, thụt vào một chút
                    #     p = doc.add_paragraph(item)
                    #     # p.paragraph_format.left_indent = Cm(0.5)   # thụt đầu dòng
                    #     p.runs[0].font.size = Pt(12)
                    doc.add_paragraph()
                    

        else:
                doc.add_paragraph("Nội dung chi tiết...").alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

        # Bảng 2 cột cho Nơi nhận và Chữ ký
        sign_table = doc.add_table(rows=1, cols=2)
        sign_table.autofit = False
        sign_table.columns[0].width = Cm(9)
        sign_table.columns[1].width = Cm(9)

        # Cột trái: Nơi nhận
        left_cell = sign_table.cell(0, 0)
        p_left = left_cell.paragraphs[0]
        p_left.alignment = WD_ALIGN_PARAGRAPH.LEFT

        run = p_left.add_run("Nơi nhận:")
        run.bold = True

        p_left.add_run("\n- VP Đảng ủy (để báo cáo);")
        p_left.add_run("\n- Lưu: Chi bộ.")

        # Cột phải: Chữ ký
        right_cell = sign_table.cell(0, 1)
        p_right = right_cell.paragraphs[0]
        p_right.alignment = WD_ALIGN_PARAGRAPH.CENTER

        p_right.add_run("T/M CHI BỘ\n").bold = True
        p_right.add_run("BÍ THƯ\n\n\n\n").bold = True   # tạo khoảng trống cho chữ ký
        p_right.add_run("Họ và tên").bold = True

        # Thêm khoảng cách sau footer nếu cần
        doc.add_paragraph() 


        f = BytesIO()
        doc.save(f)
        f.seek(0)

        filename = f"Template_{report_code.replace('/', '_')}_{now.year}.docx"

        return StreamingResponse(
            f,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))





































# ====================== PDF → WORD (DÙNG pdf2docx) ======================
def pdf_to_word(pdf_path: str, output_docx: str):
    """Chuyển PDF sang DOCX bằng pdf2docx - giữ thứ tự text và bảng tốt"""
    cv = Converter(pdf_path)
    cv.convert(output_docx, start=0, end=None)  # chuyển toàn bộ file
    cv.close()


# ====================== TRÍCH XUẤT LÝ LỊCH TỪ DOCX (GIỮ NGUYÊN HOÀN TOÀN) ======================
def extract_syll_from_docx(docx_path: str) -> dict:
    def clean_text(text):
        text = re.sub(r'[\r\n\xa0]+', ' ', text)
        text = re.sub(r'(\.{2,}|…+)', ' ', text)
        text = re.sub(r'\s+', ' ', text)
        return text.strip()

    def cut_form(content, patterns):
        for p in patterns:
            content = re.sub(p, '', content, flags=re.IGNORECASE)
        return clean_text(content)

    # =========================
    # 1. LOAD FILE WORD
    # =========================
    doc = Document(docx_path)

    # =========================
    # 2. ITERATE BLOCKS
    # =========================
    def iter_blocks(doc):
        for block in doc.element.body:
            if isinstance(block, CT_P):
                yield Paragraph(block, doc)
            elif isinstance(block, CT_Tbl):
                yield Table(block, doc)

    blocks = list(iter_blocks(doc))

    # =========================================================
    # PART A – NON TABLE
    # =========================================================
    full_text = []
    for block in blocks:
        if isinstance(block, Paragraph):
            if block.text.strip():
                full_text.append(block.text.strip())
        elif isinstance(block, Table):
            for row in block.rows:
                for cell in row.cells:
                    if cell.text.strip():
                        full_text.append(cell.text.strip())

    text = clean_text("\n".join(full_text))
    print(text)
    # =========================
    # HEADINGS
    # =========================
    headings = [
        r'01\. Họ và tên đang dùng:', r'02\. Nam, Nữ:', r'03\. Họ và tên khai sinh:',
        r'04\. Các bí danh:', r'05\. Sinh ngày', r'06\. Nơi sinh:', r'07\. Quê quán:',
        r'08\. Nơi ở hiện nay', r'09\. Dân tộc:', r'10\. Tôn giáo:',
        r'11\. Nghề nghiệp bản thân hiện nay:', r'12\. Trình độ hiện nay:',
        r'13\. Ngày và nơi vào Đoàn TNCSHCM:',
        r'14\. Đối với người xin được kết nạp lại vào Đảng:',
        r'15\. LỊCH SỬ BẢN THÂN', r'16\. NHỮNG CÔNG TÁC VÀ CHỨC VỤ ĐÃ QUA',
        r'17\. ĐẶC ĐIỂM LỊCH SỬ', r'18\. NHỮNG LỚP ĐÀO TẠO BỒI DƯỠNG ĐÃ QUA',
        r'19\. ĐI NƯỚC NGOÀI', r'20\. KHEN THƯỞNG', r'21\. KỶ LUẬT',
        r'22\. HOÀN CẢNH GIA ĐÌNH', r'23\. TỰ NHẬN XÉT',
        r'24\. CAM ĐOAN VÀ KÝ TÊN',
        r'25\. NHẬN XÉT CỦA CẤP UỶ, TỔ CHỨC ĐẢNG NƠI ĐẾN THẨM TRA LÝ LỊCH NGƯỜI VÀO ĐẢNG',
        r'26\. NHẬN XÉT CỦA CHI UỶ',
        r'27\. CHỨNG NHẬN CỦA CẤP UỶ CƠ SỞ',
    ]


    # =========================
    # FIND ALL HEADINGS
    # =========================
    found = []
    for idx, h in enumerate(headings, start=1):
        for m in re.finditer(h, text, re.IGNORECASE):
            found.append({
                "index": idx,
                "start": m.start(),
                "end": m.end(),
                "heading": m.group(0)
            })

    found.sort(key=lambda x: x["start"])

    sections = {}
    for i in range(len(found)):
        cur = found[i]
        start = cur["end"]
        end = found[i + 1]["start"] if i + 1 < len(found) else len(text)
        content = clean_text(text[start:end])
        sections[f"section_{cur['index']}"] = {
            "heading": cur["heading"],
            "content": content,
            "is_empty": not bool(content)
        }

    # =========================
    # SUB FIELD EXTRACTOR
    # =========================
    def extract_subfields(content, patterns):
        result = {}
        for key, pattern in patterns.items():
            m = re.search(pattern, content, re.IGNORECASE | re.DOTALL)
            value = m.group(1) if m else ""
            result[key] = clean_text(value)
        return result

    # SECTION 8
    if "section_8" in sections:
        sections["section_8"]["sub_fields"] = extract_subfields(
            sections["section_8"]["content"],
            {
                "permanent_address": r'Nơi thường trú:\s*(.*?)\s*(?:Nơi tạm trú:|$)',
                "temporary_address": r'Nơi tạm trú:\s*(.*)'
            }
        )

    if "section_12" in sections:
        sections["section_12"]["sub_fields"] = extract_subfields(
            sections["section_12"]["content"],
      {
    "general_education": r'Giáo dục phổ thông\s*(.*?)\s*(?:Giáo dục nghề nghiệp|$)',
    "vocational_education": r'Giáo dục nghề nghiệp\s*(.*?)\s*(?:Giáo.*đại học|$)',
    "higher_education": r'Giáo.*đại học.*?\s*(.*?)\s*(?:Chuyên môn|$)',
    "specialization": r'Chuyên môn, nghiệp vụ.*?\s*(.*?)\s*(?:Học hàm|$)',
    "academic_title": r'Học hàm\s*(.*?)\s*(?:Lý luận chính trị|$)',
    "political_theory": r'Lý luận chính trị\s*(.*?)\s*(?:Ngoại ngữ|$)',
    "foreign_language": r'Ngoại ngữ\s*(.*?)\s*(?:Tin học|$)',
    "it_skills": r'Tin học\s*(.*?)\s*(?:Tiếng dân tộc|$)',
    "ethnic_language": r'Tiếng dân tộc thiểu số.*?\s*(.*)'
}
        )

    # SECTION 14
    if "section_14" in sections:
        sections["section_14"]["sub_fields"] = extract_subfields(
            sections["section_14"]["content"],
            {
                "first_join": r'Ngày và nơi vào Đảng CSVN.*?:\s*(.*?)\s*(?:Ngày và nơi công nhận|$)',
                "official_recognition": r'Ngày và nơi công nhận chính thức.*?:\s*(.*?)\s*(?:Người giới thiệu|$)',
                "referrer_1": r'1\)\s*(.*?)\s*(?:2\)|$)',
                "referrer_2": r'2\)\s*(.*)'
            }
        )

    # SECTION 23, 24, 26, 27
    if "section_23" in sections:
        content = re.sub(r'^\(.*?\)\s*', '', sections["section_23"]["content"])
        sections["section_23"]["content"] = clean_text(content)
        sections["section_23"]["is_empty"] = not bool(sections["section_23"]["content"])

    if "section_24" in sections:
        sections["section_24"]["content"] = cut_form(
            sections["section_24"]["content"],
            [r',?\s*ngày\s*.*$', r'Ký\s*tên.*$']
        )
        sections["section_24"]["is_empty"] = not bool(sections["section_24"]["content"])

    if "section_26" in sections:
        sections["section_26"]["content"] = cut_form(
            sections["section_26"]["content"],
            [
                r'Ngày\s*.*$',
                r'T/M\s*.*$',
                r'Bí\s*thư.*$',
                r'Đây\s*là\s*chứng\s*nhận\s*của\s*cấp\s*uỷ\s*cơ\s*sở.*$'
            ]
        )
        sections["section_26"]["is_empty"] = not bool(sections["section_26"]["content"])

    if "section_27" in sections:
        content = re.sub(r'\?+', '', sections["section_27"]["content"])
        sections["section_27"]["content"] = cut_form(
            content,
            [r'Ngày\s*.*$', r'T/M\s*.*$']
        )
        sections["section_27"]["is_empty"] = not bool(sections["section_27"]["content"])

    # =========================================================
    # PART B – TABLE
    # =========================================================
    SECTION_RE = re.compile(r'^(\d{1,2})\.\s+')

    TABLE_SECTIONS = {
        16: ["from_to", "workplace", "position"],
        18: ["school", "major_form", "from_to", "certificate"],
        19: ["time", "purpose", "country"],
        20: ["time", "reason", "authority"],
        21: ["time", "reason", "authority"],
    }

    def parse_table(table, headers):
        rows = []
        for row in table.rows[1:]:
            cells = [clean_text(c.text) for c in row.cells]
            if all(not c for c in cells):
                continue
            rows.append({headers[i]: cells[i] if i < len(cells) else "" for i in range(len(headers))})
        return rows

    current_section = None
    for block in blocks:
        if isinstance(block, Paragraph):
            m = SECTION_RE.match(block.text.strip())
            if m:
                current_section = int(m.group(1))
        elif isinstance(block, Table):
            if current_section in TABLE_SECTIONS:
                key = f"section_{current_section}"
                rows = parse_table(block, TABLE_SECTIONS[current_section])
                sections.setdefault(key, {})["rows"] = rows
                sections[key]["is_empty"] = not bool(rows)
    # =========================
    # ENSURE 14 FIRST SECTIONS EXIST
    # =========================
    for i in range(1, 27):
        key = f"section_{i}"

        if key not in sections:
            sections[key] = {
                "heading": re.sub(r'\\', '', headings[i-1]),
                "content": "",
                "is_empty": True
            }

    sections = dict(
    sorted(
        sections.items(),
        key=lambda x: int(x[0].split("_")[1])
    )
)
    return sections
import re

def clean_field(text):
    if not text:
        return ""

    # bỏ newline
    text = text.replace("\n", " ")
    text = text.replace("\\n", " ")

    # bỏ dấu rác đầu chuỗi
    text = re.sub(r'^[\s:,\-\.]+', '', text)

    # bỏ dấu rác cuối chuỗi
    text = re.sub(r'[\s:,\-\.]+$', '', text)
    text = text.replace(" + ", " ")
    # chuẩn hóa khoảng trắng
    text = re.sub(r'\s+', ' ', text)

    return text.strip()

def clean_result(result):
    for sec in result.values():

        if "content" in sec:
            sec["content"] = clean_field(sec["content"])

        if "sub_fields" in sec:
            for k, v in sec["sub_fields"].items():
                sec["sub_fields"][k] = clean_field(v)

    return result


def ocr_image_to_text(image_path):

    # ================= OCR =================
    image = Image.open(image_path).convert("RGB")

    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as pdf_tmp:
        image.save(pdf_tmp.name, "PDF")
        pdf_path = pdf_tmp.name

    ocr_processor = PDFOCRProcessor(
        pdf_path=pdf_path,
        poppler_path=POPPLER_PATH,
        lang="vi",
        use_angle_cls=False,
        show_log=False
    )

    ocr_results = ocr_processor.run()

    raw_ocr_text = ""

    for page_num, regions in enumerate(ocr_results.get("per_page", []), 1):
        page_text = "\n".join(
            region.text.strip() for region in regions if region.text.strip()
        )
        if page_text:
            raw_ocr_text += page_text

    try:
        os.unlink(pdf_path)
    except:
        pass

    if not raw_ocr_text.strip():
        raise Exception("OCR không trích xuất được text")

    # ================= LLM CLEAN =================
    clean_prompt = f"""
Bạn là chuyên gia chỉnh sửa văn bản OCR tiếng Việt.

Dưới đây là văn bản OCR thô từ một mẫu lý lịch. Văn bản có thể chứa:
- lỗi OCR
- ký tự lạ
- xuống dòng sai
- thiếu dấu tiếng Việt
- khoảng trắng thừa

Nhiệm vụ:

1. Sửa lỗi OCR và chính tả nhưng không được làm mất nội dung
2. Loại bỏ ký tự xuống dòng
3. Chuẩn hóa dấu câu
4. Không thêm giải thích

Định dạng đúng theo 14 mục:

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

Văn bản OCR:
\"\"\"{raw_ocr_text}\"\"\"
"""

    try:
        response = llm.invoke(clean_prompt)
        cleaned_text = response.content.strip()

    except Exception as e:
        print("LLM clean error:", e)
        cleaned_text = raw_ocr_text

    # thêm các section còn lại
    cleaned_text += """
15. LỊCH SỬ BẢN THÂN
16. NHỮNG CÔNG TÁC VÀ CHỨC VỤ ĐÃ QUA
17. ĐẶC ĐIỂM LỊCH SỬ
18. NHỮNG LỚP ĐÀO TẠO BỒI DƯỠNG ĐÃ QUA
19. ĐI NƯỚC NGOÀI
20. KHEN THƯỞNG
21. KỶ LUẬT
22. HOÀN CẢNH GIA ĐÌNH
23. TỰ NHẬN XÉT
24. CAM ĐOAN VÀ KÝ TÊN
25. NHẬN XÉT CỦA CẤP UỶ
26. NHẬN XÉT CỦA CHI UỶ
27. CHỨNG NHẬN CỦA CẤP UỶ CƠ SỞ
"""

    return cleaned_text

def text_to_docx(text, output_path):
    doc = Document()

    for line in text.split("\n"):
        doc.add_paragraph(line)

    doc.save(output_path)


# ====================== FASTAPI ======================
@app.post("/syll")
async def extract_file(file: UploadFile = File(...)):
    # if not file.filename.lower().endswith(('.pdf', '.docx')):
    if not file.filename.lower().endswith(('.pdf', '.docx', '.png', '.jpg', '.jpeg')):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ file PDF hoặc DOCX")

    suffix = os.path.splitext(file.filename)[1].lower()

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        input_path = tmp.name

    docx_path = None
    try:

        # ===== IMAGE =====
        if suffix in [".png", ".jpg", ".jpeg"]:

            ocr_text = ocr_image_to_text(input_path)

            with tempfile.NamedTemporaryFile(delete=False, suffix='.docx') as tmp_docx:
                docx_path = tmp_docx.name

            text_to_docx(ocr_text, docx_path)


        # ===== PDF =====
        elif suffix == ".pdf":

            with tempfile.NamedTemporaryFile(delete=False, suffix='.docx') as tmp_docx:
                docx_path = tmp_docx.name

            pdf_to_word(input_path, docx_path)


        # ===== DOCX =====
        else:
            docx_path = input_path

        result = extract_syll_from_docx(docx_path)
        result = clean_result(result)
        return JSONResponse(content=result)

    finally:
        # Dọn dẹp file tạm
        for p in [input_path, docx_path]:
            if p and os.path.exists(p):
                try:
                    os.unlink(p)
                except:
                    pass







class ExtractImgResult(BaseModel):
    text: str
    cleaned_text: str
    status: str
    error: Optional[str] = None

@app.post("/extract-img", response_model=ExtractImgResult)
async def extract_img(file: UploadFile = File(...)):
    filename = file.filename.lower()
    
    if not filename.endswith((".png", ".jpg", ".jpeg")):
        raise HTTPException(400, detail="Route /extract-img chỉ hỗ trợ file ảnh: .png, .jpg, .jpeg")

    # Lưu tạm file ảnh
    with tempfile.NamedTemporaryFile(delete=False, suffix=".img") as tmp:
        shutil.copyfileobj(file.file, tmp)
        temp_path = tmp.name

    try:
        # ====================== BƯỚC 1: OCR ảnh trực tiếp ======================
        # Vì PDFOCRProcessor gốc thiết kế cho PDF, ta convert ảnh thành PDF 1 trang trước
        image = Image.open(temp_path).convert("RGB")
        
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as pdf_tmp:
            image.save(pdf_tmp.name, "PDF")
            pdf_path = pdf_tmp.name

        # Chạy OCR Processor
        ocr_processor = PDFOCRProcessor(
            pdf_path=pdf_path,
            poppler_path=POPPLER_PATH,
            lang="vi",          # dùng "vie" cho tiếng Việt tốt hơn
            use_angle_cls=False,
            show_log=False
        )
        
        ocr_results = ocr_processor.run()

        # Thu thập toàn bộ text từ tất cả các trang
        raw_ocr_text = ""
        for page_num, regions in enumerate(ocr_results.get("per_page", []), 1):
            page_text = "\n".join(region.text.strip() for region in regions if region.text.strip())
            if page_text:
                raw_ocr_text += f"{page_text}"

        # Xóa file PDF tạm
        try:
            os.unlink(pdf_path)
        except:
            pass

        if not raw_ocr_text.strip():
            raise Exception("OCR không trích xuất được text nào từ ảnh")

        clean_prompt = f"""
        Bạn là chuyên gia chỉnh sửa văn bản OCR tiếng Việt.

        Dưới đây là văn bản OCR thô từ một mẫu lý lịch. Văn bản có thể chứa:
        - lỗi OCR
        - ký tự lạ
        - xuống dòng sai
        - thiếu dấu tiếng Việt
        - khoảng trắng thừa

        Nhiệm vụ của bạn:

        1. Sửa lỗi OCR và lỗi chính tả, không được lược bỏ bớt nội dung
        2. Loại bỏ toàn bộ ký tự xuống dòng \\n
        3. Thêm dấu câu cho tiếng việt nội dung
        4. Không thêm các câu giải thích như: "Dưới đây là...", "Lưu ý:", v.v.

        Định dạng kết quả phải đúng theo 14 mục sau (giữ nguyên thứ tự):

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
        Yêu cầu định dạng:
        - Mỗi mục nằm trên một dòng
        - Không có ký tự \\n trong nội dung
        - Không thay đổi số thứ tự mục
        - Mục nào không có nội dung thì để trống

        Văn bản OCR thô:
        \"\"\"{raw_ocr_text}\"\"\"

        Văn bản đã làm sạch:
        """
        try:
            response = llm.invoke(clean_prompt)
            cleaned_text = response.content.strip()
        except Exception as e:
            cleaned_text = raw_ocr_text  # fallback nếu LLM lỗi
            print(f"LLM clean error: {e}")

        # ====================== Trả về kết quả ======================
        return {
            "text": raw_ocr_text.strip(),           # OCR thô
            "cleaned_text": cleaned_text + """15. LỊCH SỬ BẢN THÂN
        16. NHỮNG CÔNG TÁC VÀ CHỨC VỤ ĐÃ QUA
        17. ĐẶC ĐIỂM LỊCH SỬ
        18. NHỮNG LỚP ĐÀO TẠO BỒI DƯỠNG ĐÃ QUA
        19. ĐI NƯỚC NGOÀI
        20. KHEN THƯỞNG
        21. KỶ LUẬT
        22. HOÀN CẢNH GIA ĐÌNH
        23. TỰ NHẬN XÉT
        24. CAM ĐOAN VÀ KÝ TÊN
        25. NHẬN XÉT CỦA CẤP UỶ, TỔ CHỨC ĐẢNG NƠI ĐẾN THẨM TRA LÝ LỊCH NGƯỜI VÀO ĐẢNG
        26. NHẬN XÉT CỦA CHI UỶ
        27. CHỨNG NHẬN CỦA CẤP UỶ CƠ SỞ""",           # Sau khi LLM sửa
            "status": "success",
            "error": None
        }

    except Exception as e:
        return {
            "text": "",
            "cleaned_text": "",
            "status": "error",
            "error": str(e)
        }

    finally:
        # Xóa file tạm
        try:
            os.unlink(temp_path)
        except:
            pass




