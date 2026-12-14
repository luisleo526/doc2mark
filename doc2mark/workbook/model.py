"""What :func:`doc2mark.read_workbook` returns: the data classes, the limits and the errors."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field, fields
from typing import Callable, Dict, Iterator, List, Optional, Tuple, Union

from doc2mark.core.base import ProcessingError

#: Version of the structure described by these classes. It goes up when a field changes meaning or
#: disappears; new fields do not change it. Pin it when you store what you read.
WORKBOOK_SCHEMA_VERSION = 1


# --------------------------------------------------------------------------- errors


class WorkbookError(ProcessingError):
    """A workbook could not be read. Base class of the two errors below."""


class InvalidWorkbookError(WorkbookError):
    """The file is damaged, encrypted, not a workbook, or built to mislead a reader."""


class WorkbookLimitError(WorkbookError):
    """The file is larger than the :class:`WorkbookLimits` allow.

    Fields:

    * ``limit``: the :class:`WorkbookLimits` field that was exceeded, e.g. ``"max_rows"``.
    * ``allowed``: its value.
    """

    def __init__(self, limit: str, allowed: Union[int, float], detail: str = ""):
        self.limit = limit
        self.allowed = allowed
        self.detail = detail
        super().__init__(f"workbook exceeds {limit}={allowed:,}" + (f": {detail}" if detail else ""))

    def __reduce__(self):  # picklable, e.g. raised in a worker process
        return type(self), (self.limit, self.allowed, self.detail)


@dataclass(frozen=True)
class WorkbookLimits:
    """Bounds on the work one workbook may cause. Exceeding one raises :class:`WorkbookLimitError`.

    Fields:

    * ``max_sheets``: sheets in the workbook.
    * ``max_rows``: rows with content, per sheet.
    * ``max_columns``: columns with content, per sheet.
    * ``max_cells``: cells with content in the workbook; also the size (rows x columns) of all its tables
      together, because :meth:`Table.iter_rows` returns the blank cells of a table too.
    * ``max_merges``: merged ranges in the workbook.
    * ``max_annotations``: hyperlinks and comments in the workbook.
    * ``max_value_bytes``: one cell's text, in UTF-8. The default holds the longest text Excel accepts.
    * ``max_total_bytes``: the whole file, uncompressed.
    * ``max_media_bytes``: picture bytes handed out by :meth:`SheetImage.read`, together.
    * ``max_seconds``: reading time of :func:`~doc2mark.read_workbook`, and again of each
      :meth:`Table.iter_rows` pass. What the caller does between two rows does not count.
      ``None`` means no time limit.
    """

    max_sheets: int = 256
    max_rows: int = 1_048_576
    max_columns: int = 16_384
    max_cells: int = 10_000_000
    max_merges: int = 100_000
    max_annotations: int = 100_000
    max_value_bytes: int = 131_072
    max_total_bytes: int = 1 << 30
    max_media_bytes: int = 256 << 20
    max_seconds: Optional[float] = 120.0

    def __post_init__(self):
        for item in fields(self):
            value = getattr(self, item.name)
            if value is None and item.name == "max_seconds":
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
                raise ValueError(f"{item.name} must be a positive number, got {value!r}")


# --------------------------------------------------------------------------- cells, rows, tables


@dataclass(frozen=True)
class CellError:
    """A spreadsheet error value, such as ``#DIV/0!`` or ``#N/A``."""

    code: str

    def __str__(self) -> str:
        return self.code


#: What a cell can hold. ``None`` is a blank cell, or a formula without a stored value.
CellValue = Union[None, str, int, float, bool, datetime.datetime, datetime.date, datetime.time,
                  datetime.timedelta, CellError]


@dataclass(frozen=True)
class Column:
    """One column of a :class:`Table`.

    Fields:

    * ``name``: the header text, unique within the table. Rows of a multi-row header are joined top-down
      with ``/``; a column without a header is ``column_<letter>``; a repeated name gets ``_2``,
      ``_3``, ...
    * ``letter``: the column's letter in the sheet.
    * ``index``: the column's number in the sheet (``A`` is 1).
    * ``type``: ``text``, ``integer``, ``float``, ``boolean``, ``date``, ``datetime``, ``time``,
      ``duration``, ``mixed`` (values of several kinds) or ``unknown`` (no value to tell from).
      Summary rows, errors and formulas without a stored value are not counted.
    * ``number_format``: the number format of the column's first cells, e.g. ``0.0%``. A hint for display
      only: values are never rounded to it.
    """

    name: str
    letter: str
    index: int
    type: str
    number_format: Optional[str] = None


