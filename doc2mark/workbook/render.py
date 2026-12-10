"""``render_for_model()``: a workbook as text for a language model, from the same tables as the rows."""

from __future__ import annotations

import csv
import datetime
import io
from itertools import islice
from typing import Dict, List, Optional, Sequence, Tuple, Union

from openpyxl.utils import get_column_letter

from doc2mark.workbook.model import CellError, CellValue, Sheet, SheetChart, Table, Workbook
from doc2mark.workbook.package import cell_position, range_position

_LISTED = 20  # items per note line
_POINTS = 24  # chart values per series
_CUT = "[{} more rows of this table left out]"
_GENERAL_FORMATS = (None, "General", "@")


def render_for_model(workbook: Workbook, *, max_chars: Optional[int] = None) -> str:
    """The workbook as text for a model: per sheet and per table a few note lines, then the table as CSV.

    The CSV has a ``(row)`` column with each row's number in the sheet, then the table's columns with merged
    cells already filled in and every value at its stored precision (``3.2``, not the ``NT$3`` a format
    shows). The notes say what the CSV cannot: titles, hidden sheets, rows and columns, pictures, charts and
    their data, formulas saved without a result, summary rows, comments and links.

    Args:
        workbook: from :func:`~doc2mark.read_workbook`, still open.
        max_chars: the most characters to return. Notes come first; the rows share what is left, and a table
            that does not fit says how many of its rows were left out.
    """
    if max_chars is not None and max_chars < 0:
        raise ValueError("max_chars must not be negative")
    parts: List[Union[str, _Body]] = []
    count = len(workbook.sheets)
    for sheet in workbook.sheets:
        parts.append(f"## Sheet {sheet.index + 1} of {count}: {_one_line(sheet.name)}\n" + "".join(
            f"- {note}\n" for note in _sheet_notes(sheet)))
        for number, table in enumerate(sheet.tables, 1):
            rows = f"{table.row_count:,} row" + ("" if table.row_count == 1 else "s")
            head = f"### Table {number} of {len(sheet.tables)}: {table.range}, {rows}\n"
            head += "".join(f"- {note}\n" for note in _table_notes(table))
            parts.append(head)
            parts.append(_Body(table))
    fixed = sum(len(part) for part in parts if isinstance(part, str)) + len(parts)  # and the line breaks between
    bodies = [part for part in parts if isinstance(part, _Body)]
    if max_chars is None:
        for body in bodies:
            body.render(None)
    else:
        left = max(0, max_chars - fixed)
        for position, body in enumerate(sorted(bodies, key=lambda item: item.size)):
            share = left // (len(bodies) - position)
            left -= body.render(share)
    text = "\n".join(part if isinstance(part, str) else part.text for part in parts).rstrip("\n") + "\n"
    if max_chars is not None and len(text) > max_chars:
        notice = "\n[the rest was left out]\n"
        text = text[:max(0, max_chars - len(notice))] + notice if max_chars > len(notice) else text[:max_chars]
    return text


class _Body:
    """The CSV of one table, within a number of characters."""

    def __init__(self, table: Table):
        self.table = table
        self.size = table.row_count * max(1, len(table.columns))
        self.text = ""

    def render(self, budget: Optional[int]) -> int:
        table = self.table
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        names = [column.name for column in table.columns]
        writer.writerow(["(row)" if "(row)" not in names else "(sheet row)"] + names)
        lines = [buffer.getvalue()]
        used = len(lines[0])
        reserve = len(_CUT.format(f"{table.row_count:,}")) + 1
        shown = 0
        if budget is not None and used + reserve > budget:  # not even the column names fit
            notice = _CUT.format(f"{table.row_count:,}") + "\n"
            self.text = notice if len(notice) <= budget else ""
            return len(self.text)
        if table.row_count:
            for row in table.iter_rows():
                buffer.seek(0)
                buffer.truncate()
                writer.writerow([row.number] + [_text(value) for value in row.values])
                line = buffer.getvalue()
                if budget is not None and used + len(line) + reserve > budget:
                    break
                lines.append(line)
                used += len(line)
                shown += 1
        if shown < table.row_count:
            lines.append(_CUT.format(f"{table.row_count - shown:,}") + "\n")
        self.text = "".join(lines)
        return len(self.text)


def _text(value: CellValue) -> str:
    """A value at its stored precision."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
    if isinstance(value, datetime.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, datetime.timedelta):
        seconds = int(value.total_seconds())
        sign, seconds = ("-" if seconds < 0 else ""), abs(seconds)
        return f"{sign}{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    if isinstance(value, CellError):
        return value.code
    return str(value)


def _one_line(text: str, limit: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _quoted(text: str, limit: int = 120) -> str:
    return '"' + _one_line(text, limit).replace('"', "'") + '"'


def _listed(items: Sequence[str], what: str, count: Optional[int] = None) -> str:
    """The first items, and how many more there are of ``count`` (default: of ``items``)."""
    count = len(items) if count is None else count
    shown = "; ".join(items[:_LISTED])
    return shown + (f"; and {count - _LISTED:,} more {what}" if count > _LISTED else "")


def _spans(numbers: Sequence[int]) -> List[str]:
    spans: List[List[int]] = []
    for number in numbers:
        if spans and number == spans[-1][1] + 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return [str(first) if first == last else f"{first}-{last}" for first, last in spans]


def _where(sheet: Sheet, reference: str) -> str:
    """``C3 (Rating, row 3)``: a cell with the table column it is in."""
    position = range_position(reference)
    if position is None:
        return reference
    row, column = position[0], position[1]
    for table in sheet.tables:
        area = range_position(table.range)
        if area and area[0] <= row <= area[2] and area[1] <= column <= area[3]:
            name = table.columns[column - area[1]].name
            if row in table.header_rows:
                return f"{reference} (header of {_one_line(name, 60)})"
            return f"{reference} ({_one_line(name, 60)}, row {row})"
    return reference


def _sheet_notes(sheet: Sheet) -> List[str]:
    notes: List[str] = []
    if sheet.state == "hidden":
        notes.append("this sheet is hidden")
    elif sheet.state == "veryHidden":
        notes.append("this sheet is very hidden (only a program can show it)")
    if sheet.kind == "chartsheet":
        notes.append("a chart sheet: it has no cells")
    elif sheet.kind == "other":
        notes.append("a dialog or macro sheet: not read")
    elif not sheet.tables:
        notes.append("no cells with content")
    if sheet.hidden_rows:
        notes.append("hidden rows: " + _listed(_spans(sheet.hidden_rows), "ranges"))
    if sheet.hidden_columns:
        notes.append("hidden columns: " + _listed(list(sheet.hidden_columns), "columns"))
    if sheet.images:
        notes.append(f"{len(sheet.images)} picture{'s' if len(sheet.images) > 1 else ''} (not included): " + _listed(
            [f"at {image.from_cell or 'no cell'} ({image.mime_type}, {image.size:,} bytes"
             + (f", {_quoted(image.description, 80)}" if image.description else "") + ")"
             for image in sheet.images[:_LISTED]], "pictures", len(sheet.images)))
    for chart in sheet.charts[:_LISTED]:
        notes.append(_chart_note(chart))
    if len(sheet.charts) > _LISTED:
        notes.append(f"and {len(sheet.charts) - _LISTED} more charts")
    if sheet.comments:
        notes.append("comments: " + _listed([f"{_where(sheet, cell)}: {_quoted(text, 200)}" for cell, text
                                             in islice(sheet.comments.items(), _LISTED)], "comments",
                                            len(sheet.comments)))
    if sheet.links:
        notes.append("links: " + _listed([f"{_where(sheet, cell)} -> {_one_line(target, 200)}" for cell, target
                                          in islice(sheet.links.items(), _LISTED)], "links", len(sheet.links)))
    return notes


def _chart_note(chart: SheetChart) -> str:
    text = f"chart ({chart.type})" + (f" {_quoted(chart.title)}" if chart.title else "")
    text += f" at {chart.from_cell}" if chart.from_cell else ""
    described = []
    for series in chart.series[:_LISTED]:
        item = _quoted(series.name, 60) if series.name else "a series"
        if series.values_range:
            item += f" = {series.values_range}"
        if series.categories_range:
            item += f" by {series.categories_range}"
        if series.values:
            values = [_text(value) if value is not None else "" for value in series.values[:_POINTS]]
            if series.categories:
                values = [f"{_one_line(_text(category), 30)}: {value}" for category, value
                          in zip(series.categories, values)]
            more = len(series.values) - _POINTS
            item += " [" + ", ".join(values) + (f", and {more} more" if more > 0 else "") + "]"
        described.append(item)
    return text + (": " + "; ".join(described) if described else "")


def _table_notes(table: Table) -> List[str]:
    notes: List[str] = []
    for title in table.title_rows:
        notes.append(f"title (row {title.number}): {_one_line(title.text, 200)}")
    if len(table.header_rows) > 1:
        notes.append(f"header rows {', '.join(map(str, table.header_rows))} are joined into the column names")
    if table.summary_rows:
        notes.append("summary rows (a section or total label merged across columns): "
                     + _listed(_spans(table.summary_rows), "ranges"))
    if table.uncached_formula_count:
        listed = [f"{item.cell} {item.formula}" if item.formula else item.cell for item in table.uncached_formulas]
        notes.append(f"{table.uncached_formula_count:,} formula cells were saved without a result and are blank below"
                     " (formulas are not computed): " + _listed(listed, "cells"))
    formats = [f"{_one_line(column.name, 60)}: {column.number_format}" for column in table.columns
               if column.number_format not in _GENERAL_FORMATS and column.type in ("integer", "float", "mixed")]
    if formats:
        notes.append("number formats (for display only; the values below are exact): " + _listed(formats, "columns"))
    return notes
