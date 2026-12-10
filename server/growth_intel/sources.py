"""Readers that turn a file into the plain grid (list of rows) that ingest.parse_grid() expects.

Both readers are read-only and bounded in size. A file is data, never code: nothing in it is executed. A Google Sheets API source
would produce the same grid from `values.get`, so ingest.py does not care where the grid came from.
"""
import datetime as _dt
import xml.etree.ElementTree as ET
import zipfile

MAX_ROWS = 20000
MAX_COLS = 400
MAX_XML_BYTES = 200 * 1024 * 1024

_NS_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_NS_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_NS_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def _plain(v):
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.date().isoformat() if isinstance(v, _dt.datetime) else v.isoformat()
    return v


def grid_from_xlsx(path, sheet="Calling Sheet New"):
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_XML_BYTES:
            raise ValueError("The spreadsheet is too large to read safely.")
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[sheet]
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append([_plain(c) for c in r[:MAX_COLS]])
            if len(rows) >= MAX_ROWS:
                break
    finally:
        wb.close()
    while rows and not any(c not in (None, "") for c in rows[-1]):
        rows.pop()
    return rows


def _ods_cell(c):
    kind = c.get(_NS_OFFICE + "value-type")
    if kind is None:
        return None
    if kind in ("float", "percentage", "currency"):
        return float(c.get(_NS_OFFICE + "value"))
    if kind == "date":
        return (c.get(_NS_OFFICE + "date-value") or "")[:10]
    return "\n".join("".join(p.itertext()) for p in c.findall(_NS_TEXT + "p"))


def grid_from_ods(path, sheet="Calling Sheet New"):
    with zipfile.ZipFile(path) as z:
        if z.getinfo("content.xml").file_size > MAX_XML_BYTES:
            raise ValueError("The spreadsheet is too large to read safely.")
        data = z.read("content.xml")
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:             # entity tricks have no place in a spreadsheet
        raise ValueError("The spreadsheet contains XML declarations that are not allowed.")
    root = ET.fromstring(data)
    for tbl in root.iter(_NS_TABLE + "table"):
        if tbl.get(_NS_TABLE + "name") != sheet:
            continue
        rows = []
        for row in tbl.iter(_NS_TABLE + "table-row"):
            repeat = int(row.get(_NS_TABLE + "number-rows-repeated", "1"))
            vals = []
            for c in row:
                if c.tag not in (_NS_TABLE + "table-cell", _NS_TABLE + "covered-table-cell"):
                    continue
                n = int(c.get(_NS_TABLE + "number-columns-repeated", "1"))
                v = _ods_cell(c)
                vals.extend([v] * min(n, MAX_COLS - len(vals)) if len(vals) < MAX_COLS else [])
            while vals and vals[-1] in (None, ""):
                vals.pop()
            for _ in range(min(repeat, 1 if not vals else repeat)):
                rows.append(list(vals))
                if len(rows) >= MAX_ROWS:
                    return rows
        while rows and not rows[-1]:
            rows.pop()
        return rows
    raise ValueError(f"The sheet '{sheet}' was not found in the file.")
