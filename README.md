# R04 — PDF to editable DOCX

An offline, bounded **prototype** for turning PDF text and English scans into editable Word documents, with page-level provenance, warnings, and review artifacts. It is designed for an operator who can compare every result with its source, not for unattended or lossless conversion.

**Every output requires human review.** OCR may change or omit words and numbers; reading order and tables are heuristic; images, diagrams, vector graphics, annotations and other content are not faithfully reproduced. Even a page with no specific warning can be wrong. The included low-resolution FDR sample contains serious OCR mistakes. Do not use it as an authoritative transcription.

## Included examples

The files below are copies of the corresponding `converted.docx` files in `outputs/`. They are automatically generated, **unverified transcriptions**, not official government publications.

- [NWS river table — editable DOCX](examples/nws-table.docx): native text and one 11-row, 3-column candidate table.
- [FDR scanned letter — OCR DOCX](examples/fdr-image-only.docx): image-only input; notable OCR errors are intentionally retained.
- [Ford letter — forced OCR DOCX](examples/ford-forced-ocr.docx): re-OCR of a scan that already has a text layer.
- [NASA Hydra brief — native-text DOCX](examples/nasa-hydra.docx): two pages; diagrams are omitted and reading order can be wrong.

The NWS and low-resolution FDR source PDFs are genuine single-page subsets: their supplied page 1 corresponds to **original NWS page 2** and **original FDR packet page 10** respectively. See [source provenance and rights](docs/SOURCES.md).

## Set up on Linux

The recorded verification used Debian 13, Python 3.13.18, Tesseract 5.5.0 with English data, and LibreOffice Writer 25.2.3.2. Other platforms and versions have not been verified. POSIX process-group handling is required; Windows is not supported by this prototype.

```bash
# From the extracted project directory. Package installation requires network access.
sudo apt-get update
sudo apt-get install -y python3 python3-venv tesseract-ocr tesseract-ocr-eng
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
```

Optional, for the editor round-trip and PDF screenshot: `sudo apt-get install libreoffice-writer python3-uno poppler-utils`. The converter itself does not require LibreOffice or Poppler. The system Python is used for UNO because the Python package environment need not contain the OS-provided bridge.

## Convert

```bash
# One genuine native-text page with a simple table.
PYTHONPATH=src .venv/bin/python -m r04 convert \
  data/sources/nws-hydrology-dec2020-page2.pdf -o my-runs

# Image-only page: auto routing invokes Tesseract.
PYTHONPATH=src .venv/bin/python -m r04 convert \
  data/sources/fdr-green-light-packet-page10.pdf -o my-runs

# Re-OCR all selected pages, even if an existing text layer looks usable.
PYTHONPATH=src .venv/bin/python -m r04 convert \
  data/sources/nara-ford-apollo-soyuz-7347331.pdf \
  --force-ocr -o my-runs

# A non-recursive directory batch; optional page selection applies to every PDF.
PYTHONPATH=src .venv/bin/python -m r04 convert path/to/pdfs \
  --pages 1,3-5 -o my-runs

PYTHONPATH=src .venv/bin/python -m r04 convert --help
```

Each command prints the path of a newly created `run-*` directory. Inside it are `batch.json` and `batch.csv`, plus one hashed directory per input. Each successfully processed input has `converted.docx`, `raw.txt`, `clean.txt`, `qa.json`, `qa.csv`, and (when OCR ran) `ocr/*.tsv`. `qa.json` contains page numbers, text-layer decisions, blocks, approximate bounding boxes, OCR alternatives, and warnings. See the [reference](docs/REFERENCE.md) for the schema, exits, limits, and unsupported cases.

`--force-ocr` replaces the selected text in the DOCX with OCR of the **whole page**; it does not merge image-only text with the existing layer. The original native extraction is retained in `qa.json`. Tesseract and its English language data must be installed for OCR pages. Installation can use the network, but conversion does not call a cloud service or fetch source files.

## Test and inspect

```bash
# Uses the retained real PDFs; temporary files are outputs or copies, not synthetic source documents.
PYTHONPATH=src .venv/bin/python -m pytest -q

# Optional: real Writer open, edit table + body, save DOCX, and reopen via UNO.
# Choose fresh output/report paths: the script refuses to overwrite them.
DOCX=$(find outputs/nws-table -name converted.docx -print -quit)
/usr/bin/python3 tools/verify_libreoffice.py --input "$DOCX" \
  --output /tmp/r04-writer-roundtrip.docx --report /tmp/r04-writer-roundtrip.json
```

The recorded fresh-environment run passed **11 checks**; the Writer round-trip retained the edited cell and paragraph in one sample. This does not establish OCR accuracy, layout fidelity, or Microsoft Word compatibility. See [validation and evidence](docs/VALIDATION.md) and [handoff/next steps](docs/HANDOFF.md).

## Operating cautions

- Default limits: 50 MiB per PDF, 100 pages per PDF, 50 inputs, 20 million rendered pixels per OCR page, 45 seconds per worker and 600 seconds per batch. Bounds are best-effort, **not** an OS memory sandbox or a strict security guarantee. See [reference](docs/REFERENCE.md).
- Encrypted PDFs are rejected. Blank pages that produce no OCR text are reported as failures, not silently accepted. OCR is English only. Complex tables, forms, equations, handwriting and mixed image/text pages are not reliably reconstructed.
- The app stores extracted content, source names/paths, temporary copies and OCR data locally. Treat outputs and temporary storage as sensitive. Use a separately isolated, least-privileged environment with OS resource limits for untrusted PDFs.
- Third-party packages and source records have their own terms. This project does not imply NASA, NARA, or NWS endorsement; altered NWS output must not be presented as official. See [SOURCES](docs/SOURCES.md).

## Project map

`src/r04/` implementation · `tests/` real-source checks · `data/sources/` attributed inputs and checksums · `examples/` convenient DOCX copies · `outputs/` complete QA runs · `evidence/` source previews, logs and editor evidence · `tools/` optional Writer verifier.
