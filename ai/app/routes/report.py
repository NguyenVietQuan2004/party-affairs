"""
Route POST /api/reports/codes/template
Tạo file template báo cáo / biên bản theo mẫu Đảng.
"""
from datetime import datetime
from io import BytesIO

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

from app.models import ReportData

router = APIRouter()

_CO_QUAN_CHU_QUAN = "ĐẢNG BỘ TRƯỜNG CNTT&TT"
_CO_QUAN_TO_CHUC  = "CHI BỘ HỌC MÁY TÍNH"


@router.post("/api/reports/codes/template")
async def get_report_template(data: ReportData):
    try:
        report_code = data.code_id.strip() if data.code_id else "XX/XX"
        report_type = data.type_id.strip().upper() if data.type_id else "BIÊN BẢN"
        full_so     = f"{data.so}/{report_code}"

        doc = Document()

        # Lề + font
        section = doc.sections[0]
        section.top_margin    = Cm(2)
        section.bottom_margin = Cm(2)
        section.left_margin   = Cm(3)
        section.right_margin  = Cm(1.5)

        style = doc.styles["Normal"]
        style.font.name = "Cambria"
        style.font.size = Pt(13)
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")

        # ── Header ────────────────────────────────────────
        ht = doc.add_table(rows=1, cols=2)
        ht.autofit = False
        lc, rc = ht.cell(0, 0), ht.cell(0, 1)
        lc.width = Cm(8)
        rc.width = Cm(8)

        pl = lc.paragraphs[0]
        pl.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pl.add_run(f"{_CO_QUAN_CHU_QUAN.upper()}\n")
        pl.add_run(_CO_QUAN_TO_CHUC.upper()).bold = True
        pl.add_run("\n*")

        pr = rc.paragraphs[0]
        pr.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = pr.add_run("ĐẢNG CỘNG SẢN VIỆT NAM")
        run.bold = True
        run.underline = True

        # ── Số + Ngày ─────────────────────────────────────
        nt = doc.add_table(rows=1, cols=2)
        nt.autofit = False
        nlc, nrc = nt.cell(0, 0), nt.cell(0, 1)
        nlc.width = Cm(6)
        nrc.width = Cm(10)

        nlc.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT
        nlc.paragraphs[0].add_run(f"Số: {full_so}")

        nrc.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
        now = datetime.now()
        nrc.paragraphs[0].add_run(
            f"... ....... ,ngày {now.day} tháng {now.month} năm {now.year}"
        ).italic = True

        # Xóa paragraph thừa trong header cells
        for cell in [lc, rc]:
            while len(cell.paragraphs) > 1:
                last = cell.paragraphs[-1]
                if not last.text.strip() or last.text.strip() == "*":
                    cell._element.remove(last._element)

        doc.add_paragraph()

        # ── Tiêu đề ───────────────────────────────────────
        tp = doc.add_paragraph(report_type)
        tp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        tp.runs[0].bold = True

        doc.add_paragraph()

        # ── Nội dung / đề mục ─────────────────────────────
        if data.danh_sach_de_muc and data.danh_sach_de_muc.strip():
            for item in (i.strip() for i in data.danh_sach_de_muc.split(";") if i.strip()):
                p = doc.add_paragraph(item)
                p.runs[0].bold = True
                p.runs[0].font.size = Pt(13)
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                doc.add_paragraph()
        else:
            doc.add_paragraph("Nội dung chi tiết...").alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

        # ── Bảng ký tên + nơi nhận ────────────────────────
        st = doc.add_table(rows=1, cols=2)
        st.autofit = False
        st.columns[0].width = Cm(9)
        st.columns[1].width = Cm(9)

        slc = st.cell(0, 0)
        p_slc = slc.paragraphs[0]
        p_slc.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p_slc.add_run("Nơi nhận:").bold = True
        p_slc.add_run("\n- VP Đảng ủy (để báo cáo);")
        p_slc.add_run("\n- Lưu: Chi bộ.")

        src = st.cell(0, 1)
        p_src = src.paragraphs[0]
        p_src.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_src.add_run("T/M CHI BỘ\n").bold = True
        p_src.add_run("BÍ THƯ\n\n\n\n").bold = True
        p_src.add_run("Họ và tên").bold = True

        doc.add_paragraph()

        buf = BytesIO()
        doc.save(buf)
        buf.seek(0)

        filename = f"Template_{report_code.replace('/', '_')}_{now.year}.docx"
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))