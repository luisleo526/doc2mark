"""Streams the rows of a worksheet part, and what the part says about the sheet around them."""

from __future__ import annotations

from typing import Iterator, List, Optional, Tuple

from doc2mark.workbook.model import InvalidWorkbookError, WorkbookLimitError, WorkbookLimits
from doc2mark.workbook.package import MAX_COLUMN, MAX_ROW, Clock, ColumnNumbers, LocalNames, XmlStream

#: column, type, style, value text, formula text
RawCell = Tuple[int, Optional[str], Optional[str], Optional[str], Optional[str]]

_MAX_DEPTH = 64


def _relationship_id(attributes: dict) -> Optional[str]:
    return next((value for name, value in attributes.items() if name.endswith(":id")), None)


class SheetXml:
    """One pass over a worksheet part.

    :meth:`rows` yields ``(row number, hidden, cells)`` for every row of the part. The other attributes are
    complete once it is exhausted: merged ranges and hyperlinks follow the rows in the part.
    """

    def __init__(self, stream, where: str, clock: Clock, limits: WorkbookLimits):
        self._stream, self._where, self._clock, self._limits = stream, where, clock, limits
        self.merges: List[str] = []
        self.links: List[Tuple[str, Optional[str], Optional[str]]] = []  # range, relationship id, location
        self.hidden_columns: List[Tuple[int, int]] = []
        self.drawing: Optional[str] = None  # relationship id

    def rows(self) -> Iterator[Tuple[int, bool, List[RawCell]]]:
        # The handlers run for every cell of the sheet: plain local variables, no attribute lookups.
        feed = XmlStream(self._stream, self._where, self._clock)
        where, limits = self._where, self._limits
        value_limit, max_cells = limits.max_value_bytes, min(limits.max_columns, MAX_COLUMN)
        long_text = value_limit // 4  # characters; a shorter text is within the limit whatever it holds
        names, columns = LocalNames(), ColumnNumbers()
        ready: list = []
        cells: Optional[list] = None  # of the open row
        depth = 0
        in_data = False
        previous = number = 0
        row_text, row_digits, hidden = "", 0, False
        column = last_column = 0
        disordered = False
        in_cell = phonetic = False
        ctype = style = text = formula = None
        sink = 0  # where character data goes: 1 value, 2 formula

        def start(name, attributes):
            nonlocal cells, depth, in_data, number, row_text, row_digits, hidden, column, last_column, disordered
            nonlocal in_cell, phonetic, ctype, style, text, formula, sink
            depth += 1
            tag = names[name]
            if tag == "c":
                if cells is None:
                    return
                if in_cell:
                    raise InvalidWorkbookError(f"{where}: a cell inside a cell in row {row_text}")
                reference = attributes.get("r")
                if reference is None:
                    column = last_column + 1
                    if column > MAX_COLUMN:
                        raise InvalidWorkbookError(f"{where}: row {row_text} has cells past column XFD")
                elif reference.endswith(row_text):
                    column = columns[reference[:-row_digits]]
                else:
                    raise InvalidWorkbookError(f"{where}: cell {reference[:20]!r} is in row {row_text}")
                if column <= last_column:
                    disordered = True
                else:
                    last_column = column
                ctype, style = attributes.get("t"), attributes.get("s")
                if ctype == "e" and "vm" in attributes:  # maybe a picture placed in the cell
                    ctype = "vm" + attributes["vm"]
                text = formula = None
                in_cell = True
            elif tag == "v":
                if in_cell:
                    sink = 1
                    if text is None:
                        text = ""
            elif tag == "f":
                if in_cell:
                    sink = 2
                    formula = ""
            elif tag == "t":
                if in_cell and not phonetic:
                    sink = 1
                    if text is None:
                        text = ""
            elif tag == "rPh":
                phonetic = True
            elif tag == "row":
                if not in_data:
                    return
                if cells is not None:
                    raise InvalidWorkbookError(f"{where}: row {row_text} is not closed")
                stated = attributes.get("r")
                number = int(stated) if stated else previous + 1
                if not previous < number <= MAX_ROW:
                    raise InvalidWorkbookError(f"{where}: row {number} does not come after row {previous}")
                row_text = str(number)
                row_digits = len(row_text)
                hidden = attributes.get("hidden") in ("1", "true")
                cells, last_column, disordered = [], 0, False
            elif tag == "sheetData":
                in_data = True
            elif not in_data:
                self._around(tag, attributes)

        def data(chunk):
            nonlocal text, formula
            if sink == 1:
                text += chunk
                if len(text) > long_text and len(text.encode("utf-8", "replace")) > value_limit:
                    raise WorkbookLimitError("max_value_bytes", value_limit)
            elif sink == 2:
                formula += chunk
                if len(formula) > long_text and len(formula.encode("utf-8", "replace")) > value_limit:
                    raise WorkbookLimitError("max_value_bytes", value_limit)

        def end(name):
            nonlocal cells, depth, in_data, previous, in_cell, phonetic, sink
            depth -= 1
            tag = names[name]
            if tag == "c":
                if in_cell:
                    in_cell = False
                    if text is not None or formula is not None:
                        if len(cells) >= max_cells:
                            raise WorkbookLimitError("max_columns", limits.max_columns, f"row {row_text}")
                        cells.append((column, ctype, style, text, formula))
            elif tag == "v" or tag == "f" or tag == "t":
                sink = 0
            elif tag == "rPh":
                phonetic = False
            elif tag == "row":
                if cells is None:
                    return
                if disordered:
                    cells.sort(key=lambda cell: cell[0])
                    if any(left[0] == right[0] for left, right in zip(cells, cells[1:])):
                        raise InvalidWorkbookError(f"{where}: row {number} holds the same cell twice")
                ready.append((number, hidden, cells))
                previous, cells = number, None
            elif tag == "sheetData":
                in_data = False

        feed.parser.StartElementHandler = start
        feed.parser.EndElementHandler = end
        feed.parser.CharacterDataHandler = data
        more = True
        while more:
            more = feed.step()
            if depth > _MAX_DEPTH:
                raise InvalidWorkbookError(f"{where}: elements are nested too deeply")
            yield from ready
            ready.clear()

    def _around(self, tag: str, attributes: dict) -> None:
        """An element outside the rows."""
        if tag == "mergeCell":
            if len(self.merges) >= self._limits.max_merges:
                raise WorkbookLimitError("max_merges", self._limits.max_merges)
            self.merges.append(attributes.get("ref", ""))
        elif tag == "hyperlink":
            if len(self.links) >= self._limits.max_annotations:
                raise WorkbookLimitError("max_annotations", self._limits.max_annotations)
            self.links.append((attributes.get("ref", ""), _relationship_id(attributes), attributes.get("location")))
        elif tag == "col":
            if attributes.get("hidden") in ("1", "true"):
                first, last = attributes.get("min", ""), attributes.get("max", "")
                if first.isdecimal() and last.isdecimal() and len(self.hidden_columns) < 16_384:
                    self.hidden_columns.append((int(first), int(last)))
        elif tag == "drawing":
            self.drawing = self.drawing or _relationship_id(attributes)

