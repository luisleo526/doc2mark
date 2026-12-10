"""Spreadsheets as typed tables: :func:`read_workbook` and :func:`render_for_model`.

One scan of the file finds every sheet's tables (title rows, header, typed columns, merged cells, summary
rows), pictures, charts, comments and links; rows are then streamed from the file by
:meth:`Table.iter_rows`, so a large sheet is never in memory as a whole. :func:`render_for_model` writes the
same tables as text for a language model.
"""

from doc2mark.workbook.model import (
    WORKBOOK_SCHEMA_VERSION,
    CellError,
    CellValue,
    ChartSeries,
    Column,
    InvalidWorkbookError,
    Row,
    Sheet,
    SheetChart,
    SheetImage,
    Table,
    TitleRow,
    UncachedFormula,
    Workbook,
    WorkbookError,
    WorkbookLimitError,
    WorkbookLimits,
)
from doc2mark.workbook.reader import read_workbook
from doc2mark.workbook.render import render_for_model

__all__ = [
    "WORKBOOK_SCHEMA_VERSION",
    "CellError",
    "CellValue",
    "ChartSeries",
    "Column",
    "InvalidWorkbookError",
    "Row",
    "Sheet",
    "SheetChart",
    "SheetImage",
    "Table",
    "TitleRow",
    "UncachedFormula",
    "Workbook",
    "WorkbookError",
    "WorkbookLimitError",
    "WorkbookLimits",
    "read_workbook",
    "render_for_model",
]
