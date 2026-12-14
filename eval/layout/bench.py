"""File-scoped BM25 with labeled evidence, distractors and tokenizer-matched baselines."""

import json
import math
import re
from collections import Counter
from pathlib import Path

import tiktoken
from doc2mark import UnifiedDocumentLoader, read_layout

ROOT = Path(__file__).parent
ENC = tiktoken.encoding_for_model("gpt-4o")


def encode(s):
    return ENC.encode(s, disallowed_special=())


def windows(text, size, overlap):
    tokens = encode(text)
    result = []
    for i in range(0, len(tokens), size - overlap):
        result.append(ENC.decode(tokens[i : i + size]))
        if i + size >= len(tokens):
            break
    return result


def terms(text):
    return Counter(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*|[\u3400-\u9fff]", text.casefold()))


def rank(query, documents, *, identifiers=False):
    counts = [terms(text) for text in documents]
    mean = sum(map(lambda d: sum(d.values()), counts)) / len(counts)
    weights = {}
    for word in terms(query):
        df = sum(word in d for d in counts)
        weights[word] = math.log(1 + (len(counts) - df + 0.5) / (df + 0.5))

    def score(index):
        d = counts[index]
        k = 1.2 * (0.25 + 0.75 * sum(d.values()) / mean)
        return sum(idf * d[w] * 2.2 / (d[w] + k) for w, idf in weights.items())

    # Never credit a zero-score fallback simply because the correct file sorts first.
    candidates = [i for i in range(len(counts)) if score(i) > 0]
    if identifiers:
        ids = {w for w in weights if re.fullmatch(r"[a-z]+-\d+", w)}
        matching = [i for i in candidates if ids.intersection(counts[i])]
        candidates = matching or candidates
    return sorted(candidates, key=score, reverse=True)


def contains(text, value):
    # Compare equivalent currency formatting and match whole numbers only.
    def normalized(s):
        return re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", s)

    return bool(re.search(r"(?<!\d)" + re.escape(normalized(value)) + r"(?!\d)", normalized(text)))


def run(cross_file=False):
    questions = json.loads((ROOT / ("cross_file.json" if cross_file else "questions.json")).read_text())
    files = sorted({q[0] for q in questions})
    data = {}
    nearby = {}
    for name in files:
        path = ROOT / "files" / name
        text = (
            UnifiedDocumentLoader(ocr_provider=None, judge="none")
            .load(path, extract_images=False, ocr_images=False)
            .markdown
        )
        graph = read_layout(path)
        data[name] = {
            "fixed_4096_512": windows(text, 4096, 512),
            "fixed_512_64": windows(text, 512, 64),
            "fixed_128_16": windows(text, 128, 16),
        }
        data[name]["layout_single_512"] = [
            c.text for c in graph.chunks(512, measure=lambda s: len(encode(s)), pack_rows=False)
        ]
        for size in (128, 256, 512):
            chunks = graph.chunks(size, measure=lambda s: len(encode(s)))
            assert all(len(encode(c.text)) <= size for c in chunks)
            data[name][f"layout_{size}"] = [c.text for c in chunks]
            if size == 256:
                nearby[name] = [
                    graph.context(chunks, c.index, 512, measure=lambda s: len(encode(s))) for c in chunks
                ]
    for docs in data.values():
        docs["layout_256_ids"] = docs["layout_256"]
        docs["layout_256_ids_context"] = docs["layout_256"]
        docs["fixed_4096_512_ids"] = docs["fixed_4096_512"]
    results = {}
    for method in data[files[0]]:
        all_chunks = [s for name in files for s in data[name][method]]
        sources = [name for name in files for _ in data[name][method]]
        context = [v for name in files for v in nearby[name]]
        rows = []
        for name, query, answer, wrong in questions:
            docs = all_chunks if cross_file else data[name][method]

            def evidence(i):
                if method.endswith("_context"):
                    candidates = context[i] if cross_file else nearby[name][i]
                    missing = terms(query).keys() - terms(docs[i]).keys()
                    return "\n\n".join(
                        c.text
                        for c in candidates
                        if c.text == docs[i] or missing.intersection(terms(c.text))
                    )
                return docs[i]

            def correct(i):
                return (not cross_file or sources[i] == name) and contains(evidence(i), answer)

            top = rank(query, docs, identifiers="_ids" in method)[:3]
            first = evidence(top[0]) if top else ""
            hit = bool(top) and correct(top[0])
            conflicts = [w for w in wrong if contains(first, w)]
            rows.append(
                dict(
                    file=name,
                    query=query,
                    top=top,
                    top_file=(sources[top[0]] if cross_file else name) if top else None,
                    hit=hit,
                    conflicts=conflicts,
                    clean=hit and not conflicts,
                    hit3=any(correct(i) for i in top),
                    tokens=len(encode(first)),
                )
            )
        results[method] = dict(
            chunks=len(all_chunks),
            indexed_tokens=sum(len(encode(x)) for x in all_chunks),
            hit1=sum(r["hit"] for r in rows),
            hit3=sum(r["hit3"] for r in rows),
            unambiguous1=sum(r["clean"] for r in rows),
            mean_top_tokens=round(sum(r["tokens"] for r in rows) / len(rows), 1),
            results=rows,
        )
        print(method, {k: v for k, v in results[method].items() if k != "results"})
    return dict(queries=len(questions), methods=results)


if __name__ == "__main__":
    for cross_file in (False, True):
        filename = "cross_results.json" if cross_file else "results.json"
        print(filename)
        (ROOT / filename).write_text(json.dumps(run(cross_file), indent=2, ensure_ascii=False) + "\n")
