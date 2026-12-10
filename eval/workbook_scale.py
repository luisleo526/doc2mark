"""Time and memory of read_workbook() on large and hostile workbooks, each read in a child process.

    python eval/workbook_scale.py OUT_DIR [--rows 50000] [--bomb-gib 1.1]

Uses the installed doc2mark (the child runs tests/e2e/workbook_driver.py with ``python -I``) and prints one JSON
line per case: wall time, peak resident memory of the child (VmHWM), rows read and the outcome. The scale case is
"scan plus full iteration": every row of every table is read once.
"""

import argparse
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.e2e import builders_workbook as build  # noqa: E402

DRIVER = ROOT / "tests" / "e2e" / "workbook_driver.py"


def run(name: str, path: Path, *args: str) -> dict:
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-I", str(DRIVER), str(path), *args], capture_output=True, text=True,
                          timeout=900)
    result = json.loads(done.stdout) if done.stdout.strip() else {"crash": done.stderr[-2000:]}
    summary = {"case": name, "file_bytes": path.stat().st_size, "wall_seconds": round(time.perf_counter() - started, 2),
               "seconds": result.get("seconds"), "seconds_scan": result.get("seconds_scan"),
               "peak_rss_mib": result.get("peak_rss_mib"), "rows_iterated": result.get("rows_iterated"),
               "error": result.get("error"), "sum": result.get("sum"),
               "sum_without_filled": result.get("sum_without_filled")}
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def bomb(path: Path, gib: float) -> Path:
    """A real zip bomb: a sheet that inflates to ``gib`` GiB of rows."""
    build.package(path.with_name("base.xlsx"), build.worksheet(build.SMALL))
    with zipfile.ZipFile(path.with_name("base.xlsx")) as base, \
            zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for item in base.namelist():
            if item != "xl/worksheets/sheet1.xml":
                archive.writestr(item, base.read(item))
        with archive.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as sheet:
            chunk = b"<row><c><v>1</v></c></row>" * 40_000
            written, size = 0, int(gib * (1 << 30))
            sheet.write(f'<worksheet xmlns="{build.MAIN}"><sheetData>'.encode())
            while written < size:
                sheet.write(chunk)
                written += len(chunk)
            sheet.write(b"</sheetData></worksheet>")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out")
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--bomb-gib", type=float, default=1.1)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    wide = out / f"wide_{args.rows}x20.xlsx"
    if not wide.exists():
        build.wide_workbook(wide, args.rows)
    results = [run(f"scale {args.rows}x20 scan + full iteration", wide, "--sum", "col_1"),
               run(f"deadline: max_seconds=0.5 on the {args.rows}x20 workbook", wide, "--limit", "max_seconds=0.5")]
    merged, category, expected, first = build.merged_category_workbook(out / "merged_30000.xlsx", 30_000, 1_000)
    results.append(run(f"merged category 30000 rows, total of {category} (expected {expected}, first row {first})",
                       merged, "--sum", "Units", "--where", f"Category={category}"))
    results.append(run(f"zip bomb {args.bomb_gib} GiB, default limits", bomb(out / "bomb.xlsx", args.bomb_gib)))
    for case in build.HOSTILE:
        results.append(run(f"hostile {case.name}", case.build(out), *case.args))
    (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
