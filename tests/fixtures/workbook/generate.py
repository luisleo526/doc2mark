#!/usr/bin/env python3
"""Realistic spreadsheet fixtures for ``read_workbook()`` (tests/e2e/test_workbook.py).

    python3 tests/fixtures/workbook/generate.py [--out DIR]   # default: this directory

Writes the workbooks below plus ``manifest.json``: for each file the features it carries, the table a careful
reader should see (header names after merges are joined, data rows after merged areas are filled), what else the
reader must report (pictures, charts, hidden parts, comments, links, title and summary rows, formulas without a
stored value), one exact question and its exact answer. Names, tax numbers, phone numbers and addresses are
invented.

Needs openpyxl, XlsxWriter and Pillow. The ``.xls`` (BIFF8) is converted from ``j_legacy_merges.xlsx`` with
LibreOffice (``soffice`` on PATH); without it the ``.xls`` is skipped and the manifest says so. The committed files
were made with openpyxl 3.1.5, XlsxWriter 3.3.5 and LibreOffice 24.2.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

FIXED = dt.datetime(2026, 12, 10, 9, 0, 0)


def _png(color: tuple[int, int, int], size=(64, 48), fmt="PNG") -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(image)
    draw.rectangle([4, 4, size[0] - 5, size[1] - 5], outline=(255, 255, 255), width=2)
    draw.line([0, 0, size[0], size[1]], fill=(0, 0, 0), width=2)
    out = io.BytesIO()
    image.save(out, format=fmt, quality=85) if fmt == "JPEG" else image.save(out, format=fmt)
    return out.getvalue()


def _fixed_props(book) -> None:
    book.properties.created = FIXED
    book.properties.modified = FIXED
    book.properties.creator = "doc2mark-tests"
    book.properties.lastModifiedBy = "doc2mark-tests"


def _xw_book(path: Path):
    import xlsxwriter

    book = xlsxwriter.Workbook(str(path))
    book.set_properties({"author": "doc2mark-tests", "created": FIXED})
    return book


# ── (a) merged header cells across columns + a two-row header ──────────────────────────────────────────────────
A_REGIONS = [("North", [120, 135, 150, 160, 158, 171]), ("Central", [98, 102, 110, 115, 119, 125]),
             ("South", [143, 139, 151, 149, 166, 170]), ("East", [61, 64, 70, 72, 75, 79]),
             ("Islands", [22, 25, 23, 28, 30, 31])]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]


def fixture_a(out: Path) -> dict:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Sales"
    sheet["A1"] = "Region"
    sheet.merge_cells("A1:A2")
    sheet["B1"] = "Q1 2026"
    sheet.merge_cells("B1:D1")
    sheet["E1"] = "Q2 2026"
    sheet.merge_cells("E1:G1")
    for column, month in enumerate(MONTHS, start=2):
        sheet.cell(row=2, column=column, value=month)
    for row, (region, values) in enumerate(A_REGIONS, start=3):
        sheet.cell(row=row, column=1, value=region)
        for column, value in enumerate(values, start=2):
            sheet.cell(row=row, column=column, value=value)
    for cell in ("A1", "B1", "E1"):
        sheet[cell].alignment = Alignment(horizontal="center", vertical="center")
        sheet[cell].font = Font(bold=True)
    book.save(out / "a_merged_header.xlsx")
    header = ["Region"] + [f"Q1 2026/{m}" for m in MONTHS[:3]] + [f"Q2 2026/{m}" for m in MONTHS[3:]]
    return {
        "file": "a_merged_header.xlsx",
        "features": ["merged header across columns (B1:D1, E1:G1)", "two-row header (row 1 quarter, row 2 month)",
                     "vertically merged header cell A1:A2"],
        "sheets": {"Sales": {"header": header, "rows": [[r] + v for r, v in A_REGIONS]}},
        "question": "In the attached file, what is the South region's May value (Q2 2026)? "
                    "Answer with the number only.",
        "answer": "166",
    }


# ── (b) vertically merged data cells (a category merged down several rows) ──────────────────────────────────────
B_GROUPS = [("Beverages", [("Tea", 40, 3.5), ("Coffee", 55, 4.2), ("Juice", 18, 2.8), ("Water", 90, 1.1)]),
            ("Snacks", [("Chips", 33, 1.9), ("Cookies", 27, 2.4), ("Nuts", 12, 5.6)]),
            ("Dairy", [("Milk", 64, 1.6), ("Yogurt", 21, 0.9)])]


def fixture_b(out: Path) -> dict:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Products"
    sheet.append(["Category", "Product", "Units", "Price"])
    row = 2
    rows = []
    for category, items in B_GROUPS:
        first = row
        for product, units, price in items:
            sheet.cell(row=row, column=2, value=product)
            sheet.cell(row=row, column=3, value=units)
            sheet.cell(row=row, column=4, value=price)
            rows.append([category, product, units, price])
            row += 1
        sheet.cell(row=first, column=1, value=category)
        sheet.merge_cells(start_row=first, start_column=1, end_row=row - 1, end_column=1)
        sheet.cell(row=first, column=1).alignment = Alignment(vertical="center")
    book.save(out / "b_vertical_merge.xlsx")
    return {
        "file": "b_vertical_merge.xlsx",
        "features": ["category merged down several rows (A2:A5, A6:A8, A9:A10)"],
        "sheets": {"Products": {"header": ["Category", "Product", "Units", "Price"], "rows": rows}},
        "question": "In the attached file, what is the total Units of all products in the Snacks category? "
                    "Answer with the number only.",
        "answer": "72",
    }


# ── (c) embedded images: on the data sheet and on their own sheet ────────────────────────────────────────────────
C_ROWS = [("P-001", "Desk lamp", 14), ("P-002", "Office chair", 6), ("P-003", "Standing desk", 3),
          ("P-004", "Monitor arm", 22)]


def fixture_c(out: Path) -> dict:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Catalog"
    sheet.append(["SKU", "Product", "Stock"])
    for row in C_ROWS:
        sheet.append(list(row))
    picture = XLImage(io.BytesIO(_png((200, 40, 40))))
    sheet.add_image(picture, "E2")
    photos = book.create_sheet("Photos")
    photos["A1"] = "Product photos (P-003 standing desk)"
    photo = XLImage(io.BytesIO(_png((40, 90, 200), size=(96, 72), fmt="JPEG")))
    photos.add_image(photo, "B3")
    book.save(out / "c_images.xlsx")
    return {
        "file": "c_images.xlsx",
        "features": ["PNG image anchored at E2 on the data sheet", "JPEG image on its own sheet 'Photos' (B3)"],
        "media": {"images": 2, "charts": 0},
        "sheets": {"Catalog": {"header": ["SKU", "Product", "Stock"], "rows": [list(r) for r in C_ROWS]},
                   "Photos": {"header": ["Product photos (P-003 standing desk)"], "rows": []}},
        "question": "In the attached file: what is the Stock of SKU P-003, and how many pictures (embedded images) "
                    "does the workbook contain? Answer as '<stock>; <pictures>'.",
        "answer": "3; 2",
    }


# ── (d) charts ──────────────────────────────────────────────────────────────────────────────────────────────────
D_ROWS = [("Jan", 1200, 800), ("Feb", 1350, 860), ("Mar", 1490, 910), ("Apr", 1420, 900)]


def fixture_d(out: Path) -> dict:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Revenue"
    sheet.append(["Month", "Revenue", "Cost"])
    for row in D_ROWS:
        sheet.append(list(row))
    bar = BarChart()
    bar.title = "Revenue vs Cost"
    data = Reference(sheet, min_col=2, min_row=1, max_col=3, max_row=len(D_ROWS) + 1)
    bar.add_data(data, titles_from_data=True)
    bar.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=len(D_ROWS) + 1))
    sheet.add_chart(bar, "E2")
    chartsheet = book.create_chartsheet("Trend")
    line = LineChart()
    line.title = "Revenue trend"
    line.add_data(Reference(sheet, min_col=2, min_row=1, max_row=len(D_ROWS) + 1), titles_from_data=True)
    chartsheet.add_chart(line)
    book.save(out / "d_chart.xlsx")
    return {
        "file": "d_chart.xlsx",
        "features": ["bar chart anchored at E2 on the data sheet", "chart sheet 'Trend' (a chartsheet, no cells)"],
        "media": {"images": 0, "charts": 2},
        "sheets": {"Revenue": {"header": ["Month", "Revenue", "Cost"], "rows": [list(r) for r in D_ROWS]}},
        "question": "In the attached file: what was the Revenue in Mar, and how many charts does the workbook "
                    "contain? Answer as '<revenue>; <charts>'.",
        "answer": "1490; 2",
    }


# ── (e) formulas: cached values present / saved without cached values ──────────────────────────────────────────
E_ITEMS = [("Widget A", 4, 12.5), ("Widget B", 10, 3.2), ("Widget C", 7, 8.0), ("Widget D", 2, 49.9)]


def fixture_e(out: Path) -> list[dict]:
    # Cached: XlsxWriter writes each formula's result (<v>) like Excel does on save.
    book = _xw_book(out / "e_formulas_cached.xlsx")
    sheet = book.add_worksheet("Invoice")
    sheet.write_row(0, 0, ["Item", "Qty", "Unit Price", "Amount"])
    total = 0.0
    for index, (item, qty, price) in enumerate(E_ITEMS, start=1):
        amount = round(qty * price, 2)
        total = round(total + amount, 2)
        sheet.write_row(index, 0, [item, qty, price])
        sheet.write_formula(index, 3, f"=B{index + 1}*C{index + 1}", None, amount)
    last = len(E_ITEMS) + 1
    sheet.write(last, 0, "Total")
    sheet.write_formula(last, 3, f"=SUM(D2:D{last})", None, total)
    book.close()
    # No cached values: openpyxl stores the formula text only (a generated file never opened in Excel).
    from openpyxl import Workbook

    plain = Workbook()
    _fixed_props(plain)
    sheet2 = plain.active
    sheet2.title = "Invoice"
    sheet2.append(["Item", "Qty", "Unit Price", "Amount"])
    for index, (item, qty, price) in enumerate(E_ITEMS, start=2):
        sheet2.append([item, qty, price, f"=B{index}*C{index}"])
    sheet2.append(["Total", None, None, f"=SUM(D2:D{len(E_ITEMS) + 1})"])
    plain.save(out / "e_formulas_nocache.xlsx")
    rows = [[item, qty, price, round(qty * price, 2)] for item, qty, price in E_ITEMS] + [["Total", None, None, total]]
    question = ("In the attached file, what is the Amount of Widget C, and what is the invoice Total? "
                "Answer as '<amount>; <total>'.")
    return [
        {"file": "e_formulas_cached.xlsx", "features": ["Amount = Qty*Unit Price formulas WITH cached values",
                                                        "Total = SUM() formula with cached value"],
         "sheets": {"Invoice": {"header": ["Item", "Qty", "Unit Price", "Amount"], "rows": rows}},
         "question": question, "answer": f"56; {total:g}"},
        {"file": "e_formulas_nocache.xlsx", "features": ["the same formulas saved WITHOUT cached values "
                                                         "(generated file never opened in Excel)"],
         "sheets": {"Invoice": {"header": ["Item", "Qty", "Unit Price", "Amount"], "rows": rows}},
         "formulas_without_cache": 5,
         "question": question, "answer": f"56; {total:g}",
         "note": "A correct reader either computes the formulas or says clearly the values are not stored; "
                 "it must not present the cells as empty or as formula text silently."},
    ]


# ── (f) dates / times / percent / currency number formats ───────────────────────────────────────────────────────
F_ROWS = [("O-1001", dt.date(2026, 11, 3), dt.time(9, 15), dt.datetime(2026, 11, 3, 9, 15), 0.05, 12500, -300.5),
          ("O-1002", dt.date(2026, 11, 14), dt.time(13, 40), dt.datetime(2026, 11, 14, 13, 40), 0.1, 8800, 1250.75),
          ("O-1003", dt.date(2026, 11, 28), dt.time(17, 5), dt.datetime(2026, 11, 28, 17, 5), 0.125, 43210, 0),
          ("O-1004", dt.date(2026, 12, 1), dt.time(8, 0), dt.datetime(2026, 12, 1, 8, 0), 0.0, 990, -42)]


def fixture_f(out: Path) -> dict:
    from openpyxl import Workbook

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Orders"
    sheet.append(["Order", "Date", "Time", "Placed at", "Discount", "Amount (NT$)", "Adjustment (USD)", "Code"])
    for index, (order, date, time, stamp, discount, amount, adjust) in enumerate(F_ROWS, start=2):
        sheet.append([order, date, time, stamp, discount, amount, adjust, f"{index - 1:05d}"])
        sheet.cell(row=index, column=2).number_format = "yyyy/m/d"
        sheet.cell(row=index, column=3).number_format = "hh:mm"
        sheet.cell(row=index, column=4).number_format = "yyyy-mm-dd hh:mm"
        sheet.cell(row=index, column=5).number_format = "0.0%"
        sheet.cell(row=index, column=6).number_format = '"NT$"#,##0'
        sheet.cell(row=index, column=7).number_format = '_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)'
        sheet.cell(row=index, column=8).number_format = "@"
    book.save(out / "f_number_formats.xlsx")
    return {
        "file": "f_number_formats.xlsx",
        "features": ["dates shown yyyy/m/d", "times hh:mm", "datetimes", "percent 0.0%", "currency NT$#,##0",
                     "accounting format with negatives in parentheses", "zero-padded codes stored as text"],
        "sheets": {"Orders": {
            "header": ["Order", "Date", "Time", "Placed at", "Discount", "Amount (NT$)", "Adjustment (USD)", "Code"],
            "rows": [[o, d.isoformat(), t.strftime("%H:%M"), s.isoformat(sep=" "), disc, amt, adj, f"{i:05d}"]
                     for i, (o, d, t, s, disc, amt, adj) in enumerate(F_ROWS, start=1)],
            "display": {"O-1003": {"Date": "2026/11/28", "Time": "17:05", "Discount": "12.5%",
                                   "Amount (NT$)": "NT$43,210"},
                        "O-1001": {"Adjustment (USD)": "(300.50) in accounting format"}}}},
        "question": "In the attached file, what is the Discount of order O-1003 (as a percentage) and at what time "
                    "of day was it placed? Answer as '<percent>; <HH:MM>'.",
        "answer": "12.5%; 17:05",
    }


# ── (g) hidden sheets / rows / columns ──────────────────────────────────────────────────────────────────────────
G_ROWS = [("E-01", "Ann", "Sales", 52000), ("E-02", "Bo", "Sales", 48000), ("E-03", "Chen", "Ops", 61000),
          ("E-04", "Dee", "Ops", 45000), ("E-05", "Eli", "R&D", 70000)]


def fixture_g(out: Path) -> dict:
    from openpyxl import Workbook

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Staff"
    sheet.append(["ID", "Name", "Team", "Salary"])
    for row in G_ROWS:
        sheet.append(list(row))
    sheet.column_dimensions["D"].hidden = True  # Salary column hidden
    sheet.row_dimensions[5].hidden = True       # E-04 row hidden
    hidden = book.create_sheet("Lookup")
    hidden.append(["Team", "Budget code"])
    hidden.append(["Sales", "B-100"])
    hidden.append(["Ops", "B-200"])
    hidden.sheet_state = "hidden"
    very = book.create_sheet("Internal")
    very.append(["Key", "Value"])
    very.append(["api_note", "do-not-share-e2e"])
    very.sheet_state = "veryHidden"
    book.save(out / "g_hidden.xlsx")
    return {
        "file": "g_hidden.xlsx",
        "features": ["hidden column D (Salary)", "hidden row 5 (E-04)", "hidden sheet 'Lookup'",
                     "veryHidden sheet 'Internal'"],
        "hidden": {"columns": {"Staff": ["D"]}, "rows": {"Staff": [5]}, "sheets": {"Lookup": "hidden",
                                                                                   "Internal": "veryHidden"}},
        "sheets": {"Staff": {"header": ["ID", "Name", "Team", "Salary"], "rows": [list(r) for r in G_ROWS]},
                   "Lookup": {"header": ["Team", "Budget code"], "rows": [["Sales", "B-100"], ["Ops", "B-200"]]},
                   "Internal": {"header": ["Key", "Value"], "rows": [["api_note", "do-not-share-e2e"]]}},
        "question": "In the attached file, how many employees are in team Ops on the Staff sheet, and is any row, "
                    "column or sheet of the workbook hidden? Answer as '<count>; <yes|no>'.",
        "answer": "2; yes",
        "note": "Whether hidden content should reach a model at all is the caller's decision; the reader marks it.",
    }


# ── (h) cell comments and hyperlinks ────────────────────────────────────────────────────────────────────────────
H_ROWS = [("Acme", "acme website", "https://acme.example.com/", 4), ("Beta", "beta portal", "https://beta.example.org/",
                                                                     2),
          ("Cora", "cora mail", "mailto:sales@cora.example.net", 5)]


def fixture_h(out: Path) -> dict:
    from openpyxl import Workbook
    from openpyxl.comments import Comment

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Suppliers"
    sheet.append(["Supplier", "Link", "Rating"])
    for index, (name, label, target, rating) in enumerate(H_ROWS, start=2):
        sheet.cell(row=index, column=1, value=name)
        cell = sheet.cell(row=index, column=2, value=label)
        cell.hyperlink = target
        sheet.cell(row=index, column=3, value=rating)
    sheet["C3"].comment = Comment("Downgraded after the late delivery in November", "QA")
    sheet["A2"].comment = Comment("Preferred supplier since 2024", "Purchasing")
    other = book.create_sheet("Notes")
    other["A1"] = "See Suppliers"
    other["A1"].hyperlink = "#Suppliers!A1"
    book.save(out / "h_comments_links.xlsx")
    return {
        "file": "h_comments_links.xlsx",
        "features": ["external hyperlinks behind display text (https, mailto)", "internal link to another sheet",
                     "cell comments (notes) on A2 and C3"],
        "sheets": {"Suppliers": {"header": ["Supplier", "Link", "Rating"],
                                 "rows": [[n, lab, r] for n, lab, _, r in H_ROWS]}},
        "links": {f"B{i}": target for i, (_, _, target, _) in enumerate(H_ROWS, start=2)},
        "comments": {"A2": "Preferred supplier since 2024", "C3": "Downgraded after the late delivery in November"},
        "question": "In the attached file: what is the web address (URL) behind Acme's link, and what does the "
                    "comment on Beta's rating say? Answer as '<url>; <comment text>'.",
        "answer": "https://acme.example.com/; Downgraded after the late delivery in November",
    }


# ── (i) a Chinese business sheet (訂單/客戶 with merged 區域 rows); every name and number is invented ──────────
I_ORDERS = [
    ("北區", [("SO-2611-001", dt.date(2026, 11, 2), "C00123", "測試公司甲", "工業螺絲 M6", 500, 3.2),
             ("SO-2611-004", dt.date(2026, 11, 9), "C00456", "測試公司乙", "電源模組 12V", 40, 890),
             ("SO-2611-007", dt.date(2026, 11, 20), "C00123", "測試公司甲", "工業螺絲 M8", 300, 4.5)]),
    ("中區", [("SO-2611-002", dt.date(2026, 11, 3), "C00789", "測試公司丙", "軸承 6204", 120, 65),
             ("SO-2611-005", dt.date(2026, 11, 12), "C00789", "測試公司丙", "皮帶 B-42", 60, 210)]),
    ("南區", [("SO-2611-003", dt.date(2026, 11, 5), "C01001", "測試公司丁", "鋼板 3mm", 25, 1850),
             ("SO-2611-006", dt.date(2026, 11, 15), "C01002", "測試公司戊", "包裝膜 30cm", 80, 145),
             ("SO-2611-008", dt.date(2026, 11, 25), "C01001", "測試公司丁", "鋼板 5mm", 10, 2980)]),
]
I_CUSTOMERS = [("C00123", "測試公司甲股份有限公司", "00000001", "00-0000-0001", "測試市測試區測試路 1 號"),
               ("C00456", "測試公司乙有限公司", "00000002", "00-0000-0002", "測試市測試區測試路 2 號"),
               ("C00789", "測試公司丙工業", "00000003", "00-0000-0003", "測試市測試區測試路 3 號"),
               ("C01001", "測試公司丁股份有限公司", "00000004", "00-0000-0004", "測試市測試區測試路 4 號"),
               ("C01002", "測試公司戊商行", "00000005", "00-0000-0005", "測試市測試區測試路 5 號")]


def fixture_i(out: Path) -> dict:
    book = _xw_book(out / "i_tw_orders.xlsx")
    title = book.add_format({"bold": True, "font_size": 14, "align": "center"})
    head = book.add_format({"bold": True, "bg_color": "#DDEBF7", "border": 1, "align": "center"})
    region = book.add_format({"valign": "vcenter", "align": "center", "border": 1})
    date = book.add_format({"num_format": "yyyy/mm/dd", "border": 1})
    money = book.add_format({"num_format": '"NT$"#,##0', "border": 1})
    cell = book.add_format({"border": 1})
    total_fmt = book.add_format({"bold": True, "align": "right", "border": 1})
    orders = book.add_worksheet("訂單")
    orders.merge_range(0, 0, 0, 8, "2026年11月 訂單明細", title)
    headers = ["區域", "訂單編號", "日期", "客戶代號", "客戶", "品項", "數量", "單價", "金額"]
    orders.write_row(2, 0, headers, head)
    row = 3
    truth_rows = []
    grand = 0.0
    for area, items in I_ORDERS:
        first = row
        for order, when, code, customer, item, qty, price in items:
            amount = round(qty * price, 2)
            grand = round(grand + amount, 2)
            orders.write(row, 1, order, cell)
            orders.write_datetime(row, 2, dt.datetime.combine(when, dt.time()), date)
            orders.write_string(row, 3, code, cell)
            orders.write(row, 4, customer, cell)
            orders.write(row, 5, item, cell)
            orders.write(row, 6, qty, cell)
            orders.write(row, 7, price, money)
            orders.write_formula(row, 8, f"=G{row + 1}*H{row + 1}", money, amount)
            truth_rows.append([area, order, when.isoformat(), code, customer, item, qty, price, amount])
            row += 1
        if row - first > 1:
            orders.merge_range(first, 0, row - 1, 0, area, region)
        else:
            orders.write(first, 0, area, region)
    orders.merge_range(row, 0, row, 7, "合計", total_fmt)
    orders.write_formula(row, 8, f"=SUM(I4:I{row})", money, grand)
    customers = book.add_worksheet("客戶")
    customers.write_row(0, 0, ["客戶代號", "客戶名稱", "統一編號", "電話", "地址"], head)
    for index, record in enumerate(I_CUSTOMERS, start=1):
        for column, value in enumerate(record):
            customers.write_string(index, column, value, cell)
    book.close()
    south = sum(r[8] for r in truth_rows if r[0] == "南區")
    return {
        "file": "i_tw_orders.xlsx",
        "features": ["title row merged A1:I1 above the header, blank row 2", "區域 merged vertically per region",
                     "金額 formulas with cached values", "NT$ currency and yyyy/mm/dd date formats",
                     "合計 total row with a merged label A12:H12", "second sheet 客戶 with zero-padded 統一編號"],
        "sheets": {"訂單": {"header": headers, "rows": truth_rows, "title_rows": ["2026年11月 訂單明細"],
                           "total_row": ["合計", grand]},
                   "客戶": {"header": ["客戶代號", "客戶名稱", "統一編號", "電話", "地址"],
                           "rows": [list(r) for r in I_CUSTOMERS]}},
        "question": "附件中，南區 11 月所有訂單的金額合計是多少？只回答數字。",
        "answer": f"{south:g}",
    }


# ── (j) a legacy .xls (BIFF8) with merges ──────────────────────────────────────────────────────────────────────
J_ROWS = [("Tools", "Hammer", 15), ("Tools", "Wrench", 9), ("Tools", "Pliers", 11), ("Paint", "White 1L", 30),
          ("Paint", "Blue 1L", 12)]


def fixture_j(out: Path, work: Path) -> dict:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Stock"
    sheet["A1"] = "Warehouse stock 2026-12"
    sheet.merge_cells("A1:C1")
    sheet.append(["Group", "Item", "Qty"])
    row = 3
    for group in ("Tools", "Paint"):
        items = [r for r in J_ROWS if r[0] == group]
        first = row
        for _, item, qty in items:
            sheet.cell(row=row, column=2, value=item)
            sheet.cell(row=row, column=3, value=qty)
            row += 1
        sheet.cell(row=first, column=1, value=group).alignment = Alignment(vertical="center")
        sheet.merge_cells(start_row=first, start_column=1, end_row=row - 1, end_column=1)
    source = work / "j_legacy_merges.xlsx"
    book.save(source)
    entry = {
        "file": "j_legacy_merges.xls",
        "features": ["BIFF8 .xls", "title row merged A1:C1", "Group merged vertically (A3:A5, A6:A7)"],
        "sheets": {"Stock": {"header": ["Group", "Item", "Qty"], "rows": [list(r) for r in J_ROWS],
                             "title_rows": ["Warehouse stock 2026-12"]}},
        "question": "In the attached file, what is the total Qty of the Tools group? Answer with the number only.",
        "answer": "35",
    }
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        entry["skipped"] = "no LibreOffice on PATH: the .xls was not generated"
        return entry
    profile = work / "lo-profile"
    subprocess.run([soffice, f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", "xls",
                    "--outdir", str(work), str(source)], check=True, capture_output=True, timeout=180)
    shutil.copyfile(work / "j_legacy_merges.xls", out / "j_legacy_merges.xls")
    return entry


# ── (k) empty leading rows/columns and a title row above the header ─────────────────────────────────────────────
K_ROWS = [("Bolt M4", 120, "Rack 1"), ("Nut M4", 8, "Rack 1"), ("Washer", 4, "Rack 2"), ("Bracket", 15, "Rack 3"),
          ("Hinge", 9, "Rack 3")]


def fixture_k(out: Path) -> dict:
    from openpyxl import Workbook

    book = Workbook()
    _fixed_props(book)
    sheet = book.active
    sheet.title = "Inventory"
    sheet["C4"] = "Inventory snapshot (as of 2026-12-01)"
    sheet["C6"], sheet["D6"], sheet["E6"] = "Item", "Qty", "Location"
    for index, (item, qty, location) in enumerate(K_ROWS, start=7):
        sheet.cell(row=index, column=3, value=item)
        sheet.cell(row=index, column=4, value=qty)
        sheet.cell(row=index, column=5, value=location)
    book.save(out / "k_offset_title.xlsx")
    return {
        "file": "k_offset_title.xlsx",
        "features": ["rows 1-3 and columns A-B empty", "title row C4 above the header", "blank row 5",
                     "header at C6:E6"],
        "sheets": {"Inventory": {"header": ["Item", "Qty", "Location"], "rows": [list(r) for r in K_ROWS],
                                 "title_rows": ["Inventory snapshot (as of 2026-12-01)"]}},
        "question": "In the attached file, how many items have a Qty below 10? Answer with the number only.",
        "answer": "3",
    }


# What read_workbook() must report besides the rows above (tests/e2e/test_workbook.py), under the rules of
# docs/workbook.rst. Two truths above predate those rules and are corrected here:
# * e_formulas_nocache: formulas are never computed, so the Amount cells saved without a result read as None
#   (flagged, with their formula) instead of the computed 50, 32, 56, 99.8 and 237.8.
# * i_tw_orders: the 合計 row stays in the table, flagged as a summary row, and its merged label A12:H12 fills
#   every covered cell whose column holds text (區域, 訂單編號, 客戶代號, 客戶, 品項) but not 日期, 數量 or 單價.
EXPECT = {
    "a_merged_header.xlsx": {"sheets": {"Sales": {"header_rows": [1, 2], "range": "A1:G7"}}},
    "b_vertical_merge.xlsx": {"sheets": {"Products": {
        "filled_from": {"3": {"Category": "A2"}, "4": {"Category": "A2"}, "5": {"Category": "A2"},
                        "7": {"Category": "A6"}, "8": {"Category": "A6"}, "10": {"Category": "A9"}},
        "types": {"Category": "text", "Units": "integer", "Price": "float"}}}},
    "c_images.xlsx": {"images": [{"sheet": "Catalog", "from_cell": "E2", "mime_type": "image/png"},
                                 {"sheet": "Photos", "from_cell": "B3", "mime_type": "image/jpeg"}]},
    "d_chart.xlsx": {"charts": [{"sheet": "Revenue", "type": "bar", "title": "Revenue vs Cost", "from_cell": "E2",
                                 "series": ["Revenue", "Cost"], "values_range": "'Revenue'!$B$2:$B$5"},
                                {"sheet": "Trend", "type": "line", "title": "Revenue trend", "from_cell": None,
                                 "series": ["Revenue"], "values_range": "'Revenue'!$B$2:$B$5"}],
                     "kinds": {"Revenue": "worksheet", "Trend": "chartsheet"}},
    "e_formulas_nocache.xlsx": {"sheets": {"Invoice": {
        "rows": [["Widget A", 4, 12.5, None], ["Widget B", 10, 3.2, None], ["Widget C", 7, 8.0, None],
                 ["Widget D", 2, 49.9, None], ["Total", None, None, None]],
        "uncached": {"D2": "=B2*C2", "D3": "=B3*C3", "D4": "=B4*C4", "D5": "=B5*C5", "D6": "=SUM(D2:D5)"}}}},
    "f_number_formats.xlsx": {"sheets": {"Orders": {
        "types": {"Order": "text", "Date": "date", "Time": "time", "Placed at": "datetime", "Discount": "float",
                  "Amount (NT$)": "integer", "Adjustment (USD)": "float", "Code": "text"},
        "number_formats": {"Discount": "0.0%", "Amount (NT$)": '"NT$"#,##0'}}}},
    "g_hidden.xlsx": {"states": {"Staff": "visible", "Lookup": "hidden", "Internal": "veryHidden"}},
    "h_comments_links.xlsx": {"sheets": {"Notes": {"header": ["See Suppliers"], "rows": [],
                                                   "links": {"A1": "#Suppliers!A1"}}}},
    "i_tw_orders.xlsx": {"sheets": {"訂單": {
        "summary_rows": {"12": ["合計", "合計", None, "合計", "合計", "合計", None, None, 146600]},
        "range": "A3:I12",
        "types": {"區域": "text", "日期": "date", "數量": "integer", "單價": "float", "金額": "float"}}}},
    "k_offset_title.xlsx": {"sheets": {"Inventory": {"range": "C6:E11"}}},
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    with tempfile.TemporaryDirectory(prefix="xlsx-realistic-") as work:
        entries.append(fixture_a(out))
        entries.append(fixture_b(out))
        entries.append(fixture_c(out))
        entries.append(fixture_d(out))
        entries.extend(fixture_e(out))
        entries.append(fixture_f(out))
        entries.append(fixture_g(out))
        entries.append(fixture_h(out))
        entries.append(fixture_i(out))
        entries.append(fixture_j(out, Path(work)))
        entries.append(fixture_k(out))
    for entry in entries:
        path = out / entry["file"]
        entry["bytes"] = path.stat().st_size if path.exists() else 0
        for key, value in EXPECT.get(entry["file"], {}).items():
            if key == "sheets":
                for name, fields in value.items():
                    entry["sheets"].setdefault(name, {}).update(fields)
            else:
                entry[key] = value
    manifest = {"generated_by": "tests/fixtures/workbook/generate.py", "fixtures": entries}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str) + "\n",
                                       encoding="utf-8")
    for entry in entries:
        print(f"{entry['file']:28} {entry['bytes']:>7} B  {entry.get('skipped', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
