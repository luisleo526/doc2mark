"""File fixtures double as user-openable retrieval benchmarks."""

import json
from pathlib import Path

import pytest

from doc2mark import DocumentGraph, read_layout, read_workbook, UnsupportedFormatError
from doc2mark.layout import _parallel_sections

FILES = Path(__file__).parents[1] / "eval" / "layout" / "files"


@pytest.mark.parametrize(
    "filename", ["field-guide.pdf", "review.pptx", "sales.xlsx", "procurement.docx"]
)
def test_graph_integrity_and_token_budget(filename):
    graph = read_layout(FILES / filename)
    ids = {b.id for b in graph.blocks}
    assert len(ids) == len(graph.blocks) > 1
    assert all(b.parent is None or b.parent in ids for b in graph.blocks)
    assert all(e["target"] in ids and e["source"] in ids for e in graph.relations)
    assert json.loads(json.dumps(graph.to_dict()))["filename"] == filename
    assert read_layout(FILES / filename).to_dict() == graph.to_dict()
    chunks = graph.chunks(256, measure=lambda s: len(s.encode("utf-8")))
    for i, c in enumerate(chunks):
        assert c.index == i and set(c.block_ids) <= ids
        assert 0 < len(c.text.encode("utf-8")) <= 256
        assert len(c.sources) == len(c.block_ids)
        for key in ("page", "slide", "sheet"):
            assert len({s.get(key) for s in c.sources}) == 1


def test_slide_groups_chart_and_notes():
    g = read_layout(FILES / "review.pptx", include_notes=True)
    assert len([b for b in g.blocks if b.kind == "notes"]) == 3
    assert all("Draft only" not in c.text for c in g.chunks())
    assert "Draft only" not in str(read_layout(FILES / "review.pptx").to_dict())
    for site, orders in [("Taipei", 624), ("Taichung", 493), ("Kaohsiung", 405)]:
        (card,) = [c for c in g.chunks() if site in c.text and "Orders 訂單" in c.text]
        assert card.text.endswith(str(orders)) and "Revenue" not in card.text
        assert len({tuple(s["groups"]) for s in card.sources}) == 1
        assert len({s["shape"] for s in card.sources}) == 2
    (chart,) = [b for b in g.blocks if b.kind == "chart"]
    assert "Taichung: 235000" in chart.text
    by_id = {b.id: b.text for b in g.blocks}
    assert [(by_id[r["source"]], by_id[r["target"]]) for r in g.relations] == [
        ("Review costs", "Approve forecast")
    ]


def test_word_anchors_and_captions():
    g = read_layout(FILES / "procurement.docx")
    clauses = [c for c in g.chunks() if "approval limit" in c.text]
    assert len(clauses) == 6
    assert "Taichung" in clauses[3].text and "70,000" in clauses[3].text
    assert all(c.sources[0]["body_block"] and "page" not in c.sources[0] for c in clauses)
    assert len(g.relations) == 3
    assert all("Approval deadlines" in c.text for c in g.chunks() if "Reviewer" in c.text)


def test_rendered_locations_only_when_unambiguous():
    from doc2mark.utils.libreoffice import find_libreoffice

    if not find_libreoffice():
        pytest.skip("LibreOffice is optional")
    g = read_layout(FILES / "procurement.docx", render_word=True)
    assert [b.source["page"] for b in g.blocks if "approval limit" in b.text] == [1, 1, 2, 2, 3, 3]
    assert all("page" not in b.source for b in g.blocks if b.text == "Standard purchases")


def test_workbook_cached_formula_and_hidden_rows():
    path = FILES / "sales.xlsx"
    with read_workbook(path) as w:
        assert w.sheets[0].formulas == {}
    g = read_layout(path)
    assert "TEST-VOID" not in str(g.to_dict())
    rows = [b for b in g.blocks if b.kind == "row"]
    assert len(rows) == 303
    assert rows[0].attributes["references"]["B3"] == ["Shipments!E2:E101"]
    assert rows[0].attributes["formulas"]["D3"] == "=B3-C3"
    assert "388000" in rows[0].text
    for c in g.chunks(512):
        if "NP-" in c.text:
            assert "Invoice TWD" in c.text
            assert c.text.count("NP-") == len(c.sources)
    assert len(g.chunks(512)) < len(g.chunks(512, pack_rows=False))


def test_pdf_columns_and_boxes():
    g = read_layout(FILES / "field-guide.pdf")
    for page in [1, 2, 3]:
        items = [b for b in g.blocks if b.source["page"] == page]
        assert all(b.source["bbox_pt"][2] > b.source["bbox_pt"][0] for b in items)
        assert [b.text[:2] for b in items if b.text.startswith(("IN-", "RT-"))] == ["IN"] * 3 + [
            "RT"
        ] * 3
    assert not any("Inbound inspection" in c.text and "Return handling" in c.text for c in g.chunks())


