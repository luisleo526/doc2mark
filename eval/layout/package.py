"""Bundle inputs, query labels, reports and inspectable layout snapshots."""

import json
from dataclasses import asdict
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from bench import ROOT, encode
from doc2mark import read_layout, iter_contextual_records


def pack(destination):
    with ZipFile(destination, "w", compression=ZIP_DEFLATED) as archive:
        for name in [
            "README.md",
            "report.html",
            "questions.json",
            "cross_file.json",
            "results.json",
            "cross_results.json",
            "generate.py",
            "bench.py",
            "report.py",
            "package.py",
            "excel_scale.py",
        ]:
            archive.write(ROOT / name, name)
        for name in ["sales.xlsx", "review.pptx", "procurement.docx", "field-guide.pdf"]:
            path = ROOT / "files" / name
            archive.write(path, "files/" + name)
            g = read_layout(path)
            records = list(
                iter_contextual_records(
                    g, chunk_size=256, context_size=512, measure=lambda t: len(encode(t))
                )
            )
            cs = [r.chunk for r in records]
            archive.writestr(
                "context/" + name + ".json",
                json.dumps(
                    [{"index": r.chunk.index, "media": r.media, **r.request()} for r in records],
                    ensure_ascii=False,
                    indent=2,
                ),
            )
            archive.writestr(
                "graphs/" + name + ".json", json.dumps(g.to_dict(), ensure_ascii=False, indent=2)
            )
            archive.writestr(
                "chunks/" + name + ".json",
                json.dumps([asdict(c) for c in cs], ensure_ascii=False, indent=2),
            )
    with ZipFile(destination) as archive:
        assert archive.testzip() is None
        for name in archive.namelist():
            if name.endswith(".json"):
                json.loads(archive.read(name))


if __name__ == "__main__":
    import sys

    pack(Path(sys.argv[1]))
