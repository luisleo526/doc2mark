"""Workbooks for tests/e2e/test_workbook.py, built at test time: a large merged-category sheet and hostile files."""

import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def merged_category_workbook(path: Path, rows: int, block: int):
    """``rows`` data rows whose Category is merged down every ``block`` rows. Returns (path, the middle category,
    the total of its Units, the Units of its first row only)."""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Stock"
    sheet.append(["Category", "SKU", "Units", "Price", "Warehouse", "Note"])
    totals, first = {}, {}
    for index in range(rows):
        category = f"Cat-{index // block + 1:03d}"
        units = (index * 37) % 97 + 1
        totals[category] = totals.get(category, 0) + units
        first.setdefault(category, units)
        sheet.append([category if index % block == 0 else None, f"SKU-{index:06d}", units,
                      round(1 + (index % 13) * 0.75, 2), f"WH-{index % 7}", f"batch {index // 50:04d} in good order"])
    for start in range(0, rows, block):
        end = min(start + block, rows)
        if end - start > 1:
            sheet.merge_cells(start_row=start + 2, start_column=1, end_row=end + 1, end_column=1)
    book.save(path)
    asked = f"Cat-{(rows // block) // 2 + 1:03d}"
    return path, asked, totals[asked], first[asked]


def wide_workbook(path: Path, rows: int, columns: int = 20) -> Path:
    """``rows`` x ``columns`` of text, numbers and dates (the scale check)."""
    import datetime

    from openpyxl import Workbook

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Data")
    sheet.append([f"col_{index}" for index in range(columns)])
    for row in range(rows):
        sheet.append([f"ACC{row:07d}", row, row * 1.25, datetime.date(2026, 1, 1) + datetime.timedelta(days=row % 300),
                      "North" if row % 2 else "South"] + [f"text {row} {index}" for index in range(columns - 5)])
    book.save(path)
    return path


# --------------------------------------------------------------------------- hand-made packages


