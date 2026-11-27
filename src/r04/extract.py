"""Page extraction. PDF and OCR work run only inside a bounded child process."""
from __future__ import annotations

import csv
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import pdfplumber
import pypdfium2
from pypdf import PdfReader

from .layout import build_blocks, build_ocr_blocks

MAX_WORDS = 20_000
MAX_NATIVE_CHARACTERS = 250_000


def inspect_pdf(path: str, maximum_pages: int) -> dict[str, Any]:
    reader = PdfReader(path, strict=False)
    if reader.is_encrypted:
        return {"ok": False, "error_code": "encrypted_pdf", "error": "Encrypted PDFs are not supported, even if a password is known."}
    count = len(reader.pages)
    if count < 1:
        return {"ok": False, "error_code": "empty_pdf", "error": "PDF has no pages."}
    if count > maximum_pages:
        return {"ok": False, "error_code": "page_limit", "error": f"PDF has {count} pages; the configured limit is {maximum_pages}."}
    return {"ok": True, "page_count": count}


def assess_native(text: str, word_count: int) -> dict[str, Any]:
    nonspace = [c for c in text if not c.isspace()]
    alnum = sum(c.isalnum() for c in nonspace)
    printable = sum(c.isprintable() and c not in "\ufffd\x00" for c in nonspace) / max(1, len(nonspace))
    alpha_words = re.findall(r"[A-Za-z]+", text)
    singles = sum(len(w) == 1 and w.lower() not in {"a", "i"} for w in alpha_words) / max(1, len(alpha_words))
    usable = alnum >= 25 and word_count >= 4 and printable >= 0.95 and singles <= 0.55
    reasons = []
    if alnum < 25:
        reasons.append("fewer than 25 alphanumeric characters")
    if word_count < 4:
        reasons.append("fewer than four geometric words")
    if printable < 0.95:
        reasons.append("low printable-character ratio")
    if singles > 0.55:
        reasons.append("many isolated single-letter tokens")
    return {"usable": usable, "alphanumeric_characters": alnum, "geometric_words": word_count,
            "printable_ratio": round(printable, 4), "isolated_single_letter_ratio": round(singles, 4),
            "decision": "usable native layer" if usable else "; ".join(reasons)}


def _native(path: str, page_number: int) -> dict[str, Any]:
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[page_number - 1]
        chars = page.chars
        if len(chars) > MAX_NATIVE_CHARACTERS:
            raise ValueError(f"Native character limit exceeded ({len(chars)} > {MAX_NATIVE_CHARACTERS}).")
        raw = page.extract_text() or ""
        if len(raw) > MAX_NATIVE_CHARACTERS:
            raise ValueError("Native text limit exceeded.")
        words = page.extract_words(x_tolerance=2, y_tolerance=3, extra_attrs=["fontname", "size"])
        if len(words) > MAX_WORDS:
            raise ValueError(f"Native word limit exceeded ({len(words)} > {MAX_WORDS}).")
        images = []
        for img in page.images[:500]:
            images.append({"bbox": [round(float(img.get(k, 0)), 2) for k in ("x0", "top", "x1", "bottom")]})
        vector_counts = {"lines": len(page.lines), "rectangles": len(page.rects), "curves": len(page.curves)}
        return {"width": float(page.width), "height": float(page.height), "rotation": int(page.rotation),
                "raw": raw, "words": words, "images": images, "image_count": len(page.images),
                "vector_counts": vector_counts, "annotation_count": len(page.annots or [])}


def _parse_tsv(tsv: str, width: float, height: float, image_width: int, image_height: int, psm: int) -> dict[str, Any]:
    # Tesseract TSV does not CSV-escape quotation marks in the text column.
    rows = csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)
    words, lines, confidences = [], OrderedDict(), []
    for row in rows:
        value = row.get("text", "").strip()
        if row.get("level") != "5" or not value:
            continue
        try:
            x0 = float(row["left"]) * width / image_width
            top = float(row["top"]) * height / image_height
            x1 = (float(row["left"]) + float(row["width"])) * width / image_width
            bottom = (float(row["top"]) + float(row["height"])) * height / image_height
            confidence = float(row.get("conf", "-1"))
        except (TypeError, ValueError, KeyError):
            continue
        if confidence >= 0:
            confidences.append(confidence)
        key = tuple(row.get(k, "") for k in ("page_num", "block_num", "par_num", "line_num"))
        words.append({"text": value, "x0": x0, "top": top, "x1": x1, "bottom": bottom,
                      "size": bottom - top, "fontname": "ocr", "confidence": confidence,
                      "line_key": key, "paragraph_key": key[:3]})
        lines.setdefault(key, []).append(value)
        if len(words) > MAX_WORDS:
            raise RuntimeError(f"OCR word limit exceeded ({MAX_WORDS}).")
    raw = "\n".join(" ".join(line) for line in lines.values())
    if len(raw) > MAX_NATIVE_CHARACTERS:
        raise RuntimeError("OCR text limit exceeded.")
    # This is a routing heuristic, not a measured accuracy or a language model.
    score = sum(max(0.0, w["confidence"]) / 100 for w in words
                if w["confidence"] >= 30 and len(re.sub(r"[^A-Za-z0-9]", "", w["text"])) >= 2)
    return {"psm": psm, "raw": raw, "words": words, "tsv": tsv,
            "mean_confidence": round(sum(confidences) / len(confidences), 2) if confidences else None,
            "word_count": len(words), "selection_score": round(score, 2)}


def _ocr(path: str, page_number: int, dpi: int, max_pixels: int, executable: str, timeout: int):
    resolved = shutil.which(executable)
    if not resolved:
        raise RuntimeError(f"Tesseract executable not found: {executable}")
    started = time.monotonic()
    with pypdfium2.PdfDocument(path) as pdf:
        page = pdf[page_number - 1]
        try:
            width, height = page.get_size()
            px_w, px_h = math.ceil(width * dpi / 72), math.ceil(height * dpi / 72)
            if width <= 0 or height <= 0 or px_w * px_h > max_pixels or max(px_w, px_h) > 10_000:
                raise RuntimeError(f"Rendering limit exceeded: {px_w} x {px_h} pixels (limit {max_pixels:,}).")
            with tempfile.TemporaryDirectory(prefix="r04-ocr-") as tmp:
                image_path = Path(tmp) / "page.png"
                bitmap = page.render(scale=dpi / 72)
                try:
                    image = bitmap.to_pil()
                    try:
                        image_width, image_height = image.size
                        image.save(image_path, format="PNG")
                    finally:
                        image.close()
                finally:
                    bitmap.close()
                env = os.environ.copy()
                env["OMP_THREAD_LIMIT"] = "1"

                def recognize(psm: int) -> dict[str, Any]:
                    remaining = timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        raise RuntimeError(f"OCR exceeded {timeout}s.")
                    try:
                        run = subprocess.run([resolved, str(image_path), "stdout", "-l", "eng", "--psm", str(psm), "tsv"],
                                             capture_output=True, timeout=remaining, check=False, env=env)
                    except subprocess.TimeoutExpired as exc:
                        raise RuntimeError(f"Tesseract exceeded the {timeout}s page OCR budget.") from exc
                    if run.returncode != 0:
                        raise RuntimeError(f"Tesseract failed (exit {run.returncode}): {run.stderr.decode('utf-8', 'replace')[:1000]}")
                    if len(run.stdout) > 25_000_000:
                        raise RuntimeError("OCR TSV output exceeded 25 MB.")
                    return _parse_tsv(run.stdout.decode("utf-8", "replace"), width, height, image_width, image_height, psm)

                candidates = [recognize(3)]
                first = candidates[0]
                if first["word_count"] < 20 or (first["mean_confidence"] is not None and first["mean_confidence"] < 75):
                    candidates.append(recognize(6))
                chosen = max(candidates, key=lambda c: c["selection_score"])
                if not chosen["raw"].strip():
                    raise RuntimeError("OCR returned no text; the page may be blank or unreadable.")
                alternate = [c for c in candidates if c is not chosen]
                chosen.update({"width": width, "height": height, "image_pixels": [image_width, image_height],
                               "candidates": [{"psm": c["psm"], "word_count": c["word_count"],
                                               "mean_confidence": c["mean_confidence"], "selection_score": c["selection_score"],
                                               "selected": c is chosen} for c in candidates],
                               "alternates": alternate})
                return chosen
        finally:
            page.close()

