"""
Dịch vụ trích xuất lý lịch Đảng (syll):
- PDF  → pdf2docx → extract_syll_from_docx
- Ảnh  → OCR → LLM clean → text_to_docx → extract_syll_from_docx
- DOCX → extract_syll_from_docx trực tiếp
"""
import os
import re
import tempfile

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pdf2docx import Converter
from PIL import Image

from app.config import POPPLER_PATH, llm
from  ocr.helpers.pdf_ocr_processor import PDFOCRProcessor


# ─────────────────────────────────────────────────────────
# Helpers nội bộ
# ─────────────────────────────────────────────────────────

def _clean_text(text: str) -> str:
    text = re.sub(r"[\r\n\xa0]+", " ", text)
    text = re.sub(r"(\.{2,}|…+)", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _cut_form(content: str, patterns: list) -> str:
    for p in patterns:
        content = re.sub(p, "", content, flags=re.IGNORECASE)
    return _clean_text(content)


def _iter_blocks(doc):
    for block in doc.element.body:
        if isinstance(block, CT_P):
            yield Paragraph(block, doc)
        elif isinstance(block, CT_Tbl):
            yield Table(block, doc)


def _extract_subfields(content: str, patterns: dict) -> dict:
    result = {}
    for key, pattern in patterns.items():
        m = re.search(pattern, content, re.IGNORECASE | re.DOTALL)
        result[key] = _clean_text(m.group(1)) if m else ""
    return result


def _parse_table(table, headers: list) -> list:
    rows = []
    for row in table.rows[1:]:
        cells = [_clean_text(c.text) for c in row.cells]
        if all(not c for c in cells):
            continue
        rows.append({headers[i]: cells[i] if i < len(cells) else "" for i in range(len(headers))})
    return rows


# ─────────────────────────────────────────────────────────
# Công khai
# ─────────────────────────────────────────────────────────

HEADINGS = [
    r"01\. Họ và tên đang dùng:",      r"02\. Nam, Nữ:",
    r"03\. Họ và tên khai sinh:",      r"04\. Các bí danh:",
    r"05\. Sinh ngày",                  r"06\. Nơi sinh:",
    r"07\. Quê quán:",                  r"08\. Nơi ở hiện nay",
    r"09\. Dân tộc:",                   r"10\. Tôn giáo:",
    r"11\. Nghề nghiệp bản thân hiện nay:",
    r"12\. Trình độ hiện nay:",
    r"13\. Ngày và nơi vào Đoàn TNCSHCM:",
    r"14\. Đối với người xin được kết nạp lại vào Đảng:",
    r"15\. LỊCH SỬ BẢN THÂN",
    r"16\. NHỮNG CÔNG TÁC VÀ CHỨC VỤ ĐÃ QUA",
    r"17\. ĐẶC ĐIỂM LỊCH SỬ",
    r"18\. NHỮNG LỚP ĐÀO TẠO BỒI DƯỠNG ĐÃ QUA",
    r"19\. ĐI NƯỚC NGOÀI",             r"20\. KHEN THƯỞNG",
    r"21\. KỶ LUẬT",                    r"22\. HOÀN CẢNH GIA ĐÌNH",
    r"23\. TỰ NHẬN XÉT",               r"24\. CAM ĐOAN VÀ KÝ TÊN",
    r"25\. NHẬN XÉT CỦA CẤP UỶ, TỔ CHỨC ĐẢNG NƠI ĐẾN THẨM TRA LÝ LỊCH NGƯỜI VÀO ĐẢNG",
    r"26\. NHẬN XÉT CỦA CHI UỶ",
    r"27\. CHỨNG NHẬN CỦA CẤP UỶ CƠ SỞ",
]

TABLE_SECTIONS = {
    16: ["from_to", "workplace", "position"],
    18: ["school", "major_form", "from_to", "certificate"],
    19: ["time", "purpose", "country"],
    20: ["time", "reason", "authority"],
    21: ["time", "reason", "authority"],
}


def extract_syll_from_docx(docx_path: str) -> dict:
    doc    = Document(docx_path)
    blocks = list(_iter_blocks(doc))

    # ── Part A: text ──────────────────────────────────────
    full_text = []
    for block in blocks:
        if isinstance(block, Paragraph) and block.text.strip():
            full_text.append(block.text.strip())
        elif isinstance(block, Table):
            for row in block.rows:
                for cell in row.cells:
                    if cell.text.strip():
                        full_text.append(cell.text.strip())

    text = _clean_text("\n".join(full_text))

    # ── Tìm heading → sections ────────────────────────────
    found = []
    for idx, h in enumerate(HEADINGS, start=1):
        for m in re.finditer(h, text, re.IGNORECASE):
            found.append({"index": idx, "start": m.start(), "end": m.end(), "heading": m.group(0)})
    found.sort(key=lambda x: x["start"])

    sections: dict = {}
    for i, cur in enumerate(found):
        end     = found[i + 1]["start"] if i + 1 < len(found) else len(text)
        content = _clean_text(text[cur["end"]:end])
        sections[f"section_{cur['index']}"] = {
            "heading":  cur["heading"],
            "content":  content,
            "is_empty": not bool(content),
        }

    # ── Sub-fields ────────────────────────────────────────
    if "section_8" in sections:
        sections["section_8"]["sub_fields"] = _extract_subfields(
            sections["section_8"]["content"],
            {
                "permanent_address": r"Nơi thường trú:\s*(.*?)\s*(?:Nơi tạm trú:|$)",
                "temporary_address": r"Nơi tạm trú:\s*(.*)",
            },
        )

    if "section_12" in sections:
        sections["section_12"]["sub_fields"] = _extract_subfields(
            sections["section_12"]["content"],
            {
                "general_education":    r"Giáo dục phổ thông\s*(.*?)\s*(?:Giáo dục nghề nghiệp|$)",
                "vocational_education": r"Giáo dục nghề nghiệp\s*(.*?)\s*(?:Giáo.*đại học|$)",
                "higher_education":     r"Giáo.*đại học.*?\s*(.*?)\s*(?:Chuyên môn|$)",
                "specialization":       r"Chuyên môn, nghiệp vụ.*?\s*(.*?)\s*(?:Học hàm|$)",
                "academic_title":       r"Học hàm\s*(.*?)\s*(?:Lý luận chính trị|$)",
                "political_theory":     r"Lý luận chính trị\s*(.*?)\s*(?:Ngoại ngữ|$)",
                "foreign_language":     r"Ngoại ngữ\s*(.*?)\s*(?:Tin học|$)",
                "it_skills":            r"Tin học\s*(.*?)\s*(?:Tiếng dân tộc|$)",
                "ethnic_language":      r"Tiếng dân tộc thiểu số.*?\s*(.*)",
            },
        )

    if "section_14" in sections:
        sections["section_14"]["sub_fields"] = _extract_subfields(
            sections["section_14"]["content"],
            {
                "first_join":           r"Ngày và nơi vào Đảng CSVN.*?:\s*(.*?)\s*(?:Ngày và nơi công nhận|$)",
                "official_recognition": r"Ngày và nơi công nhận chính thức.*?:\s*(.*?)\s*(?:Người giới thiệu|$)",
                "referrer_1":           r"1\)\s*(.*?)\s*(?:2\)|$)",
                "referrer_2":           r"2\)\s*(.*)",
            },
        )

    # Dọn section 23, 24, 26, 27
    for key, patterns in [
        ("section_23", [r"^\(.*?\)\s*"]),
        ("section_24", [r",?\s*ngày\s*.*$", r"Ký\s*tên.*$"]),
        ("section_26", [r"Ngày\s*.*$", r"T/M\s*.*$", r"Bí\s*thư.*$",
                        r"Đây\s*là\s*chứng\s*nhận\s*của\s*cấp\s*uỷ\s*cơ\s*sở.*$"]),
        ("section_27", [r"\?+", r"Ngày\s*.*$", r"T/M\s*.*$"]),
    ]:
        if key in sections:
            sections[key]["content"]  = _cut_form(sections[key]["content"], patterns)
            sections[key]["is_empty"] = not bool(sections[key]["content"])

    # ── Part B: tables ────────────────────────────────────
    SECTION_RE    = re.compile(r"^(\d{1,2})\.\s+")
    current_sec   = None

    for block in blocks:
        if isinstance(block, Paragraph):
            m = SECTION_RE.match(block.text.strip())
            if m:
                current_sec = int(m.group(1))
        elif isinstance(block, Table) and current_sec in TABLE_SECTIONS:
            key  = f"section_{current_sec}"
            rows = _parse_table(block, TABLE_SECTIONS[current_sec])
            sections.setdefault(key, {})["rows"] = rows
            sections[key]["is_empty"] = not bool(rows)

    # ── Đảm bảo đủ 27 section ────────────────────────────
    for i in range(1, 28):
        key = f"section_{i}"
        if key not in sections:
            sections[key] = {
                "heading":  re.sub(r"\\", "", HEADINGS[i - 1]),
                "content":  "",
                "is_empty": True,
            }

    return dict(sorted(sections.items(), key=lambda x: int(x[0].split("_")[1])))


def clean_result(result: dict) -> dict:
    def _clean_field(text):
        if not text:
            return ""
        text = text.replace("\n", " ").replace("\\n", " ")
        text = re.sub(r"^[\s:,\-\.]+", "", text)
        text = re.sub(r"[\s:,\-\.]+$", "", text)
        text = text.replace(" + ", " ")
        return re.sub(r"\s+", " ", text).strip()

    for sec in result.values():
        if "content" in sec:
            sec["content"] = _clean_field(sec["content"])
        if "sub_fields" in sec:
            sec["sub_fields"] = {k: _clean_field(v) for k, v in sec["sub_fields"].items()}

    return result


def pdf_to_word(pdf_path: str, output_docx: str):
    cv = Converter(pdf_path)
    cv.convert(output_docx, start=0, end=None)
    cv.close()


def text_to_docx(text: str, output_path: str):
    doc = Document()
    for line in text.split("\n"):
        doc.add_paragraph(line)
    doc.save(output_path)


_SYLL_SECTIONS_SUFFIX = """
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
25. NHẬN XÉT CỦA CẤP UỶ, TỔ CHỨC ĐẢNG NƠI ĐẾN THẨM TRA LÝ LỊCH NGƯỜI VÀO ĐẢNG
26. NHẬN XÉT CỦA CHI UỶ
27. CHỨNG NHẬN CỦA CẤP UỶ CƠ SỞ
"""


def ocr_image_to_text(image_path: str) -> str:
    """OCR ảnh → LLM clean → trả chuỗi text chuẩn 27 mục."""
    image = Image.open(image_path).convert("RGB")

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
    ocr_results = ocr_processor.run()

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
        raise Exception("OCR không trích xuất được text")

    clean_prompt = f"""
Bạn là chuyên gia chỉnh sửa văn bản OCR tiếng Việt.

Dưới đây là văn bản OCR thô từ một mẫu lý lịch. Văn bản có thể chứa:
- lỗi OCR, ký tự lạ, xuống dòng sai, thiếu dấu tiếng Việt, khoảng trắng thừa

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
        response     = llm.invoke(clean_prompt)
        cleaned_text = response.content.strip()
    except Exception as e:
        print("LLM clean error:", e)
        cleaned_text = raw_ocr_text

    return cleaned_text + _SYLL_SECTIONS_SUFFIX