# North Pier retrieval benchmark

Four editable or viewable fixtures describe a fictional logistics operator. No customer data, real invoices or secrets are included. The files share three branches and a quarter, with plausible conflicting figures. The original documents are the source of truth.

| File | Contents | Things to verify |
|---|---|---|
| [review.pptx](files/review.pptx) | Four slides with grouped bilingual cards, speaker notes, chart and linked shapes | Preserve title–value pairs and exclude draft notes |
| [procurement.docx](files/procurement.docx) | Three branch policies, six approval limits, lists and captioned tables | Retain the branch and clause, cite only uniquely matched rendered pages |
| [sales.xlsx](files/sales.xlsx) | 300 shipments, one hidden void record, nine cached formulas, two sheets, one chart | Keep column names, cell addresses, formula references and stored values |
| [field-guide.pdf](files/field-guide.pdf) | Three branch procedures, staggered and aligned columns | Follow each lane before the adjacent column, retain the full-width policy |

## Reproduce

Run from the checkout with Python 3.10+.

```sh
python -m pip install -e ".[tokenizers]" xlsxwriter pytest
python eval/layout/bench.py
python eval/layout/report.py
python -m pytest tests/test_layout_graph.py -q
```

The four committed documents suffice for scoring. To regenerate equivalent files, run `python eval/layout/generate.py`. Office package timestamps can change file hashes and block IDs. The optional Word pagination test requires LibreOffice. The tokenizer may download its vocabulary on first use. Neither generation nor scoring calls an LLM.

## Interpretation

- `questions.json` contains 29 single-file probes. `cross_file.json` contains 16 queries over all four files, including Chinese and English. Each row gives the expected file, query, expected literal and listed distractors.
- BM25 uses the same tokenization, k1=1.2 and b=0.75 for all candidates. The collection statistics differ with segmentation. Ties retain file and chunk order. Queries without a positive match get no answer.
- `fixed_SIZE_OVERLAP` cuts the existing Markdown with the GPT-4o tokenizer. It approximates the TeamSync splitter defaults before cleaning, embedding, contextualization or reranking. `layout_SIZE` indexes ordered blocks within boundaries and repeats table headings. Long tables pack contiguous rows. `layout_single_512` isolates each row.
- `_ids` gives exact matching alphanumeric identifiers priority when present. `_context` can add a neighbor contributing a missing query term within the same document area, up to 512 tokens total. It changes the evidence read after ranking, without indexing the expansion.
- A hit requires the correct source file and answer string in the evidence. Thousands separators are normalized. Top 3 accepts a hit in any of three matches. The stricter first-hit count also excludes the listed distractors. Large chunks often contain multiple legitimate answers. A distractor means more context for the reader to disambiguate, not a proven error.
- The two suites may be used for regression work. They are small synthetic examples used during development. Their scores are not estimates of production accuracy. The report does not measure OCR, embeddings, generated answers or user satisfaction. Compare against independently labeled, permission-scoped real documents before changing production.

## Integrating retrieval

Index child chunks with source file version, layout version, tokenizer, settings, permissions and source positions. Keep the original graph available for bounded expansion and highlighting. Search exact IDs and multilingual semantic candidates in parallel. Apply the same authorization and document-version filters before retrieving neighbors. Compare equal answer-context budgets and inspect mismatched sources and distractors. Stage a new index separately for replay and rollback. Recalculate indexing and contextualization estimates from the same chunk plan used by the worker.

## Excel scale and contextual evidence

```sh
python eval/layout/excel_scale.py 100000
python eval/layout/package.py North-Pier-benchmark.zip
```

The scale script generates four temporary workbooks and verifies real extraction.
It checks every row number and repeated header on a long sheet, repeated labels on
two merged years, every field in a 101-column sheet and reconstruction of an
oversized note. The streaming path scans workbook structure first and buffers a
limited number of row chunks. It does not render charts or run OCR.

The archive also contains `context/` with sample target and neighbor text and
references to related visual blocks. The target and its neighboring text are
inputs for an optional contextualizer. Their budgets are separate. No generated
context, model output, image bytes or external credentials are included.
