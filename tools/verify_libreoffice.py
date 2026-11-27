#!/usr/bin/env python3
"""Round-trip an R04 NWS output through real LibreOffice Writer via UNO.

Run with the system Python that has python3-uno. Starts a private headless office
process, edits a table cell and body text, saves DOCX, reopens and verifies it.
The original input is never saved over. This is an editor check, not an OCR
accuracy assessment or a Microsoft Word compatibility claim.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    import uno
    from com.sun.star.beans import PropertyValue
    from com.sun.star.connection import NoConnectException
except ImportError as exc:
    raise SystemExit("UNO is missing. On Debian install libreoffice-writer and python3-uno and run this script with /usr/bin/python3.") from exc

EXPECTED = [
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
MARKER = "R04 LIBREOFFICE BODY EDIT CHECK"
EDITED_HEADER = "Location [LO EDIT CHECK]"


def prop(name, value):
    item = PropertyValue()
    item.Name = name
    item.Value = value
    return item


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cells(table):
    rows = table.getRows().getCount()
    cols = table.getColumns().getCount()
    if cols > 26:
        raise RuntimeError("This check expects at most 26 table columns.")
    return [[table.getCellByName(f"{chr(65 + col)}{row + 1}").getString()
             for col in range(cols)] for row in range(rows)]


def open_document(desktop, path: Path):
    doc = desktop.loadComponentFromURL(path.resolve().as_uri(), "_blank", 0,
                                       (prop("Hidden", True), prop("ReadOnly", False)))
    if not doc:
        raise RuntimeError(f"LibreOffice could not open {path}")
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="R04 NWS converted.docx")
    parser.add_argument("--output", type=Path, required=True, help="New edited DOCX, never the input")
    parser.add_argument("--report", type=Path, required=True, help="JSON verification log")
    parser.add_argument("--timeout", type=int, default=25)
    args = parser.parse_args()
    source, output, report = args.input.resolve(), args.output.resolve(), args.report.resolve()
    if not source.is_file() or source == output or source == report or output == report:
        raise SystemExit("Input must exist and input, output, and report paths must differ.")
    if output.exists() or report.exists():
        raise SystemExit("Refusing to overwrite an existing editor output or report.")
    office = shutil.which("soffice")
    if not office:
        raise SystemExit("LibreOffice soffice executable not found.")
    version = subprocess.run([office, "--version"], capture_output=True, text=True, timeout=10, check=True).stdout.strip()
    original_hash = digest(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    pipe = "r04verify" + uuid.uuid4().hex
    doc = None
    with tempfile.TemporaryDirectory(prefix="r04-lo-profile-") as profile:
        command = [office, "--headless", "--nologo", "--nodefault", "--nofirststartwizard", "--norestore",
                   "-env:UserInstallation=" + Path(profile).as_uri(),
                   f"--accept=pipe,name={pipe};urp;StarOffice.ServiceManager"]
        env = os.environ.copy()
        # Let --headless choose LibreOffice's headless backend; forcing "gen"
        # would require an X11 display on many Linux installations.
        env.pop("SAL_USE_VCLPLUGIN", None)
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        try:
            local = uno.getComponentContext()
            resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
            deadline = time.monotonic() + args.timeout
            context = None
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("LibreOffice exited before the UNO bridge was ready: " + process.stderr.read().decode("utf-8", "replace")[:1000])
                try:
                    context = resolver.resolve(f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext")
                    break
                except NoConnectException:
                    time.sleep(0.1)
            if context is None:
                raise RuntimeError("Timed out connecting to LibreOffice UNO.")
            desktop = context.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", context)
            doc = open_document(desktop, source)
            tables = doc.getTextTables()
            if tables.getCount() != 1:
                raise RuntimeError(f"Expected one table, got {tables.getCount()}.")
            table = tables.getByIndex(0)
            before = cells(table)
            if before != EXPECTED:
                raise RuntimeError("Opened table cells do not match the manually inspected NWS table.")
            table.getCellByName("A1").setString(EDITED_HEADER)
            text = doc.getText()
            cursor = text.createTextCursor()
            cursor.gotoEnd(False)
            text.insertString(cursor, "\n" + MARKER + "\n", False)
            doc.storeAsURL(output.as_uri(), (prop("FilterName", "MS Word 2007 XML"), prop("Overwrite", False)))
            doc.close(True)
            doc = None
            if digest(source) != original_hash:
                raise RuntimeError("Original DOCX changed unexpectedly.")
            doc = open_document(desktop, output)
            tables = doc.getTextTables()
            if tables.getCount() != 1:
                raise RuntimeError("Round-tripped document lost or gained a table.")
            after = cells(tables.getByIndex(0))
            expected_after = [row[:] for row in EXPECTED]
            expected_after[0][0] = EDITED_HEADER
            if after != expected_after or MARKER not in doc.getText().getString():
                raise RuntimeError("An edit or an unedited table cell did not survive save and reopen.")
            doc.close(True)
            doc = None
            result = {
                "checked_utc": datetime.now(timezone.utc).isoformat(),
                "editor": version,
                "mode": "headless LibreOffice Writer using UNO",
                "input": str(source), "input_sha256": original_hash,
                "output": str(output), "output_sha256": digest(output),
                "source_table_rows_including_header": len(before),
                "source_table_columns": len(before[0]),
                "verified_source_table_cells": before,
                "edited_cell": "A1", "edited_cell_value": EDITED_HEADER,
                "body_edit_marker": MARKER,
                "all_table_cells_survived_save_and_reopen": True,
                "body_edit_survived_save_and_reopen": True,
                "original_input_unchanged": True,
                "scope": "One sample document only; not a visual-fidelity or Microsoft Word test.",
            }
            report.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(json.dumps(result, indent=2, ensure_ascii=False))
        finally:
            if doc is not None:
                try:
                    doc.close(True)
                except Exception:
                    pass
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
