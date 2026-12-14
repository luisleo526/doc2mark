"""Opt-in document structure for retrieval. No inference or file conversion by default."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from doc2mark.core.base import UnsupportedFormatError


@dataclass
class Block:
    id: str
    kind: str
    text: str
    source: dict
    parent: str | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class LayoutChunk:
    text: str
    block_ids: list[str]
    sources: list[dict]
    parent: str | None
    index: int


@dataclass
class DocumentGraph:
    filename: str
    digest: str
    blocks: list[Block] = field(default_factory=list)
    relations: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    version: int = 1

    def add(self, kind, text, source, parent=None, **attrs):
        node = Block(f"{self.digest}:b{len(self.blocks)+1}", kind, text, source, parent, attrs)
        self.blocks.append(node)
        return node.id

    def link(self, source, kind, target, **attributes):
        self.relations.append({"source": source, "type": kind, "target": target, **attributes})

    def to_dict(self):
        return asdict(self)

    def context(
        self,
        chunks: list[LayoutChunk],
        index: int,
        max_size: int,
        *,
        measure: Callable[[str], int] = len,
    ) -> list[LayoutChunk]:
        """Return the hit and adjacent evidence in source order, within the same parent area.

        For sections on a Word/PDF page, include sibling subsections under the same
        heading. Other formats keep their group/table boundary. Keep original citations.
        """
        hit = chunks[index]
        if hit.index != index or measure(hit.text) > max_size:
            raise ValueError("Expected a valid hit within the requested budget")
        lookup = {b.id: b for b in self.blocks}

        def area(c):
            source = c.sources[0]
            parent = lookup.get(c.parent)
            key = c.parent
            if parent and parent.kind == "heading" and parent.parent:
                key = parent.parent
            return (
                key,
                source.get("slide"),
                source.get("sheet"),
                source.get("page", source.get("page_hint")),
            )

        if any(i not in lookup for i in hit.block_ids):
            raise ValueError("Chunk belongs to another document")
        if not hit.parent:
            return [hit]
        found = [hit]
        for j in (index - 1, index + 1):
            if (
                0 <= j < len(chunks)
                and all(b in lookup for b in chunks[j].block_ids)
                and area(chunks[j]) == area(hit)
            ):
                candidate = sorted(found + [chunks[j]], key=lambda c: c.index)
                if measure("\n\n".join(c.text for c in candidate)) <= max_size:
                    found = candidate
        return found

    def chunks(
        self, max_size: int = 1200, *, measure: Callable[[str], int] = len, pack_rows: bool = True
    ) -> list[LayoutChunk]:
        """Pack related siblings. Size includes the heading path and repeated table header.

        Supply a tokenizer's length function to bound tokens instead of characters.
        On long sheets pack adjacent rows with a shared header. Set pack_rows=False
        for individually indexed rows. IDs are local to a graph and content hash.
        """
        if max_size < 1:
            raise ValueError("max_size must be positive")
        lookup = {b.id: b for b in self.blocks}
        parents = set()
        for block in self.blocks:
            if not block.text or block.kind in {"footer", "header", "notes"}:
                continue
            ancestor = block.parent
            while ancestor and ancestor not in parents:
                parents.add(ancestor)
                ancestor = lookup[ancestor].parent
        captions = {r["source"]: lookup[r["target"]] for r in self.relations if r["type"] == "caption"}
        captions = {
            k: v
            for k, v in captions.items()
            if lookup[k].text and measure(v.text + "\n" + lookup[k].text[:1]) <= max_size
        }
        attached = {b.id for b in captions.values()}
        chunks = []
        lines, members = [], []
        previous = None

        def flush():
            if lines:
                sources = members + [captions[m.id] for m in members if m.id in captions]
                chunks.append(
                    LayoutChunk(
                        "\n".join(lines),
                        [m.id for m in sources],
                        [m.source for m in sources],
                        members[0].parent,
                        len(chunks),
                    )
                )
            lines.clear()
            members.clear()

        for b in self.blocks:
            if not b.text or b.id in attached or b.kind in {"notes", "header", "footer"}:
                continue
            if (
                b.kind in {"heading", "sheet", "grid"}
                and b.id in parents
                and measure(b.text + "\n ") < max_size
            ):
                continue
            key = (
                b.parent,
                b.source.get("page", b.source.get("page_hint")),
                b.source.get("slide"),
                b.source.get("sheet"),
                b.kind if b.kind in {"table", "chart", "image"} else None,
            )
            compact = (
                b.kind == "row" and pack_rows and lookup[b.parent].attributes.get("row_count", 0) > 12
            )
            isolate = b.kind == "table" or (b.kind == "row" and not compact) or b.id in captions
            if key != previous or isolate:
                flush()
            previous = key
            path = []
            parent = b.parent
            while parent:
                node = lookup[parent]
                if node.text:
                    path.append(node.text)
                parent = node.parent
            heading = " › ".join(reversed(path))
            if b.id in captions:
                caption = captions[b.id].text
                heading = "\n".join(filter(None, (heading, caption)))
                if measure(heading + "\n" + b.text[:1]) > max_size:
                    heading = caption
            text = b.text
            if compact:
                header = " | ".join(lookup[b.parent].attributes["columns"])
                context = "\n".join(filter(None, [heading, header]))
                line = " | ".join(b.attributes["values"])
                if measure(context + "\n" + line) <= max_size:
                    heading, text = context, line
                else:
                    flush()
                    isolate = True
            # Split Markdown tables by complete rows and repeat their header.
            rows = text.splitlines()
            if b.kind == "table" and len(rows) > 2 and re.fullmatch(r"[ |:\-]+", rows[1]):
                heading = "\n".join(filter(None, [heading, *rows[:2]]))
                if measure(heading + "\n" + rows[2][:1]) <= max_size:
                    units = rows[2:]
                else:
                    # The header itself is oversized. Retain every character.
                    heading = captions[b.id].text if b.id in captions else ""
                    units = [text]
            else:
                units = [text]
            for unit in units:
                if lines and measure("\n".join(lines + [unit])) > max_size:
                    flush()
                prefix = (
                    heading + "\n" if heading and measure(heading + "\n" + unit[:1]) <= max_size else ""
                )
                if not lines and measure(prefix + unit) > max_size:
                    for part in _split(unit, prefix, max_size, measure):
                        lines.append(part)
                        members.append(b)
                        flush()
                    continue
                if not lines and prefix:
                    lines.append(heading)
                lines.append(unit)
                if not members or members[-1] is not b:
                    members.append(b)
            if isolate:
                flush()
        flush()
        return chunks


def _split(text, prefix, budget, measure):
    """Cut only between Unicode characters, preferring a word boundary."""
    while text:
        low, high = 0, min(len(text), max(64, budget * 10))
        while low < high:
            mid = (low + high + 1) // 2
            if measure(prefix + text[:mid]) <= budget:
                low = mid
            else:
                high = mid - 1
        if not low:
            if prefix:
                prefix = ""
                continue
            raise ValueError("One character exceeds max_size")
        if low < len(text):
            at = max(text.rfind(c, low // 2, low) for c in (" ", "\n", "。"))
            if at >= 0 and measure(prefix + text[: at + 1]) <= budget:
                low = at + 1
        yield prefix + text[:low]
        text = text[low:]


def read_layout(path, *, ocr=None, include_notes=False, render_word=False) -> DocumentGraph:
    """Read PDF, DOCX, PPTX or XLSX as ordered blocks with source locations."""
    path = Path(path)
    fmt = path.suffix.lower()
    if fmt not in {".pdf", ".docx", ".pptx", ".xlsx"}:
        raise UnsupportedFormatError(f"No layout reader for {fmt}")
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(data)
    graph = DocumentGraph(path.name, h.hexdigest())
    if fmt == ".xlsx":
        _sheets(graph, path)
    elif fmt == ".pptx":
        _slides(graph, path, ocr, include_notes)
    else:
        _pages(graph, path, ocr)
        if fmt == ".docx" and render_word:
            _word_pages(graph, path)
    return graph


def _parallel_sections(items):
    """Recover aligned text columns only with paired headings and a clear gutter.

    A grid of short labels and values must keep its row order. This linear pass
    also handles pages above the native geometric splitter's unit limit.
    """
    from itertools import groupby

    ordered = []
    for _, page in groupby(items, key=lambda item: item["page"]):
        page = list(page)
        i = 0
        while i < len(page):
            first = page[i]
            ordered.append(first)
            i += 1
            if i == len(page) or first["type"] != "text:section" or not first.get("bbox"):
                continue
            second = page[i]
            if (
                second["type"] != first["type"]
                or second.get("level") != first.get("level")
                or not second.get("bbox")
            ):
                continue
            a, b = first["bbox"], second["bbox"]
            if abs(a[1] - b[1]) > 3 or b[0] - a[2] < 12:
                continue
            left, right = [], []
            j = i + 1
            while j < len(page):
                line = page[j]
                box = line.get("bbox")
                if not box or line["type"] != "text:normal":
                    break
                if box[2] <= b[0] - 6 and box[0] >= a[0] - 6:
                    left.append(line)
                elif box[0] >= b[0] - 6:
                    right.append(line)
                else:
                    break
                j += 1
            if all(
                len(side) >= 2 and sum(x["content"].count("\n") >= 2 for x in side) >= 2
                for side in (left, right)
            ):
                ordered.extend([*left, second, *right])
                i = j
    return ordered


def _pages(graph, path, ocr):
    from doc2mark.pipelines.office_advanced_pipeline import DocxLoader
    from doc2mark.pipelines.pymupdf_advanced_pipeline import PDFLoader

    pdf = path.suffix.lower() == ".pdf"
    loader = (PDFLoader if pdf else DocxLoader)(path, ocr=ocr)
    loader._layout_sources = True
    try:
        result = loader.convert_to_json(
            extract_images=True, ocr_images=ocr is not None, show_progress=False
        )
    finally:
        if pdf:
            loader.close()
    stack = []
    last = None
    items = result["content"]
    if pdf:
        items = _parallel_sections(items)
    for item in items:
        kind = item.get("region") or item["type"].removeprefix("text:")
        text = item["content"] if kind != "image" else ""
        loc = dict(item.get("source", {}))
        loc["page" if pdf else "page_hint"] = item["page"]
        if item.get("bbox"):
            loc["bbox_pt"] = item["bbox"]
        if item.get("marker"):
            text = f"{item['marker']} {text}"
        if kind in {"title", "section"}:
            level = int(item.get("level") or (1 if kind == "title" else 2))
            while stack and stack[-1][0] >= level:
                stack.pop()
            kind = "heading"
        parent = stack[-1][1] if stack and kind not in {"header", "footer"} else None
        if pdf and kind == "normal" and len(stack) > 1 and loc.get("bbox_pt"):
            # A full-width paragraph below two columns closes the column heading.
            left, _, right, _ = loc["bbox_pt"]
            box = stack[-1][2]
            if box and left < box[0] - 20 and right > box[2]:
                stack.pop()
                parent = stack[-1][1]
        block = graph.add(kind, text, loc, parent)
        if kind == "heading":
            stack.append((level, block, loc.get("bbox_pt")))
        if last and last.source.get("page", last.source.get("page_hint")) == item["page"]:
            if kind == "caption" and last.kind in {"image", "table", "image_description"}:
                graph.link(last.id, "caption", block)
            elif last.kind == "caption" and kind in {"table", "image", "image_description"}:
                graph.link(block, "caption", last.id)
        last = graph.blocks[-1]


def _word_pages(graph, path):
    """Use only unambiguous rendered matches. Never present a page hint as a citation."""
    import tempfile
    import pymupdf
    from doc2mark.utils.libreoffice import convert_office_to

    def compact(s):
        return "".join(s.split()).casefold()

    with tempfile.TemporaryDirectory() as directory:
        pdf = convert_office_to(path.resolve(), "pdf", directory)
        with pymupdf.open(pdf) as doc:
            pages = [compact(page.get_text()) for page in doc]
    for b in graph.blocks:
        needle = compact(b.text)
        if len(needle) >= 6:
            matches = [i for i, page in enumerate(pages, 1) if needle in page]
            if len(matches) == 1:
                b.source["page"] = matches[0]
                b.source["pagination"] = "libreoffice"


def _slides(graph, path, ocr, include_notes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from doc2mark.pipelines.office_advanced_pipeline import PptxLoader, _pptx_hidden

    loader = PptxLoader(path, ocr=ocr)
    pending = []

    def visit(shapes, parent, groups=(), transform=(1, 1, 0, 0)):
        sx, sy, tx, ty = transform
        for shape in sorted(shapes, key=lambda s: (s.top or 0, s.left or 0)):
            if _pptx_hidden(shape):
                continue
            x, y = tx + (shape.left or 0) * sx, ty + (shape.top or 0) * sy
            w, h = (shape.width or 0) * sx, (shape.height or 0) * sy
            loc = {
                "slide": number,
                "shape": shape.shape_id,
                "groups": list(groups),
                "bbox_pt": [round(v / 12700, 3) for v in (x, y, x + w, y + h)],
            }
            if shape.rotation:
                graph.warnings.append(f"Unrotated bounds: slide {number}, shape {shape.shape_id}")
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                group = graph.add("group", "", loc, parent)
                ids[shape.shape_id] = group
                xf = shape._element.grpSpPr.xfrm
                child = transform
                if xf is not None and xf.chExt is not None and xf.chOff is not None:
                    a, b = w / (xf.chExt.cx or 1), h / (xf.chExt.cy or 1)
                    child = a, b, x - a * xf.chOff.x, y - b * xf.chOff.y
                visit(shape.shapes, group, groups + (shape.shape_id,), child)
                continue
            kind, text = "text", ""
            if shape.has_table:
                table = loader._extract_table_from_shape(shape, number)
                kind, text = "table", table["content"] if table else ""
            elif shape.has_chart:
                chart = shape.chart
                title = chart.chart_title.text_frame.text if chart.has_title else ""
                parts = [title]
                for plot in chart.plots:
                    try:
                        labels = [c.label for c in plot.categories]
                    except (AttributeError, ValueError):
                        labels = []
                    for series in plot.series:
                        parts.append(str(series.name or ""))
                        parts.extend(
                            f"{labels[i] if i < len(labels) else i+1}: {v}"
                            for i, v in enumerate(series.values)
                        )
                kind, text = "chart", "\n".join(filter(None, parts))
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                kind = "image"
                if ocr is not None:
                    text = loader._ocr_image(shape.image.blob, {"slide": number}) or ""
            elif shape.has_text_frame:
                text = shape.text.strip()
                if shape.shape_id in titles:
                    kind = "heading"
            elif shape.shape_type == MSO_SHAPE_TYPE.LINE:
                ends = [shape._element.xpath(f".//a:{name}Cxn") for name in ("st", "end")]
                if all(ends):
                    pending.append(tuple(int(end[0].get("id")) for end in ends))
                continue
            if text or kind == "image":
                ids[shape.shape_id] = graph.add(kind, text, loc, None if kind == "heading" else parent)
                if kind == "heading" and not groups:
                    parent = ids[shape.shape_id]

    for number, slide in enumerate(loader.doc.slides, 1):
        ids = {}
        pending.clear()
        if slide._element.get("show") in ("0", "false"):
            continue
        titles = {
            s.shape_id
            for s in slide.shapes
            if s.has_text_frame
            and (
                s == slide.shapes.title or "title" in s.name.lower() and "subtitle" not in s.name.lower()
            )
        }
        visit(slide.shapes, None)
        for a, b in pending:
            if a in ids and b in ids:
                graph.link(ids[a], "connected_to", ids[b])
        if include_notes:
            note = loader._extract_slide_notes(slide, number)
            if note:
                graph.add("notes", note["content"], {"slide": number})


def _sheets(graph, path):
    from openpyxl.formula import Tokenizer
    from openpyxl.formula.tokenizer import TokenizerError
    from doc2mark.workbook import read_workbook

    with read_workbook(path, include_formulas=True) as book:
        for sheet in book.sheets:
            if sheet.state != "visible":
                continue
            hidden, hidden_cols = set(sheet.hidden_rows), set(sheet.hidden_columns)
            from doc2mark.workbook.package import cell_position

            def hidden_cell(ref):
                pos = cell_position(ref)
                return bool(pos and (pos[0] in hidden or ref.rstrip("0123456789") in hidden_cols))

            root = graph.add("sheet", sheet.name, {"sheet": sheet.name})
            for table in sheet.tables:
                if hidden.intersection(table.header_rows):
                    graph.warnings.append(f"Skipped hidden header: {sheet.name}!{table.range}")
                    continue
                cols = [(i, c) for i, c in enumerate(table.columns) if c.letter not in hidden_cols]
                title = (
                    ""
                    if hidden_cols
                    else " / ".join(t.text for t in table.title_rows if t.number not in hidden)
                )
                parent = graph.add(
                    "grid",
                    title,
                    {"sheet": sheet.name, "range": table.range},
                    root,
                    columns=[c.name for _, c in cols],
                    row_count=table.row_count,
                )
                for row in table.iter_rows():
                    if row.hidden or row.number in hidden:
                        continue
                    cells, formulas, references, values = [], {}, {}, []
                    for i, col in cols:
                        addr = f"{col.letter}{row.number}"
                        if col.name in row.filled_from and hidden_cell(row.filled_from[col.name]):
                            values.append("")
                            continue
                        val = row.values[i]
                        values.append(
                            str(val).replace("|", "\uff5c").replace("\n", " ") if val is not None else ""
                        )
                        if val is not None:
                            cells.append(f"{col.name}: {val}")
                        if addr in sheet.formulas:
                            formula = sheet.formulas[addr]
                            formulas[addr] = formula
                            if val is None:
                                cells.append(f"{col.name}: [no cached result]")
                                values[-1] = "[no cached result]"
                            if formula:
                                try:
                                    references[addr] = [
                                        t.value
                                        for t in Tokenizer(formula).items
                                        if t.type == "OPERAND" and t.subtype == "RANGE"
                                    ]
                                except (TokenizerError, IndexError):
                                    graph.warnings.append(f"Unparsed formula: {sheet.name}!{addr}")
                    if cells:
                        loc = {
                            "sheet": sheet.name,
                            "range": f"{cols[0][1].letter}{row.number}:{cols[-1][1].letter}{row.number}",
                        }
                        graph.add(
                            "row",
                            " | ".join(cells),
                            loc,
                            parent,
                            formulas=formulas,
                            references=references,
                            values=values,
                        )
            for picture in sheet.images:
                if picture.from_cell and hidden_cell(picture.from_cell):
                    continue
                graph.add(
                    "image",
                    picture.description or "",
                    {"sheet": sheet.name, "cell": picture.from_cell},
                    root,
                )
            for chart in sheet.charts:
                if chart.from_cell and hidden_cell(chart.from_cell):
                    continue
                graph.add(
                    "chart",
                    chart.title or "",
                    {"sheet": sheet.name, "cell": chart.from_cell},
                    root,
                    series=[
                        {"categories": s.categories_range, "values": s.values_range}
                        for s in chart.series
                    ],
                )

    _sheet_links(graph)


def _sheet_links(graph):
    """Attach local A1 references to their owning table without expanding a cell range."""
    from doc2mark.workbook.package import range_position

    tables = {}
    for node in graph.blocks:
        if node.kind == "grid":
            tables.setdefault(node.source["sheet"].casefold(), []).append(
                (node.id, range_position(node.source["range"]))
            )
    by_ref = {}
    for b in graph.blocks:
        if b.kind not in {"chart", "row"}:
            continue
        sources = [
            (addr, ref) for addr, refs in b.attributes.get("references", {}).items() for ref in refs
        ]
        sources.extend(
            (None, ref) for series in b.attributes.get("series", []) for ref in series.values() if ref
        )
        for addr, ref in sources:
            sheet, sep, cells = ref.rpartition("!")
            sheet = sheet.strip("'").replace("''", "'") if sep else b.source["sheet"]
            key = sheet.casefold(), cells.replace("$", "").upper()
            if key not in by_ref:
                area = range_position(key[1])
                by_ref[key] = None
                if area:
                    y, x, bottom, right = area
                    for target, bounds in tables.get(key[0], []):
                        if (
                            bounds
                            and bounds[0] <= y <= bottom <= bounds[2]
                            and bounds[1] <= x <= right <= bounds[3]
                        ):
                            by_ref[key] = target
                            break
            if by_ref[key]:
                graph.link(
                    b.id, "depends_on" if addr else "plots", by_ref[key], cell=addr, reference=ref
                )
