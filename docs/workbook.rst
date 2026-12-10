Spreadsheets as typed tables
============================

:func:`~doc2mark.read_workbook` reads a spreadsheet as data: every sheet's tables with typed columns and
rows, plus the pictures, charts, comments, links and hidden parts around them. It is meant for programs that
build database tables from a workbook and also hand it to a language model: both come from the same parse
and the same rules, :func:`~doc2mark.render_for_model` writing the text for the model. The Markdown output
of :meth:`~doc2mark.UnifiedDocumentLoader.load` is unchanged by it.

.. code-block:: python

   from doc2mark import read_workbook, render_for_model

   with read_workbook("orders.xlsx") as book:
       for sheet in book.sheets:
           for table in sheet.tables:
               print(sheet.name, table.range, [(c.name, c.type) for c in table.columns])
               for row in table.iter_rows():          # streamed from the file, never all in memory
                   print(row.number, row.values, row.filled_from, row.summary)
       text = render_for_model(book, max_chars=50_000)

Formats: ``.xlsx``, ``.xlsm``, ``.xls`` (converted by LibreOffice first, as the loader does, with its
timeout), ``.csv`` and ``.tsv``; not ``.ods``. The source is a path, a binary file object or the file's
bytes; for a stream, ``filename=`` gives the extension, else the format is told from the content.
Formulas are never computed.

What you get
------------

``Workbook.sheets``
   :class:`~doc2mark.workbook.Sheet`: ``name``, ``index``, ``kind`` (``worksheet``, ``chartsheet`` or
   ``other``), ``state`` (``visible``, ``hidden``, ``veryHidden``), ``hidden_rows``, ``hidden_columns``,
   ``merges``, ``images``, ``charts``, ``tables``, and ``links`` / ``comments`` by cell. Hidden sheets,
   rows and columns are read like the others and marked; whether they go further is the caller's choice.
``Sheet.tables``
   :class:`~doc2mark.workbook.Table`: ``range`` (header and data, e.g. ``A3:I12``), ``title_rows``,
   ``header_rows``, ``columns`` (``name``, ``letter``, ``index``, ``type``, ``number_format``),
   ``row_count``, ``summary_rows``, ``uncached_formulas``, and :meth:`~doc2mark.workbook.Table.iter_rows`.
``Table.iter_rows()``
   :class:`~doc2mark.workbook.Row`: ``number`` (the row in the sheet), ``values`` (one per column),
   ``filled_from``, ``hidden``, ``summary``, ``links``, ``comments``, ``uncached_formulas``;
   ``row["Column name"]`` and ``row.to_dict()``. Each call reads the rows from the file again, so it can be
   called as often as needed while the workbook is open.
``Sheet.images``
   :class:`~doc2mark.workbook.SheetImage`: ``from_cell`` / ``to_cell`` (the anchor), ``mime_type`` from
   the picture's own bytes, ``size``, ``description`` (alternative text); ``read()`` returns the bytes. A
   picture placed in a cell (Excel stores the cell as ``#VALUE!``) is listed with that cell as its anchor,
   and the cell reads as blank.
``Sheet.charts``
   :class:`~doc2mark.workbook.SheetChart`: ``type``, ``title``, anchor, and ``series`` with their name,
   the ranges of their categories and values, and the values stored with the chart.

Original coordinates are kept everywhere: row numbers, column letters and cell references are the
sheet's own, also when empty rows and columns are skipped. :data:`~doc2mark.WORKBOOK_SCHEMA_VERSION` (now
``1``) goes up when a field changes meaning or disappears; pin it when you store what you read.

The rules
---------

One set of rules, the same for every sheet, every table and every output:

1. **Merged cells.** In the header, a range merged across columns is a group label joined into the
   column names top-down with ``/`` (``Q1 2026/Jan``). In the data, a merged range's value fills every
   cell it covers, across and down, but only where it fits that column's kind of value: a text label never
   lands in a number column. ``Row.filled_from`` names the cell each filled value comes from. A row that
   holds nothing but one label merged across columns is a section row, and a row with such a label and
   totals (``合計``, ``Total``) is a total row: both are flagged ``summary``, never dropped.
2. **Titles and headers.** Rows of text above the header (a single text, or two over a header of four or
   more cells) are ``title_rows``, not the header. A header row tied to the next one by a merged header
   cell makes a multi-row header. Empty leading rows and columns are skipped. A column without a header is
   ``column_<letter>``; a repeated name gets ``_2``, ``_3``, ...
