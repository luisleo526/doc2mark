"""``read_workbook()``: one scan of the file finds the tables; their rows are streamed from it on demand."""

from __future__ import annotations

import datetime
import io
import os
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import IO, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple, Union

from openpyxl.utils import get_column_letter

from doc2mark.core.base import ConversionError, UnsupportedFormatError
from doc2mark.utils.number_format import format_cell_value
from doc2mark.workbook import cells as k
from doc2mark.workbook.cells import CellReader, Styles, text_kind
from doc2mark.workbook.delimited import Delimited, caster
from doc2mark.workbook.delimited import text_kind as field_kind
from doc2mark.workbook.drawings import image_from_part, in_cell_pictures, read_drawing
from doc2mark.workbook.layout import Grid, TablePlan, find_tables
from doc2mark.workbook.model import (
    CellError,
    CellValue,
    InvalidWorkbookError,
    Row,
    Sheet,
    SheetImage,
    Table,
    TitleRow,
    UncachedFormula,
    Workbook,
    WorkbookError,
    WorkbookLimitError,
    WorkbookLimits,
)
from doc2mark.workbook.package import Clock, Package, SharedStrings, cell_position, range_position, typed_errors
from doc2mark.workbook.sheetxml import SheetXml

Source = Union[str, "os.PathLike[str]", IO[bytes], bytes]

_FORMATS = {".xlsx": "xlsx", ".xlsm": "xlsm", ".xls": "xls", ".csv": "csv", ".tsv": "tsv"}
_ZIP, _OLE2 = b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ENCRYPTED = "EncryptedPackage".encode("utf-16-le")
_MAX_SAMPLES = 1_000  # formulas without a stored value listed per sheet
_MAX_FORMULA = 8_192  # characters, Excel's own limit
_MAX_LINK_CELLS = 10_000  # a hyperlink over a larger range is given to its first cell only


def read_workbook(source: Source, *, limits: Optional[WorkbookLimits] = None,
                  filename: Optional[str] = None, include_formulas: bool = False) -> Workbook:
    """Read a spreadsheet as typed tables.

    Args:
        source: a path, a binary file object (seekable or not) or the file's bytes. Formats: ``.xlsx``,
            ``.xlsm``, ``.xls`` (converted by LibreOffice first), ``.csv`` and ``.tsv``. The format comes from
            the extension of the path, of ``filename`` or of the stream's ``name``, else from the content.
        limits: bounds on the work the file may cause (:class:`WorkbookLimits`; its defaults when None).
        include_formulas: expose worksheet formulas by cell address, including cached ones.
        filename: the file's name, when ``source`` is a stream or bytes.

    Returns:
        An open :class:`Workbook`; close it (or use ``with``) when done. The file is scanned once here; rows
        are read again from it by :meth:`Table.iter_rows`. Formulas are never computed.

    Raises:
        UnsupportedFormatError: the extension is not one of the above.
        WorkbookLimitError: the file exceeds a limit; ``.limit`` names which.
        InvalidWorkbookError: the file is damaged, encrypted or not a spreadsheet.
        ConversionError: LibreOffice could not convert a ``.xls`` file.
    """
    limits = WorkbookLimits() if limits is None else limits
    if not isinstance(limits, WorkbookLimits):
        raise TypeError("limits must be a WorkbookLimits")
    clock = Clock(limits)
    state = _State()
    closers: List[Callable[[], None]] = []
    try:
        stream, fmt, stem = _open(source, filename, limits, closers)
        if fmt in ("csv", "tsv"):
            sheets = _DelimitedBook(stream, fmt, stem, limits, clock, state).read()
        else:
            if fmt == "xls":
                stream = _from_xls(stream, clock, closers)
            book = _XlsxBook(stream, limits, clock, state)
            book.include_formulas = include_formulas
            closers.append(book.close)
            sheets = book.read()
        closers.append(state.close)
        return Workbook(fmt, tuple(sheets), _on_close=closers)
    except BaseException:
        for close in reversed(closers):
            try:
                close()
            except Exception:  # the error being raised is the one to report
                pass
        raise


class _State:
    closed = False

    def close(self) -> None:
        self.closed = True

    def check(self) -> None:
        if self.closed:
            raise WorkbookError("the workbook is closed")


# --------------------------------------------------------------------------- opening the source


def _open(source: Source, filename: Optional[str], limits: WorkbookLimits, closers: list):
    """``(seekable binary stream, format, name without extension)``."""
    if isinstance(source, (str, os.PathLike)):
        path = Path(source)
        name = Path(filename or path.name)
        fmt = _FORMATS.get(name.suffix.lower())
        if fmt is None:
            raise UnsupportedFormatError(f"read_workbook() reads .xlsx, .xlsm, .xls, .csv and .tsv files, "
                                         f"not {name.suffix or 'files without an extension'}")
        stream = open(path, "rb")
        closers.append(stream.close)
        return stream, _checked(stream, fmt), name.stem
    if isinstance(source, (bytes, bytearray, memoryview)):
        stream = io.BytesIO(bytes(source))
    elif isinstance(source, io.TextIOBase) or not hasattr(source, "read"):
        raise TypeError("read_workbook() takes a path, a file object opened in binary mode, or bytes")
    else:
        stream = source
        if not (getattr(stream, "seekable", None) and stream.seekable()):
            stream = _spooled(stream, limits)
            closers.append(stream.close)
    name = filename or getattr(source, "name", None)
    name = Path(name) if isinstance(name, str) else None
    fmt = _FORMATS.get(name.suffix.lower()) if name is not None else None
    fmt = fmt or _sniff(stream)
    return stream, _checked(stream, fmt), (name.stem if name is not None else "Sheet1")


def _spooled(stream, limits: WorkbookLimits):
    """A seekable copy of a stream that is not: in memory up to 8 MiB, else in a temporary file."""
    copy = io.BytesIO()
    size = 0
    while True:
        chunk = stream.read(1 << 20)
        if not chunk:
            break
        size += len(chunk)
        if size > limits.max_total_bytes:
            copy.close()
            raise WorkbookLimitError("max_total_bytes", limits.max_total_bytes)
        if isinstance(copy, io.BytesIO) and size > 8 << 20:
            spilled = tempfile.TemporaryFile(prefix="doc2mark-workbook-")
            spilled.write(copy.getvalue())
            copy = spilled
        copy.write(chunk)
    copy.seek(0)
    return copy


def _sniff(stream) -> str:
    stream.seek(0)
    head = stream.read(8)
    if head.startswith(_ZIP):
        return "xlsx"
    if head == _OLE2:
        return "xls"
    stream.seek(0)
    line = stream.read(1 << 16).split(b"\n", 1)[0]
    return "tsv" if line.count(b"\t") > max(line.count(b","), line.count(b";")) else "csv"


def _checked(stream, fmt: str) -> str:
    """The format the content has: an .xls named .xlsx is read as .xls, an .xlsx named .xls as .xlsx; a
    password-protected workbook is refused."""
    if fmt in ("csv", "tsv"):
        return fmt
    stream.seek(0)
    head = stream.read(8)
    if head == _OLE2:
        stream.seek(0)
        start = stream.read(1 << 20)
        stream.seek(max(0, stream.seek(0, 2) - (1 << 16)))
        if _ENCRYPTED in start or _ENCRYPTED in stream.read():
            raise InvalidWorkbookError("the workbook is password-protected")
        fmt = "xls"
    elif head.startswith(_ZIP):
        fmt = "xlsx" if fmt == "xls" else fmt
    elif fmt != "xls":
        raise InvalidWorkbookError(f"not an .{fmt} file")
    stream.seek(0)
    return fmt


def _from_xls(stream, clock: Clock, closers: list):
    """A legacy workbook, converted to .xlsx by LibreOffice."""
    from doc2mark.utils.libreoffice import convert_office_to

    work = tempfile.TemporaryDirectory(prefix="doc2mark-workbook-")
    closers.append(work.cleanup)
    source = Path(work.name) / "workbook.xls"
    stream.seek(0)
    with open(source, "wb") as copy:
        shutil.copyfileobj(stream, copy, 1 << 20)
    left = clock.left
    clock.check()
    timeout = 60 if left is None else max(1, min(60, int(left)))
    try:
        converted = convert_office_to(source, "xlsx", work.name, timeout=timeout)
    except ConversionError:
        clock.check()
        raise
    opened = open(converted, "rb")
    closers.append(opened.close)
    return opened


# --------------------------------------------------------------------------- workbook-wide counts


class _Budget:
    """What the whole workbook has used of its limits so far."""

    def __init__(self, limits: WorkbookLimits):
        self.limits = limits
        self.cells = self.area = self.merges = self.annotations = self.media = 0

    def add(self, what: str, count: int, limit: str) -> None:
        total = getattr(self, what) + count
        setattr(self, what, total)
        allowed = getattr(self.limits, limit)
        if total > allowed:
            raise WorkbookLimitError(limit, allowed)


# --------------------------------------------------------------------------- reading rows


class _Cursor:
    """One pass over a sheet's rows, which a table below can take over from the table above it."""

    def __init__(self, source: "_SheetSource"):
        self.clock = Clock(source.limits)
        self._rows = source.stream(self.clock)
        self._held = None
        self.position = 0

    def between(self, first: int, last: int):
        while True:
            row, self._held = self._held, None
            if row is None:
                row = next(self._rows, None)
                if row is None:
                    return
            if row[0] > last:
                self._held = row
                return
            self.position = row[0]
            if row[0] >= first:
                yield row

    def close(self) -> None:
        self._rows.close()


class _SheetSource:
    """Reads a sheet's rows: ``(number, hidden, columns, values, {column: formula} or None)``."""

    def __init__(self, limits: WorkbookLimits):
        self.limits = limits
        self._parked: Optional[_Cursor] = None

    def stream(self, clock: Clock) -> Iterator[tuple]:
        raise NotImplementedError

    def fetch(self, wanted: Set[int], clock: Clock) -> Dict[Tuple[int, int], Tuple[CellValue, Optional[str]]]:
        """``{(row, column): (value, number format)}`` of the cells of the rows ``wanted``."""
        raise NotImplementedError

    def take(self, first: int) -> _Cursor:
        cursor, self._parked = self._parked, None
        if cursor is not None:
            if cursor.position < first:
                cursor.clock.restart()
                return cursor
            cursor.close()
        return _Cursor(self)

    def release(self, cursor: _Cursor, finished: bool) -> None:
        cursor.clock.pause()
        if finished and self._parked is None:
            self._parked = cursor
        else:
            cursor.close()

    def close(self) -> None:
        if self._parked is not None:
            self._parked.close()
            self._parked = None


class _TableRows:
    """``Table.iter_rows()`` of one table."""

    def __init__(self, source: _SheetSource, plan: TablePlan, names: List[str],
                 casts: List[Tuple[int, Callable]], links: Dict[int, Dict[int, str]],
                 comments: Dict[int, Dict[int, str]], state: _State):
        self.source, self.plan, self.names, self.casts = source, plan, names, casts
        self.links, self.comments, self.state = links, comments, state

    def __call__(self) -> Iterator[Row]:
        self.state.check()
        return self._rows()

    def _rows(self) -> Iterator[Row]:
        plan, names, casts, links, comments = self.plan, self.names, self.casts, self.links, self.comments
        if not plan.row_count:
            return
        low, high = plan.low, plan.high
        width = high - low + 1
        positions = {name: position for position, name in enumerate(names)}
        summary, fills, families = plan.summary_rows, plan.fills, plan.families
        pointer, active = 0, []
        cursor = self.source.take(plan.first_row)
        clock = cursor.clock
        finished = False
        try:
            for number, hidden, columns, values, uncached in cursor.between(plan.first_row, plan.last_row):
                if len(columns) == width and columns[0] == low and columns[-1] == high:
                    row = values
                else:
                    row = [None] * width
                    own = False
                    for column, value in zip(columns, values):
                        if low <= column <= high:
                            row[column - low] = value
                            own = True
                    if not own:
                        continue
                filled: Dict[str, str] = {}
                if pointer < len(fills) or active:
                    while pointer < len(fills) and fills[pointer][0].first_row <= number:
                        merge, family = fills[pointer]
                        pointer += 1
                        value = row[merge.first_column - low] if merge.first_row == number else None
                        if value is not None:  # the columns it fills: those that hold its kind of value
                            reference = f"{get_column_letter(merge.first_column)}{merge.first_row}"
                            offsets = [column - low for column in range(merge.first_column,
                                                                        min(merge.last_column, high) + 1)
                                       if not family or families.get(column, family) == family]
                            active.append((merge, value, reference, offsets))
                    if active and any(item[0].last_row < number for item in active):
                        active = [item for item in active if item[0].last_row >= number]
                    for merge, value, reference, offsets in active:
                        anchor = merge.first_column - low if merge.first_row == number else -1
                        for offset in offsets:
                            if offset != anchor:
                                row[offset] = value
                                filled[names[offset]] = reference
                for offset, cast in casts:
                    if row[offset] is not None:
                        row[offset] = cast(row[offset])
                row_links = _named(links.get(number), low, high, names) if links else {}
                row_comments = _named(comments.get(number), low, high, names) if comments else {}
                row_uncached = _named(uncached, low, high, names) if uncached else {}
                clock.pause()
                yield Row(number, tuple(row), filled, hidden, number in summary, row_links, row_comments, row_uncached,
                          positions)
                clock.resume()
                self.state.check()
            finished = True
        finally:
            self.source.release(cursor, finished)


def _named(found: Optional[Dict[int, object]], low: int, high: int, names: List[str]) -> dict:
    if not found:
        return {}
    return {names[column - low]: item for column, item in found.items() if low <= column <= high}


def _as_datetime(value):
    if type(value) is datetime.date:
        return datetime.datetime(value.year, value.month, value.day)
    return value


# --------------------------------------------------------------------------- tables from a scanned sheet


def _label(found: Optional[Tuple[CellValue, Optional[str]]]) -> str:
    """A header or title cell as one line of text, as the sheet shows it."""
    if found is None or found[0] is None:
        return ""
    value, number_format = found
    if isinstance(value, CellError):
        text = value.code
    elif isinstance(value, str):
        text = value
    else:
        try:
            text = format_cell_value(value, number_format or "General")
        except Exception:  # an odd format must not lose the header
            text = str(value)
    return " ".join(text.split())


def _make_tables(sheet: str, grid: Grid, source: _SheetSource, clock: Clock, budget: _Budget, state: _State,
                 samples: List[Tuple[int, int, Optional[str]]], links: Dict[int, Dict[int, str]],
                 comments: Dict[int, Dict[int, str]], cast_for: Callable[[str], Optional[Callable]]
                 ) -> Tuple[Tuple[Table, ...], Dict[Tuple[int, int], str]]:
    """The tables of a scanned sheet, and the texts of the header cells (for chart series names)."""
    plans = find_tables(grid, clock.check)
    budget.add("area", sum((plan.high - plan.low + 1) * (plan.row_count + len(plan.header_rows)) for plan in plans),
               "max_cells")
    wanted: Set[int] = set()
    for plan in plans:
        wanted.update(row for row, _ in plan.title_rows)
        wanted.update(plan.header_rows)
        wanted.update(plan.sample_rows)
    found = source.fetch(wanted, clock)
    labels: Dict[Tuple[int, int], str] = {}
    tables = []
    for plan in plans:
        names = _names(plan, found)
        for row in plan.header_rows:
            for column in range(plan.low, plan.high + 1):
                if (row, column) in found:
                    labels[(row, column)] = _label(found[(row, column)])
        columns = []
        casts = []
        for offset, column in enumerate(range(plan.low, plan.high + 1)):
            kind = plan.types[offset]
            hint = next((found[(row, column)][1] for row in plan.sample_rows if (row, column) in found
                         and found[(row, column)][1] not in (None, "General", "@")), None)
            columns.append(_column(names[offset], column, kind, hint))
            cast = cast_for(kind)
            if cast is not None:
                casts.append((offset, cast))
        titles = tuple(TitleRow(row, " ".join(text for text in (_label(found.get((row, column))) for column in where)
                                              if text)) for row, where in plan.title_rows)
        uncached = tuple(UncachedFormula(f"{get_column_letter(column)}{row}", formula)
                         for row, column, formula in samples
                         if plan.top <= row <= plan.bottom and plan.low <= column <= plan.high)
        reference = f"{get_column_letter(plan.low)}{plan.top}:{get_column_letter(plan.high)}{plan.bottom}"
        reader = _TableRows(source, plan, names, casts, links, comments, state)
        tables.append(Table(sheet, reference, titles, tuple(plan.header_rows), tuple(columns), plan.row_count,
                            tuple(sorted(plan.summary_rows)), uncached, plan.uncached, reader))
    return tuple(tables), labels


def _column(name: str, column: int, kind: str, hint: Optional[str]):
    from doc2mark.workbook.model import Column

    return Column(name, get_column_letter(column), column, kind, hint)


def _names(plan: TablePlan, found) -> List[str]:
    """Column names: the header rows' texts, top-down, joined with ``/``; unique."""
    covering: Dict[Tuple[int, int], Tuple[int, int]] = {}
    for merge in plan.header_merges:
        for row in plan.header_rows:
            if merge.first_row <= row <= merge.last_row:
                for column in range(max(plan.low, merge.first_column), min(plan.high, merge.last_column) + 1):
                    covering[(row, column)] = (merge.first_row, merge.first_column)
    names: List[str] = []
    used: Set[str] = set()
    following: Dict[str, int] = {}  # the next suffix to try for a repeated name
    for column in range(plan.low, plan.high + 1):
        parts: List[str] = []
        previous = None
        for row in plan.header_rows:
            anchor = covering.get((row, column), (row, column))
            if anchor == previous:
                continue
            previous = anchor
            text = _label(found.get(anchor))
            if text and (not parts or parts[-1] != text):
                parts.append(text)
        base = "/".join(parts) or f"column_{get_column_letter(column)}"
        name, suffix = base, following.get(base.casefold(), 2)
        while name.casefold() in used:
            name, suffix = f"{base}_{suffix}", suffix + 1
        following[base.casefold()] = suffix
        used.add(name.casefold())
        names.append(name)
    return names


# --------------------------------------------------------------------------- .xlsx


class _XlsxSheet(_SheetSource):
    def __init__(self, book: "_XlsxBook", part: str):
        super().__init__(book.limits)
        self.book, self.part = book, part

    def stream(self, clock: Clock) -> Iterator[tuple]:
        value = self.book.cells.value
        with self.book.package.open(self.part) as stream:
            xml = SheetXml(stream, self.part, clock, self.limits)
            for number, hidden, cells in xml.rows():
                columns, values, uncached = [], [], None
                with typed_errors(self.part):
                    for column, ctype, style, text, formula in cells:
                        found = value(ctype, style, text)
                        if found is None:
                            if formula is None or (ctype == "str" and text is not None):
                                continue
                            if uncached is None:
                                uncached = {}
                            uncached[column] = _formula(formula)
                        columns.append(column)
                        values.append(found)
                if columns:
                    yield number, hidden, columns, values, uncached

    def fetch(self, wanted, clock):
        found = {}
        if not wanted:
            return found
        last, value, formats = max(wanted), self.book.cells.value, self.book.styles.formats
        with self.book.package.open(self.part) as stream:
            for number, _hidden, cells in SheetXml(stream, self.part, clock, self.limits).rows():
                if number > last:
                    break
                if number in wanted:
                    with typed_errors(self.part):
                        for column, ctype, style, text, _formula_text in cells:
                            item = value(ctype, style, text)
                            if item is not None:
                                found[(number, column)] = (item, formats.get(style, "General"))
        return found


