import json
import re
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.units import mm
from xml.sax.saxutils import escape


PROPOSALS = Path.home() / "AgentWorkspace" / "Proposals"


def document_create(filename, format, content):
    PROPOSALS.mkdir(parents=True, exist_ok=True)

    filename = Path(filename).name
    filename = re.sub(r'[^\w .()-]', '_', filename).strip()

    if not filename:
        raise ValueError("Nieprawidłowa nazwa pliku.")

    format = format.lower().lstrip(".")

    extensions = {
        "pdf": ".pdf",
        "docx": ".docx",
        "xlsx": ".xlsx",
        "txt": ".txt"
    }

    if format not in extensions:
        raise ValueError("Obsługiwane formaty: PDF, DOCX, XLSX, TXT.")

    if Path(filename).suffix.lower() != extensions[format]:
        filename = Path(filename).stem + extensions[format]

    target = (PROPOSALS / filename).resolve()

    if target.parent != PROPOSALS.resolve():
        raise PermissionError("Niedozwolona ścieżka.")

    if target.exists():
        raise FileExistsError(
            "Plik o tej nazwie już istnieje. Wybierz inną nazwę."
        )

    if not isinstance(content, str) or len(content) > 100_000:
        raise ValueError("Treść musi być tekstem o maksymalnej długości 100 000 znaków.")

    if format == "txt":
        target.write_text(content, encoding="utf-8")

    elif format == "docx":
        doc = Document()

        for line in content.splitlines():
            if line.strip():
                doc.add_paragraph(line)
            else:
                doc.add_paragraph()

        doc.save(target)

    elif format == "xlsx":
        try:
            rows = json.loads(content)
        except json.JSONDecodeError:
            raise ValueError(
                "Dane Excel muszą być tablicą JSON, np. [[\"Nazwa\",\"Kwota\"],[\"Transport\",120]]."
            )

        if not isinstance(rows, list) or not all(isinstance(row, list) for row in rows):
            raise ValueError("Dane Excel muszą być listą wierszy.")

        wb = Workbook()
        ws = wb.active
        ws.title = "Dane"

        for row in rows:
            ws.append(row)

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

        for column in ws.columns:
            letter = column[0].column_letter
            longest = max(
                (len(str(cell.value)) if cell.value is not None else 0)
                for cell in column
            )
            ws.column_dimensions[letter].width = min(longest + 3, 45)

        wb.save(target)

    elif format == "pdf":
        styles = getSampleStyleSheet()

        font_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
        try:
            pdfmetrics.registerFont(TTFont("ArialUnicode", font_path))
            font_name = "ArialUnicode"
        except Exception:
            font_name = "Helvetica"

        body = ParagraphStyle(
            "PolishBody",
            parent=styles["BodyText"],
            fontName=font_name,
            fontSize=10,
            leading=15,
            alignment=TA_LEFT,
            spaceAfter=7
        )

        title = ParagraphStyle(
            "PolishTitle",
            parent=styles["Title"],
            fontName=font_name,
            fontSize=17,
            leading=22,
            spaceAfter=18
        )

        story = []

        for index, line in enumerate(content.splitlines()):
            if not line.strip():
                story.append(Spacer(1, 3 * mm))
            elif index == 0:
                story.append(Paragraph(escape(line), title))
            else:
                story.append(Paragraph(escape(line), body))

        pdf = SimpleDocTemplate(
            str(target),
            pagesize=A4,
            rightMargin=20 * mm,
            leftMargin=20 * mm,
            topMargin=20 * mm,
            bottomMargin=20 * mm
        )

        pdf.build(story)

    return {
        "created": True,
        "filename": filename,
        "format": format,
        "location": str(target),
        "approval": "Plik jest wersją roboczą. Sprawdź go przed użyciem."
    }