@dataclass
class Row:
    """One data row of a :class:`Table`. ``row["Column name"]`` is that column's value.

    Fields:

    * ``number``: the row's number in the sheet.
    * ``values``: one value per table column, in column order.
    * ``filled_from``: ``{column name: cell}`` for the values that come from a merged range, with the cell
      that stores the value.
    * ``hidden``: the row is hidden in the sheet.
    * ``summary``: a section or total row: one wide merged label, alone or with totals.
    * ``links``: ``{column name: target}`` of the row's hyperlinks.
    * ``comments``: ``{column name: text}`` of the row's comments and notes.
    * ``uncached_formulas``: ``{column name: formula}`` of the cells whose formula has no stored value
      (their value is ``None``). The formula is ``None`` where the file does not spell it out.
    """

    __slots__ = ("number", "values", "filled_from", "hidden", "summary", "links", "comments",
                 "uncached_formulas", "_positions")

    number: int
    values: Tuple[CellValue, ...]
    filled_from: Dict[str, str]
    hidden: bool
    summary: bool
    links: Dict[str, str]
    comments: Dict[str, str]
    uncached_formulas: Dict[str, Optional[str]]
    _positions: Dict[str, int]

    def __getitem__(self, name: str) -> CellValue:
        return self.values[self._positions[name]]

    def to_dict(self) -> Dict[str, CellValue]:
        """``{column name: value}``, in column order."""
        return {name: self.values[position] for name, position in self._positions.items()}

    def __repr__(self) -> str:
        flags = "".join(f", {name}=True" for name in ("hidden", "summary") if getattr(self, name))
        return f"Row(number={self.number}, values={self.values!r}{flags})"


@dataclass(frozen=True)
class TitleRow:
    """A row of text above a table's header."""

    number: int
    text: str


@dataclass(frozen=True)
class UncachedFormula:
    """A cell whose formula was saved without its result."""

    cell: str
    formula: Optional[str]


@dataclass
class Table:
    """A table found on a sheet.

    Fields:

    * ``sheet``: the sheet's name.
    * ``range``: the header and data cells, e.g. ``A3:I12``.
    * ``title_rows``: rows of text above the header.
    * ``header_rows``: row numbers of the header.
    * ``columns``: the columns, left to right.
    * ``row_count``: how many rows :meth:`iter_rows` returns.
    * ``summary_rows``: row numbers of the section and total rows among them.
    * ``uncached_formulas``: the table's first formulas without a stored value (at most 1,000 per sheet);
      ``Row.uncached_formulas`` has all of them.
    * ``uncached_formula_count``: how many there are.
    """

    sheet: str
    range: str
    title_rows: Tuple[TitleRow, ...]
    header_rows: Tuple[int, ...]
    columns: Tuple[Column, ...]
    row_count: int
    summary_rows: Tuple[int, ...]
    uncached_formulas: Tuple[UncachedFormula, ...]
    uncached_formula_count: int
    _read: Callable[[], Iterator[Row]] = field(repr=False, compare=False)

    def iter_rows(self) -> Iterator[Row]:
        """Stream the data rows, top to bottom, blank rows left out.

        Every call reads the file again from the start of the table, so rows are never all in memory and
        the method can be called any number of times while the workbook is open.
        """
        return self._read()


# --------------------------------------------------------------------------- pictures and charts


@dataclass
class SheetImage:
    """A picture on a sheet.

    Fields:

    * ``sheet``: the sheet's name.
    * ``from_cell``: the cell under the picture's top-left corner, ``None`` when it is not tied to a cell.
    * ``to_cell``: the cell under its bottom-right corner, ``None`` when the file does not say.
    * ``mime_type``: taken from the picture's own bytes (``application/octet-stream`` when unknown).
    * ``size``: in bytes.
    * ``description``: its alternative text, when it has one.
    """

    sheet: str
    from_cell: Optional[str]
    to_cell: Optional[str]
    mime_type: str
    size: int
    description: Optional[str] = None
    _read: Callable[[], bytes] = field(default=bytes, repr=False, compare=False)

    def read(self) -> bytes:
        """The picture's bytes. They are only read when you ask."""
        return self._read()