3. **Typed values, never rounded.** A cell holds its stored value: ``3.2`` (not the ``NT$3`` a format
   shows), a ``str`` for a text code such as ``00123``, a ``date`` / ``datetime`` / ``time`` /
   ``timedelta`` for dates and times (1900 and 1904 date systems), a :class:`~doc2mark.workbook.CellError`
   for ``#DIV/0!``. ``Column.number_format`` is a display hint only. ``Column.type`` is the column's kind
   of value (``text``, ``integer``, ``float``, ``boolean``, ``date``, ``datetime``, ``time``,
   ``duration``, ``mixed`` or ``unknown``), summary rows left out.
4. **Formulas without a stored value** (a file saved by a program that does not calculate) read as
   ``None`` and are flagged: ``Row.uncached_formulas`` and ``Table.uncached_formulas`` have the formula
   text, which is never given as the value.
5. **Hidden** sheets (``hidden`` and ``veryHidden``), rows and columns are read and marked.
6. **Several tables on a sheet** are separated by blank rows and blank columns. A single blank row does not
   end a table when the rows after it use the same columns with the same kinds of value.
7. **Comments and hyperlinks** are kept per cell.

CSV and TSV files follow the same title and header rules; a column is converted to numbers, dates or
booleans only when every value in it reads as one (so ``007`` stays text).

Text for a model
----------------

:func:`~doc2mark.render_for_model` writes each sheet and table as a few note lines (titles, hidden parts,
pictures, charts with their data, formulas without a value, summary rows, comments and links, number
formats) and then the table as CSV, with a ``(row)`` column holding each row's number in the sheet, merged
cells already filled in and values at full precision. With ``max_chars``, notes come first and the rows
share the rest; a table that does not fit ends with ``[N more rows of this table left out]``.

.. code-block:: text

   ## Sheet 1 of 2: 訂單

   ### Table 1 of 1: A3:I12, 9 rows
   - title (row 1): 2026年11月 訂單明細
   - summary rows (a section or total label merged across columns): 12
   - number formats (for display only; the values below are exact): 單價: "NT$"#,##0; 金額: "NT$"#,##0

   (row),區域,訂單編號,日期,客戶代號,客戶,品項,數量,單價,金額
   4,北區,SO-2611-001,2026-11-02,C00123,測試公司甲,工業螺絲 M6,500,3.2,1600
   5,北區,SO-2611-004,2026-11-09,C00456,測試公司乙,電源模組 12V,40,890,35600
   ...
   11,南區,SO-2611-008,2026-11-25,C01001,測試公司丁,鋼板 5mm,10,2980,29800
   12,合計,合計,,合計,合計,合計,,,146600

(``tests/fixtures/workbook/i_tw_orders.xlsx``, first sheet.) Row 12's merged label ``合計`` (``A12:H12``)
fills the text columns it covers and not ``日期``, ``數量`` or ``單價``.

Limits and errors
-----------------

Sheet XML is parsed as a stream: a pass keeps only the current rows, the first scan keeps one small entry per
distinct row layout, and the string table is packed (and goes to a temporary file past 64 MiB). A
50,000 x 20 workbook (4.3 MB) is scanned and read in full in about 4 s with a peak of about 60 MiB.
:class:`~doc2mark.WorkbookLimits` bounds the rest; exceeding one raises
:class:`~doc2mark.WorkbookLimitError`, whose ``limit`` names the field:

.. list-table::
   :header-rows: 1
   :widths: 28 22 50

   * - Field
     - Default
     - Bounds
   * - ``max_sheets``
     - 256
     - sheets in the workbook
   * - ``max_rows``
     - 1,048,576
     - rows with content, per sheet
   * - ``max_columns``
     - 16,384
     - columns with content, per sheet
   * - ``max_cells``
     - 10,000,000
     - cells with content, and the size (rows x columns) of all tables together
   * - ``max_merges``
     - 100,000
     - merged ranges
   * - ``max_annotations``
     - 100,000
     - hyperlinks and comments
   * - ``max_value_bytes``
     - 131,072
     - one cell's text in UTF-8 (the longest text Excel accepts fits)
   * - ``max_total_bytes``
     - 1 GiB
     - the file, uncompressed (checked before anything is inflated)
   * - ``max_media_bytes``
     - 256 MiB
     - picture bytes handed out by ``SheetImage.read()``
   * - ``max_seconds``
     - 120
     - reading time of ``read_workbook()``, and again of each ``iter_rows()`` pass (time the caller spends
       between rows does not count); ``None`` for no limit

A damaged, encrypted or misleading file raises :class:`~doc2mark.InvalidWorkbookError`: a part with a
document type declaration (entities), elements nested too deeply, a tag longer than 4 MiB, rows out of order
or repeated, a part outside the package. A merged range over a whole sheet is a few numbers, never expanded
cell by cell; the ``<dimension>`` a file declares is ignored; external relationships are never opened. Both
errors derive from :class:`~doc2mark.WorkbookError`, a :class:`~doc2mark.ProcessingError`.
