"""Write editable documents and auditable sidecars."""
from __future__ import annotations

import csv
import io
import json
import os
import re
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_BREAK
from docx.shared import Inches, Pt, RGBColor


def atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def write_text(path: Path, value: str) -> None:
    atomic_bytes(path, value.encode("utf-8"))


def write_json(path: Path, value: Any) -> None:
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def csv_safe(value: Any) -> str:
    s = "" if value is None else str(value)
    # Protect spreadsheet users when a file name or error is attacker-controlled.
    if s.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + s
    return s


def page_rows(file_id: str, pages: list[dict[str, Any]], file_error: dict[str, Any] | None = None):
    if file_error and not pages:
        return [{"file_id": file_id, "page": "", "status": "failed", "route": "none",
                 "native_alnum": "", "ocr_mean_confidence": "", "blocks": 0, "tables": 0,
                 "warnings": "", "error_code": file_error.get("error_code", ""), "error": file_error.get("error", "")}]
    result = []
    for p in pages:
        result.append({"file_id": file_id, "page": p["page"], "status": p["status"], "route": p.get("route", "none"),
                       "native_alnum": p.get("native_quality", {}).get("alphanumeric_characters", ""),
                       "ocr_mean_confidence": (p.get("ocr") or {}).get("mean_word_confidence", ""),
                       "blocks": len(p.get("blocks", [])), "tables": p.get("layout", {}).get("table_candidates", 0),
                       "warnings": " | ".join(p.get("warnings", [])), "error_code": p.get("error_code", ""),
                       "error": p.get("error", "")})
    return result


CSV_FIELDS = ["file_id", "page", "status", "route", "native_alnum", "ocr_mean_confidence", "blocks", "tables", "warnings", "error_code", "error"]


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: csv_safe(row.get(key)) for key in CSV_FIELDS})
    write_text(path, out.getvalue())


def _marker(paragraph, page: int, block_id: str) -> None:
    run = paragraph.add_run(f"[p{page}:{block_id}] ")
    run.font.size = Pt(8)
    run.font.bold = False
    run.font.italic = False
    run.font.color.rgb = RGBColor.from_string("777777")


def _append_text(paragraph, value: str) -> None:
    lines = value.split("\n")
    for index, line in enumerate(lines):
        if index:
            paragraph.add_run().add_break(WD_BREAK.LINE)
        paragraph.add_run(line)


def create_docx(path: Path, source_name: str, pages: list[dict[str, Any]], total: int) -> None:
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.72)
    section.bottom_margin = Inches(0.72)
    section.left_margin = Inches(0.8)
    section.right_margin = Inches(0.8)
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    style.paragraph_format.space_after = Pt(5)
    style.paragraph_format.line_spacing = 1.12
    doc.core_properties.title = f"Editable transcription — {source_name}"
    doc.core_properties.subject = "Automatic extraction; verify against the source and QA report"
    for idx, page in enumerate(pages):
        if idx:
            doc.add_page_break()
        heading = doc.add_paragraph()
        heading.paragraph_format.space_after = Pt(10)
        r = heading.add_run(f"SOURCE PAGE {page['page']} OF {total}  ·  {page.get('route', 'none').upper()}")
        r.bold = True
        r.font.size = Pt(8)
        r.font.color.rgb = RGBColor.from_string("43617A")
        notice = doc.add_paragraph()
        notice.paragraph_format.space_after = Pt(5)
        r = notice.add_run("Automatic transcription: verify against the source. Undetected content or structure may be missing or flattened.")
        r.italic = True
        r.font.size = Pt(8)
        r.font.color.rgb = RGBColor.from_string("777777")
        if page["status"] == "failed":
            paragraph = doc.add_paragraph()
            paragraph.add_run("PAGE EXTRACTION FAILED. ").bold = True
            _append_text(paragraph, f"{page.get('error_code', 'unknown')}: {page.get('error', 'See QA report.')}")
            if page.get("native_raw_text"):
                doc.add_paragraph("Unverified native text recovered before failure:")
                doc.add_paragraph(page["native_raw_text"])
            continue
        for block in page.get("blocks", []):
            kind = block["kind"]
            if kind == "table":
                caption = doc.add_paragraph()
                _marker(caption, page["page"], block["id"])
                caption.add_run("Table candidate — verify cell order and contents.").italic = True
                cells = block["cells"]
                table = doc.add_table(rows=len(cells), cols=max(len(row) for row in cells))
                table.style = "Table Grid"
                for row_index, row in enumerate(cells):
                    for col_index, cell in enumerate(row):
                        table.cell(row_index, col_index).text = cell["text"]
                continue
            if kind == "heading":
                paragraph = doc.add_paragraph(style="Heading 2")
            elif kind == "list":
                # Keep original numeric/bullet markers rather than inventing Word numbering.
                paragraph = doc.add_paragraph(style="List Paragraph")
            else:
                paragraph = doc.add_paragraph()
            _marker(paragraph, page["page"], block["id"])
            if kind == "note":
                note = paragraph.add_run("Possible note: ")
                note.italic = True
            _append_text(paragraph, block["clean_text"])
        if "visual_content_not_reproduced" in page.get("warnings", []):
            paragraph = doc.add_paragraph()
            run = paragraph.add_run("Visual content is not reproduced; consult the source page and QA report.")
            run.italic = True
            run.font.size = Pt(8)
            run.font.color.rgb = RGBColor.from_string("777777")
    tmp = path.with_name(path.name + ".tmp")
    doc.save(tmp)
    os.replace(tmp, path)


def text_outputs(pages: list[dict[str, Any]]) -> tuple[str, str]:
    raw_parts, cleaned_parts = [], []
    for page in pages:
        title = f"[SOURCE PAGE {page['page']} | {page['status']} | {page.get('route', 'none')}]"
        if page["status"] == "failed":
            exception = f"[PAGE EXTRACTION FAILED: {page.get('error_code')}: {page.get('error')}]"
            native = page.get("native_raw_text", "")
            raw_parts.append(title + "\n" + exception + ("\n[UNVERIFIED NATIVE TEXT]\n" + native if native else ""))
            cleaned_parts.append(title + "\n" + exception)
        else:
            raw_parts.append(title + "\n" + page.get("raw_text", ""))
            clean = []
            for block in page.get("blocks", []):
                label = f"[p{page['page']}:{block['id']}]"
                kind = "[POSSIBLE NOTE] " if block["kind"] == "note" else ("[TABLE CANDIDATE]\n" if block["kind"] == "table" else "")
                clean.append(label + " " + kind + block["clean_text"])
            cleaned_parts.append(title + "\n" + "\n\n".join(clean))
    return "\n\f\n".join(raw_parts) + "\n", "\n\f\n".join(cleaned_parts) + "\n"
