"""
Các hàm tiện ích dùng chung (text formatting, filtering, chunking).
"""


def format_ordered_text(ordered_text) -> str:
    return "\n".join(item["text"].strip() for item in ordered_text if item["text"].strip())


def table_to_markdown(table_data) -> str:
    if not table_data or "column_headers" not in table_data:
        return "[Bảng không hợp lệ]\n"

    headers = table_data.get("column_headers", [])
    rows    = table_data.get("rows", [])

    if not headers:
        return "[Không có header]\n"

    md  = "| " + " | ".join(str(h) for h in headers) + " |\n"
    md += "| " + ("--- | " * len(headers)) + "\n"

    for row in rows:
        values = [str(row.get("row_label", ""))] if row.get("row_label") else []
        values += [str(v) if v is not None else "-" for v in row.get("values", [])]
        while len(values) < len(headers):
            values.append("-")
        md += "| " + " | ".join(values) + " |\n"

    return md


def _overlaps(box1, box2) -> bool:
    x1, y1, x2, y2 = box1
    bx1, by1, bx2, by2 = box2
    return not (x2 < bx1 or x1 > bx2 or y2 < by1 or y1 > by2)


def filter_non_table_text(ordered_text_all, regions_per_page, table_keys, figure_keys, page_num=None):
    table_bboxes  = []
    figure_bboxes = []

    for p_num, regions in regions_per_page.items():
        if page_num is not None and p_num != page_num:
            continue
        for region in regions:
            key = f"page{p_num}_region{region.region_id}"
            x1, y1, x2, y2 = region.bbox
            if key in table_keys:
                table_bboxes.append((x1, y1, x2, y2))
            elif key in figure_keys:
                figure_bboxes.append((x1, y1, x2, y2))

    filtered = [
        item for item in ordered_text_all
        if (page_num is None or item.get("page") == page_num)
        and not any(_overlaps(item["bbox"], b) for b in table_bboxes + figure_bboxes)
    ]

    print(f"Lọc bỏ {len(ordered_text_all) - len(filtered)} dòng text thuộc table/figure")
    return filtered


def chunk_text(text: str, chunk_size: int = 5000, overlap: int = 300):
    lines = text.split("\n")
    chunks, curr_chunk, curr_len = [], [], 0

    for line in lines:
        curr_chunk.append(line)
        curr_len += len(line)
        if curr_len >= chunk_size:
            chunks.append("\n".join(curr_chunk))
            curr_chunk = curr_chunk[-(overlap // max(1, len(line))):] if overlap > 0 else []
            curr_len = sum(len(l) for l in curr_chunk)

    if curr_chunk:
        chunks.append("\n".join(curr_chunk))

    return chunks