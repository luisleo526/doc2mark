"""E2E tests for read_workbook() and render_for_model(): only the installed package's public API is used.

Each test runs tests/e2e/workbook_driver.py in a child process (``python -I``, so the checkout is not imported) and
checks the JSON it prints: against the truth in tests/fixtures/workbook/manifest.json for the realistic fixtures,
and against known answers for generated workbooks.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.e2e import builders_workbook as build

DRIVER = Path(__file__).resolve().parent / "workbook_driver.py"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "workbook"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))["fixtures"]


def read(path, *args, timeout=300):
    done = subprocess.run([sys.executable, "-I", str(DRIVER), str(path), *map(str, args)], capture_output=True,
                          text=True, timeout=timeout, cwd=str(Path(path).parent))
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout)


def same(value, truth) -> bool:
    kind, found = value
    if truth is None:
        return found is None
    if kind in ("int", "float") and isinstance(truth, (int, float)) and not isinstance(truth, bool):
        return found == truth
    if kind == "time" and isinstance(truth, str) and len(truth) == 5:
        return found == truth + ":00"
    return kind in ("str", "date", "datetime", "time") and found == truth


def compare(entry: dict, result: dict) -> list:
    """Every difference between what the driver read and the fixture's truth."""
    problems = []
    if "error" in result:
        return [f"error: {result['error']}"]
    sheets = {sheet["name"]: sheet for sheet in result["sheets"]}
    for name, truth in entry.get("sheets", {}).items():
        sheet = sheets.get(name)
        if sheet is None:
            problems.append(f"{name}: no such sheet")
            continue
        if not sheet["tables"]:
            problems.append(f"{name}: no table")
            continue
        table = sheet["tables"][0]
        header = [column["name"] for column in table["columns"]]
        if header != truth["header"]:
            problems.append(f"{name}: header {header} != {truth['header']}")
        summary = {str(number) for number in table["summary_rows"]}
        rows = [row for row in table["rows"] if str(row["number"]) not in summary]
        if len(rows) != len(truth["rows"]):
            problems.append(f"{name}: {len(rows)} rows != {len(truth['rows'])}")
        for row, expected in zip(rows, truth["rows"]):
            for column, value, want in zip(header, row["values"], expected):
                if not same(value, want):
                    problems.append(f"{name}!row {row['number']} {column}: {value} != {want!r}")
        for number, expected in truth.get("summary_rows", {}).items():
            row = next((row for row in table["rows"] if str(row["number"]) == number), None)
            if row is None or not row["summary"]:
                problems.append(f"{name}: row {number} is not a summary row")
            elif not all(same(value, want) for value, want in zip(row["values"], expected)):
                problems.append(f"{name}: summary row {number} {row['values']} != {expected}")
        if sorted(summary) != sorted(truth.get("summary_rows", {})):
            problems.append(f"{name}: summary rows {sorted(summary)} != {sorted(truth.get('summary_rows', {}))}")
        titles = [text for _, text in table["title_rows"]]
        if titles != truth.get("title_rows", []):
            problems.append(f"{name}: titles {titles} != {truth.get('title_rows', [])}")
        for key in ("header_rows", "range"):
            if key in truth and table[key] != truth[key]:
                problems.append(f"{name}: {key} {table[key]} != {truth[key]}")
        types = {column["name"]: column["type"] for column in table["columns"]}
        for column, want in truth.get("types", {}).items():
            if types.get(column) != want:
                problems.append(f"{name}: {column} is {types.get(column)}, not {want}")
        formats = {column["name"]: column["number_format"] for column in table["columns"]}
        for column, want in truth.get("number_formats", {}).items():
            if formats.get(column) != want:
                problems.append(f"{name}: {column} format {formats.get(column)!r} != {want!r}")
        by_number = {str(row["number"]): row for row in table["rows"]}
        for number, filled in truth.get("filled_from", {}).items():
            if by_number.get(number, {}).get("filled_from") != filled:
                problems.append(f"{name}: row {number} filled_from {by_number.get(number, {}).get('filled_from')}")
        if "uncached" in truth:
            listed = dict(table["uncached_formulas"])
            if listed != truth["uncached"] or table["uncached_formula_count"] != len(truth["uncached"]):
                problems.append(f"{name}: uncached {listed} != {truth['uncached']}")
            flagged = {f"{letter}{row['number']}": formula for row in table["rows"]
                       for column, formula in row["uncached"].items()
                       for letter in [next(c["letter"] for c in table["columns"] if c["name"] == column)]}
            if flagged != truth["uncached"]:
                problems.append(f"{name}: rows flag {flagged}")
        if "links" in truth and sheet["links"] != truth["links"]:
            problems.append(f"{name}: links {sheet['links']} != {truth['links']}")
    for kind, field in (("columns", "hidden_columns"), ("rows", "hidden_rows")):
        for name, want in entry.get("hidden", {}).get(kind, {}).items():
            if sheets.get(name, {}).get(field) != want:
                problems.append(f"{name}: {field} {sheets.get(name, {}).get(field)} != {want}")
    for name, want in {**entry.get("hidden", {}).get("sheets", {}), **entry.get("states", {})}.items():
        if sheets.get(name, {}).get("state") != want:
            problems.append(f"{name}: state {sheets.get(name, {}).get('state')} != {want}")
    for name, want in entry.get("kinds", {}).items():
        if sheets.get(name, {}).get("kind") != want:
            problems.append(f"{name}: kind {sheets.get(name, {}).get('kind')} != {want}")
    images = [image for sheet in result["sheets"] for image in sheet["images"]]
    if "media" in entry or "images" in entry:
        want = entry.get("images", [])
        found = [{key: image[key] for key in ("sheet", "from_cell", "mime_type")} for image in images]
        if found != want or len(images) != entry.get("media", {}).get("images", len(want)):
            problems.append(f"images {found} != {want}")
    charts = [chart for sheet in result["sheets"] for chart in sheet["charts"]]
    if "media" in entry or "charts" in entry:
        want = entry.get("charts", [])
        found = [{"sheet": chart["sheet"], "type": chart["type"], "title": chart["title"],
                  "from_cell": chart["from_cell"], "series": [series["name"] for series in chart["series"]],
                  "values_range": chart["series"][0]["values_range"] if chart["series"] else None}
                 for chart in charts]
        if found != want:
            problems.append(f"charts {found} != {want}")
    if "links" in entry or "comments" in entry:
        first = result["sheets"][0]
        if first["links"] != entry.get("links", {}):
            problems.append(f"links {first['links']} != {entry.get('links')}")
        if first["comments"] != entry.get("comments", {}):
            problems.append(f"comments {first['comments']} != {entry.get('comments')}")
        table = first["tables"][0]
        for cell, target in entry.get("links", {}).items():
            row = next(row for row in table["rows"] if str(row["number"]) == cell[1:])
            if target not in row["links"].values():
                problems.append(f"row {cell[1:]} does not carry the link of {cell}")
    return problems