def _formula(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    return "=" + (text if len(text) <= _MAX_FORMULA else text[:_MAX_FORMULA] + "…")


class _XlsxBook:
    def __init__(self, stream, limits: WorkbookLimits, clock: Clock, state: _State):
        self.limits, self.clock, self.state = limits, clock, state
        self.package = Package(stream, limits, clock)
        self.budget = _Budget(limits)
        self.strings = SharedStrings(text_kind, limits)
        self.styles = Styles()
        self.cells: Optional[CellReader] = None
        self._sources: List[_SheetSource] = []
        self.include_formulas = False

    def close(self) -> None:
        for source in self._sources:
            source.close()
        self.strings.close()
        self.package.close()

    def read(self) -> List[Sheet]:
        package, limits = self.package, self.limits
        main = next((rel.target for rel in package.relationships("").values()
                     if rel.kind == "officeDocument" and not rel.external), "xl/workbook.xml")
        if main not in package:
            raise InvalidWorkbookError("the package holds no workbook")
        entries: List[Tuple[str, str, Optional[str]]] = []
        date1904 = []

        def start(tag, attributes):
            if tag == "sheet":
                if len(entries) >= limits.max_sheets:
                    raise WorkbookLimitError("max_sheets", limits.max_sheets)
                entries.append((attributes.get("name", ""), attributes.get("state") or "visible",
                                attributes.get("r:id")))
            elif tag == "workbookPr" and attributes.get("date1904") in ("1", "true"):
                date1904.append(True)

        package.walk(main, start)
        rels = package.relationships(main)
        for rel in rels.values():
            if rel.kind == "sharedStrings" and rel.target in package and not len(self.strings):
                with package.open(rel.target) as stream:
                    self.strings.load(stream, rel.target, self.clock)
            elif rel.kind == "styles" and rel.target in package and not self.styles.formats:
                self.styles.load(package, rel.target)
        self.cells = CellReader(self.strings, self.styles, bool(date1904), in_cell_pictures(package))
        sheets: List[Sheet] = []
        headers: Dict[str, Dict[Tuple[int, int], str]] = {}
        for index, (name, state, rid) in enumerate(entries):
            rel = rels.get(rid or "")
            state = state if state in ("visible", "hidden", "veryHidden") else "visible"
            if rel is None or rel.external or rel.target not in package:
                raise InvalidWorkbookError(f"sheet {name!r}: its part is missing")
            if rel.kind == "worksheet":
                sheet, headers[name] = self._worksheet(index, name, state, rel.target)
            elif rel.kind == "chartsheet":
                sheet = self._chartsheet(index, name, state, rel.target)
            else:
                sheet = Sheet(name, index, "other", state)
            sheets.append(sheet)
        _name_series(sheets, headers)
        return sheets

    # ----------------------------------------------------------------------- sheets

    def _worksheet(self, index: int, name: str, state: str, part: str):
        limits, clock, budget = self.limits, self.clock, self.budget
        grid, hidden_rows, samples, placed = Grid(), [], [], []
        formulas = {}
        kind, pictures = self.cells.kind, self.cells.pictures
        with self.package.open(part) as stream:
            xml = SheetXml(stream, part, clock, limits)
            for number, hidden, cells in xml.rows():
                if hidden:
                    hidden_rows.append(number)
                if not cells:
                    continue
                codes = []
                with typed_errors(part):
                    for column, ctype, style, text, formula in cells:
                        if self.include_formulas and formula is not None:
                            budget.add("annotations", 1, "max_annotations")
                            formulas[f"{get_column_letter(column)}{number}"] = _formula(formula)
                        found = kind(ctype, style, text, formula)
                        if found:
                            codes.append(column << 4 | found)
                            if found == k.UNCACHED and len(samples) < _MAX_SAMPLES:
                                samples.append((number, column, _formula(formula)))
                        elif pictures and ctype and ctype[2:] in pictures and ctype.startswith("vm"):
                            budget.add("annotations", 1, "max_annotations")
                            placed.append((number, column, pictures[ctype[2:]]))
                if codes:
                    grid.add(number, codes)
                    budget.add("cells", len(codes), "max_cells")
                    if len(grid) > limits.max_rows:
                        raise WorkbookLimitError("max_rows", limits.max_rows, f"sheet {name!r}")
        used = grid.columns() if len(grid) else set()
        if len(used) > limits.max_columns:
            raise WorkbookLimitError("max_columns", limits.max_columns, f"sheet {name!r}")
        budget.add("merges", len(xml.merges), "max_merges")
        grid.set_merges(filter(None, map(range_position, xml.merges)), clock.check)
        rels = self.package.relationships(part)
        links, sheet_links = self._links(xml.links, rels)
        comments, sheet_comments = self._comments(rels)
        images, charts = self._drawing(rels, xml.drawing, name, part)
        looked: Dict[str, SheetImage] = {}
        for row, column, picture in placed:  # pictures placed in a cell: anchored to it
            clock.check()
            reference = f"{get_column_letter(column)}{row}"
            if picture not in looked:
                looked[picture] = image_from_part(self.package, picture, name, None, None, None, self._read_media)
            images.append(replace(looked[picture], from_cell=reference, to_cell=reference))
        source = _XlsxSheet(self, part)
        self._sources.append(source)
        tables, headers = _make_tables(name, grid, source, clock, budget, self.state, samples, links, comments,
                                       lambda kind_name: _as_datetime if kind_name == "datetime" else None)
        last_row, last_column = (grid.rows[-1], max(used)) if used else (0, 0)
        hidden_columns = sorted({column for first, last in xml.hidden_columns
                                 for column in range(max(first, 1), min(last, last_column) + 1)})
        sheet = Sheet(name, index, "worksheet", state,
                      hidden_rows=tuple(row for row in hidden_rows if row <= last_row),
                      hidden_columns=tuple(get_column_letter(column) for column in hidden_columns),
                      merges=tuple(xml.merges), images=tuple(images), charts=tuple(charts), tables=tables,
                      links=sheet_links, comments=sheet_comments, formulas=formulas)
        return sheet, headers

    def _chartsheet(self, index: int, name: str, state: str, part: str) -> Sheet:
        rels = self.package.relationships(part)
        drawing: List[str] = []
        self.package.walk(part, lambda tag, attributes: drawing.append(attributes.get("r:id", ""))
                          if tag == "drawing" else None)
        images, charts = self._drawing(rels, drawing[0] if drawing else None, name, part)
        return Sheet(name, index, "chartsheet", state, images=tuple(images), charts=tuple(charts))

    def _drawing(self, rels, rid: Optional[str], sheet: str, part: str):
        rel = rels.get(rid or "")
        if rel is None or rel.external or rel.target not in self.package:
            return [], []
        return read_drawing(self.package, rel.target, sheet, self._read_media)

    def _read_media(self, part: str) -> bytes:
        self.state.check()
        self.budget.add("media", self.package.size(part), "max_media_bytes")
        with self.package.open(part) as stream, typed_errors(part):
            return stream.read()

    def _links(self, found, rels):
        """Hyperlinks, ``{row: {column: target}}`` and ``{reference: target}``."""
        by_row: Dict[int, Dict[int, str]] = {}
        listed: Dict[str, str] = {}
        self.budget.add("annotations", len(found), "max_annotations")
        expanded = 0
        for reference, rid, location in found:
            rel = rels.get(rid or "")
            target = rel.target if rel is not None else None
            if location:
                target = f"{target}#{location}" if target else f"#{location}"
            position = range_position(reference)
            if not target or position is None:
                continue
            listed[reference] = target
            first_row, first_column, last_row, last_column = position
            area = (last_row - first_row + 1) * (last_column - first_column + 1)
            if area > _MAX_LINK_CELLS or expanded + area > self.limits.max_annotations:
                last_row, last_column, area = first_row, first_column, 1
            expanded += area
            for row in range(first_row, last_row + 1):
                for column in range(first_column, last_column + 1):
                    by_row.setdefault(row, {})[column] = target
        return by_row, listed

    def _comments(self, rels):
        """Comments and notes, ``{row: {column: text}}`` and ``{cell: text}``."""
        notes: Dict[str, str] = {}
        threads: Dict[str, List[str]] = {}
        limit = self.limits.max_value_bytes
        for rel in rels.values():
            if rel.external or rel.target not in self.package:
                continue
            if rel.kind == "comments":
                path: List[str] = []
                texts: List[str] = []
                current = ["", 0]  # the comment's cell, and the characters of its text so far

                def start(tag, attributes):
                    path.append(tag)
                    if tag == "comment":
                        current[:] = [attributes.get("ref", ""), 0]
                        texts.clear()

                def end(tag, text):
                    path.pop()
                    if tag == "t" and "rPh" not in path:
                        current[1] += len(text)
                        if current[1] > limit:
                            raise WorkbookLimitError("max_value_bytes", limit, f"comment on {current[0]}")
                        texts.append(text)
                    elif tag == "comment":
                        self._note(notes, current[0], "".join(texts), limit)

                self.package.walk(rel.target, start, end)
            elif rel.kind.lower() == "threadedcomment" or rel.kind.lower() == "threadedcomments":
                where = [""]
                sizes: Dict[str, int] = {}

                def start_thread(tag, attributes):
                    if tag == "threadedComment":
                        where[0] = attributes.get("ref", "")
                        if where[0] not in threads:
                            self.budget.add("annotations", 1, "max_annotations")

                def end_thread(tag, text):
                    if tag == "text" and where[0]:
                        sizes[where[0]] = sizes.get(where[0], 0) + len(text)
                        if sizes[where[0]] > limit:
                            raise WorkbookLimitError("max_value_bytes", limit, f"comment on {where[0]}")
                        threads.setdefault(where[0], []).append(text)

                self.package.walk(rel.target, start_thread, end_thread)
        for reference, texts in threads.items():  # the conversation, not the placeholder note Excel writes
            self._note(notes, reference, "\n".join(texts), limit)
        by_row: Dict[int, Dict[int, str]] = {}
        for reference, text in notes.items():
            position = cell_position(reference)
            if position is not None:
                by_row.setdefault(position[0], {})[position[1]] = text
        return by_row, notes

    def _note(self, notes: Dict[str, str], reference: str, text: str, limit: int) -> None:
        if reference not in notes:
            self.budget.add("annotations", 1, "max_annotations")
        self.clock.check()
        if len(text.encode("utf-8", "replace")) > limit:
            raise WorkbookLimitError("max_value_bytes", limit, f"comment on {reference}")
        notes[reference] = text.replace("\r\n", "\n").replace("\r", "\n")


def _name_series(sheets: Sequence[Sheet], headers: Dict[str, Dict[Tuple[int, int], str]]) -> None:
    """A series whose name is only a reference to a header cell gets that cell's text."""
    for sheet in sheets:
        charts = []
        for chart in sheet.charts:
            series = []
            for item in chart.series:
                if item.name is None and item.name_range:
                    where, _, cell = item.name_range.rpartition("!")
                    position = cell_position(cell.replace("$", ""))
                    text = headers.get(where.strip("'").replace("''", "'") or sheet.name, {}).get(position or (0, 0))
                    if text:
                        item = replace(item, name=text)
                series.append(item)
            charts.append(replace(chart, series=tuple(series)))
        sheet.charts = tuple(charts)


# --------------------------------------------------------------------------- .csv and .tsv


class _DelimitedSheet(_SheetSource):
    def __init__(self, reader: Delimited, limits: WorkbookLimits):
        super().__init__(limits)
        self.reader = reader

    def stream(self, clock: Clock) -> Iterator[tuple]:
        return self.reader.rows(clock)

    def fetch(self, wanted, clock):
        found = {}
        if wanted:
            last = max(wanted)
            rows = self.reader.rows(clock)
            for number, _hidden, columns, values, _ in rows:
                if number > last:
                    break
                if number in wanted:
                    for column, value in zip(columns, values):
                        found[(number, column)] = (value, None)
            rows.close()
        return found


class _DelimitedBook:
    def __init__(self, stream, fmt: str, name: str, limits: WorkbookLimits, clock: Clock, state: _State):
        self.stream, self.fmt, self.name, self.limits, self.clock, self.state = stream, fmt, name, limits, clock, state

    def read(self) -> List[Sheet]:
        limits, clock = self.limits, self.clock
        with typed_errors(self.name):
            reader = Delimited(self.stream, self.fmt == "tsv", limits, clock)
        grid, budget = Grid(), _Budget(limits)
        widest = 0
        for number, _hidden, columns, values, _ in reader.rows(clock):
            codes = [column << 4 | kind for column, kind in zip(columns, map(field_kind, values)) if kind]
            if codes:
                grid.add(number, codes)
                widest = max(widest, columns[-1])
                budget.add("cells", len(codes), "max_cells")
                if len(grid) > limits.max_rows:
                    raise WorkbookLimitError("max_rows", limits.max_rows)
        source = _DelimitedSheet(reader, limits)
        tables, _ = _make_tables(self.name, grid, source, clock, budget, self.state, [], {}, {}, caster)
        return [Sheet(self.name, 0, "worksheet", "visible", tables=tables)]
