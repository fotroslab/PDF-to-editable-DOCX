# Handoff

## Delivered

- A local Python CLI with native-text extraction, English whole-page OCR, conservative numeric table candidates, editable DOCX and page-level QA. It deliberately does not claim to be a layout-preserving PDF editor.
- Attributed real-source PDFs, source-page previews, four convenient DOCX examples, full sample runs with JSON/CSV/text/TSV, and reproducible tests. See [SOURCES](SOURCES.md) and [VALIDATION](VALIDATION.md).
- A fresh Python 3.13 virtual-environment install from pinned dependencies, followed by 11 passing checks. Tesseract and Writer were installed as operating-system packages. Installation requires access to package repositories; conversion is local.
- One actual **headless LibreOffice Writer** UNO open/edit/save/reopen check of the NWS DOCX, with a table-cell edit, body edit, unchanged other table cells and untouched original input. This does not test Microsoft Word or visual fidelity.

No commits, publication, or remote repository changes were made. No formal OCR, reading-order, layout-fidelity, or cross-editor accuracy metric has been established. The examples remain drafts requiring page-by-page review.

## Known priority gaps

1. Low-resolution scans can corrupt or omit important numbers and sentences; the FDR example visibly reads `300 teams` as `900 …` and `6,000` as `6,009`. Even the Ford example has errors despite high engine confidence. Improve source acquisition/preprocessing and evaluate against independently reviewed transcriptions before asserting accuracy.
2. Existing OCR layers can look superficially usable but be wrong; mixed image/text pages may lose image text on the automatic native route. `--force-ocr` reprocesses the entire page, not selected image regions, and may degrade good native text. A future version could support bounded region-based OCR and explicit reconciliation.
3. Reading order, captions, notes, tables and diagrams can be wrong. One NASA example interleaves a footer/disclaimer with other text. Implement and validate more robust layout handling; never silently assert complete preservation.
4. Only one simple numeric native table has been verified cell-by-cell and round-tripped in Writer. Scanned tables, merged cells, complicated multi-column documents, formulas and forms need real, rights-cleared cases and human review. This check is not a general table-fidelity score.
5. `ok` means no known warning, not correctness. Page-specific warnings are incomplete; inspect the general warnings and original for every page. Blank pages currently fail if OCR returns no text.
6. This is not hardened against hostile PDFs. Add OS-level sandboxing, enforced memory/disk/process limits, bounded subprocess output capture, stronger interrupt cleanup, and real-source malformed/encrypted/large-file test coverage before deployment.
7. Verify supported Python/OS combinations, other Tesseract installations and actual Microsoft Word/other editors. Test additional languages only after explicit implementation and evaluation.

For daily operation follow [README](../README.md) and [REFERENCE](REFERENCE.md), retain source/QA alongside the DOCX, and obtain human sign-off before relying on any extraction.
