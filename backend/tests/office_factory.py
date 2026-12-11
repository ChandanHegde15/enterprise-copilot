"""Small Word, PowerPoint and Excel files for tests, built with the same libraries the app reads
them with (nothing binary is checked in)."""

from __future__ import annotations

import io
from datetime import date


def make_docx(blocks: list[tuple[str, object]]) -> bytes:
    """``blocks``: ("title" | "h1".."h3" | "p", text) or ("table", [[cell, ...], ...])."""
    import docx

    document = docx.Document()
    for kind, value in blocks:
        if kind == "title":
            document.add_heading(str(value), level=0)
        elif kind.startswith("h"):
            document.add_heading(str(value), level=int(kind[1:]))
        elif kind == "p":
            document.add_paragraph(str(value))
        elif kind == "table":
            rows = value  # type: ignore[assignment]
            table = document.add_table(rows=len(rows), cols=len(rows[0]))
            for r, row in enumerate(rows):
                for c, text in enumerate(row):
                    table.cell(r, c).text = text
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def make_pptx(slides: list[dict]) -> bytes:
    """Each slide: {"title", "bullets", "notes", "table"}, all optional."""
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    for spec in slides:
        layout = presentation.slide_layouts[1 if spec.get("bullets") else 5]
        slide = presentation.slides.add_slide(layout)
        if spec.get("title") is not None:
            slide.shapes.title.text = spec["title"]
        if spec.get("bullets"):
            body = slide.placeholders[1].text_frame
            body.text = spec["bullets"][0]
            for bullet in spec["bullets"][1:]:
                body.add_paragraph().text = bullet
        if spec.get("table"):
            rows = spec["table"]
            shape = slide.shapes.add_table(
                len(rows), len(rows[0]), Inches(1), Inches(3), Inches(6), Inches(2)
            )
            for r, row in enumerate(rows):
                for c, text in enumerate(row):
                    shape.table.cell(r, c).text = text
        if spec.get("notes"):
            slide.notes_slide.notes_text_frame.text = spec["notes"]
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


def make_xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    import openpyxl

    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


SAMPLE_XLSX_ROWS: list[list[object]] = [
    ["Name", "Team", "Start date", "Laptops"],
    ["Asha", "Platform", date(2026, 1, 5), 2.0],
    [None, None, None, None],
    ["Ravi", "Security", date(2026, 3, 1), 1],
]