def package(path: Path, sheet: str, *, parts: Optional[dict] = None, sheet_rels: str = "", workbook: str = "",
            workbook_rels: str = "", compress: int = zipfile.ZIP_DEFLATED) -> Path:
    """An .xlsx with one sheet whose XML is ``sheet`` (the rest is filled in when not given)."""
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
                               'package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/>'
                               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                               'relationships+xml"/></Types>',
        "_rels/.rels": f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/officeDocument" '
                       f'Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": workbook or f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets><sheet name="Data" '
                                       f'sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": workbook_rels or f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" '
                                                       f'Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/>'
                                                       f'</Relationships>',
        "xl/worksheets/sheet1.xml": sheet,
    }
    if sheet_rels:
        files["xl/worksheets/_rels/sheet1.xml.rels"] = sheet_rels
    files.update(parts or {})
    with zipfile.ZipFile(path, "w", compress) as archive:
        for name, data in files.items():
            archive.writestr(name, data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def cell(reference: str, value) -> str:
    if isinstance(value, str):
        return f'<c r="{reference}" t="inlineStr"><is><t>{value}</t></is></c>'
    return f'<c r="{reference}"><v>{value}</v></c>'


def worksheet(rows: Sequence[tuple], before: str = "", after: str = "") -> str:
    """``rows``: (row number, [(reference, value), ...])."""
    body = "".join(f'<row r="{number}">' + "".join(cell(ref, value) for ref, value in cells) + "</row>"
                   for number, cells in rows)
    return f'<worksheet xmlns="{MAIN}" xmlns:r="{REL}">{before}<sheetData>{body}</sheetData>{after}</worksheet>'


SMALL = [(1, [("A1", "Item"), ("B1", "Qty")]), (2, [("A2", "Bolt"), ("B2", 3)]), (3, [("A3", "Nut"), ("B3", 5)])]


def _bomb(directory: Path, name: str, size: int) -> Path:
    """An .xlsx whose sheet inflates to ``size`` bytes of rows from a few kilobytes."""
    path = directory / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        package_parts = {}
        package(directory / "base.xlsx", worksheet(SMALL))
        with zipfile.ZipFile(directory / "base.xlsx") as base:
            for item in base.namelist():
                if item != "xl/worksheets/sheet1.xml":
                    package_parts[item] = base.read(item)
        for item, data in package_parts.items():
            archive.writestr(item, data)
        with archive.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as sheet:
            sheet.write(f'<worksheet xmlns="{MAIN}"><sheetData>'.encode())
            chunk = b'<row><c t="inlineStr"><is><t>x</t></is></c></row>' * 20_000
            written = 0
            while written < size:
                sheet.write(chunk)
                written += len(chunk)
            sheet.write(b"</sheetData></worksheet>")
    return path


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82")


def _drawing(anchor: str, picture: str) -> str:
    return ('<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            f'xmlns:r="{REL}"><xdr:oneCellAnchor>{anchor}<xdr:ext cx="10" cy="10"/><xdr:pic><xdr:nvPicPr>'
            f'<xdr:cNvPr id="1" name="p"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill>{picture}</xdr:blipFill>'
            '<xdr:spPr/></xdr:pic><xdr:clientData/></xdr:oneCellAnchor></xdr:wsDr>')


def _with_drawing(path: Path, anchor: str, picture: str, drawing_rels: str, extra_sheet_rels: str = "",
                  after: str = "") -> Path:
    return package(path, worksheet(SMALL, after='<drawing r:id="rId1"/>' + after),
                   sheet_rels=f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/drawing" '
                              f'Target="../drawings/drawing1.xml"/>{extra_sheet_rels}</Relationships>',
                   parts={"xl/drawings/drawing1.xml": _drawing(anchor, picture),
                          "xl/drawings/_rels/drawing1.xml.rels": f'<Relationships xmlns="{PKG}">{drawing_rels}'
                                                                 f'</Relationships>',
                          "xl/media/image1.png": PNG})


@dataclass
class Hostile:
    name: str
    build: Callable[[Path], Path]
    error: Optional[str] = None  # the error type expected, None for a correct read
    limit: Optional[str] = None
    args: Sequence[str] = ()
    check: Callable[[dict], None] = field(default=lambda result: None)
    seconds: float = 20.0


def _tables(result: dict) -> list:
    return [table for sheet in result["sheets"] for table in sheet["tables"]]


def _check_small(result: dict) -> None:
    tables = _tables(result)
    assert [column["name"] for column in tables[0]["columns"]] == ["Item", "Qty"], tables
    assert tables[0]["row_count"] == 2, tables


def _check_sparse(result: dict) -> None:
    tables = _tables(result)
    assert [table["range"] for table in tables] == ["A1:A1", "XFD1048576:XFD1048576"], tables


def _check_whole_sheet_merge(result: dict) -> None:
    assert result["sheets"][0]["merges"] == ["A1:XFD1048576"], result


def _check_broken_anchor(result: dict) -> None:
    images = result["sheets"][0]["images"]
    assert len(images) == 1 and images[0]["from_cell"] is None and images[0]["mime_type"] == "image/png", images
    _check_small(result)


def _check_external(result: dict) -> None:
    sheet = result["sheets"][0]
    assert sheet["images"] == [], sheet["images"]
    assert sheet["links"] == {"A2": "http://example.invalid/bolt"}, sheet["links"]
    _check_small(result)


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


HOSTILE = [
    Hostile("zip_bomb", lambda d: _bomb(d, "bomb.xlsx", 120 << 20), "WorkbookLimitError", "max_total_bytes",
            ("--limit", "max_total_bytes=100000000")),
    Hostile("entity_expansion", lambda d: package(
        d / "laughs.xlsx", '<?xml version="1.0"?><!DOCTYPE w [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;'
        '&a;&a;&a;&a;"><!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>' + worksheet(SMALL).replace("Bolt", "&c;")),
        "InvalidWorkbookError"),
    Hostile("external_entity", lambda d: package(
        d / "xxe.xlsx", worksheet(SMALL), workbook='<?xml version="1.0"?><!DOCTYPE w [<!ENTITY e SYSTEM '
        f'"file:///etc/passwd">]><workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets><sheet name="&e;" sheetId="1" '
        'r:id="rId1"/></sheets></workbook>'), "InvalidWorkbookError"),
    Hostile("merge_over_the_whole_sheet", lambda d: package(
        d / "merge.xlsx",
        worksheet(SMALL, after='<mergeCells count="1"><mergeCell ref="A1:XFD1048576"/></mergeCells>')),
        check=_check_whole_sheet_merge),
    Hostile("lying_dimension", lambda d: package(
        d / "dimension.xlsx", worksheet(SMALL, before='<dimension ref="A1:XFD1048576"/>')), check=_check_small),
    Hostile("sparse_last_row", lambda d: package(
        d / "sparse.xlsx", worksheet([(1, [("A1", "first")]), (1_048_576, [("XFD1048576", "last")])])),
        check=_check_sparse),
    Hostile("rows_out_of_order", lambda d: package(d / "order.xlsx", worksheet([SMALL[0], SMALL[2], SMALL[1]])),
            "InvalidWorkbookError"),
    Hostile("duplicate_rows", lambda d: package(d / "twice.xlsx", worksheet([SMALL[0], SMALL[1], SMALL[1]])),
            "InvalidWorkbookError"),
    Hostile("broken_anchor", lambda d: _with_drawing(
        d / "anchor.xlsx", "<xdr:from><xdr:col>-3</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>x</xdr:row>"
                           "<xdr:rowOff>0</xdr:rowOff></xdr:from>", '<a:blip r:embed="rId1"/>',
        f'<Relationship Id="rId1" Type="{REL}/image" Target="../media/image1.png"/>'), check=_check_broken_anchor),
    Hostile("external_relationships", lambda d: _with_drawing(
        d / "external.xlsx", "<xdr:from><xdr:col>3</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>1</xdr:row>"
                             "<xdr:rowOff>0</xdr:rowOff></xdr:from>", '<a:blip r:embed="rId1" r:link="rId2"/>',
        f'<Relationship Id="rId1" Type="{REL}/image" Target="http://example.invalid/a.png" TargetMode="External"/>'
        f'<Relationship Id="rId2" Type="{REL}/image" Target="file:///etc/passwd" TargetMode="External"/>',
        f'<Relationship Id="rId2" Type="{REL}/hyperlink" Target="http://example.invalid/bolt" TargetMode="External"/>',
        '<hyperlinks><hyperlink ref="A2" r:id="rId2"/></hyperlinks>'), check=_check_external),
    Hostile("part_names_leaving_the_package", lambda d: package(
        d / "escape.xlsx", worksheet(SMALL), parts={"../../evil.xml": "<x/>"},
        workbook_rels=f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/worksheet" '
                      f'Target="../../../../../etc/passwd"/></Relationships>'), "InvalidWorkbookError"),
    Hostile("deep_nesting", lambda d: package(
        d / "deep.xlsx", f'<worksheet xmlns="{MAIN}"><sheetData>' + "<x>" * 200_000 + "</x>" * 200_000
        + "</sheetData></worksheet>"), "InvalidWorkbookError"),
    Hostile("endless_tag", lambda d: package(
        d / "tag.xlsx", worksheet(SMALL).replace('<row r="1">', '<row r="1" x="' + "y" * (6 << 20) + '">')),
        "InvalidWorkbookError"),
    Hostile("huge_cell_text", lambda d: package(d / "text.xlsx", worksheet([(1, [("A1", "x" * 200_000)])])),
            "WorkbookLimitError", "max_value_bytes"),
    Hostile("diagonal_over_every_column", lambda d: package(
        d / "diagonal.xlsx", worksheet([(row, [(_letters(row % 16_384 + 1) + str(row), row)])
                                        for row in range(1, 20_001)])), "WorkbookLimitError", "max_cells"),
    Hostile("merge_flood", lambda d: package(
        d / "merges.xlsx", worksheet(SMALL, after="<mergeCells>" + "".join(
            f'<mergeCell ref="C{row}:D{row}"/>' for row in range(1, 120_001)) + "</mergeCells>")),
        "WorkbookLimitError", "max_merges"),
    Hostile("string_table_flood", lambda d: package(
        d / "strings.xlsx", worksheet(SMALL), parts={"xl/sharedStrings.xml": f'<sst xmlns="{MAIN}">' + "<si/>" * 300_000
                                                     + "</sst>"},
        workbook_rels=f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/worksheet" Target="worksheets/'
                      f'sheet1.xml"/><Relationship Id="rId2" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
                      f'</Relationships>'), "WorkbookLimitError", "max_cells", ("--limit", "max_cells=200000")),
    Hostile("encrypted", lambda d: _write(d / "locked.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 504
                                          + "EncryptedPackage".encode("utf-16-le") + b"\0" * 1024),
            "InvalidWorkbookError"),
    Hostile("not_a_zip", lambda d: _write(d / "noise.xlsx", os.urandom(4096)), "InvalidWorkbookError"),
    Hostile("truncated_zip", lambda d: _write(d / "cut.xlsx", package(d / "whole.xlsx", worksheet(SMALL))
                                              .read_bytes()[:700]), "InvalidWorkbookError"),
    Hostile("csv_endless_line", lambda d: _write(d / "line.csv", b"a," * (3 << 20)), "InvalidWorkbookError"),
    Hostile("csv_too_wide", lambda d: _write(d / "wide.csv", (",".join(["x"] * 20_000) + "\n").encode()),
            "WorkbookLimitError", "max_columns"),
    Hostile("one_row_of_millions_of_cells", lambda d: package(
        d / "row.xlsx", f'<worksheet xmlns="{MAIN}"><sheetData><row r="1">' + '<c r="A1"><v>1</v></c>' * 2_000_000
        + "</row></sheetData></worksheet>"), "WorkbookLimitError", "max_columns"),
    Hostile("cells_past_column_xfd", lambda d: package(
        d / "past.xlsx", f'<worksheet xmlns="{MAIN}"><sheetData><row r="1">' + "<c/>" * 18_300
        + '<c t="inlineStr"><is><t>x</t></is></c></row></sheetData></worksheet>'), "InvalidWorkbookError"),
    Hostile("a_merge_across_every_column_on_every_row", lambda d: package(
        d / "wide_merges.xlsx", worksheet([(1, [("A1", "first"), ("XFD1", "last")])]
                                          + [(row, [(f"A{row}", "x")]) for row in range(2, 30_002)],
                                          after="<mergeCells>" + "".join(f'<mergeCell ref="A{row}:XFD{row}"/>'
                                                                         for row in range(2, 30_002))
                                          + "</mergeCells>")), "WorkbookLimitError", "max_cells"),
    Hostile("style_flood", lambda d: _with_part(
        d / "styles.xlsx", "xl/styles.xml", f'<styleSheet xmlns="{MAIN}"><cellXfs>' + '<xf numFmtId="0"/>' * 150_000
        + "</cellXfs></styleSheet>", "styles", "styles.xml"), "InvalidWorkbookError"),
    Hostile("endless_comment", lambda d: _with_part(
        d / "comment.xlsx", "xl/comments1.xml", f'<comments xmlns="{MAIN}"><commentList><comment ref="A1"><text>'
        + "<r><t>ab</t></r>" * 300_000 + "</text></comment></commentList></comments>", "comments",
        "../comments1.xml", sheet=worksheet(SMALL)), "WorkbookLimitError", "max_value_bytes"),
    Hostile("tsv_in_utf16_without_a_byte_order_mark", lambda d: _write(
        d / "utf16.tsv", "Item\tQty\nBolt\t3\nNut\t5\n".encode("utf-16-le")), check=_check_tsv),
    Hostile("csv_with_nul_bytes", lambda d: _write(d / "nul.csv", b"Item,Qty\nBo\x00lt,3\nNut,5\n"),
            check=_check_small),
]


def _with_part(path: Path, part: str, xml: str, rel_type: str, target: str, sheet: str = "") -> Path:
    """An .xlsx whose workbook (or, with ``sheet``, whose sheet) has one more related part."""
    rel = f'<Relationship Id="rId9" Type="{REL}/{rel_type}" Target="{target}"/>'
    if sheet:
        return package(path, sheet, parts={part: xml}, sheet_rels=f'<Relationships xmlns="{PKG}">{rel}</Relationships>')
    return package(path, worksheet(SMALL), parts={part: xml},
                   workbook_rels=f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/worksheet" '
                                 f'Target="worksheets/sheet1.xml"/>{rel}</Relationships>')


def _check_tsv(result: dict) -> None:
    _check_small(result)
    assert result["sheets"][0]["tables"][0]["columns"][1]["type"] == "integer", result


def _letters(number: int) -> str:
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters

