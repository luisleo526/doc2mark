"""Reproduce Excel header checks on temporary synthetic workbooks."""

import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import tiktoken
from openpyxl import Workbook

from doc2mark import iter_spreadsheet_chunks, read_layout


def fixture(path, kind, n):
    w = Workbook()
    s = w.active
    s.title = "北區出貨"
    if kind == "merged":
        s.append(["出貨單號", "2025", None, "2026", None])
        s.merge_cells("B1:C1")
        s.merge_cells("D1:E1")
        s.append(["代號", "收入", "成本", "收入", "成本"])
    elif kind == "wide":
        s.append(["出貨單號"] + [f"欄位名稱{i:03}" for i in range(100)])
    else:
        s.append(["出貨單號", "品名", "未稅金額", "稅額", "備註"])
    for i in range(n):
        key = f"NP-{i:05}"
        if kind == "wide":
            s.append([key] + [f"V{i:02}-{j:03}" for j in range(100)])
        elif kind == "merged":
            s.append([key, 100 + i, 50 + i, 120 + i, 65 + i])
        else:
            s.append(
                [
                    key,
                    "樣品",
                    100 + i,
                    10 + i,
                    "超長運送說明" * 600 if kind == "long" and i == 15 else "常溫件",
                ]
            )
    w.save(path)


def audit(path, kind, n):
    enc = tiktoken.encoding_for_model("gpt-4o")

    def measure(t):
        return len(enc.encode(t, disallowed_special=()))

    start = perf_counter()
    count = max_tokens = numbers = fields = 0
    note = []
    stream = iter_spreadsheet_chunks(path, 256, measure=measure)
    expected = iter(read_layout(path).chunks(256, measure=measure)) if n < 1000 else None
    for c in stream:
        if expected is not None:
            assert next(expected) == c
        assert count == c.index
        count += 1
        size = measure(c.text)
        assert 0 < size <= 256
        max_tokens = max(size, max_tokens)
        if kind == "wide":
            values = re.findall(r"V(\d+)-(\d+)", c.text)
            for i, j in values:
                assert f"欄位名稱{j}: V{i}-{j}" in c.text
                assert f"NP-{int(i):05}" in c.text
            fields += len(values)
        elif kind == "long" and c.sources[0].get("cell") == "E17":
            assert "備註: " in c.text and "NP-00015" in c.text
            note.append(c.text.split("備註: ", 1)[1])
        elif kind == "merged":
            assert "2025/收入 | 2025/成本 | 2026/收入 | 2026/成本" in c.text
        elif kind in ("standard", "long"):
            assert "出貨單號 | 品名 | 未稅金額 | 稅額 | 備註" in c.text or "出貨單號:" in c.text
        if kind in ("standard", "merged"):
            for value in re.findall(r"NP-(\d{5})", c.text):
                assert int(value) == numbers
                numbers += 1
    if kind in ("standard", "merged"):
        assert numbers == n
    if kind == "wide":
        assert fields == n * 100
    if kind == "long":
        assert "".join(note) == "超長運送說明" * 600
    if expected is not None:
        assert next(expected, None) is None
    return dict(
        case=kind,
        rows=n,
        chunks=count,
        max_tokens=max_tokens,
        verified=True,
        seconds=round(perf_counter() - start, 3),
    )


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        for kind, n in [
            ("standard", int(sys.argv[1]) if len(sys.argv) > 1 else 10000),
            ("merged", 80),
            ("wide", 20),
            ("long", 30),
        ]:
            p = Path(td) / f"{kind}.xlsx"
            fixture(p, kind, n)
            print(json.dumps(audit(p, kind, n)), flush=True)
