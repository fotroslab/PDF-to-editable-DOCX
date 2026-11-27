# Example documents

Each DOCX here is an unchanged copy of the `converted.docx` from a retained run in `../outputs/`, for convenient opening. Verify with `sha256sum -c SHA256SUMS`. All are automatic drafts and require review against the source.

- `nws-table.docx` — `../outputs/nws-table/`; source subset `../data/sources/nws-hydrology-dec2020-page2.pdf`. Contains one editable table. This derivative is not an official NWS product.
- `fdr-image-only.docx` — `../outputs/fdr-image-only/`; source subset `../data/sources/fdr-green-light-packet-page10.pdf`. OCR contains serious errors, including incorrect numbers.
- `ford-forced-ocr.docx` — `../outputs/ford-forced-ocr/`; source `../data/sources/nara-ford-apollo-soyuz-7347331.pdf`. The original text layer was bypassed and retained in QA; OCR is unverified.
- `nasa-hydra.docx` — `../outputs/nasa-native-batch/` for `nasa-19680000155.pdf`. Figure graphics are missing and reading order is heuristic.

Full provenance, source-page mapping, limits and verification findings are in `../docs/`.
