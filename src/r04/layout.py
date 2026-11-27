"""Conservative geometric layout inference; never claim semantic certainty."""
from __future__ import annotations

import math
import re
import statistics
import unicodedata
from typing import Any

LIST_RE = re.compile(r"^\s*(?:[•●▪◦*\-–]\s+|\(\d{1,3}\)\s+|\d{1,3}[.)]\s+|\([a-zA-Z]\)\s+|[a-zA-Z][.)]\s+)")
NOTE_RE = re.compile(r"^\s*(?:[*†‡]|\d{1,2}[.)])\s*\S")


def clean_text(value: str) -> str:
    """Normalize presentation, not spelling, hyphenation, or content."""
    value = unicodedata.normalize("NFC", value).replace("\u00a0", " ")
    value = "".join(c for c in value if c in "\n\t" or (ord(c) >= 32 and ord(c) != 127))
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in value.splitlines()).strip()


def union(items: list[dict[str, Any]]) -> list[float]:
    return [round(min(a["x0"] for a in items), 2), round(min(a["top"] for a in items), 2),
            round(max(a["x1"] for a in items), 2), round(max(a["bottom"] for a in items), 2)]


def _line(words: list[dict[str, Any]]) -> dict[str, Any]:
    words = sorted(words, key=lambda w: w["x0"])
    bbox = union(words)
    sizes = [float(w.get("size") or (w["bottom"] - w["top"])) for w in words]
    return {"text": " ".join(w["text"] for w in words), "x0": bbox[0], "top": bbox[1],
            "x1": bbox[2], "bottom": bbox[3], "size": statistics.median(sizes),
            "bold": sum("bold" in str(w.get("fontname", "")).lower() for w in words) >= len(words) / 2,
            "words": words}


