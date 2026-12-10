"""Unit tests for doc2mark.workbook: one test per table rule (docs/workbook.rst), plus limits and errors.

Workbooks are built here with openpyxl; the realistic fixtures and the hostile files are covered end to end by
tests/e2e/test_workbook.py.
"""

import datetime
import io

import pytest
from openpyxl import Workbook as OpenpyxlWorkbook
from openpyxl.comments import Comment
from openpyxl.utils.datetime import CALENDAR_MAC_1904

from doc2mark import (
    WORKBOOK_SCHEMA_VERSION,
    InvalidWorkbookError,
    WorkbookError,
    WorkbookLimitError,
    WorkbookLimits,
    read_workbook,
    render_for_model,
)
from doc2mark.workbook import CellError


def save(book, tmp_path, name="book.xlsx"):
    path = tmp_path / name
    book.save(path)
    return path


def only_table(book):
    tables = [table for sheet in book.sheets for table in sheet.tables]
    assert len(tables) == 1, tables
    return tables[0]


def rows_of(table):
    return [row.values for row in table.iter_rows()]


# --------------------------------------------------------------------------- rule 1: merged cells


def test_rule1_merged_cells_header_labels_fill_and_summary_rows(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws["A1"], ws["B1"] = "Region", "Q1"
    ws.merge_cells("A1:A2")
    ws.merge_cells("B1:C1")
    ws["B2"], ws["C2"], ws["D1"] = "Jan", "Feb", "Note"
    ws.merge_cells("D1:D2")
    ws["A3"], ws["B3"], ws["C3"], ws["D3"] = "North", 1, 2, "x"
    ws["B4"], ws["C4"], ws["D4"] = 3, 4, "y"
    ws.merge_cells("A3:A4")  # a category down two rows
    ws["A5"] = "Section B"  # a row that is only a wide label
    ws.merge_cells("A5:D5")
    ws["A6"], ws["B6"], ws["C6"], ws["D6"] = "South", 5, 6, "z"
    ws["A7"], ws["C7"] = "Total", 12  # a wide label with totals
    ws.merge_cells("A7:B7")
    with read_workbook(save(wb, tmp_path)) as book:
        table = only_table(book)
        assert [column.name for column in table.columns] == ["Region", "Q1/Jan", "Q1/Feb", "Note"]
        assert table.header_rows == (1, 2)
        rows = {row.number: row for row in table.iter_rows()}
    assert rows[4].values == ("North", 3, 4, "y") and rows[4].filled_from == {"Region": "A3"}
    assert rows[3].filled_from == {}
    assert rows[5].summary and rows[5].values == ("Section B", None, None, "Section B")  # text only where text fits
    assert rows[5].filled_from == {"Note": "A5"}
    assert rows[7].summary and rows[7].values == ("Total", None, 12, None)  # "Total" never lands in Q1/Jan
    assert not rows[6].summary and table.summary_rows == (5, 7)


def test_rule1_merged_values_fill_across_where_the_type_fits(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws.append(["Item", "Mon", "Tue", "Code"])
    ws.append(["A", 5, None, "c1"])
    ws.merge_cells("B2:C2")  # one number over two number columns
    ws.append(["B", 1, 2, "c2"])
    with read_workbook(save(wb, tmp_path)) as book:
        rows = list(only_table(book).iter_rows())
    assert rows[0].values == ("A", 5, 5, "c1") and rows[0].filled_from == {"Tue": "B2"}
    assert not rows[0].summary


# --------------------------------------------------------------------------- rule 2: titles and headers


def test_rule2_titles_multi_row_header_offsets_and_names(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws["C4"] = "Inventory snapshot"  # rows 1-3 and columns A-B are empty
    ws["C6"], ws["D6"], ws["F6"], ws["G6"] = "Item", "Qty", "Qty", None
    ws["E6"] = "  "
    ws.append([])
    for index, (item, qty) in enumerate([("Bolt", 1), ("Nut", 2)], start=7):
        ws.cell(index, 3, item)
        ws.cell(index, 4, qty)
        ws.cell(index, 5, "e")
        ws.cell(index, 6, qty * 2)
        ws.cell(index, 7, "g")
    with read_workbook(save(wb, tmp_path)) as book:
        table = only_table(book)
    assert [title.text for title in table.title_rows] == ["Inventory snapshot"]
    assert table.title_rows[0].number == 4 and table.range == "C6:G8"
    assert [column.name for column in table.columns] == ["Item", "Qty", "column_E", "Qty_2", "column_G"]
    assert [column.letter for column in table.columns] == ["C", "D", "E", "F", "G"]


def test_rule2_a_title_merged_across_empty_columns_does_not_widen_the_table(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws["A1"], ws["A2"] = "Stock report", "Generated on 2026-12-01"
    ws.merge_cells("A1:F1")
    ws.merge_cells("A2:F2")
    ws["A4"], ws["B4"] = "Item", "Qty"
    ws["A5"], ws["B5"] = "Bolt", 3
    with read_workbook(save(wb, tmp_path)) as book:
        table = only_table(book)
    assert [title.text for title in table.title_rows] == ["Stock report", "Generated on 2026-12-01"]
    assert table.range == "A4:B5" and [column.name for column in table.columns] == ["Item", "Qty"]


def test_rule2_a_title_above_the_header_without_a_gap(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws.append(["Orders, November"])
    ws.append(["Order", "Qty", "Price"])
    ws.append(["O-1", 2, 3.5])
    with read_workbook(save(wb, tmp_path)) as book:
        table = only_table(book)
    assert [title.text for title in table.title_rows] == ["Orders, November"]
    assert [column.name for column in table.columns] == ["Order", "Qty", "Price"]


# --------------------------------------------------------------------------- rule 3: typed values


def test_rule3_values_at_full_precision_with_the_format_as_a_hint(tmp_path):
    wb = OpenpyxlWorkbook()
    wb.epoch = CALENDAR_MAC_1904
    ws = wb.active
    ws.append(["Price", "Code", "Day", "Result", "Share"])
    ws.append([3.2, "00123", datetime.date(2026, 11, 28), "#DIV/0!", 0.125])
    ws.append([4.5, "00007", datetime.date(1904, 1, 2), 1, 0.5])
    ws["A2"].number_format = ws["A3"].number_format = '"NT$"#,##0'
    ws["C2"].number_format = ws["C3"].number_format = "yyyy/m/d"
    ws["E2"].number_format = "0.0%"
    with read_workbook(save(wb, tmp_path)) as book:
        table = only_table(book)
        rows = rows_of(table)
    assert rows[0] == (3.2, "00123", datetime.date(2026, 11, 28), CellError("#DIV/0!"), 0.125)
    assert rows[1][:3] == (4.5, "00007", datetime.date(1904, 1, 2))
    types = {column.name: (column.type, column.number_format) for column in table.columns}
    assert types["Price"] == ("float", '"NT$"#,##0') and types["Code"] == ("text", None)
    assert types["Day"] == ("date", "yyyy/m/d") and types["Share"] == ("float", "0.0%")


# --------------------------------------------------------------------------- rule 4: formulas without a value


def test_rule4_a_formula_without_a_stored_value_is_none_and_flagged(tmp_path):
    wb = OpenpyxlWorkbook()  # openpyxl saves formulas without their results
    ws = wb.active
    ws.append(["Qty", "Price", "Amount"])
    ws.append([2, 3.5, "=A2*B2"])
    with read_workbook(save(wb, tmp_path)) as book:
        table = only_table(book)
        row = next(table.iter_rows())
        text = render_for_model(book)
    assert row.values == (2, 3.5, None) and row.uncached_formulas == {"Amount": "=A2*B2"}
    assert table.uncached_formula_count == 1 and table.uncached_formulas[0].cell == "C2"
    assert "C2 =A2*B2" in text and ",2,3.5,\n" in text  # metadata in the notes, never the value


# --------------------------------------------------------------------------- rule 5: hidden parts


def test_rule5_hidden_sheets_rows_and_columns_are_read_and_marked(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws.title = "Staff"
    for row in (["ID", "Name", "Salary"], ["E1", "Ann", 1], ["E2", "Bo", 2], ["E3", "Chen", 3]):
        ws.append(row)
    ws.column_dimensions["C"].hidden = True
    ws.row_dimensions[3].hidden = True
    hidden = wb.create_sheet("Lookup")
    hidden.append(["Key", "Value"])
    hidden.sheet_state = "hidden"
    secret = wb.create_sheet("Internal")
    secret.append(["Key", "Value"])
    secret.append(["note", "secret"])
    secret.sheet_state = "veryHidden"
    with read_workbook(save(wb, tmp_path)) as book:
        staff, lookup, internal = book.sheets
        rows = list(staff.tables[0].iter_rows())
        secret_row = next(internal.tables[0].iter_rows())
        text = render_for_model(book)
    assert (staff.hidden_rows, staff.hidden_columns) == ((3,), ("C",))
    assert [row.hidden for row in rows] == [False, True, False] and rows[1].values == ("E2", "Bo", 2)
    assert (lookup.state, internal.state) == ("hidden", "veryHidden")
    assert secret_row.values == ("note", "secret")
    assert "this sheet is hidden" in text and "very hidden" in text and "hidden rows: 3" in text


# --------------------------------------------------------------------------- rule 6: several tables


def test_rule6_tables_split_at_blank_rows_and_columns_but_not_one_blank_row(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws.append(["Item", "Qty", None, "City", "Code"])
    ws.append(["Bolt", 1, None, "Taipei", "T"])
    ws.append([None])  # one blank row inside the left table: same columns and types after it
    ws.append(["Nut", 2])
    ws.append([])
    ws.append([])
    ws.append(["Day", "Visits"])  # two blank rows: a new table
    ws.append([datetime.date(2026, 1, 1), 10])
    with read_workbook(save(wb, tmp_path)) as book:
        tables = book.sheets[0].tables
        assert [table.range for table in tables] == ["A1:B4", "D1:E2", "A7:B8"]
        assert rows_of(tables[0]) == [("Bolt", 1), ("Nut", 2)]
        assert rows_of(tables[1]) == [("Taipei", "T")]
        assert [column.type for column in tables[2].columns] == ["date", "integer"]


def test_rule6_one_blank_row_before_a_new_header_splits(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws.append(["Item", "Qty"])
    ws.append(["Bolt", 1])
    ws.append([])
    ws.append(["Item", "Qty"])  # text where the table above has numbers: a header
    ws.append(["Nut", 2])
    with read_workbook(save(wb, tmp_path)) as book:
        assert [table.range for table in book.sheets[0].tables] == ["A1:B2", "A4:B5"]


# --------------------------------------------------------------------------- rule 7: comments and links


def test_rule7_comments_and_hyperlinks_are_kept_per_cell(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws.append(["Supplier", "Link", "Rating"])
    ws.append(["Acme", "website", 4])
    ws["B2"].hyperlink = "https://acme.example.com/"
    ws["C2"].comment = Comment("Downgraded in November", "QA")
    with read_workbook(save(wb, tmp_path)) as book:
        sheet = book.sheets[0]
        row = next(sheet.tables[0].iter_rows())
        text = render_for_model(book)
    assert row.values == ("Acme", "website", 4)
    assert row.links == {"Link": "https://acme.example.com/"} and row.comments == {"Rating": "Downgraded in November"}
    assert sheet.links == {"B2": "https://acme.example.com/"} and sheet.comments == {"C2": "Downgraded in November"}
    assert "C2 (Rating, row 2)" in text and "B2 (Link, row 2) -> https://acme.example.com/" in text


# --------------------------------------------------------------------------- API, limits, errors


def test_rows_stream_again_on_every_call_and_stop_when_closed(tmp_path):
    wb = OpenpyxlWorkbook()
    ws = wb.active
    ws.append(["N"])
    for number in range(1, 2001):
        ws.append([number])
    book = read_workbook(save(wb, tmp_path))
    table = only_table(book)
    assert book.schema_version == WORKBOOK_SCHEMA_VERSION and book.format == "xlsx"
    assert sum(row["N"] for row in table.iter_rows()) == sum(row.values[0] for row in table.iter_rows()) == 2001000
    rows = table.iter_rows()
    next(rows)
    book.close()
    with pytest.raises(WorkbookError):
        list(rows)
    with pytest.raises(WorkbookError):
        list(table.iter_rows())


def test_streams_bytes_and_csv(tmp_path):
    wb = OpenpyxlWorkbook()
    wb.active.append(["A", "B"])
    wb.active.append(["x", 1])
    data = io.BytesIO()
    wb.save(data)
    with read_workbook(data.getvalue()) as book:
        assert rows_of(only_table(book)) == [("x", 1)]
    csv = "sep=;\nReport\n\nCode;Qty;Day\n007;3;2026-01-02\n010;4;2026-01-03\n".encode("cp950")
    with read_workbook(io.BytesIO(csv), filename="stock.csv") as book:
        table = only_table(book)
        assert [title.text for title in table.title_rows] == ["Report"]
        assert [(column.name, column.type) for column in table.columns] == [
            ("Code", "text"), ("Qty", "integer"), ("Day", "date")]
        assert rows_of(table) == [("007", 3, datetime.date(2026, 1, 2)), ("010", 4, datetime.date(2026, 1, 3))]


@pytest.mark.parametrize("limit, value", [("max_rows", 3), ("max_cells", 5), ("max_columns", 1),
                                          ("max_total_bytes", 1000), ("max_value_bytes", 4), ("max_sheets", 1)])
def test_limits_raise_a_typed_error_naming_the_limit(tmp_path, limit, value):
    wb = OpenpyxlWorkbook()
    wb.active.append(["Name", "Qty"])
    for number in range(5):
        wb.active.append([f"item {number}", number])
    wb.create_sheet("Second")
    with pytest.raises(WorkbookLimitError) as error:
        read_workbook(save(wb, tmp_path), limits=WorkbookLimits(**{limit: value}))
    assert error.value.limit == limit and error.value.allowed == value


def test_a_deadline_interrupts_reading(tmp_path):
    wb = OpenpyxlWorkbook()
    for number in range(20000):
        wb.active.append([number, f"text {number}"])
    with pytest.raises(WorkbookLimitError) as error:
        read_workbook(save(wb, tmp_path), limits=WorkbookLimits(max_seconds=0.001))
    assert error.value.limit == "max_seconds"


def test_a_stream_that_cannot_seek(tmp_path):
    wb = OpenpyxlWorkbook()
    wb.active.append(["A", "B"])
    wb.active.append(["x", 1])
    data = io.BytesIO()
    wb.save(data)

    class Pipe:  # read() only, like a network response
        def __init__(self, payload):
            self._data = io.BytesIO(payload)

        def read(self, size=-1):
            return self._data.read(size)

    with read_workbook(Pipe(data.getvalue()), filename="pipe.xlsx") as book:
        assert rows_of(only_table(book)) == [("x", 1)]


def test_many_repeated_header_names_stay_unique_and_fast(tmp_path):
    wb = OpenpyxlWorkbook()
    wb.active.append(["x"] * 3000)
    wb.active.append(list(range(3000)))
    with read_workbook(save(wb, tmp_path)) as book:
        names = [column.name for column in only_table(book).columns]
    assert names[:3] == ["x", "x_2", "x_3"] and len(set(names)) == 3000


def test_east_asian_built_in_date_format(tmp_path):
    import re
    import zipfile

    wb = OpenpyxlWorkbook()
    wb.active.append(["Day"])
    wb.active.append([datetime.date(2026, 12, 1)])
    wb.active["A2"].number_format = 'yyyy"年"m"月"d"日"'
    path = save(wb, tmp_path)
    patched = tmp_path / "builtin.xlsx"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(patched, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/styles.xml":  # the format as a zh-TW Excel stores it: built-in number 31 only
                number = re.search(rb'numFmtId="(\d+)" formatCode="yyyy&quot;', data).group(1)
                data = re.sub(rb"<numFmts.*?</numFmts>", b"", data)
                data = data.replace(b'numFmtId="' + number + b'"', b'numFmtId="31"')
            target.writestr(item, data)
    with read_workbook(patched) as book:
        table = only_table(book)
        assert rows_of(table) == [(datetime.date(2026, 12, 1),)]
        assert table.columns[0].type == "date"


def test_a_big5_csv_is_decoded(tmp_path):
    lines = ["品名,數量"] + [f"螺絲{number},{number}" for number in range(6000)]
    path = tmp_path / "big5.csv"
    path.write_bytes("\n".join(lines).encode("cp950"))
    with read_workbook(path) as book:
        table = only_table(book)
        rows = rows_of(table)
    assert [column.name for column in table.columns] == ["品名", "數量"]
    assert rows[0] == ("螺絲0", 0) and rows[-1] == ("螺絲5999", 5999)


def test_damaged_files_raise_invalid_workbook_error(tmp_path):
    path = tmp_path / "noise.xlsx"
    path.write_bytes(b"PK\x03\x04" + b"\0" * 100)
    with pytest.raises(InvalidWorkbookError):
        read_workbook(path)
    with pytest.raises(WorkbookError):
        read_workbook(io.BytesIO(b"<x/>"), filename="x.xlsx")


def test_render_for_model_respects_max_chars(tmp_path):
    wb = OpenpyxlWorkbook()
    wb.active.append(["Item", "Qty"])
    for number in range(500):
        wb.active.append([f"item {number}", number])
    with read_workbook(save(wb, tmp_path)) as book:
        full = render_for_model(book)
        cut = render_for_model(book, max_chars=800)
    assert "(row),Item,Qty\n2,item 0,0\n" in full and "left out" not in full
    assert len(cut) <= 800 and "more rows of this table left out]" in cut