def render_problems(entry: dict, result: dict) -> list:
    """What the text for a model must mention."""
    text = result.get("render", "")
    wanted = [title for sheet in entry.get("sheets", {}).values() for title in sheet.get("title_rows", [])]
    wanted += list(entry.get("links", {}).values()) + list(entry.get("comments", {}).values())
    wanted += [chart["title"] for chart in entry.get("charts", [])]
    wanted += [image["from_cell"] for image in entry.get("images", [])]
    wanted += [",".join(sheet["header"]) for sheet in entry.get("sheets", {}).values() if sheet.get("rows")]
    if entry.get("states"):
        wanted += ["this sheet is hidden", "very hidden"]
    if entry.get("hidden"):
        wanted += ["hidden rows: 5", "hidden columns: D"]
    for sheet in entry.get("sheets", {}).values():
        wanted += [f"{cell} {formula}" for cell, formula in sheet.get("uncached", {}).items()]
        if sheet.get("summary_rows"):
            wanted.append("summary rows")
    return [f"render does not mention {item!r}" for item in wanted if item not in text]


@pytest.mark.parametrize("entry", MANIFEST, ids=[entry["file"] for entry in MANIFEST])
def test_fixture_reads_as_the_truth(entry, require_tool):
    if entry["file"].endswith(".xls"):
        require_tool("soffice")
    result = read(FIXTURES / entry["file"], "--rows", "--render", "--read-images")
    problems = compare(entry, result) + render_problems(entry, result)
    assert not problems, "\n".join(problems) + "\n" + json.dumps(result, ensure_ascii=False)[:4000]


def test_a_stream_without_a_name_reads_like_the_file():
    path = FIXTURES / "i_tw_orders.xlsx"
    by_path, by_stream = read(path, "--rows"), read(path, "--rows", "--stream")
    assert by_stream["format"] == "xlsx"
    assert by_stream["sheets"] == by_path["sheets"]


def test_a_picture_placed_in_a_cell_is_a_picture_not_an_error(sample_documents_dir):
    """Excel stores a picture placed in a cell as the error #VALUE! with a pointer to the picture."""
    result = read(sample_documents_dir / "sample_spreadsheet_incell.xlsx", "--rows", "--render", "--read-images")
    images = result["sheets"][0]["images"]
    assert [(image["from_cell"], image["to_cell"], image["mime_type"]) for image in images] == [
        ("B4", "B4", "image/png")], images
    assert images[0]["read_bytes"] == images[0]["size"] > 0
    assert "#VALUE!" not in json.dumps(result, ensure_ascii=False)
    assert "picture (not included): at B4 (image/png" in result["render"]


def test_merged_category_total_counts_every_row(e2e_dir):
    """30,000 rows whose Category is merged down blocks of 1,000: the total of one category is the sum of its
    1,000 rows, not of the one row that stores the label."""
    path, category, expected, first_row_only = build.merged_category_workbook(e2e_dir / "merged.xlsx", 30_000, 1_000)
    result = read(path, "--sum", "Units", "--where", f"Category={category}")
    assert "error" not in result, result["error"]
    assert result["sum"] == expected == 49_055
    assert result["sum_without_filled"] == first_row_only == 64
    assert result["rows_iterated"] == 30_000


def test_render_for_model_cut_says_how_many_rows_are_left_out(e2e_dir):
    path, *_ = build.merged_category_workbook(e2e_dir / "merged.xlsx", 3_000, 100)
    result = read(path, "--max-chars", 5_000)
    text = result["render"]
    assert len(text) <= 5_000
    assert "more rows of this table left out]" in text
    shown = sum(1 for line in text.splitlines() if line[:1].isdigit())
    assert f"[{3_000 - shown:,} more rows of this table left out]" in text


@pytest.mark.parametrize("case", build.HOSTILE, ids=[case.name for case in build.HOSTILE])
def test_hostile_file_ends_in_a_read_or_a_typed_error(case, e2e_dir):
    path = case.build(e2e_dir)
    result = read(path, *case.args, timeout=120)
    assert result["seconds"] < case.seconds and result["peak_rss_mib"] < 400, result
    if case.error:
        assert result.get("error", {}).get("type") == case.error, result
        if case.limit:
            assert result["error"]["limit"] == case.limit, result
    else:
        assert "error" not in result, result
        case.check(result)
