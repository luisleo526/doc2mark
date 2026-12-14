"""Local retrieval preparation. Callers own access checks, inference and storage."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import chain, islice
from pathlib import Path

from doc2mark.layout import Block, DocumentGraph, LayoutChunk, _split
from doc2mark.workbook import WorkbookLimits, read_workbook
from doc2mark.workbook.package import cell_position, range_position


def _label(text):
    return str(text).replace("|", "｜").replace("\r", " ").replace("\n", " ")


def _columns(sheet, table, hidden, hidden_cols):
    """Recognize repeated leaf headings under multiple merged column bands.

    The typed reader deliberately treats a populated cell below a plain header
    as data. Only promote a second header in the layout view when independent
    merged bands share multiple distinct labels and numeric data follows.
    """
    cols = [(i, c) for i, c in enumerate(table.columns) if c.letter not in hidden_cols]
    rows = iter(table.iter_rows())
    if len(table.header_rows) != 1 or not sheet.merges or hidden_cols or table.row_count < 2:
        return cols, rows, table.header_rows
    top = table.header_rows[0]
    spans = []
    for ref in sheet.merges:
        rect = range_position(ref)
        if rect and rect[0] == rect[2] == top and rect[1] < rect[3]:
            spans.append((rect[1], rect[3]))
    if len(spans) < 2:
        return cols, rows, table.header_rows
    from dataclasses import replace

    sample = list(islice(rows, 2))
    if (
        len(sample) == 2
        and sample[0].number == top + 1
        and all(not r.hidden and r.number not in hidden for r in sample)
    ):
        first, second = sample
        labels = [str(v).strip() if isinstance(v, str) else "" for v in first.values]
        by_index = {c.index: i for i, c in cols}
        bands = {}
        for start, stop in spans:
            if start not in by_index or stop not in by_index:
                continue
            a, b = by_index[start], by_index[stop] + 1
            keys = tuple(labels[a:b])
            if (
                all(keys)
                and len(set(keys)) >= 2
                and all(isinstance(v, (int, float)) for v in second.values[a:b])
            ):
                bands.setdefault(keys, []).append((a, b))
        if all(labels) and any(len(v) > 1 for v in bands.values()):
            heads = [c.name for _, c in cols]
            for sets in bands.values():
                for a, b in sets:
                    heads[a:b] = [heads[a]] * (b - a)
            names = [f"{name}/{leaf}" if name != leaf else name for name, leaf in zip(heads, labels)]
            if len(set(names)) == len(names):
                return (
                    [(i, replace(c, name=names[i])) for i, c in cols],
                    chain(sample[1:], rows),
                    (top, top + 1),
                )
    return cols, chain(sample, rows), table.header_rows


def _tables(sheet, digest):
    hidden, hidden_cols = set(sheet.hidden_rows), set(sheet.hidden_columns)

    def excluded(ref):
        addr = cell_position(ref)
        return addr and (addr[0] in hidden or ref.rstrip("0123456789") in hidden_cols)

    def entries(table, rows, cols, grid):
        for row in rows:
            if row.hidden or row.number in hidden:
                continue
            values, cells, addresses = [], [], []
            for i, col in cols:
                original = table.columns[i].name
                addr = f"{col.letter}{row.number}"
                val = row.values[i]
                if original in row.filled_from and excluded(row.filled_from[original]):
                    values.append("")
                    continue
                if val is None and original in row.uncached_formulas:
                    val = "[no cached result]"
                values.append(_label(val) if val is not None else "")
                if val is not None:
                    cells.append(f"{col.name}: {val}")
                    addresses.append(addr)
            if cells:
                loc = {
                    "sheet": sheet.name,
                    "range": f"{cols[0][1].letter}{row.number}:{cols[-1][1].letter}{row.number}",
                    "table": table.range,
                    "header_rows": grid.attributes["header_rows"],
                }
                yield Block(
                    f"{grid.id}:r{row.number}",
                    "row",
                    " | ".join(cells),
                    loc,
                    grid.id,
                    {"values": values, "row": row.number},
                ), addresses

    for table in sheet.tables:
        if hidden.intersection(table.header_rows):
            continue
        cols, rows, headers = _columns(sheet, table, hidden, hidden_cols)
        if not cols:
            continue
        title = (
            "" if hidden_cols else " / ".join(t.text for t in table.title_rows if t.number not in hidden)
        )
        key = f"{digest}:s{sheet.index}:{table.range}"
        grid = Block(
            key,
            "grid",
            title,
            {"sheet": sheet.name, "range": table.range},
            None,
            {
                "columns": [_label(c.name) for _, c in cols],
                "letters": [c.letter for _, c in cols],
                "header_rows": list(headers),
                "row_count": table.row_count - (len(headers) - len(table.header_rows)),
            },
        )
        yield grid, entries(table, rows, cols, grid)


def _fragments(block, grid, budget, measure):
    """Split oversized records only at cell boundaries, or within one labelled value."""
    names = grid.attributes["columns"]
    values = block.attributes["values"]
    letters = grid.attributes["letters"]
    number = block.attributes["row"]
    key = f"{names[0]}: {values[0]}" if values[0] else ""
    group = []
    active = []

    def make(text, columns, **metadata):
        address = f"{columns[0]}{number}:{columns[-1]}{number}"
        source = {**block.source, "range": address, "row": number, "columns": list(columns), **metadata}
        return LayoutChunk(text, [block.id], [source], block.parent, 0)

    for name, val, letter in zip(names, values, letters):
        if not val:
            continue
        addr = f"{letter}{number}"
        label = f"{name}: "
        identity = f"{grid.source['sheet']}!{addr}"
        prefixes = [f"{identity} · {key}\n", f"{identity}\n", f"{addr}\n"]
        if grid.text:
            prefixes.insert(0, f"{grid.text} · {identity} · {key}\n")
        if letter == letters[0]:
            prefixes = [f"{identity}\n", f"{addr}\n"]
        # Keep a compact record key on every split when it leaves useful space.
        prefix = next(
            (
                p
                for p in prefixes
                if measure(p + label + val[:1]) <= budget
                and (measure(p + label + val) <= budget or measure(p + label) <= budget * 0.75)
            ),
            None,
        )
        if prefix is None:
            prefix = next((p for p in prefixes if measure(p + label + val[:1]) <= budget), None)
        if prefix is None:
            raise ValueError(
                f"max_size cannot fit the source, column name and one character at {identity}"
            )
        field = f"{name}: {val}"
        if group and measure(group[0] + " | " + field) <= budget:
            group[0] += " | " + field
            active.append(letter)
            continue
        if group:
            yield make(group[0], active)
            group.clear()
        if measure(prefix + field) <= budget:
            group.append(prefix + field)
            active = [letter]
        else:
            fixed = prefix + label
            for part, fragment in enumerate(_split(val, fixed, budget, measure), 1):
                if not fragment.startswith(fixed):
                    raise ValueError(f"max_size cannot repeat the column name at {identity}")
                yield make(fragment, [letter], cell=addr, part=part)
    if group:
        yield make(group[0], active)


def _row_chunks(grid, rows, budget, measure, pack_rows=True):
    heading = " › ".join(filter(None, (grid.source["sheet"], grid.text)))
    prefix = heading + "\n" + " | ".join(grid.attributes["columns"]) + "\n"
    compact = pack_rows and grid.attributes["row_count"] > 12
    lines, members = [], []

    def emit():
        return LayoutChunk(
            prefix + "\n".join(lines), [b.id for b in members], [b.source for b in members], grid.id, 0
        )

    for b in rows:
        line = " | ".join(b.attributes["values"])
        if lines and measure(prefix + "\n".join([*lines, line])) > budget:
            yield emit()
            lines.clear()
            members.clear()
        if compact and measure(prefix + line) <= budget:
            lines.append(line)
            members.append(b)
        elif measure(heading + "\n" + b.text) <= budget:
            yield LayoutChunk(heading + "\n" + b.text, [b.id], [b.source], grid.id, 0)
        else:
            yield from _fragments(b, grid, budget, measure)
    if lines:
        yield emit()


def iter_spreadsheet_chunks(
    path,
    max_size: int = 1200,
    *,
    measure: Callable[[str], int] = len,
    limits: WorkbookLimits | None = None,
    pack_rows: bool = True,
) -> Iterator[LayoutChunk]:
    """Stream visible tabular data after read_workbook's bounded structural scan.

    Never opens an image or evaluates a formula. Output retains source row ranges.
    Use read_layout for charts, pictures, formulas and their relationships.
    """
    if max_size < 1:
        raise ValueError("max_size must be positive")
    path = Path(path)
    from doc2mark.layout import _digest

    digest = _digest(path)
    index = 0
    with read_workbook(path, limits=limits) as book:
        for sheet in book.sheets:
            if sheet.state != "visible":
                continue
            for grid, entries in _tables(sheet, digest):
                for chunk in _row_chunks(grid, (b for b, _ in entries), max_size, measure, pack_rows):
                    chunk.index = index
                    index += 1
                    yield chunk


def build_context_requests(
    chunks: Sequence[str] | Sequence[LayoutChunk],
    window: int,
    *,
    target_lo: int = 0,
    target_hi: int | None = None,
    max_size: int | None = None,
    measure: Callable[[str], int] = len,
) -> list[dict[str, str]]:
    """Prepare one request per target, including surrounding evidence in source order.

    A string list represents one authorized document. With LayoutChunk inputs,
    scope neighbors to one parent, page, slide or table. Limits cover the joined
    document only. Callers own the separate target, prompt and response budget.
    """
    if window < 0 or (max_size is not None and max_size < 1):
        raise ValueError("Invalid context window or budget")
    n = len(chunks)
    hi = n if target_hi is None else min(n, target_hi)

    def text(i):
        c = chunks[i]
        return c if isinstance(c, str) else c.text

    def scope(i):
        c = chunks[i]
        if isinstance(c, str):
            return None
        if not c.sources or not c.block_ids:
            raise ValueError("A layout chunk must have a source and block identity")
        src = c.sources[0]
        return (
            c.block_ids[0].partition(":")[0],
            c.parent,
            src.get("sheet"),
            src.get("slide"),
            src.get("page", src.get("page_hint")),
            src.get("row"),
        )

    out = []
    for i in range(max(0, target_lo), hi):
        target = text(i)
        if max_size is not None and measure(target) > max_size:
            raise ValueError("Target chunk exceeds the context budget")
        left = right = i
        key = scope(i)
        for distance in range(1, min(n, window + 1)):
            if left == i - distance + 1 and left > 0 and scope(left - 1) == key:
                if (
                    max_size is None
                    or measure("\n".join(text(j) for j in range(left - 1, right + 1))) <= max_size
                ):
                    left -= 1
            if right == i + distance - 1 and right + 1 < n and scope(right + 1) == key:
                if (
                    max_size is None
                    or measure("\n".join(text(j) for j in range(left, right + 2))) <= max_size
                ):
                    right += 1
            if left > i - distance and right < i + distance:
                break
        out.append({"document": "\n".join(text(j) for j in range(left, right + 1)), "chunk": target})
    return out


@dataclass
class ContextualRecord:
    """One retrieval unit and the request for an optional caller-owned contextualizer."""

    chunk: LayoutChunk
    document: str
    media: list[dict]

    def request(self) -> dict[str, str]:
        return {"document": self.document, "chunk": self.chunk.text}


def _visual_index(graph):
    """Return references only. No image bytes, credentials, or signed URLs."""
    from collections import defaultdict

    links = defaultdict(list)
    by_parent = defaultdict(list)
    for b in graph.blocks:
        if b.kind in {"image", "image_description", "chart"}:
            ref = {"block_id": b.id, "kind": b.kind, "source": b.source}
            links[b.id].append(ref)
            if b.parent and b.source.get("groups"):
                by_parent[b.parent].append(ref)
    for rel in graph.relations:
        if rel["type"] == "caption":
            links[rel["target"]].extend(links.get(rel["source"], ()))
        elif rel["type"] == "plots":
            by_parent[rel["target"]].extend(links.get(rel["source"], ()))
    return links, by_parent


def iter_contextual_records(
    source: DocumentGraph | Iterator[LayoutChunk],
    *,
    window: int = 1,
    chunk_size: int = 1200,
    context_size: int = 2400,
    measure: Callable[[str], int] = len,
) -> Iterator[ContextualRecord]:
    """Emit request inputs and source references with bounded neighbor buffering.

    Supply one document per invocation. For large sheets pass the iterator from
    iter_spreadsheet_chunks. No media download or model call occurs here.
    """
    from collections import deque

    if window < 0 or context_size < 1 or chunk_size < 1:
        raise ValueError("Invalid window or size")
    if isinstance(source, DocumentGraph):
        stream = iter(source.chunks(chunk_size, measure=measure))
        links, groups = _visual_index(source)
    else:
        stream = iter(source)
        links, groups = {}, {}
    pending = deque(islice(stream, window + 1))
    before = deque(maxlen=window)
    while pending:
        current = pending[0]
        if measure(current.text) > chunk_size:
            raise ValueError("Source chunk exceeds chunk_size")
        batch = [*before, *pending]
        i = len(before)
        request = build_context_requests(
            batch, window, target_lo=i, target_hi=i + 1, max_size=context_size, measure=measure
        )[0]
        media = {r["block_id"]: r for r in groups.get(current.parent, ())}
        for block_id in current.block_ids:
            for ref in links.get(block_id, ()):
                media[ref["block_id"]] = ref
        yield ContextualRecord(current, request["document"], list(media.values()))
        before.append(pending.popleft())
        following = next(stream, None)
        if following is not None:
            pending.append(following)


def split_table_text(
    text: str, *, max_size: int, measure: Callable[[str], int], split_text: Callable[[str], list[str]]
) -> list[str]:
    """Split extracted Markdown without reopening a file or running a second OCR pass.

    Handle doc2mark pipe tables only. Other spans go to the consumer's existing
    splitter. Markdown row numbers are relative to the table, never cell citations.
    """
    import re

    if max_size < 1:
        raise ValueError("max_size must be positive")
    if "|" not in text:
        return split_text(text)

    def cells(line):
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|") or len(stripped) < 2:
            return []
        return [c.strip() for c in re.split(r"(?<!\\)\|", stripped[1:-1])]

    def table_parts(name, header, body, columns):
        prefix = header + "\n"
        if name and measure(name + "\n" + prefix + body[0]) <= max_size:
            prefix = name + "\n" + prefix
        pieces = []
        for number, line in enumerate(body, 1):
            if pieces and measure(prefix + "\n".join([*pieces, line])) > max_size:
                yield prefix + "\n".join(pieces)
                pieces = []
            if measure(prefix + line) <= max_size:
                pieces.append(line)
                continue
            values = cells(line)
            if len(values) != len(columns):
                raise ValueError("Cannot safely label malformed oversized Markdown row")
            for j, (label, value) in enumerate(zip(columns, values), 1):
                if not value:
                    continue
                tag = f"row {number} / {label or f'column {j}'}: "
                if j > 1 and values[0]:
                    keyed = f"{columns[0] or 'ID'}: {values[0]} | {tag}"
                    if measure(keyed + value[:1]) <= max_size and measure(keyed) <= max_size * 0.75:
                        tag = keyed
                for fragment in _split(value, tag, max_size, measure):
                    if not fragment.startswith(tag):
                        raise ValueError("max_size cannot fit a Markdown column name and value")
                    yield fragment
        if pieces:
            yield prefix + "\n".join(pieces)

    lines = text.splitlines(keepends=True)
    result = []
    i = start = 0
    sheet = ""
    fence = None
    while i + 2 < len(lines):
        line = lines[i].strip()
        if line.startswith(("```", "~~~")):
            if not fence:
                fence = line[:3]
            elif line.startswith(fence):
                fence = None
            i += 1
            continue
        if fence:
            i += 1
            continue
        if line.lstrip("# ").startswith("Sheet: "):
            sheet = line.lstrip("# ")
        cols = cells(line)
        rule = cells(lines[i + 1])
        if not cols or len(cols) != len(rule) or not all(re.fullmatch(r":?-{3,}:?", c) for c in rule):
            i += 1
            continue
        j = i + 2
        while j < len(lines) and len(cells(lines[j])) == len(cols):
            if (
                j + 1 < len(lines)
                and cells(lines[j + 1])
                and all(re.fullmatch(r":?-{3,}:?", c) for c in cells(lines[j + 1]))
            ):
                break
            j += 1
        if j == i + 2:
            i += 1
            continue
        preceding = "".join(lines[start:i])
        if preceding.strip():
            result.extend(split_text(preceding))
        header = line + "\n" + lines[i + 1].strip()
        result.extend(table_parts(sheet, header, [s.strip() for s in lines[i + 2 : j]], cols))
        start = i = j
    if start == 0:
        return split_text(text)
    tail = "".join(lines[start:])
    if tail.strip():
        result.extend(split_text(tail))
    return result


def render_fields(fields) -> str:
    """Render preselected (label, value) pairs for row retrieval. Keep zero and False."""
    return "\n".join(
        f"{_label(label)}: {_label(value)}"
        for label, value in fields
        if value is not None and str(value).strip()
    )


def iter_native_sections(document, *, presentation: bool = False):
    """Group the already parsed native text by its original page, slide or sheet.

    No re-opening, OCR or inference. Callers can fall back to raw lines when
    structured items are unavailable. Never include base64 image items.
    """
    pages = {}
    for item in document.json_content or ():
        page, content = item.get("page"), item.get("content")
        kind = str(item.get("type", ""))
        if (
            isinstance(page, int)
            and page > 0
            and isinstance(content, str)
            and (kind.startswith("text") or kind == "table")
        ):
            pages.setdefault(page, []).append(content)
    sheets = document.metadata.sheet_names or []
    for page, parts in pages.items():
        text = "\n".join(parts).strip()
        if text:
            label = (
                f"sheet {sheets[page-1]}"
                if page <= len(sheets)
                else f"{'slide' if presentation else 'page'} {page}"
            )
            yield label, text
