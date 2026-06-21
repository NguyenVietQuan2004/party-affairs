from pydantic import BaseModel
from typing import Optional, List


# ── /extract ──────────────────────────────────────────────
class ExtractionResult(BaseModel):
    markdown: Optional[str] = None
    deadline: str
    summary: str
    status: str
    pages_processed: Optional[int] = None
    tables_found: Optional[int] = None
    figures_found: Optional[int] = None
    error: Optional[str] = None


# ── /classify-meeting ─────────────────────────────────────
class RequestData(BaseModel):
    fullString: str
    structure: str


# ── /create-docx ──────────────────────────────────────────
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


# ── /api/reports/codes/template ───────────────────────────
class ReportData(BaseModel):
    code_id: str
    so: int
    type_id: str
    danh_sach_de_muc: Optional[str] = None


# ── /extract-img ──────────────────────────────────────────
class ExtractImgResult(BaseModel):
    text: str
    cleaned_text: str
    status: str
    error: Optional[str] = None