def test_dense_columns_and_short_form_rows():
    def item(x, y, text, kind="text:normal"):
        return {"page": 1, "type": kind, "bbox": (x, y, x + 100, y + 10), "content": text}

    headings = [item(0, 0, "Left", "text:section"), item(125, 0, "Right", "text:section")]
    rows = [item(x, n, str(n)) for n in range(1, 202) for x in (0, 125)]
    assert _parallel_sections(headings + rows) == headings + rows
    for row in rows:
        row["content"] += "\nsecond\nthird"
    assert _parallel_sections(headings + rows) == [headings[0], *rows[::2], headings[1], *rows[1::2]]


def test_oversize_content_and_unsupported_format():
    graph = DocumentGraph("test", "x")
    text = "長段落🔖" * 100
    graph.add("normal", text, {})
    assert "".join(c.text for c in graph.chunks(13)) == text
    with pytest.raises(ValueError):
        graph.chunks(0)
    with pytest.raises(UnsupportedFormatError):
        read_layout("unknown.xyz")


def test_formula_edges_and_chart_source():
    graph = read_layout(FILES / "sales.xlsx")
    by_id = {b.id: b for b in graph.blocks}
    (link,) = [r for r in graph.relations if r.get("cell") == "B3"]
    assert by_id[link["target"]].source["sheet"] == "Shipments"
    assert link["reference"] == "Shipments!E2:E101"
    assert any(r["type"] == "plots" and "$D$3" in r["reference"] for r in graph.relations)


def test_context_expands_only_within_boundary_and_budget():
    g = read_layout(FILES / "procurement.docx")
    chunks = g.chunks()
    ix = next(c.index for c in chunks if "80,000" in c.text)
    assert g.context(chunks, ix, len(chunks[ix].text)) == [chunks[ix]]
    group = g.context(chunks, ix, 2000)
    assert len(group) == 3 and all("Taipei" in c.text for c in group)
    with pytest.raises(ValueError):
        read_layout(FILES / "sales.xlsx").context(chunks, ix, 2000)


def test_legacy_item_shape_stays_unchanged():
    from doc2mark.pipelines.office_advanced_pipeline import DocxLoader
    from doc2mark.pipelines.pymupdf_advanced_pipeline import PDFLoader

    doc = DocxLoader(FILES / "procurement.docx").convert_to_json(show_progress=False)
    assert all("source" not in item for item in doc["content"])
    loader = PDFLoader(FILES / "field-guide.pdf")
    try:
        pdf = loader.convert_to_json(show_progress=False)
        assert all("bbox" not in item for item in pdf["content"])
    finally:
        loader.close()


def test_no_spill_between_pptx_groups_and_unchanged_flat_order():
    from doc2mark.pipelines.office_advanced_pipeline import PptxLoader

    p = FILES / "review.pptx"
    raw = PptxLoader(p).convert_to_json(show_progress=False)["content"]
    assert [item["content"] for item in raw[2:5]] == ["Revenue 營收", "Orders 訂單", "On time 準時率"]
    g = read_layout(p)
    chunks = g.chunks()
    order = next(c for c in chunks if "Orders 訂單" in c.text)
    assert g.context(chunks, order.index, 2000) == [order]


def test_word_table_repeats_header_and_preserves_rows():
    g = DocumentGraph("test.docx", "x")
    header = "| Location | Orders |\n| --- | --- |"
    rows = [f"| Store {i} | {i*10} |" for i in range(25)]
    g.add("table", "\n".join([header, *rows]), {"body_block": 1})
    chunks = g.chunks(100)
    assert len(chunks) > 1 and all(c.text.startswith(header) and len(c.text) <= 100 for c in chunks)
    assert [row for c in chunks for row in c.text.splitlines()[2:]] == rows


def test_uncached_values_and_hidden_columns_are_not_invented(tmp_path):
    from openpyxl import Workbook

    p = tmp_path / "audit.xlsx"
    w = Workbook()
    ws = w.active
    ws.append(["Location", "Units", "Value", "Internal"])
    for i in range(5):
        ws.append([f"Store {i}", i, f"=B{i+2}*10", "Private annotation"])
    ws.column_dimensions["D"].hidden = True
    other = w.create_sheet("Hidden sheet")
    other.append(["Old forecast"])
    other.sheet_state = "hidden"
    w.save(p)
    g = read_layout(p)
    assert "Private annotation" not in str(g.to_dict()) and "Old forecast" not in str(g.to_dict())
    assert any("[no cached result]" in c.text for c in g.chunks())


def test_formula_annotations_respect_workbook_limit():
    from doc2mark import WorkbookLimitError, WorkbookLimits

    with pytest.raises(WorkbookLimitError):
        read_workbook(
            FILES / "sales.xlsx", include_formulas=True, limits=WorkbookLimits(max_annotations=2)
        )
