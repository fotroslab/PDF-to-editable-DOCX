"""Batch CLI: bounded inputs, separate workers, no network or cloud services."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Any

from . import __version__
from .outputs import page_rows, text_outputs, write_csv, write_json, write_text

MAX_BYTES = 50 * 1024 * 1024
MAX_PAGES = 100
MAX_PIXELS = 20_000_000
MAX_FILES = 50
GENERAL_WARNINGS = [
    "Every output requires human review against the source, including pages without a specific warning.",
    "Detection is incomplete: undetected tables, equations, images, forms, annotations, text, or reading order may be flattened, omitted, or incorrect.",
]


def parse_pages(value: str) -> list[int]:
    pages: set[int] = set()
    for item in value.split(","):
        if not re.fullmatch(r"\d+(?:-\d+)?", item.strip()):
            raise argparse.ArgumentTypeError("Pages must look like 1,3-5,9.")
        pieces = item.strip().split("-")
        first, last = int(pieces[0]), int(pieces[-1])
        if first < 1 or last < first or last > MAX_PAGES:
            raise argparse.ArgumentTypeError(f"Page numbers must be within 1..{MAX_PAGES}; ranges must be ascending.")
        pages.update(range(first, last + 1))
    return sorted(pages)


def bounded_int(minimum: int, maximum: int):
    def parse(value: str) -> int:
        try:
            result = int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("Must be an integer.") from exc
        if not minimum <= result <= maximum:
            raise argparse.ArgumentTypeError(f"Must be between {minimum} and {maximum}.")
        return result
    return parse


def slug(name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9._-]+", "-", Path(name).stem).strip(".-_")[:48]
    return name or "document"


def get_inputs(paths: list[str]) -> list[Path]:
    result: list[Path] = []
    for item in paths:
        p = Path(item).expanduser()
        if p.is_dir():
            matches = []
            for child in p.iterdir():
                if child.is_file() and child.suffix.lower() == ".pdf":
                    matches.append(child)
                    if len(result) + len(matches) > MAX_FILES:
                        raise ValueError(f"Too many input PDFs; maximum {MAX_FILES}.")
            result.extend(sorted(matches))
        else:
            result.append(p)
            if len(result) > MAX_FILES:
                raise ValueError(f"Too many input PDFs; maximum {MAX_FILES}.")
    return result


def stage_input(path: Path, staged: Path, deadline: float) -> tuple[str, int]:
    if path.suffix.lower() != ".pdf":
        raise ValueError("unsupported_type: Only files with a .pdf extension are accepted.")
    if not path.is_file():
        raise ValueError("input_not_found: Input is not an accessible regular file.")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"file_size_limit: PDF exceeds {MAX_BYTES} bytes.")
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as source, open(staged, "wb") as target:
        while True:
            if time.monotonic() >= deadline:
                raise ValueError("batch_timeout: Batch deadline reached while reading input.")
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError(f"file_size_limit: PDF exceeds {MAX_BYTES} bytes.")
            digest.update(chunk)
            target.write(chunk)
    with open(staged, "rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("invalid_pdf_header: File does not start with a PDF header.")
    return digest.hexdigest(), size


def run_worker(arguments: list[str], timeout: float) -> tuple[dict[str, Any] | None, str, str | None]:
    if timeout <= 0:
        return None, "", "batch_timeout"
    command = [sys.executable, "-m", "r04.worker", *arguments]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=(os.name == "posix"))
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        proc.communicate()
        return None, "", "worker_timeout"
    diagnostic = stderr.decode("utf-8", "replace")[:4000]
    if proc.returncode != 0:
        return None, diagnostic, "worker_crashed"
    try:
        return json.loads(stdout.decode("utf-8")), diagnostic, None
    except (ValueError, UnicodeDecodeError):
        return None, diagnostic, "worker_invalid_response"


def _failed_page(page: int, code: str, message: str) -> dict[str, Any]:
    return {"page": page, "status": "failed", "route": "none", "warnings": [], "raw_text": "", "blocks": [],
            "error_code": code, "error": message}


def _error_from_exception(exc: Exception) -> dict[str, str]:
    message = str(exc)
    if ": " in message and re.fullmatch(r"[a-z_]+", message.split(": ", 1)[0]):
        code, message = message.split(": ", 1)
    else:
        code = "input_error"
    return {"error_code": code, "error": message}


def _environment(executable: str) -> dict[str, Any]:
    packages = {name: version(name) for name in ("pdfplumber", "pypdfium2", "pypdf", "python-docx", "Pillow")}
    found = shutil.which(executable)
    tesseract_version = None
    if found:
        try:
            p = subprocess.run([found, "--version"], capture_output=True, text=True, timeout=5)
            tesseract_version = (p.stdout or p.stderr).splitlines()[0]
        except Exception:
            tesseract_version = "version unavailable"
    return {"app": __version__, "python": sys.version.split()[0], "packages": packages,
            "tesseract": tesseract_version, "tesseract_path": found}


def convert(args: argparse.Namespace) -> int:
    if os.name != "posix":
        print("This MVP requires a POSIX platform for worker-process timeout handling; tested on Linux.", file=sys.stderr)
        return 2
    inputs = get_inputs(args.inputs)
    if not inputs:
        print("No input PDFs found.", file=sys.stderr)
        return 2
    if len(inputs) > MAX_FILES:
        print(f"Too many inputs: {len(inputs)}; maximum {MAX_FILES}.", file=sys.stderr)
        return 2
    out_root = Path(args.output).expanduser()
    out_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = out_root / f"run-{timestamp}-{uuid.uuid4().hex[:12]}"
    run.mkdir(exist_ok=False)
    write_text(run / "RUNNING.txt", "Conversion has not completed. If this marker remains, inspect the run; do not assume success.\n")
    deadline = time.monotonic() + args.batch_timeout
    env = _environment(args.tesseract)
    summary: dict[str, Any] = {"schema_version": "1.0", "run_id": run.name, "created_utc": datetime.now(timezone.utc).isoformat(),
                               "environment": env, "limits": {"max_file_bytes": MAX_BYTES, "max_pdf_pages": MAX_PAGES,
                               "max_inputs": MAX_FILES, "max_render_pixels": MAX_PIXELS, "dpi": args.dpi,
                               "page_timeout_seconds": args.page_timeout, "batch_timeout_seconds": args.batch_timeout},
                               "options": {"ocr_mode": "force" if args.force_ocr else "auto"},
                               "general_warnings": GENERAL_WARNINGS,
                               "files": [], "duplicates": [], "completed": False}
    all_rows: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], str] = {}
    used_ids: set[str] = set()
    any_failed = False
    for input_path in inputs:
        source_name = input_path.name
        pages: list[dict[str, Any]] = []
        file_error = None
        diagnostics = []
        digest = None
        size = None
        with tempfile.TemporaryDirectory(prefix="r04-input-") as staging:
            staged = Path(staging) / "source.pdf"
            try:
                digest, size = stage_input(input_path, staged, deadline)
            except Exception as exc:
                file_error = _error_from_exception(exc)
            duplicate_key = (source_name, digest) if digest else None
            if duplicate_key is not None and duplicate_key in seen:
                summary["duplicates"].append({"source_path": str(input_path), "file_id": seen[duplicate_key],
                                              "reason": "same name and SHA-256 already processed"})
                print(f"DUPLICATE {source_name}: same name and content; skipped", flush=True)
                continue
            base_id = f"{slug(source_name)}--{digest}" if digest else f"{slug(source_name)}--unreadable-{uuid.uuid4().hex[:12]}"
            file_id = base_id
            suffix = 2
            while file_id in used_ids:
                file_id = f"{base_id}-{suffix}"
                suffix += 1
            used_ids.add(file_id)
            if duplicate_key is not None:
                seen[duplicate_key] = file_id
            directory = run / file_id
            directory.mkdir()
            total = None
            selected: list[int] = []
            if file_error is None:
                remaining = deadline - time.monotonic()
                inspected, diag, failure = run_worker(["inspect", str(staged), str(MAX_PAGES)], min(args.page_timeout, remaining))
                if diag:
                    diagnostics.append({"step": "inspect", "stderr": diag})
                if failure:
                    file_error = {"error_code": failure, "error": "PDF preflight did not complete within its limit or the worker failed."}
                elif not inspected or not inspected.get("ok"):
                    file_error = {"error_code": (inspected or {}).get("error_code", "invalid_pdf"),
                                  "error": (inspected or {}).get("error", "PDF could not be read.")}
                else:
                    total = inspected["page_count"]
                    selected = args.pages if args.pages is not None else list(range(1, total + 1))
                    if any(number > total for number in selected):
                        file_error = {"error_code": "page_selection_out_of_range", "error": f"Selected page exceeds this PDF's {total} pages."}
            if file_error is None:
                assert total is not None
                print(f"PROCESS {source_name}: {len(selected)}/{total} page(s)", flush=True)
                for number in selected:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        page = _failed_page(number, "batch_timeout", "Batch deadline reached before this page was processed.")
                    else:
                        timeout = min(args.page_timeout, remaining)
                        outcome, diag, failure = run_worker(["page", str(staged), str(number), str(args.dpi), str(MAX_PIXELS),
                                                             args.tesseract, str(max(1, args.page_timeout - 2)),
                                                             "force" if args.force_ocr else "auto"], timeout)
                        if diag:
                            diagnostics.append({"step": f"page_{number}", "stderr": diag})
                        if failure:
                            page = _failed_page(number, failure, f"Page worker did not complete within {timeout:.1f} seconds or exited unexpectedly.")
                        elif not outcome or outcome.get("ok") is False:
                            page = _failed_page(number, (outcome or {}).get("error_code", "worker_failed"),
                                                (outcome or {}).get("error", "Page worker failed."))
                        else:
                            page = outcome
                            tsv = page.pop("ocr_tsv", None)
                            if tsv is not None:
                                relative = f"ocr/page-{number:04d}.tsv"
                                write_text(directory / relative, tsv)
                                page["ocr"]["tsv_file"] = relative
                            for alternate in page.get("ocr_alternates", []):
                                alt_tsv = alternate.pop("tsv", None)
                                if alt_tsv is not None:
                                    alt_path = f"ocr/page-{number:04d}-alternative-psm{alternate['psm']}.tsv"
                                    write_text(directory / alt_path, alt_tsv)
                                    alternate["tsv_file"] = alt_path
                    pages.append(page)
                    print(f"  p{number}: {page['route']} / {page['status']}" + (f" ({page.get('error_code')})" if page['status'] == 'failed' else ""), flush=True)
                raw, clean = text_outputs(pages)
                write_text(directory / "raw.txt", raw)
                write_text(directory / "clean.txt", clean)
                docx_data = Path(staging) / "docx-input.json"
                write_json(docx_data, {"source_name": source_name, "pages": pages, "total": total})
                remaining = deadline - time.monotonic()
                output, diag, failure = run_worker(["docx", str(docx_data), str(directory / "converted.docx")],
                                                   min(args.page_timeout, remaining))
                if diag:
                    diagnostics.append({"step": "docx", "stderr": diag})
                if failure or not output or not output.get("ok"):
                    file_error = {"error_code": "docx_write_failed", "error": (failure or (output or {}).get("error", "DOCX worker failed."))}
                    (directory / "converted.docx.tmp").unlink(missing_ok=True)
            page_failures = sum(p["status"] == "failed" for p in pages)
            if file_error or page_failures:
                any_failed = True
                status = "partial" if pages and page_failures < len(pages) and not file_error else "failed"
            elif any(p["status"] == "review" for p in pages) or (total and len(selected) != total):
                status = "review"
            else:
                status = "ok"
            record = {"schema_version": "1.0", "file_id": file_id, "source_name": source_name,
                      "source_path_at_run": str(input_path), "sha256": digest, "source_bytes": size,
                      "status": status, "error": file_error, "page_count": total, "selected_pages": selected,
                      "selection_is_partial": bool(total and len(selected) != total),
                      "unselected_pages": [n for n in range(1, total + 1) if n not in selected] if total else [],
                      "coordinate_system": "PDF page points; origin top-left, x right, y down; approximate OCR boxes",
                      "general_warnings": GENERAL_WARNINGS,
                      "pages": pages, "worker_diagnostics": diagnostics}
            write_json(directory / "qa.json", record)
            rows = page_rows(file_id, pages, file_error)
            # Include a separate row for a document-writing failure after page processing.
            if file_error and pages:
                rows += page_rows(file_id, [], file_error)
            write_csv(directory / "qa.csv", rows)
            all_rows.extend(rows)
            summary["files"].append({"file_id": file_id, "source_name": source_name, "sha256": digest,
                                     "status": status, "page_count": total, "selected_pages": selected,
                                     "selection_is_partial": record["selection_is_partial"], "error": file_error,
                                     "directory": file_id})
            if file_error:
                print(f"FAILED {source_name}: {file_error['error_code']}: {file_error['error']}", file=sys.stderr, flush=True)
    summary["completed"] = True
    summary["status"] = "failed_or_partial" if any_failed else ("review" if any(f["status"] == "review" for f in summary["files"]) else "ok")
    write_json(run / "batch.json", summary)
    write_csv(run / "batch.csv", all_rows)
    (run / "RUNNING.txt").unlink()
    print(f"RUN: {run.resolve()}")
    print(f"STATUS: {summary['status']} (human review is always required)")
    return 2 if any_failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="r04", description="Offline PDF text/OCR to editable DOCX with page-level QA.")
    sub = parser.add_subparsers(dest="command", required=True)
    cv = sub.add_parser("convert", help="Convert files or PDFs directly inside directories; no recursion.")
    cv.add_argument("inputs", nargs="+", help="One or more PDF files or directories.")
    cv.add_argument("-o", "--output", required=True, help="Output root; a fresh run directory is always created.")
    cv.add_argument("--pages", type=parse_pages, help="1-based selection applied to every input, e.g. 1,3-5.")
    cv.add_argument("--dpi", type=bounded_int(150, 350), default=300, help="OCR rendering DPI (default 300).")
    cv.add_argument("--page-timeout", type=bounded_int(2, 180), default=45, help="Preflight/page timeout in seconds (default 45).")
    cv.add_argument("--batch-timeout", type=bounded_int(5, 1800), default=600, help="Total batch budget in seconds (default 600).")
    cv.add_argument("--tesseract", default="tesseract", help="Local executable name or path (default: tesseract).")
    cv.add_argument("--force-ocr", action="store_true", help="OCR every selected page even when it has a usable text layer; native text is retained in QA.")
    args = parser.parse_args(argv)
    try:
        return convert(args)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
