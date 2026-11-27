"""Internal worker protocol. Invoked by the CLI in a separate process."""
from __future__ import annotations

import argparse
import json
import sys
from .extract import inspect_pdf, extract_page
from pathlib import Path
from .outputs import create_docx


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    pre = sub.add_parser("inspect")
    pre.add_argument("path")
    pre.add_argument("max_pages", type=int)
    page = sub.add_parser("page")
    page.add_argument("path")
    page.add_argument("number", type=int)
    page.add_argument("dpi", type=int)
    page.add_argument("max_pixels", type=int)
    page.add_argument("tesseract")
    page.add_argument("ocr_timeout", type=int)
    page.add_argument("ocr_mode", choices=("auto", "force"))
    docx = sub.add_parser("docx")
    docx.add_argument("data_path")
    docx.add_argument("output_path")
    args = parser.parse_args()
    try:
        if args.action == "inspect":
            result = inspect_pdf(args.path, args.max_pages)
        elif args.action == "page":
            result = extract_page(args.path, args.number, args.dpi, args.max_pixels, args.tesseract, args.ocr_timeout, args.ocr_mode)
        else:
            with open(args.data_path, encoding="utf-8") as stream:
                data = json.load(stream)
            create_docx(Path(args.output_path), data["source_name"], data["pages"], data["total"])
            result = {"ok": True}
    except Exception as exc:
        result = {"ok": False, "error_code": "worker_exception", "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
