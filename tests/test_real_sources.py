"""Integration checks using only the retained, attributable real-source PDFs.

Temporary files are conversion outputs or byte-for-byte copies of real PDFs, not
manufactured source documents. These are regression checks, not accuracy metrics.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "data" / "sources"
sys.path.insert(0, str(ROOT / "src"))
from r04.cli import parse_pages, run_worker, stage_input  # noqa: E402
from r04.outputs import csv_safe  # noqa: E402


def convert(tmp_path: Path, inputs: list[Path], *options: str):
    out = tmp_path / "runs"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    command = [sys.executable, "-m", "r04", "convert", *map(str, inputs), "-o", str(out), *options]
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    runs = list(out.glob("run-*"))
    assert len(runs) == 1, (result.stdout, result.stderr)
    run = runs[0]
    assert not (run / "RUNNING.txt").exists(), (result.stdout, result.stderr)
    batch = json.loads((run / "batch.json").read_text(encoding="utf-8"))
    assert batch["completed"] is True
    return result, run, batch


def details(run: Path, file_record: dict):
    directory = run / file_record["directory"]
    return directory, json.loads((directory / "qa.json").read_text(encoding="utf-8"))


def test_retained_sources_match_recorded_sha256():
    entries = (SOURCES / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert len(entries) >= 7
    for entry in entries:
        expected, filename = entry.split("  ", 1)
        assert hashlib.sha256((SOURCES / filename).read_bytes()).hexdigest() == expected


def test_real_native_table_and_editable_docx(tmp_path):
    pdf = SOURCES / "nws-hydrology-dec2020-page2.pdf"
    result, run, batch = convert(tmp_path, [pdf])
    assert result.returncode == 0, result.stderr
    directory, qa = details(run, batch["files"][0])
    page = qa["pages"][0]
    assert page["route"] == "native"
    assert page["layout"]["table_candidates"] == 1
    assert "table_candidates_require_review" in page["warnings"]
    assert "vector_graphics_not_reproduced" in page["warnings"]
    expected = [
        ["Location", "River", "% of Normal"],
        ["Scottville", "Pere Marquette", "103"],
        ["Whitehall", "White", "94"],
        ["Evart", "Muskegon", "94"],
        ["Mt. Pleasant", "Chippewa", "115"],
        ["Lansing", "Grand", "81"],
        ["Grand Rapids", "Grand", "94"],
        ["East Lansing", "Red Cedar", "84"],
        ["Hastings", "Thornapple", "107"],
        ["Battle Creek", "Battle Creek", "112"],
        ["Battle Creek", "Kalamazoo", "89"],
    ]
    table_blocks = [b for b in page["blocks"] if b["kind"] == "table"]
    assert len(table_blocks) == 1
    assert [[cell["text"] for cell in row] for row in table_blocks[0]["cells"]] == expected
    assert any("undetected tables" in w.lower() for w in qa["general_warnings"])
    doc = Document(directory / "converted.docx")
    assert any("Undetected content or structure" in p.text for p in doc.paragraphs)
    assert len(doc.tables) == 1
    assert [[cell.text for cell in row.cells] for row in doc.tables[0].rows] == expected
    # Edit and reopen the output; no source document is synthesized.
    doc.tables[0].cell(1, 2).text = "103 (edit check)"
    edited = tmp_path / "python-docx-edited-output.docx"
    doc.save(edited)
    assert Document(edited).tables[0].cell(1, 2).text == "103 (edit check)"
    with (directory / "qa.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1 and rows[0]["tables"] == "1"
    assert (directory / "raw.txt").is_file() and (directory / "clean.txt").is_file()


def test_native_multi_page_batch_and_duplicate(tmp_path):
    first = SOURCES / "nasa-19680000155.pdf"
    second = SOURCES / "nasa-19680000026.pdf"
    result, run, batch = convert(tmp_path, [first, second, first])
    assert result.returncode == 0, result.stderr
    assert len(batch["files"]) == 2 and len(batch["duplicates"]) == 1
    assert batch["duplicates"][0]["reason"] == "same name and SHA-256 already processed"
    directory, qa = details(run, batch["files"][0])
    assert qa["page_count"] == 2 and qa["selected_pages"] == [1, 2]
    assert [p["route"] for p in qa["pages"]] == ["native", "native"]
    assert "image_text_not_separately_ocrd" in qa["pages"][0]["warnings"]
    assert "Hydra" in (directory / "clean.txt").read_text(encoding="utf-8")
    assert (directory / "converted.docx").is_file()


def test_distinct_real_inputs_with_same_normalized_name_are_not_dropped(tmp_path):
    source = SOURCES / "nasa-19680000026.pdf"
    one, two = tmp_path / "same name.pdf", tmp_path / "same@name.pdf"
    shutil.copyfile(source, one)
    shutil.copyfile(source, two)
    assert one.read_bytes() == two.read_bytes() == source.read_bytes()
    result, _, batch = convert(tmp_path, [one, two])
    assert result.returncode == 0, result.stderr
    assert len(batch["files"]) == 2 and not batch["duplicates"]
    assert len({record["directory"] for record in batch["files"]}) == 2


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract with English data is required")
def test_auto_ocr_of_genuine_image_only_page(tmp_path):
    pdf = SOURCES / "fdr-green-light-packet-page10.pdf"
    result, run, batch = convert(tmp_path, [pdf], "--page-timeout", "60")
    assert result.returncode == 0, result.stderr
    directory, qa = details(run, batch["files"][0])
    page = qa["pages"][0]
    assert page["route"] == "ocr" and not page["native_quality"]["usable"]
    assert "ocr_text_unverified" in page["warnings"]
    assert "ocr_reading_order_and_tables_unverified" in page["warnings"]
    assert page["ocr"]["word_count"] >= 20
    assert "baseball" in (directory / "raw.txt").read_text(encoding="utf-8").lower()
    assert (directory / page["ocr"]["tsv_file"]).is_file()
    assert Document(directory / "converted.docx").paragraphs


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract with English data is required")
def test_force_ocr_with_existing_real_text_layer(tmp_path):
    pdf = SOURCES / "nara-ford-apollo-soyuz-7347331.pdf"
    result, run, batch = convert(tmp_path, [pdf], "--force-ocr", "--page-timeout", "60")
    assert result.returncode == 0, result.stderr
    directory, qa = details(run, batch["files"][0])
    page = qa["pages"][0]
    assert batch["options"]["ocr_mode"] == "force"
    assert page["route"] == "ocr" and page["native_quality"]["usable"]
    assert page["native_raw_text"].strip()
    assert "ocr_forced_native_layer_bypassed" in page["warnings"]
    assert "apollo" in (directory / "raw.txt").read_text(encoding="utf-8").lower()
    assert page["ocr"]["mode"] == "force"


def test_ocr_failure_is_visible_and_retains_existing_native_text(tmp_path):
    pdf = SOURCES / "nara-ford-apollo-soyuz-7347331.pdf"
    result, run, batch = convert(tmp_path, [pdf], "--force-ocr", "--tesseract", "/not-installed/r04-tesseract")
    assert result.returncode == 2 and batch["status"] == "failed_or_partial"
    directory, qa = details(run, batch["files"][0])
    page = qa["pages"][0]
    assert page["status"] == "failed" and page["error_code"] == "ocr_failed"
    assert page["native_raw_text"].strip()
    assert "PAGE EXTRACTION FAILED" in (directory / "clean.txt").read_text(encoding="utf-8")
    text = "\n".join(p.text for p in Document(directory / "converted.docx").paragraphs)
    assert "PAGE EXTRACTION FAILED" in text and "Unverified native text" in text


def test_page_selection_out_of_range_is_reported(tmp_path):
    pdf = SOURCES / "nara-ford-apollo-soyuz-7347331.pdf"
    result, run, batch = convert(tmp_path, [pdf], "--pages", "2")
    assert result.returncode == 2
    directory, qa = details(run, batch["files"][0])
    assert qa["error"]["error_code"] == "page_selection_out_of_range"
    assert not (directory / "converted.docx").exists()


def test_non_pdf_and_missing_input_are_reported(tmp_path):
    result, run, batch = convert(tmp_path, [ROOT / "requirements.txt", tmp_path / "not-found.pdf"])
    assert result.returncode == 2
    errors = [details(run, item)[1]["error"]["error_code"] for item in batch["files"]]
    assert errors == ["unsupported_type", "input_not_found"]


def test_pages_validation_and_spreadsheet_formula_escaping():
    assert parse_pages("1,3-5,3") == [1, 3, 4, 5]
    for invalid in ["0", "3-2", "101", "1,", "-1"]:
        with pytest.raises(argparse.ArgumentTypeError):
            parse_pages(invalid)
    assert csv_safe(" =1+1") == "' =1+1"
    assert csv_safe("@SUM(A1)") == "'@SUM(A1)"
    assert csv_safe("safe") == "safe"


def test_real_preflight_worker_deadlines_and_staging(tmp_path):
    pdf = SOURCES / "nasa-19680000026.pdf"
    staged = tmp_path / "staged-copy.pdf"
    digest, size = stage_input(pdf, staged, time.monotonic() + 10)
    assert size == pdf.stat().st_size
    assert digest == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert staged.read_bytes() == pdf.read_bytes()
    with pytest.raises(ValueError, match="batch_timeout"):
        stage_input(pdf, tmp_path / "late-copy.pdf", time.monotonic() - 1)
    data, _, failure = run_worker(["inspect", str(pdf), "100"], 0)
    assert data is None and failure == "batch_timeout"
    data, _, failure = run_worker(["inspect", str(pdf), "100"], 0.000001)
    assert data is None and failure == "worker_timeout"
