# Validation and evidence

Recorded 2026-11-27 on Linux x86_64. These are narrowly scoped checks of a prototype, not a representative benchmark. The corpus has no independently reviewed full-page ground truth and no word-error, character-error, reading-order, or layout-fidelity metrics are claimed.

## Fresh installation and regression checks

A fresh virtual environment was made using Python 3.13.18, then the pinned `requirements.txt` was installed without pip's cache. `pip check` returned no broken requirements. With the locally installed Tesseract 5.5.0 `eng` data, `PYTHONPATH=src /tmp/r04-clean-verification/bin/python -m pytest -q` produced **11 passed, 0 skipped** in the recorded run. [Full concise transcript](../evidence/logs/clean-install-and-tests.txt).

The checks use actual source PDFs or byte-for-byte copies of them, never invented test PDFs. They cover source hashes; the real native table and editable DOCX; a multi-file/multipage native batch and duplicate suppression; same-slug filename collisions; real image-only auto OCR; forced OCR on a scan with an existing text layer; visible OCR failure with native text retained; invalid page selection; unsupported and missing inputs; page parsing, CSV escaping, staging, and worker deadlines. Passing means these specific behaviors were observed, **not** that all content was correctly transcribed.

## Retained conversion runs

The four successful sample runs selected **16 pages across six real inputs**: 13 NASA pages, one NWS subset page, one FDR packet subset page, and one Ford page. Page numbering below refers to the retained PDF; see [SOURCES](SOURCES.md) for subset-to-original mappings.

| Input / command mode | Observed result | Evidence |
|---|---|---|
| NWS page 1 (original report page 2), auto | Native route, one 11-by-3 table candidate, review status; source has rules/rectangles that are not reproduced as original graphics. All 33 displayed table cells were compared with the source page and matched in this one example. | [Source image](../evidence/nws-hydrology-p2-source.png), [DOCX](../examples/nws-table.docx), [QA](../outputs/nws-table/run-20261127T141701Z-772be2e222cf/nws-hydrology-dec2020-page2--cd2c358070129e8fd846e72db821ddb7857db95c11af06b9fdd4a9ba49019c35/qa.json), [log](../evidence/logs/nws-table.log) |
| FDR packet subset page 1 (original packet page 10), auto | No usable native layer; Tesseract selected PSM 6 over PSM 3, review status. It recognized 291 tokens with mean word confidence 76.89, but the transcription has serious omissions and mistakes. Confidence is not accuracy. | [Source image](../evidence/fdr-green-light-p10-source.png), [DOCX](../examples/fdr-image-only.docx), [QA](../outputs/fdr-image-only/run-20261127T141701Z-f086496f2708/fdr-green-light-packet-page10--e299da75a9fbdce6f622f2ae8d2ef3acc034b863df1c783caf6155362d1b3bb2/qa.json), [log](../evidence/logs/fdr-image-only.log) |
| Ford Apollo-Soyuz letter page 1, `--force-ocr` | The input had a usable existing text layer, retained in QA; the DOCX uses whole-page Tesseract OCR. Mean engine confidence was 92.78, yet there are still visible recognition errors, e.g. `I asm confident` instead of `I am confident`. | [Source image](../evidence/nara-ford-apollo-soyuz-source.png), [DOCX](../examples/ford-forced-ocr.docx), [QA](../outputs/ford-forced-ocr/run-20261127T141701Z-6b1fe9c1b140/nara-ford-apollo-soyuz-7347331--8c2e17fbb94136740432f169e34c88b032f43daea0ac340dccafed9d62908eac/qa.json), [log](../evidence/logs/ford-forced-ocr.log) |
| Three NASA PDFs, all pages, auto | 1 + 2 + 10 pages routed to their existing text layers. All are review status, e.g. because full-page images are not reproduced and may contain text. In the Hydra brief, diagram labels and footer text can be interleaved with the body. | [Hydra source page](../evidence/nasa-19680000155-p1-source.png), [Hydra DOCX](../examples/nasa-hydra.docx), [batch QA](../outputs/nasa-native-batch/run-20261127T141701Z-1fed30741f6c/batch.json), [log](../evidence/logs/nasa-native-batch.log) |

An especially consequential example in the FDR OCR is `if 900 ... 6,009` where the original says `if 300 teams ... 6,000`. This is a partial visual check, not an exhaustive comparison. The OCR output is **not corrected by the software**.

A separate deliberate missing-Tesseract run with a real Ford input returned **exit 2**, page error `ocr_failed`, and retained the pre-existing native text as unverified rather than silently declaring success. [Failure log](../evidence/logs/expected-ocr-failure.log); the full report is under `outputs/expected-ocr-failure/`.

## Real editor round-trip

LibreOffice Writer **25.2.3.2**, headless through the UNO bridge, opened the unmodified NWS DOCX. The verifier compared its 11×3 table with the manually checked values, changed cell `A1`, appended a body-text marker, saved to a **new** DOCX, closed, reopened, and verified the cell edit, body edit and all other table cells. It also confirmed the original DOCX hash remained unchanged. An independent `python-docx` reread saw the edited header and body marker.

- [Machine-readable editor verification](../evidence/editor/libreoffice-verification.json) and [log](../evidence/logs/libreoffice-verification.log).
- [Edited round-trip DOCX](../evidence/editor/nws-table-edited-in-libreoffice.docx). It deliberately contains test markers; it is not the original or an official NWS document.
- [Writer-rendered screenshot of the unedited sample](../evidence/editor/render/nws-table-libreoffice-page1.png) and [rendered PDF](../evidence/editor/render/converted.pdf). The rendering is one page in this environment, but fonts, styling and table borders differ from the source; no visual-similarity metric was measured.
- Reproduction: install `libreoffice-writer` and `python3-uno`, then run `tools/verify_libreoffice.py` as described in the [README](../README.md). It expects the NWS example and refuses to overwrite the source or existing outputs. This is a real Writer engine check, not an interactive GUI or Microsoft Word check.

## What remains unverified

The corpus is small and mainly English U.S. government records. The checks do not establish accuracy across arbitrary PDFs, languages, fonts, handwriting, rotated pages, complex tables, forms, equations, or all graphical content. Failure handling for actual encrypted, corrupted, oversized, adversarial, or 100-plus-page sources was not exercised with a real rights-cleared input. Other platforms, Microsoft Word, and full layout fidelity remain unverified. Review every page against its source before relying on the results.