def _rows(words: list[dict[str, Any]], width: float) -> list[dict[str, Any]]:
    # Tolerance is in page points, not rendered pixels.
    rows: list[dict[str, Any]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if not rows or abs(w["top"] - rows[-1]["anchor"]) > 3.0:
            rows.append({"anchor": w["top"], "words": [w]})
        else:
            rows[-1]["words"].append(w)
    for row in rows:
        ordered = sorted(row["words"], key=lambda w: w["x0"])
        segments: list[list[dict[str, Any]]] = [[]]
        for word in ordered:
            if segments[-1] and word["x0"] - segments[-1][-1]["x1"] > max(19.0, width * 0.035):
                segments.append([])
            segments[-1].append(word)
        row["segments"] = [_line(s) for s in segments if s]
        row["top"] = min(w["top"] for w in ordered)
        row["bottom"] = max(w["bottom"] for w in ordered)
    return rows


def _tables(rows: list[dict[str, Any]]) -> dict[int, tuple[int, dict[str, Any]]]:
    """Find strictly aligned, contiguous, numeric borderless tables.

    Rows are not dropped: their text is moved into an editable candidate table.
    Merged cells and nonnumeric tables are intentionally not guessed.
    """
    found: dict[int, tuple[int, dict[str, Any]]] = {}
    i = 0
    while i < len(rows):
        seg = rows[i]["segments"]
        if not 2 <= len(seg) <= 6:
            i += 1
            continue
        starts = [s["x0"] for s in seg]
        j = i + 1
        while j < len(rows):
            other = rows[j]["segments"]
            delta_y = rows[j]["top"] - rows[j - 1]["top"]
            height = max(6.0, rows[j-1]["bottom"] - rows[j-1]["top"])
            if (len(other) != len(seg) or delta_y > max(30.0, 3.0 * height)
                    or any(abs(a - b["x0"]) > 18 for a, b in zip(starts, other))):
                break
            j += 1
        run = rows[i:j]
        # A merely aligned pair of prose columns is not a table. Require a
        # predominantly numeric final column, not just digits in an address.
        numeric = sum(bool(re.fullmatch(r"[+−-]?\d[\d,.%]*", row["segments"][-1]["text"].strip())) for row in run)
        if len(run) >= 3 and numeric >= 2 and numeric / len(run) >= 0.6:
            cells = [[{"text": clean_text(cell["text"]),
                       "bbox": [cell["x0"], cell["top"], cell["x1"], cell["bottom"]]}
                      for cell in row["segments"]] for row in run]
            all_segments = [c for row in run for c in row["segments"]]
            text = "\n".join("\t".join(c["text"] for c in row) for row in cells)
            found[i] = (j, {"kind": "table", "bbox": union(all_segments),
                             "clean_text": text, "raw_text": text, "cells": cells,
                             "detection": "aligned_numeric_rows_candidate"})
            i = j
        else:
            i += 1
    return found


def _column_boundary(rows: list[dict[str, Any]], table_rows: set[int], width: float) -> float | None:
    candidates = []
    for fraction in [0.38, 0.40, 0.42, 0.44, 0.46, 0.48, 0.50, 0.52, 0.54, 0.56, 0.58, 0.60, 0.62]:
        x = width * fraction
        words = [w for i, row in enumerate(rows) if i not in table_rows for w in row["words"]]
        if len(words) < 40:
            continue
        left = sum(w["x1"] < x - 4 for w in words)
        right = sum(w["x0"] > x + 4 for w in words)
        cross = sum(w["x0"] < x < w["x1"] for w in words)
        paired = sum(any(s["x1"] < x for s in r["segments"]) and
                     any(s["x0"] > x for s in r["segments"])
                     for i, r in enumerate(rows) if i not in table_rows)
        if left >= 15 and right >= 15 and paired >= 3 and cross <= max(2, len(words) * 0.035):
            candidates.append((cross + abs(fraction - 0.5) * 10, x))
    return min(candidates)[1] if candidates else None


def _events(rows: list[dict[str, Any]], tables: dict[int, tuple[int, dict[str, Any]]], width: float):
    table_rows = {k for i, (j, _) in tables.items() for k in range(i, j)}
    boundary = _column_boundary(rows, table_rows, width)
    raw_events: list[dict[str, Any]] = []
    i = 0
    while i < len(rows):
        if i in tables:
            end, table = tables[i]
            raw_events.append({"table": table, "top": table["bbox"][1], "bottom": table["bbox"][3]})
            i = end
        else:
            raw_events.append({"segments": rows[i]["segments"], "top": rows[i]["top"], "bottom": rows[i]["bottom"]})
            i += 1
    if boundary is None:
        output = []
        for event in raw_events:
            output.extend([event["table"]] if "table" in event else event["segments"])
        return output, None
    output, left, right = [], [], []

    def flush():
        output.extend(left)
        output.extend(right)
        left.clear()
        right.clear()

    prev_bottom = None
    for event in raw_events:
        if prev_bottom is not None and event["top"] - prev_bottom > 58:
            flush()
        prev_bottom = event["bottom"]
        if "table" in event:
            flush()
            output.append(event["table"])
            continue
        segments = event["segments"]
        wide = [s for s in segments if s["x0"] < boundary < s["x1"]]
        if wide:
            flush()
            output.extend(segments)
            continue
        for segment in segments:
            (left if segment["x1"] <= boundary else right).append(segment)
    flush()
    return output, round(boundary, 2)


def _kind(line: dict[str, Any], page_height: float, body_size: float, source: str) -> str:
    text = line["text"].strip()
    if re.match(r"^(?:notes?|footnotes?)\s*:", text, re.IGNORECASE):
        return "note"
    if re.match(r"^[*†‡]\S", text) and line["size"] <= body_size * 1.05:
        return "note"
    if line["top"] > page_height * 0.70 and NOTE_RE.match(text) and line["size"] <= body_size * 1.05:
        return "note"
    if LIST_RE.match(text):
        return "list"
    letters = [c for c in text if c.isalpha()]
    upper = len(letters) >= 4 and sum(c.isupper() for c in letters) / len(letters) > 0.90
    if len(text) <= 100 and not re.search(r"[.!?]$", text):
        if upper or (source != "tesseract_ocr" and len(letters) >= 3 and (line.get("bold") or line["size"] >= body_size * 1.27)):
            return "heading"
    return "paragraph"


def _join_lines(lines: list[dict[str, Any]]) -> str:
    if not lines:
        return ""
    text = clean_text(lines[0]["text"])
    for line in lines[1:]:
        # Do not guess whether a line-end hyphen is part of a word.
        separator = "\n" if text.endswith(("-", "‐", "‑")) else " "
        text += separator + clean_text(line["text"])
    return text


def build_blocks(words: list[dict[str, Any]], width: float, height: float, source: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    usable_words = []
    for w in words:
        try:
            if (str(w.get("text", "")).strip() and all(math.isfinite(float(w[k])) for k in ("x0", "x1", "top", "bottom"))):
                usable_words.append(w)
        except (ValueError, TypeError, KeyError):
            continue
    if not usable_words:
        return [], {"columns": 1, "table_candidates": 0, "line_end_hyphens": False}
    rows = _rows(usable_words, width)
    tables = _tables(rows)
    ordered, boundary = _events(rows, tables, width)
    sizes = [w.get("size") or (w["bottom"] - w["top"]) for w in usable_words]
    body_size = statistics.median(float(s) for s in sizes if float(s) > 0)
    blocks: list[dict[str, Any]] = []
    buffer: list[dict[str, Any]] = []
    buffer_kind = "paragraph"

    def flush_buffer():
        nonlocal buffer
        if not buffer:
            return
        text = _join_lines(buffer)
        blocks.append({"kind": buffer_kind, "bbox": union(buffer), "raw_text": "\n".join(l["text"] for l in buffer),
                       "clean_text": text, "lines": [{"text": l["text"], "bbox": [l["x0"], l["top"], l["x1"], l["bottom"]]} for l in buffer]})
        buffer = []

    for event in ordered:
        if event.get("kind") == "table":
            flush_buffer()
            blocks.append(event)
            continue
        kind = _kind(event, height, body_size, source)
        join = False
        if buffer and buffer_kind in ("paragraph", "note") and kind == buffer_kind:
            previous = buffer[-1]
            gap = event["top"] - previous["bottom"]
            same_indent = abs(event["x0"] - previous["x0"]) <= 20
            first_line_indent = len(buffer) == 1 and previous["x0"] > event["x0"] and not re.search(r"[.!?:]$", previous["text"])
            new_indent_after_sentence = (event["x0"] > previous["x0"] + 11 and re.search(r"[.!?]$", previous["text"]))
            join = -1 <= gap <= max(8.0, body_size * 0.9) and (same_indent or first_line_indent) and not new_indent_after_sentence
        if not join:
            flush_buffer()
            buffer_kind = kind
        buffer.append(event)
    flush_buffer()
    for index, block in enumerate(blocks, 1):
        block["id"] = f"b{index:04d}"
        block["source"] = source
    return blocks, {"columns": 2 if boundary is not None else 1, "column_boundary_x": boundary,
                    "table_candidates": len(tables),
                    "line_end_hyphens": any("\n" in b["clean_text"] and "-\n" in b["clean_text"] for b in blocks)}


def build_ocr_blocks(words: list[dict[str, Any]], width: float, height: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Preserve Tesseract's line and paragraph order; do not re-sort noisy boxes.

    OCR tables are not inferred here; the original TSV is retained for review.
    """
    from collections import OrderedDict
    groups: dict[tuple, list[dict[str, Any]]] = OrderedDict()
    for word in words:
        groups.setdefault(tuple(word["line_key"]), []).append(word)
    lines: list[dict[str, Any]] = []
    for key, members in groups.items():
        line = _line(members)
        # The engine already supplies a reading order for words on each line.
        line["text"] = " ".join(w["text"] for w in members)
        line["paragraph_key"] = key[:3]
        lines.append(line)
    if not lines:
        return [], {"columns": None, "table_candidates": 0, "line_end_hyphens": False}
    sizes = [float(w["size"]) for w in words if float(w["size"]) > 0]
    body_size = statistics.median(sizes) if sizes else 10.0
    blocks: list[dict[str, Any]] = []
    buffer: list[dict[str, Any]] = []
    buffer_kind = "paragraph"

    def flush():
        nonlocal buffer
        if not buffer:
            return
        confidences = [w["confidence"] for line in buffer for w in line["words"] if w["confidence"] >= 0]
        blocks.append({"kind": buffer_kind, "bbox": union(buffer), "raw_text": "\n".join(l["text"] for l in buffer),
                       "clean_text": _join_lines(buffer), "source": "tesseract_ocr",
                       "mean_word_confidence": round(sum(confidences) / len(confidences), 2) if confidences else None,
                       "lines": [{"text": l["text"], "bbox": [l["x0"], l["top"], l["x1"], l["bottom"]]} for l in buffer]})
        buffer = []

    for line in lines:
        kind = _kind(line, height, body_size, "tesseract_ocr")
        if buffer:
            prev = buffer[-1]
            gap = line["top"] - prev["bottom"]
            if (line["paragraph_key"] != prev["paragraph_key"] or gap > max(12.0, body_size * 1.3)
                    or kind != buffer_kind or kind in ("heading", "list")):
                flush()
        if not buffer:
            buffer_kind = kind
        buffer.append(line)
    flush()
    for index, block in enumerate(blocks, 1):
        block["id"] = f"b{index:04d}"
    return blocks, {"columns": None, "column_boundary_x": None, "table_candidates": 0,
                    "line_end_hyphens": any("-\n" in b["clean_text"] for b in blocks),
                    "ordering": "Tesseract TSV block/paragraph/line order"}
