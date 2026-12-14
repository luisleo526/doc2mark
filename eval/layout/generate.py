"""Build fictional but internally consistent North Pier benchmark documents."""

from datetime import datetime
from pathlib import Path

import pymupdf as fitz
import xlsxwriter
from docx import Document
from docx.shared import Pt
from pptx import Presentation
from pptx.dml.color import RGBColor as Ink
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt as FontSize

ROOT = Path(__file__).parent / "files"
NAVY, TEAL, PALE = "14344A", "00796F", "E9F5F3"
SITES = ["Taipei", "Taichung", "Kaohsiung"]
REVENUE = [1248000, 986000, 810000]
COST = [860000, 751000, 634000]


def slides():
    book = Presentation()
    book.slide_width, book.slide_height = Inches(13.33), Inches(7.5)

    def box(container, x, y, w, h, text, size, color=NAVY, bold=False):
        shape = container.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        shape.text = text
        font = shape.text_frame.paragraphs[0].font
        font.size, font.name, font.bold = FontSize(size), "Arial", bold
        font.color.rgb = Ink.from_string(color)
        return shape

    for i, site in enumerate(SITES):
        slide = book.slides.add_slide(book.slide_layouts[6])
        box(
            slide.shapes,
            0.66,
            0.4,
            8,
            0.4,
            "NORTH PIER    /    OPERATIONS    +    2026 Q2",
            13,
            TEAL,
            True,
        )
        box(slide.shapes, 0.65, 1.0, 11, 0.8, f"{site}   /   營運概況", 34, bold=True).name = "Title"
        cards = [
            ("Revenue 營收", f"NT$ {REVENUE[i]:,}"),
            ("Orders 訂單", str([624, 493, 405][i])),
            ("On time 準時率", ["98.4%", "95.6%", "97.1%"][i]),
        ]
        for j in (2, 0, 1):
            x = 0.75 + 4 * j
            card = slide.shapes.add_group_shape()
            bg = card.shapes.add_shape(
                MSO_SHAPE.RECTANGLE, Inches(x), Inches(2.4), Inches(3.72), Inches(2.24)
            )
            bg.fill.solid()
            bg.fill.fore_color.rgb = Ink.from_string(PALE)
            bg.line.fill.background()
            box(card.shapes, x + 0.15, 3.36, 3.5, 0.74, cards[j][1], 26, bold=True)
            box(card.shapes, x + 0.15, 2.72, 3.45, 0.55, cards[j][0], 17, TEAL, True)
        box(
            slide.shapes,
            0.68,
            5.32,
            11.7,
            0.6,
            "Delivery performance excludes customer-requested holds.",
            17,
        )
        box(slide.shapes, 0.68, 6.67, 11, 0.35, "SYNTHETIC DATA    /    Management review", 11, TEAL)
        slide.notes_slide.notes_text_frame.text = f"Draft only: {site} previous forecast 999 orders."
    from pptx.enum.shapes import MSO_CONNECTOR
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.chart.data import CategoryChartData

    slide = book.slides.add_slide(book.slide_layouts[6])
    box(slide.shapes, 0.7, 0.5, 12, 0.8, "Gross profit   /   2026 Q2", 30, bold=True).name = "Title"
    data = CategoryChartData()
    data.categories = SITES
    data.add_series("Gross profit TWD", [r - c for r, c in zip(REVENUE, COST)])
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.7), Inches(1.6), Inches(7.6), Inches(4.9), data
    ).chart
    chart.has_legend = False
    left = box(slide.shapes, 8.9, 2, 3.8, 0.75, "Review costs", 19, TEAL, True)
    right = box(slide.shapes, 8.9, 4.4, 3.8, 0.75, "Approve forecast", 19, TEAL, True)
    connector = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(10), Inches(3), Inches(10), Inches(4)
    )
    connector.begin_connect(left, 2)
    connector.end_connect(right, 0)
    book.save(ROOT / "review.pptx")


def policy():
    d = Document()
    d.core_properties.author = "North Pier / Simulation"
    d.styles["Normal"].font.name = "Arial"
    d.styles["Normal"].font.size = Pt(11)
    d.sections[0].header.paragraphs[
        0
    ].text = "NORTH PIER    /    FINANCE                                      POLICY   2026.04"
    d.sections[0].footer.paragraphs[0].text = "Illustrative data     •     Procurement operations"
    for i, site in enumerate(SITES):
        if i:
            d.add_page_break()
        d.add_heading(f"{site} 採購辦法", 1)
        for j, name in enumerate(["Standard purchases", "Emergency purchases"]):
            d.add_heading(name, 2)
            limit = [[35000, 80000], [30000, 70000], [25000, 60000]][i][j]
            d.add_paragraph(
                f"The approval limit is NT$ {limit:,} per supplier per day. "
                "Amounts include shipping and local tax. Split payments are subject to the same limit."
            )
            d.add_paragraph(
                "Attach the invoice and the service request to the approval record.", "List Bullet"
            )
            d.add_paragraph("Escalate any exception to the finance controller.", "List Bullet")
        d.add_heading("Review timetable", 2)
        d.add_paragraph("Table 1. Approval deadlines", "Caption")
        table = d.add_table(rows=0, cols=3)
        table.style = "Light Shading Accent 1"
        for values in [
            ("Type", "Reviewer", "Deadline"),
            ("Standard", "Site lead", "5 days"),
            ("Emergency", "Controller", f"{[12,18,24][i]} hours"),
        ]:
            for cell, text in zip(table.add_row().cells, values):
                cell.text = text
    d.save(ROOT / "procurement.docx")


