"""
Dịch vụ DOCX: trích text đơn giản + tạo file biên bản cuộc họp.
"""
from collections import defaultdict
from datetime import datetime
from io import BytesIO

from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn

from app.models import CreateDocRequest


# ── Trích xuất text thuần ─────────────────────────────────
def extract_text_from_docx(docx_path: str) -> str:
    doc = Document(docx_path)
    full_text = []

    for para in doc.paragraphs:
        if para.text.strip():
            full_text.append(para.text.strip())

    for table in doc.tables:
        for row in table.rows:
            row_cells = [
                cell.text.strip().replace("\n", " ").replace("\r", " ")
                for cell in row.cells
                if cell.text.strip()
            ]
            if row_cells:
                full_text.append(" | ".join(row_cells))

    return "\n\n".join(full_text)


# ── Tạo file biên bản cuộc họp ────────────────────────────
def _parse_id(id_str: str):
    return [int(x) for x in id_str.split(".")]


def build_meeting_docx(data: CreateDocRequest) -> BytesIO:
    doc = Document()

    # Lề
    section = doc.sections[0]
    section.top_margin    = Cm(2)
    section.bottom_margin = Cm(2)
    section.left_margin   = Cm(3)
    section.right_margin  = Cm(1.5)

    # Font mặc định
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")

    # ── Header: cơ quan + quốc hiệu ──────────────────────
    ht = doc.add_table(rows=1, cols=2)
    ht.autofit = False
    lc, rc = ht.cell(0, 0), ht.cell(0, 1)
    lc.width = Cm(6)
    rc.width = Cm(10)

    pl = lc.paragraphs[0]
    pl.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pl.add_run(f"{data.coQuanChuQuan.upper()}\n")
    pl.add_run(data.coQuanToChuc.upper()).bold = True

    pr = rc.paragraphs[0]
    pr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pr.add_run("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\n").bold = True
    pr.add_run("Độc lập – Tự do – Hạnh phúc").bold = True

    # ── Số + ngày ─────────────────────────────────────────
    nt = doc.add_table(rows=1, cols=2)
    nt.autofit = False
    nlc, nrc = nt.cell(0, 0), nt.cell(0, 1)
    nlc.width = Cm(6)
    nrc.width = Cm(10)

    nlc.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT
    nlc.paragraphs[0].add_run(f"Số: {data.so}")

    nrc.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    now = datetime.now()
    nrc.paragraphs[0].add_run(
        f"... ....... ,ngày {now.day} tháng {now.month} năm {now.year}"
    ).italic = True

    doc.add_paragraph()

    # ── Tiêu đề ───────────────────────────────────────────
    p_bb = doc.add_paragraph("BIÊN BẢN")
    p_bb.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p_bb.runs[0]
    r.bold = True
    r.font.size = Pt(14)

    p_ten = doc.add_paragraph(data.tenCuocHop.upper())
    p_ten.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_ten.runs[0].bold = True

    # ── Thông tin cuộc họp ────────────────────────────────
    for line in [
        f"Thời gian bắt đầu: {data.thoiGianBatDau}",
        f"Địa điểm: {data.diaDiem}",
        f"Thành phần tham dự: {data.thanhPhanThamDu}",
        f"Chủ trì (chủ tọa): {data.chuTri}",
        f"Thư ký (người ghi biên bản): {data.thuKy}",
        "Nội dung (theo diễn biến cuộc họp/hội nghị/hội thảo):",
    ]:
        doc.add_paragraph(line)

    # ── Nội dung phân loại ────────────────────────────────
    sorted_items  = sorted(data.classified, key=lambda x: _parse_id(x.heading.id))
    grouped       = defaultdict(list)
    for item in sorted_items:
        grouped[(item.heading.level, item.heading.title)].append(item.text.strip())

    level_counters: dict = {}
    used_keys: set = set()

    for item in sorted_items:
        level = item.heading.level
        title = item.heading.title
        key   = (level, title)

        if key in used_keys:
            t = item.text.strip()
            if t:
                t = t[0].upper() + t[1:]
            p = doc.add_paragraph(t)
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.runs[0].font.size = Pt(12)
            continue

        used_keys.add(key)

        level_counters.setdefault(level, 0)
        level_counters[level] += 1
        for l in range(level + 1, max(level_counters.keys()) + 1):
            level_counters[l] = 0

        numbering = ".".join(
            str(level_counters[l]) for l in range(1, level + 1) if l in level_counters
        )

        p_h = doc.add_paragraph(f"{numbering}. {title}")
        p_h.runs[0].bold = True
        p_h.runs[0].font.size = Pt(13 if level == 1 else 12)
        p_h.alignment = WD_ALIGN_PARAGRAPH.LEFT

        for t in grouped[key]:
            if t:
                t = t[0].upper() + t[1:]
            p = doc.add_paragraph(t)
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.runs[0].font.size = Pt(12)

    # ── Kết thúc ──────────────────────────────────────────
    doc.add_paragraph(f"Cuộc họp (hội nghị, hội thảo) kết thúc vào {data.ketThucNgayGio}.")
    doc.add_paragraph()

    # ── Bảng ký tên ───────────────────────────────────────
    st = doc.add_table(rows=1, cols=2)
    st.autofit = False

    def _sign_cell(cell, role_label, sign_note, name):
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run(f"{role_label}\n").bold = True
        r2 = p.add_run(f"({sign_note})\n\n")
        r2.font.size = Pt(12)
        r2.italic = True
        p.add_run("HỌ VÀ TÊN\n").bold = True
        p.add_run(name.upper())

    _sign_cell(st.cell(0, 0), "THƯ KÝ", "Chữ ký", data.thuKy)
    _sign_cell(st.cell(0, 1), "CHỦ TỌA", "Chữ ký, dấu nếu có", data.chuTri)

    doc.add_paragraph()

    # ── Nơi nhận ──────────────────────────────────────────
    p_nr = doc.add_paragraph("Nơi nhận:")
    p_nr.runs[0].bold = True
    doc.add_paragraph("...")

    # ── Định dạng chung ───────────────────────────────────
    for para in doc.paragraphs:
        para.paragraph_format.space_before    = Pt(6)
        para.paragraph_format.space_after     = Pt(6)
        para.paragraph_format.line_spacing    = 1.2
        para.paragraph_format.line_spacing_rule = WD_LINE_SPACING.MULTIPLE

    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf