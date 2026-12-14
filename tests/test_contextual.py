from pathlib import Path

import pytest
from openpyxl import Workbook

from doc2mark import (
    DocumentGraph,
    LayoutChunk,
    build_context_requests,
    iter_contextual_records,
    iter_spreadsheet_chunks,
    read_layout,
    read_workbook,
)

FILES = Path(__file__).parents[1] / "eval" / "layout" / "files"


def test_legacy_target_slices_and_window_identity():
    strings = ["東", "西", "South", "<|endoftext|>", "North"]
    for radius in (0, 1, 2, 10):
        for lo, hi in [(-1, 2), (1, 4), (2, 20), (8, 9)]:
            assert build_context_requests(strings, radius, target_lo=lo, target_hi=hi) == [
                {
                    "document": "\n".join(strings[max(i - radius, 0) : i + radius + 1]),
                    "chunk": strings[i],
                }
                for i in range(max(lo, 0), min(hi, len(strings)))
            ]
    with pytest.raises(ValueError):
        build_context_requests(strings, -1)


def test_rolling_context_includes_no_foreign_table_page_or_file():
    chunks = [
        LayoutChunk(str(i), [doc + ":b" + str(i)], [{"sheet": tab}], group, i)
        for i, (doc, tab, group) in enumerate(
            [("a", "A", "x"), ("a", "A", "x"), ("a", "B", "x"), ("a", "B", "y"), ("b", "B", "y")]
        )
    ]
    requests = build_context_requests(chunks, 3)
    assert [r["document"] for r in requests] == ["0\n1", "0\n1", "2", "3", "4"]
    assert [r.request() for r in iter_contextual_records(iter(chunks), window=3)] == requests
    with pytest.raises(ValueError):
        build_context_requests(["too large"], window=0, max_size=2)
    assert build_context_requests(["L", "target", "R"], 2, max_size=6)[1]["document"] == "target"


def test_limited_read_ahead():
    seen = []

    def source():
        for i in range(300):
            seen.append(i)
            yield LayoutChunk(str(i), ["file:b" + str(i)], [{"page": 1}], None, i)

    records = iter_contextual_records(source(), window=2)
    assert next(records).document == "0\n1\n2"
    assert seen == [0, 1, 2]


def test_chart_and_caption_are_references_only():
    graph = read_layout(FILES / "sales.xlsx")
    result = list(iter_contextual_records(graph, window=0))
    item = next(r for r in result if "388000" in r.chunk.text)
    assert len(item.media) == 1
    assert item.media[0]["source"] == {"sheet": "Q2 totals", "cell": "A8"}
    assert not any(r.media for r in result if "NP-" in r.chunk.text)
    graph = DocumentGraph("photo.pdf", "d")
    image = graph.add("image", "", {"page": 2, "bbox_pt": [1, 2, 3, 4]})
    caption = graph.add("caption", "Figure 2. Package", {"page": 2})
    graph.link(image, "caption", caption)
    (record,) = iter_contextual_records(graph)
    assert record.media[0]["block_id"] == image
    assert record.request()["chunk"] == "Figure 2. Package"


def test_multi_level_header_and_stream_agree(tmp_path):
    path = tmp_path / "quarter.xlsx"
    book = Workbook()
    s = book.active
    s.append(["Branch", "2025", None, "2026", None])
    s.merge_cells("B1:C1")
    s.merge_cells("D1:E1")
    s.append(["Code", "Gross", "Net", "Gross", "Net"])
    for i in range(60):
        s.append([f"BR-{i:03}", i, 2 * i, 3 * i, 4 * i])
    book.save(path)
    stream = list(iter_spreadsheet_chunks(path, 149))
    assert len(stream) > 1
    assert stream == read_layout(path).chunks(149)
    assert all("2025/Gross | 2025/Net | 2026/Gross | 2026/Net" in c.text for c in stream)
    assert sum(len(c.sources) for c in stream) == 60
    # Keep typed workbook reads backward compatible.
    with read_workbook(path) as w:
        assert w.sheets[0].tables[0].row_count == 61


def test_oversize_cell_and_wide_rows_repeat_labels(tmp_path):
    path = tmp_path / "wide.xlsx"
    b = Workbook()
    s = b.active
    s.append(["ID"] + [f"Col {i}" for i in range(20)] + ["Note"])
    note = "零件規格🔍" * 101
    for i in range(20):
        s.append([f"ID-{i}"] + [f"value-{j}" for j in range(20)] + [note if i == 0 else "OK"])
    b.save(path)
    chunks = list(iter_spreadsheet_chunks(path, 108))
    assert all(len(c.text) <= 108 for c in chunks)
    assert chunks == read_layout(path).chunks(108)
    parts = [c for c in chunks if c.sources[0].get("cell") == "V2"]
    assert len(parts) > 1 and all("ID-0" in c.text and "Note: " in c.text for c in parts)
    assert "".join(c.text.split("Note: ", 1)[1] for c in parts) == note
    assert [c.sources[0]["part"] for c in parts] == list(range(1, len(parts) + 1))
    for i in range(20):
        assert sum(f"Col {i}: value-{i}" in c.text for c in chunks) == 20
    with pytest.raises(ValueError, match="column name"):
        list(iter_spreadsheet_chunks(path, 3))


def test_markdown_split_preserves_data_and_fences():
    from doc2mark import split_table_text

    table = "| ID | Amount |\n| --- | --- |\n" + "".join(f"| X-{i} | {i} |\n" for i in range(16))

    def split(value):
        return split_table_text(value, max_size=98, measure=len, split_text=lambda s: [s])

    chunks = split("# Sheet: A\n" + table + "\nTail")
    assert all("ID | Amount" in c and len(c) <= 98 for c in chunks if "X-" in c)
    assert sum(c.count("X-") for c in chunks) == 16
    literal = "```md\n" + table + "```"
    assert split(literal) == [literal]
    long = "| Code | Notes |\n| --- | --- |\n| A10 | " + "細節" * 120 + " |"
    pieces = [s for s in split(long) if "Notes:" in s]
    assert len(pieces) > 1 and all("Code: A10" in s for s in pieces)
    assert "".join(s.split("Notes: ")[1] for s in pieces) == "細節" * 120


def test_native_sections_and_fields_are_data_only():
    from types import SimpleNamespace
    from doc2mark import iter_native_sections, render_fields

    doc = SimpleNamespace(
        json_content=[
            {"type": "image", "content": "raw", "page": 1},
            {"type": "text:title", "content": "A", "page": 1},
            {"type": "table", "content": "B", "page": 2},
        ],
        metadata=SimpleNamespace(sheet_names=[]),
    )
    assert list(iter_native_sections(doc, presentation=True)) == [("slide 1", "A"), ("slide 2", "B")]
    assert (
        render_fields([("Zero", 0), ("No", False), ("Empty", ""), ("Missing", None)])
        == "Zero: 0\nNo: False"
    )