def ledger():
    b = xlsxwriter.Workbook(ROOT / "sales.xlsx")
    b.set_properties({"author": "North Pier", "created": datetime(2026, 7, 1)})
    head = b.add_format({"bg_color": "#" + NAVY, "font_color": "white", "bold": True})
    cash = b.add_format({"num_format": "#,##0"})
    title = b.add_format({"font_size": 15, "font_color": "#" + TEAL, "bold": True})
    s = b.add_worksheet("Q2 totals")
    s.set_column("A:D", 22)
    s.merge_range("A1:D1", "North Pier   /   2026 Q2 by site", title)
    s.set_row(0, 30)
    s.write_row("A2", ["Branch", "Revenue TWD", "Cost TWD", "Gross profit TWD"], head)
    detail = b.add_worksheet("Shipments")
    detail.set_column("A:F", 20)
    detail.write_row("A1", ["Shipment", "Branch", "Service", "Pallets", "Invoice TWD", "Cost TWD"], head)
    detail.freeze_panes(1, 1)
    for sheet in (s, detail):
        sheet.set_landscape()
        sheet.fit_to_pages(1, 0)
        sheet.set_paper(9)
        sheet.set_footer("&LNorth Pier   /   Synthetic records&R&P / &N")
    detail.repeat_rows(0)
    detail.autofilter("A1:F301")
    s.print_area("A1:D23")
    for i, site in enumerate(SITES):
        r = i + 3
        s.write(f"A{r}", site)
        for c, ref, amount in [("B", "E", REVENUE[i]), ("C", "F", COST[i])]:
            s.write_formula(f"{c}{r}", f"=SUM(Shipments!{ref}{2+100*i}:{ref}{101+100*i})", cash, amount)
        s.write_formula(f"D{r}", f"=B{r}-C{r}", cash, REVENUE[i] - COST[i])
        for j in range(100):
            delta = (2 * j - 99) * 21
            detail.write_row(
                i * 100 + j + 1,
                0,
                [
                    f"NP-{i+1}{j:03}",
                    site,
                    ["Air", "Rail", "Road"][j % 3],
                    1 + j % 7,
                    REVENUE[i] // 100 + delta,
                    COST[i] // 100 + delta // 3,
                ],
            )
    detail.write_row("A302", ["TEST-VOID", "Taipei", "Cancelled", 99, 980000, 410000])
    detail.set_row(301, None, None, {"hidden": True})
    chart = b.add_chart({"type": "column"})
    chart.add_series(
        {
            "name": "Gross profit",
            "categories": "='Q2 totals'!$A$3:$A$5",
            "values": "='Q2 totals'!$D$3:$D$5",
            "fill": {"color": "#" + TEAL},
        }
    )
    chart.set_title({"name": "Quarterly gross profit (TWD)"})
    chart.set_legend({"none": True})
    s.insert_chart("A8", chart)
    b.close()


def report():
    doc = fitz.open()
    for i, site in enumerate(SITES):
        p = doc.new_page(width=595, height=842)
        p.draw_rect((0, 0, 595, 125), fill=(0.08, 0.20, 0.29), color=None)
        p.insert_text(
            (42, 42),
            "NORTH PIER    /    FIELD REPORT     +     2026 Q2",
            fontsize=11,
            color=(0.5, 0.93, 0.85),
        )
        p.insert_text((42, 92), site + " operations", fontsize=27, fontname="hebo", color=(1, 1, 1))
        for side, topic in enumerate(["Inbound inspection", "Return handling"]):
            x = 42 + side * 265
            p.insert_text((x, 171), topic, fontsize=16, fontname="hebo", color=(0, 0.42, 0.39))
            code = ["IN", "RT"][side] + f"-{31+i}"
            for n, (label, action) in enumerate(
                [
                    ("Intake", "Check each seal and log the vehicle number."),
                    ("Control", "Record the temperature before unloading."),
                    ("Release", "Require sign-off from the duty manager."),
                ]
            ):
                y = 215 + n * 155 + side * (14 if i == 0 else 0)
                lead = [
                    f"Use lane {code} at {site}.",
                    f"Hold for {[[40,70],[45,75],[50,80]][i][side]} minutes before release.",
                    f"File a {code} release form.",
                ][n]
                lines = [
                    f"{code}   /   {label}",
                    lead,
                    action,
                    "Retain the original timestamp and link",
                    "the record to the shipment reference.",
                ]
                p.insert_text(
                    (x, y), "\n".join(lines), fontsize=10, lineheight=1.45, color=(0.1, 0.18, 0.25)
                )
        p.draw_line((42, 686), (550, 686), color=(0, 0.42, 0.39))
        p.insert_text(
            (42, 722),
            "Both lanes must retain signed logs for 90 days after the end of the quarter.",
            fontsize=12,
        )
        p.insert_text(
            (42, 803),
            f"SYNTHETIC DATA     /     Field procedures                                    {i+1} of 3",
            fontsize=9,
        )
    doc.save(ROOT / "field-guide.pdf", deflate=True, no_new_id=True)


if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True)
    for build in (slides, policy, ledger, report):
        build()