@dataclass(frozen=True)
class ChartSeries:
    """One series of a chart.

    Fields:

    * ``name``: the series' name, ``None`` when the file does not store it.
    * ``categories_range``: where its categories (x values) come from, as written in the file.
    * ``values_range``: where its values come from.
    * ``categories``: the categories stored with the chart (at most 5,000), empty when none are.
    * ``values``: the values stored with the chart, likewise.
    * ``name_range``: the cell the name comes from.
    """

    name: Optional[str]
    categories_range: Optional[str]
    values_range: Optional[str]
    categories: Tuple[Union[str, int, float, None], ...] = ()
    values: Tuple[Union[str, int, float, None], ...] = ()
    name_range: Optional[str] = None


@dataclass(frozen=True)
class SheetChart:
    """A chart on a sheet.

    Fields:

    * ``sheet``: the sheet's name.
    * ``type``: ``bar``, ``line``, ``pie``, ``scatter``, ...; ``bar+line`` for a combined chart.
    * ``title``: the chart's title, when it has one.
    * ``from_cell``: as for :class:`SheetImage`.
    * ``to_cell``: as for :class:`SheetImage`.
    * ``series``: the data series.
    """

    sheet: str
    type: str
    title: Optional[str]
    from_cell: Optional[str]
    to_cell: Optional[str]
    series: Tuple[ChartSeries, ...] = ()


# --------------------------------------------------------------------------- sheets and the workbook


@dataclass
class Sheet:
    """One sheet.

    Fields:

    * ``name``: the sheet's name.
    * ``index``: its position in :attr:`Workbook.sheets`, from 0.
    * ``kind``: ``worksheet``, ``chartsheet`` or ``other`` (a dialog or macro sheet, not read).
    * ``state``: ``visible``, ``hidden`` or ``veryHidden``. Hidden sheets are read like any other.
    * ``hidden_rows``: numbers of the hidden rows, down to the last row with content.
    * ``hidden_columns``: letters of the hidden columns, up to the last column with content.
    * ``merges``: the merged ranges, e.g. ``A1:C1``.
    * ``images``: the pictures.
    * ``charts``: the charts.
    * ``formulas``: addresses and formulas when requested, subject to the annotation budget.
    * ``tables``: the tables, top to bottom and left to right.
    * ``links``: ``{cell or range: target}`` of every hyperlink.
    * ``comments``: ``{cell: text}`` of every comment and note.
    """

    name: str
    index: int
    kind: str = "worksheet"
    state: str = "visible"
    hidden_rows: Tuple[int, ...] = ()
    hidden_columns: Tuple[str, ...] = ()
    merges: Tuple[str, ...] = ()
    images: Tuple[SheetImage, ...] = ()
    charts: Tuple[SheetChart, ...] = ()
    tables: Tuple[Table, ...] = ()
    links: Dict[str, str] = field(default_factory=dict)
    comments: Dict[str, str] = field(default_factory=dict)
    formulas: Dict[str, Optional[str]] = field(default_factory=dict)


@dataclass
class Workbook:
    """An open workbook. Close it, or use it in a ``with`` statement: rows and pictures are read from the
    file on demand.

    Fields:

    * ``format``: ``xlsx``, ``xlsm``, ``xls``, ``csv`` or ``tsv``.
    * ``sheets``: every sheet, in workbook order.
    * ``schema_version``: :data:`WORKBOOK_SCHEMA_VERSION`.
    """

    format: str
    sheets: Tuple[Sheet, ...]
    schema_version: int = WORKBOOK_SCHEMA_VERSION
    _on_close: List[Callable[[], None]] = field(default_factory=list, repr=False, compare=False)

    def close(self) -> None:
        """Release the file. Reading rows or pictures afterwards raises :class:`WorkbookError`."""
        while self._on_close:
            self._on_close.pop()()

    def __enter__(self) -> "Workbook":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()