def extract_page(path: str, page_number: int, dpi: int, max_pixels: int, executable: str, timeout: int, ocr_mode: str = "auto") -> dict[str, Any]:
    if ocr_mode not in {"auto", "force"}:
        raise ValueError("OCR mode must be auto or force.")
    warnings: list[str] = []
    native_error = None
    native: dict[str, Any] = {"raw": "", "words": [], "images": [], "image_count": 0, "rotation": 0}
    try:
        native = _native(path, page_number)
    except Exception as exc:
        native_error = f"{type(exc).__name__}: {exc}"
        warnings.append("native_extraction_error")
    quality = assess_native(native["raw"], len(native["words"]))
    result: dict[str, Any] = {"page": page_number, "native_raw_text": native["raw"], "native_quality": quality,
                              "image_count": native.get("image_count", 0), "image_bboxes": native.get("images", []),
                              "vector_counts": native.get("vector_counts", {}),
                              "annotation_count": native.get("annotation_count", 0),
                              "rotation_degrees": native.get("rotation", 0), "warnings": warnings,
                              "native_error": native_error, "ocr": None}
    if native.get("image_count", 0) > 500:
        warnings.append("image_bbox_list_truncated")
    if native.get("rotation", 0):
        warnings.append("rotated_page_check_geometry")
    if any(native.get("vector_counts", {}).values()):
        warnings.extend(["vector_graphics_not_reproduced", "visual_content_not_reproduced"])
    if native.get("annotation_count", 0):
        warnings.append("annotations_or_links_not_reproduced")
    if quality["usable"] and ocr_mode == "auto":
        route, raw, words = "native", native["raw"], native["words"]
        width, height = native["width"], native["height"]
        if native["image_count"]:
            warnings.extend(["visual_content_not_reproduced", "image_text_not_separately_ocrd"])
            if any(max(0, im["bbox"][2]-im["bbox"][0]) * max(0, im["bbox"][3]-im["bbox"][1]) > .5 * width * height for im in native["images"]):
                warnings.append("native_layer_may_be_preexisting_ocr")
    else:
        route = "ocr"
        if ocr_mode == "force":
            warnings.append("ocr_forced_native_layer_bypassed" if quality["usable"] else "ocr_forced")
        if not quality["usable"]:
            warnings.append("native_layer_unusable_or_missing")
        try:
            ocr = _ocr(path, page_number, dpi, max_pixels, executable, timeout)
        except Exception as exc:
            warnings[:] = list(dict.fromkeys(warnings))
            result.update({"status": "failed", "route": "ocr", "raw_text": "", "blocks": [],
                           "error_code": "ocr_failed", "error": f"{type(exc).__name__}: {exc}",
                           "width_pt": native.get("width"), "height_pt": native.get("height")})
            return result
        raw, words, width, height = ocr["raw"], ocr["words"], ocr["width"], ocr["height"]
        result["ocr"] = {"engine": "tesseract", "language": "eng", "mode": ocr_mode, "psm": ocr["psm"], "dpi": dpi,
                         "mean_word_confidence": ocr["mean_confidence"], "word_count": ocr["word_count"],
                         "rendered_pixels": ocr["image_pixels"], "candidates": ocr["candidates"],
                         "selection_method": "confidence-weighted count of alphanumeric tokens; heuristic, not accuracy"}
        result["ocr_tsv"] = ocr["tsv"]  # moved into a separate file by the parent
        result["ocr_alternates"] = [{"psm": c["psm"], "raw_text": c["raw"], "tsv": c["tsv"]} for c in ocr["alternates"]]
        warnings.extend(["ocr_text_unverified", "visual_content_not_reproduced"])
        if len(ocr["candidates"]) > 1:
            warnings.append("ocr_segmentation_selected_heuristically")
        if ocr["mean_confidence"] is not None and ocr["mean_confidence"] < 85:
            warnings.append("low_ocr_confidence")
    if route == "ocr":
        blocks, geometry = build_ocr_blocks(words, width, height)
        warnings.append("ocr_reading_order_and_tables_unverified")
    else:
        blocks, geometry = build_blocks(words, width, height, "native_pdf_text")
    if not blocks:
        warnings[:] = list(dict.fromkeys(warnings))
        result.update({"status": "failed", "route": route, "raw_text": raw, "blocks": [],
                       "error_code": "no_geometric_blocks", "error": "Text was found but no geometric blocks could be constructed.",
                       "width_pt": round(width, 2), "height_pt": round(height, 2)})
        return result
    if geometry["columns"] == 2:
        warnings.append("multi_column_order_is_heuristic")
    if geometry["table_candidates"]:
        warnings.append("table_candidates_require_review")
    if geometry["line_end_hyphens"]:
        warnings.append("line_end_hyphens_not_resolved")
    if any(b["kind"] == "note" for b in blocks):
        warnings.append("possible_notes_are_not_native_footnotes")
    # A warning is not a measurement of correctness. Every output still requires human review.
    warnings[:] = list(dict.fromkeys(warnings))
    result.update({"status": "review" if warnings else "ok", "route": route, "raw_text": raw,
                   "width_pt": round(width, 2), "height_pt": round(height, 2), "blocks": blocks,
                   "layout": geometry, "error_code": None, "error": None})
    return result
