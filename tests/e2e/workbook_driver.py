#!/usr/bin/env python3
"""Black-box driver for tests/e2e/test_workbook.py: reads one spreadsheet through doc2mark's public API only and
prints what it found as one JSON object. Run it with ``python -I`` so that the installed doc2mark is the one tested.

    python -I tests/e2e/workbook_driver.py FILE [--rows] [--render] [--max-chars N]
        [--sum COLUMN --where NAME=VALUE] [--limit NAME=VALUE ...] [--filename NAME] [--stream]

Values are ``[type, value]`` pairs (``["date", "2026-11-03"]``). A reading error is reported as ``{"error":
{"type", "limit", "message"}}`` (exit code 0); ``peak_rss_mib`` is the process's peak resident memory.
"""

import argparse
import datetime
import json
import sys
import time


def peak_rss_mib() -> float:
    try:
        with open("/proc/self/status") as status:  # VmHWM is this process's own peak, unlike ru_maxrss after exec
            for line in status:
                if line.startswith("VmHWM:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1 << 20) if sys.platform == "darwin" else peak / 1024, 1)


def typed(value):
    if value is None:
        return ["none", None]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", value]
    if isinstance(value, float):
        return ["float", value]
    if isinstance(value, str):
        return ["str", value]
    if isinstance(value, datetime.datetime):
        return ["datetime", value.isoformat(sep=" ")]
    if isinstance(value, datetime.date):
        return ["date", value.isoformat()]
    if isinstance(value, datetime.time):
        return ["time", value.isoformat()]
    if isinstance(value, datetime.timedelta):
        return ["duration", value.total_seconds()]
    if type(value).__name__ == "CellError":
        return ["error", str(value)]
    return [type(value).__name__, str(value)]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("file")
    parser.add_argument("--rows", action="store_true", help="list every row")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--max-chars", type=int)
    parser.add_argument("--sum", help="add up this column over every table")
    parser.add_argument("--where", help="NAME=VALUE: only rows whose NAME column is VALUE")
    parser.add_argument("--limit", action="append", default=[], help="a WorkbookLimits field, NAME=VALUE")
    parser.add_argument("--filename", help="pass the file as a stream, with this name")
    parser.add_argument("--stream", action="store_true", help="pass the file as a stream without a name")
    parser.add_argument("--read-images", action="store_true")
    args = parser.parse_args()

    import doc2mark
    from doc2mark import WorkbookError, WorkbookLimits, read_workbook, render_for_model

    out = {"doc2mark": doc2mark.__file__, "version": doc2mark.__version__}
    limits = {}
    for item in args.limit:
        name, _, value = item.partition("=")
        limits[name] = float(value) if "." in value else int(value)
    started = time.perf_counter()
    try:
        source = open(args.file, "rb") if (args.filename or args.stream) else args.file
        with read_workbook(source, limits=WorkbookLimits(**limits), filename=args.filename) as book:
            out["seconds_scan"] = round(time.perf_counter() - started, 3)
            out["format"], out["schema_version"] = book.format, book.schema_version
            out["sheets"] = []
            where = args.where.split("=", 1) if args.where else None
            total = own_total = 0
            iterated = 0
            for sheet in book.sheets:
                item = {"name": sheet.name, "index": sheet.index, "kind": sheet.kind, "state": sheet.state,
                        "hidden_rows": list(sheet.hidden_rows), "hidden_columns": list(sheet.hidden_columns),
                        "merges": list(sheet.merges), "links": sheet.links, "comments": sheet.comments,
                        "images": [], "charts": [], "tables": []}
                for image in sheet.images:
                    found = {"sheet": image.sheet, "from_cell": image.from_cell, "to_cell": image.to_cell,
                             "mime_type": image.mime_type, "size": image.size, "description": image.description}
                    if args.read_images:
                        found["read_bytes"] = len(image.read())
                    item["images"].append(found)
                for chart in sheet.charts:
                    item["charts"].append({"sheet": chart.sheet, "type": chart.type, "title": chart.title,
                                           "from_cell": chart.from_cell, "to_cell": chart.to_cell,
                                           "series": [{"name": series.name, "values_range": series.values_range,
                                                       "categories_range": series.categories_range,
                                                       "values": list(series.values),
                                                       "categories": list(series.categories)}
                                                      for series in chart.series]})
                for table in sheet.tables:
                    found = {"range": table.range, "title_rows": [[t.number, t.text] for t in table.title_rows],
                             "header_rows": list(table.header_rows),
                             "columns": [{"name": c.name, "letter": c.letter, "index": c.index, "type": c.type,
                                          "number_format": c.number_format} for c in table.columns],
                             "row_count": table.row_count, "summary_rows": list(table.summary_rows),
                             "uncached_formulas": [[u.cell, u.formula] for u in table.uncached_formulas],
                             "uncached_formula_count": table.uncached_formula_count, "rows": []}
                    names = [column.name for column in table.columns]
                    count = 0
                    for row in table.iter_rows():
                        count += 1
                        if args.rows:
                            found["rows"].append({"number": row.number, "values": [typed(v) for v in row.values],
                                                  "filled_from": row.filled_from, "hidden": row.hidden,
                                                  "summary": row.summary, "links": row.links,
                                                  "comments": row.comments, "uncached": row.uncached_formulas})
                        if args.sum and args.sum in names and (where is None or (
                                where[0] in names and str(row[where[0]]) == where[1])):
                            value = row[args.sum]
                            if isinstance(value, (int, float)) and not isinstance(value, bool):
                                total += value
                                if where is None or where[0] not in row.filled_from:
                                    own_total += value
                    found["iterated"] = count
                    iterated += count
                    item["tables"].append(found)
                out["sheets"].append(item)
            out["rows_iterated"] = iterated
            if args.sum:
                out["sum"], out["sum_without_filled"] = total, own_total
            if args.render or args.max_chars is not None:
                out["render"] = render_for_model(book, max_chars=args.max_chars)
    except WorkbookError as error:
        out["error"] = {"type": type(error).__name__, "limit": getattr(error, "limit", None), "message": str(error)}
    except Exception as error:  # noqa: BLE001 - reported for the test to judge
        out["error"] = {"type": type(error).__name__, "limit": None, "message": str(error)}
    out["seconds"] = round(time.perf_counter() - started, 3)
    out["peak_rss_mib"] = peak_rss_mib()
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
