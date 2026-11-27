# Operator and implementation reference

## Interface

```text
PYTHONPATH=src python -m r04 convert INPUT [INPUT ...] -o OUTPUT_ROOT
    [--pages 1,3-5] [--dpi 150..350] [--page-timeout 2..180]
    [--batch-timeout 5..1800] [--tesseract EXECUTABLE] [--force-ocr]
```

Inputs may be PDF files or directories; directory scanning is non-recursive, sorted, and includes files with a `.pdf` extension regardless of case. The supplied PDF must start with `%PDF-`. The same 1-based `--pages` selection is applied to every input; selection outside a PDF's actual page count fails that file. A PDF with more than 100 pages is rejected even when only a few pages are selected. Encrypted PDFs are rejected, including those with known passwords. No passwords are accepted.

Each invocation makes a fresh run directory. Identical **basename plus content hash** entries in one batch are skipped and recorded as duplicates. Different names are processed even if their contents are the same; normalized-name collisions are disambiguated. No source files are modified.

Exit **0** means the run finished without a file/page failure; it may still be `review` and it is not a correctness guarantee. Exit **2** covers argument/input problems or at least one failed/partial file. Inspect `batch.json`, each `qa.json`, and stderr. A remaining `RUNNING.txt` indicates an interrupted/incomplete run; its absence does not mean the content is correct. The process may leave temporary material on abnormal termination.

## Routing and layout

1. Each input is copied into temporary storage while calculating SHA-256, limited to 50 MiB. A worker inspects page count and encryption. A separate worker handles each selected page.
2. `pdfplumber` extracts existing text and geometric words. A native layer is heuristically considered usable when it has at least 25 alphanumeric characters, at least 4 words, at least 95% printable nonspace characters and at most 55% isolated non-`a`/`i` English-letter tokens. These checks do **not** establish correctness. A scanned page can already have an inaccurate searchable OCR layer.
3. Otherwise, PDFium renders the entire page at 300 dpi by default and Tesseract runs locally using `eng`. `--force-ocr` bypasses even an apparently usable native layer; native text remains in QA but is not merged into the DOCX. OCR uses segmentation mode 3. If it yields fewer than 20 words or mean confidence below 75, mode 6 is also tried. The selected candidate maximizes a confidence-weighted count of alphanumeric tokens of length at least two with confidence at least 30. This is a routing heuristic, biased toward more recognized tokens, **not a measured accuracy score**. The chosen TSV and any alternative TSV/text are retained. A successful OCR run can still omit, corrupt, or hallucinate text.
4. Native text is grouped geometrically into lines/blocks; simple column order, headings, lists, and possible notes are inferred. Only closely aligned native-text rows with 2–6 segments, at least 3 rows, and a predominantly numeric last column become candidate editable tables. OCR table structure is not reconstructed. Most other tables, merged cells, complex layouts, forms, equations, images and graphics can be flattened, misordered or omitted. Detection can fail without a page-specific warning. Notes are ordinary paragraphs, not actual Word footnotes. Original formatting, page size, headers/footers, and pagination are not preserved faithfully. A source page may span multiple Word pages.
5. An editable DOCX is created from scratch, with source-page and block markers and a review notice. `clean.txt` applies NFC and basic whitespace normalization and joins some lines without guessing how to resolve line-end hyphens. `raw.txt` is the extraction engine's text, not the original PDF bytes. Figures and images are not embedded in the output.

The pipeline does not try to detect handwriting, infer meaning from diagrams, reconstruct charts, validate numerical correctness, or reliably handle right-to-left/multilingual OCR. English is the only configured OCR language. Blank/unreadable pages that yield no OCR text are failed rather than silently marked complete.

## Output and provenance

- `run-*/batch.json` records environment versions, options, limits, input status, selected pages, SHA-256 and duplicate entries; `batch.csv` gives one row per page or file error.
- Each hashed document directory has `qa.json` and `qa.csv`; `qa.json` includes general warnings, file/page errors, `native_raw_text`, raw extraction, blocks, approximate PDF-point bounding boxes, OCR choices and diagnostics. Coordinates use top-left origin; rotated/complex pages require extra care. Text and paths in these files can be sensitive.
- `converted.docx` is editable text and candidate tables. A failed page is visibly marked; if native text was extracted before an OCR failure it is included as **unverified** native text. `raw.txt` and `clean.txt` retain failure indicators.
- `ocr/page-NNNN.tsv` is selected Tesseract word data. Alternative segmentation TSVs and their raw text are retained if tried. Mean confidence is the engine's own value, **not character or word accuracy**.
- `ok` means no specific warning was triggered; `review` means one or more cautions or an incomplete page selection; `partial`/`failed` indicate failure. Human review is required for all of them. General warnings explicitly cover structures the heuristics did not detect.

Important page warnings include: `visual_content_not_reproduced`, `vector_graphics_not_reproduced`, `annotations_or_links_not_reproduced`, `image_text_not_separately_ocrd`, `native_layer_may_be_preexisting_ocr`, `native_layer_unusable_or_missing`, `ocr_forced_native_layer_bypassed`, `ocr_text_unverified`, `ocr_segmentation_selected_heuristically`, `low_ocr_confidence`, `ocr_reading_order_and_tables_unverified`, `multi_column_order_is_heuristic`, `table_candidates_require_review`, `line_end_hyphens_not_resolved`, and `possible_notes_are_not_native_footnotes`. Vector warnings may be triggered by simple decorative rules, not only charts. Image/annotation detection and these warnings are not exhaustive.

## Resource and security boundaries

Hard-coded input limits: 50 MiB/file, 100 PDF pages/file, 50 inputs/batch, at most 20 million OCR-rendered pixels and a maximum rendered side of 10,000 pixels. Native text is capped at 250,000 characters/page and 20,000 words/page; OCR words are similarly capped, with a 25 MB TSV check after capture. Defaults are 300 dpi, 45 seconds per preflight/page/DOCX worker and a 600-second batch budget. Allowed CLI ranges are shown above. A timeout kills the worker process group on POSIX, including its normal Tesseract child.

These are practical safeguards, **not hard memory/CPU/disk isolation or a strict end-to-end wall-clock guarantee**. PDF parsing/rendering and captured output may allocate large amounts before a post-capture limit is checked; final report writing and cleanup may extend beyond the batch deadline. Corrupt or hostile PDFs may exploit native libraries or exhaust resources. Run untrusted inputs in a separate least-privileged container/VM with OS-enforced memory, CPU, disk, process and network restrictions. Use a trusted Tesseract binary and data directory.

Conversion makes no intended network calls, but writes staging copies and rendered PNGs to the OS temporary directory and writes text, TSV, reports and DOCX to the requested output directory. Temporary files are normally cleaned up; crashes or forced termination may leave them. `source_path_at_run` and filenames in reports/logs can reveal local information. Manage permissions, retention, and deletion according to the sensitivity of your documents.
