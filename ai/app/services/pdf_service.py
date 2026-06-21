"""
Xử lý PDF: OCR → layout → VLM → markdown.
"""
from pdf2image import convert_from_path

from app.config import (
    POPPLER_PATH, DPI, MIN_CONFIDENCE, DEFAULT_PADDING,
    GROQ_API_KEY, VLM_MODEL,
)
from app.services.utils import (
    format_ordered_text, table_to_markdown, filter_non_table_text,
)
from  ocr.helpers.pdf_ocr_processor import PDFOCRProcessor
from  ocr.helpers.pdf_layout_processor import PDFLayoutProcessor
from  ocr.helpers.layout_region_cropper import LayoutRegionCropper
from  ocr.helpers.vlm_analyzer import VLMAnalyzer
from ocr.helpers.reading_order import LayoutReaderOrdering


def process_pdf_to_markdown(pdf_path: str) -> dict:
    # ── 1. OCR ────────────────────────────────────────────
    ocr_processor = PDFOCRProcessor(
        pdf_path=pdf_path,
        poppler_path=POPPLER_PATH,
        lang="en",
        use_angle_cls=False,
        show_log=False,
    )
    ocr_results = ocr_processor.run()

    layout_reader   = LayoutReaderOrdering()
    ordered_text_all = []
    pages = convert_from_path(pdf_path, dpi=DPI, poppler_path=POPPLER_PATH)

    for page_num, page_regions in enumerate(ocr_results["per_page"], 1):
        if not page_regions:
            continue
        reading_order = layout_reader.get_reading_order(page_regions)
        ordered_text  = layout_reader.get_ordered_text(page_regions, reading_order)
        for item in ordered_text:
            item["page"] = page_num
        ordered_text_all.extend(ordered_text)

    # ── 2. Layout detection ───────────────────────────────
    layout_processor = PDFLayoutProcessor(
        pdf_path=pdf_path,
        poppler_path=POPPLER_PATH,
        model_name="PP-DocLayout-L",
        dpi=DPI,
        min_confidence=MIN_CONFIDENCE,
    )
    layout_processor.run()
    regions_per_page = {
        page: data["regions"]
        for page, data in layout_processor.all_layout_results.items()
    }

    # ── 3. Crop + VLM ─────────────────────────────────────
    cropper = LayoutRegionCropper(
        pdf_path=pdf_path,
        poppler_path=POPPLER_PATH,
        layout_regions_per_page=regions_per_page,
        dpi=DPI,
        default_padding=DEFAULT_PADDING,
    )
    analyzer = VLMAnalyzer(
        model_name=VLM_MODEL,
        temperature=0.0,
        groq_api_key=GROQ_API_KEY,
    )

    all_cropped   = {}
    global_offset = 0

    for page in sorted(regions_per_page.keys()):
        cropper.process_page(page, padding=DEFAULT_PADDING)
        page_cropped = cropper.get_cropped_dict(page)

        normalized = {}
        for k, v in page_cropped.items():
            try:
                normalized[int(k)] = v
            except (ValueError, TypeError):
                print(f"[SKIP] key không hợp lệ: {k!r} (trang {page})")

        for rid, data in normalized.items():
            global_rid = global_offset + rid
            all_cropped[global_rid] = data.copy()
            all_cropped[global_rid]["page"] = page
            all_cropped[global_rid]["original_type"] = data.get("type", "unknown")

        global_offset += 1000

    analyzer.set_cropped_regions(all_cropped)

    # ── 4. Extract tables / figures ───────────────────────
    REGION_TYPES = {"table", "chart", "figure", "image", "text_block", "logo", "stamp"}
    extracted = {"text": "", "tables": {}, "figures": {}, "pages": {}}
    global_offset = 0

    for page_num, regions in regions_per_page.items():
        page_info = {"tables": [], "figures": []}
        extracted["pages"][page_num] = page_info

        for region in regions:
            rid   = region.region_id
            rtype = region.region_type.lower()
            if rtype not in REGION_TYPES:
                continue
            try:
                global_rid = global_offset + rid
                raw    = analyzer.auto_analyze(global_rid)
                parsed = analyzer.parse_json_safe(raw)
                key    = f"page{page_num}_region{rid}"

                if rtype == "table":
                    extracted["tables"][key] = {
                        "page": page_num, "type": rtype,
                        "conf": round(region.confidence, 3), "data": parsed,
                    }
                    page_info["tables"].append(rid)
                else:
                    extracted["figures"][key] = {
                        "page": page_num, "type": rtype,
                        "conf": round(region.confidence, 3), "data": parsed,
                    }
                    page_info["figures"].append(rid)
            except Exception:
                pass

        global_offset += 1000

    # ── 5. Filter & format text ───────────────────────────
    table_keys  = list(extracted["tables"].keys())
    figure_keys = list(extracted["figures"].keys())
    filtered_all = []

    for page_num in sorted(regions_per_page):
        page_filtered = filter_non_table_text(
            ordered_text_all, regions_per_page, table_keys, figure_keys, page_num
        )
        filtered_all.extend(page_filtered)

    clean_text = format_ordered_text(filtered_all)
    extracted["text"] = clean_text

    # ── 6. Build Markdown ─────────────────────────────────
    md_lines = [
        "# Nội dung trích xuất từ PDF\n",
        "## Văn bản chính\n",
        "```\n" + clean_text + "\n```\n",
    ]

    if extracted["tables"]:
        md_lines.append("## Các bảng\n")
        for k, tbl in extracted["tables"].items():
            md_lines += [
                f"### Bảng {k} (trang {tbl.get('page','?')}, conf {tbl.get('conf','?')})\n",
                table_to_markdown(tbl.get("data", {})),
                "\n",
            ]

    if extracted["figures"]:
        md_lines.append("## Hình ảnh / Logo / Dấu / Chữ ký\n")
        for k, fig in extracted["figures"].items():
            d    = fig.get("data", {})
            line = (
                f"- **{k}** (trang {fig.get('page','?')}, "
                f"type: {fig.get('type','?')}, conf {fig.get('conf','?')}): "
            )
            if "error" in d:
                line += f"[Lỗi] {d['error']}"
            else:
                line += f"**Mô tả**: {d.get('description', 'Không mô tả')}"
                txt = d.get("extracted_text", "")[:400]
                if txt.strip():
                    line += (
                        f"  **Văn bản**: {txt}"
                        f"{'...' if len(d.get('extracted_text','')) > 400 else ''}"
                    )
            md_lines += [line, ""]

    return {
        "markdown":           "\n".join(md_lines),
        "clean_text_for_llm": clean_text,
        "pages_processed":    len(regions_per_page),
        "tables_found":       len(extracted["tables"]),
        "figures_found":      len(extracted["figures"]),
    }