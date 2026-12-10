"""Where the tables of a sheet are: titles, headers, columns, merged cells and summary rows.

The first scan of a sheet keeps one :class:`Grid`: for every row with content, which columns hold what kind of
value (rows that look alike share one entry), and the merged ranges. :func:`find_tables` works out the tables
from it alone, so nothing here depends on the file format or needs the cells' values.

The rules:

* Tables are separated by blank rows and blank columns. One blank row does not end a table when the rows after
  it use the same columns with the same kinds of value.
* Rows above the header that hold a single text (or two, over a header of four or more cells) are titles.
* The first row below them is the header. The next row belongs to it as well when a merged header cell ties
  the two together.
* A merged range in the data gives its value to every cell it covers whose column holds that kind of value.
* A row that holds nothing but a label merged across columns, or such a label and totals, is a summary row.
"""

from __future__ import annotations

import bisect
import heapq
from array import array
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from doc2mark.workbook import cells as k

_MAX_TITLE_ROWS = 8
_MAX_HEADER_ROWS = 8
_MAX_TITLE_GAP = 5  # blank rows between a title and its table
_MAX_SIDE_BY_SIDE = 50  # a sheet with more columns of tables than this is read as one table
_MAX_TABLES = 500  # likewise for a sheet with more tables than this
_MAX_NESTING = 6

# Families: kinds that can share a column. Errors and formulas without a value fit anywhere.
_TEXT, _NUMBER, _BOOLEAN, _DATE, _TIME, _DURATION = 1, 2, 4, 8, 16, 32
FAMILY = {k.TEXT: _TEXT, k.TOTAL: _TEXT, k.INTEGER: _NUMBER, k.YEAR: _NUMBER, k.FLOAT: _NUMBER,
          k.BOOLEAN: _BOOLEAN, k.DATE: _DATE, k.DATETIME: _DATE, k.TIME: _TIME, k.DURATION: _DURATION,
          k.ERROR: 0, k.UNCACHED: 0, k.BLANK: 0}
_HEADER_KINDS = frozenset((k.TEXT, k.TOTAL, k.YEAR, k.DATE, k.DATETIME))
_LABELS = frozenset((k.TEXT, k.TOTAL))

Cells = List[Tuple[int, int]]  # (column, kind), left to right


class Merge(NamedTuple):
    first_row: int
    first_column: int
    last_row: int
    last_column: int


class Grid:
    """The rows of a sheet that have content."""

    def __init__(self):
        self.rows = array("I")  # row numbers, ascending
        self._shapes = array("I")  # for each row, its entry in _patterns
        self._patterns: List[bytes] = []  # the distinct rows: (column << 4 | kind) per cell
        self._ids: Dict[bytes, int] = {}
        self.merges: List[Merge] = []  # ranges whose first cell has content, top to bottom; they do not overlap
        self._merge_rows: List[int] = []
        self._decoded: Dict[int, array] = {}  # recently decoded patterns

    def __len__(self) -> int:
        return len(self.rows)

    def add(self, number: int, codes: Sequence[int]) -> None:
        pattern = array("I", codes).tobytes()
        shape = self._ids.get(pattern)
        if shape is None:
            shape = self._ids[pattern] = len(self._patterns)
            self._patterns.append(pattern)
        self.rows.append(number)
        self._shapes.append(shape)

    def codes(self, shape: int) -> array:
        """The pattern's ``column << 4 | kind`` codes, left to right (do not change the array)."""
        codes = self._decoded.get(shape)
        if codes is None:
            if len(self._decoded) >= 256:
                self._decoded.clear()
            codes = self._decoded[shape] = array("I")
            codes.frombytes(self._patterns[shape])
        return codes

    def kind_at(self, index: int, column: int) -> int:
        """The kind of the cell of row ``index`` in ``column``; BLANK (0) when it has none."""
        codes = self.codes(self._shapes[index])
        at = bisect.bisect_left(codes, column << 4)
        return codes[at] & 15 if at < len(codes) and codes[at] >> 4 == column else 0

    def shape(self, index: int) -> int:
        return self._shapes[index]

    def shapes(self, indices: Iterable[int]) -> Counter:
        shapes = self._shapes
        return Counter(shapes[index] for index in indices)

    def pattern(self, shape: int, low: int, high: int) -> Cells:
        return [(code >> 4, code & 15) for code in self.codes(shape) if low <= code >> 4 <= high]

    def cells(self, index: int, low: int, high: int) -> Cells:
        """The content of row ``index`` in columns ``low`` to ``high``."""
        return self.pattern(self._shapes[index], low, high)

    def columns(self) -> Set[int]:
        return {code >> 4 for shape in range(len(self._patterns)) for code in self.codes(shape)}

    def index_of(self, number: int) -> int:
        """The index of row ``number``, -1 when it has no content."""
        index = bisect.bisect_left(self.rows, number)
        return index if index < len(self.rows) and self.rows[index] == number else -1

    def set_merges(self, ranges: Iterable[Tuple[int, int, int, int]], check: Callable[[], None]) -> None:
        """Keep the merged ranges that matter: of more than one cell, with a value, not over an earlier one."""
        kept: List[Merge] = []
        starts: List[int] = []  # first columns of the kept ranges that reach the current row, left to right
        reaching: Dict[int, Merge] = {}  # the same ranges, by first column
        ending: List[Tuple[int, int]] = []  # heap of their (last row, first column)
        for count, merge in enumerate(sorted(Merge(*item) for item in ranges)):
            if count % 256 == 0:
                check()
            if merge[:2] == merge[2:]:
                continue
            index = self.index_of(merge.first_row)
            if index < 0 or not self.kind_at(index, merge.first_column):
                continue
            while ending and ending[0][0] < merge.first_row:
                column = heapq.heappop(ending)[1]
                starts.pop(bisect.bisect_left(starts, column))
                del reaching[column]
            left = bisect.bisect_right(starts, merge.last_column)
            if left and reaching[starts[left - 1]].last_column >= merge.first_column:
                continue  # over an earlier range
            starts.insert(left, merge.first_column)
            reaching[merge.first_column] = merge
            heapq.heappush(ending, (merge.last_row, merge.first_column))
            kept.append(merge)
        self.merges = kept
        self._merge_rows = [merge.first_row for merge in kept]

    def merges_from(self, first_row: int, last_row: int, low: int, high: int) -> List[Merge]:
        """The merged ranges whose first cell is in these rows and columns."""
        start = bisect.bisect_left(self._merge_rows, first_row)
        stop = bisect.bisect_right(self._merge_rows, last_row)
        return [merge for merge in self.merges[start:stop] if low <= merge.first_column <= high]


@dataclass
class TablePlan:
    """One table: rows and columns of the sheet."""

    low: int
    high: int
    title_rows: List[Tuple[int, List[int]]]  # row and columns of each
    header_rows: List[int]
    first_row: int = 0  # of the data; 0 when there is none
    last_row: int = 0
    row_count: int = 0
    sample_rows: List[int] = field(default_factory=list)  # the first data rows
    types: List[str] = field(default_factory=list)  # per column
    header_merges: List[Merge] = field(default_factory=list)
    fills: List[Tuple[Merge, int]] = field(default_factory=list)  # a range, and the family of its value
    families: Dict[int, int] = field(default_factory=dict)  # column -> the family most of its values have
    summary_rows: Set[int] = field(default_factory=set)
    uncached: int = 0

    @property
    def top(self) -> int:
        return self.header_rows[0]

    @property
    def bottom(self) -> int:
        return self.last_row or self.header_rows[-1]


@dataclass
class _Run:
    """Rows without a blank row between them, as indices into the grid, and what their columns hold."""

    rows: array
    columns: Set[int]
    families: Dict[int, int]  # column -> families, the rows of text at the top left out
    starts_with_text: bool
    gap: int  # blank rows after it


class _Block(NamedTuple):
    rows: array
    low: int
    high: int
    titles: List[Tuple[int, int, int]]  # row, and the columns to look for it in


def find_tables(grid: Grid, check: Callable[[], None]) -> List[TablePlan]:
    """The tables of a sheet, in reading order. ``check`` is called often, to stop a long search."""
    if not len(grid):
        return []
    columns = grid.columns()
    finder = _Finder(grid, check)
    rows = array("I", range(len(grid)))
    blocks = finder.blocks(rows, min(columns), max(columns), 0)
    if blocks is None or len(blocks) > _MAX_TABLES:
        low, high = min(columns), max(columns)
        count = finder.count_titles(rows, low, high)
        blocks = [_Block(rows[count:], low, high, [(index, low, high) for index in rows[:count]])]
    return [finder.plan(block) for block in blocks]


class _Finder:
    def __init__(self, grid: Grid, check: Callable[[], None]):
        self.grid, self.check = grid, check

    # ----------------------------------------------------------------------- splitting

    def blocks(self, rows: array, low: int, high: int, nesting: int) -> Optional[List[_Block]]:
        """Split a region at its blank rows, then each part at its blank columns, and so on. None when that
        gives an implausible number of tables."""
        grid = self.grid
        found: List[_Block] = []
        waiting: List[int] = []  # title rows that still have to be given to a table
        runs = self._runs(rows, low, high)
        for position, run in enumerate(runs):
            self.check()
            following = runs[position + 1] if position + 1 < len(runs) else None
            if following is not None and self._is_title(run, low, high) and \
                    grid.rows[following.rows[0]] - grid.rows[run.rows[-1]] <= _MAX_TITLE_GAP + 1:
                waiting.extend(run.rows)
                continue
            titles = self.count_titles(run.rows, low, high)
            body = run.rows[titles:]
            groups = self._column_groups(body, low, high) if nesting < _MAX_NESTING else [(low, high)]
            if len(groups) > _MAX_SIDE_BY_SIDE:
                return None
            if len(groups) == 1:
                parts = [_Block(body, *groups[0], [])]
            else:
                parts = []
                for first, last in groups:
                    inner = self.blocks(self._rows_with_content(body, first, last), first, last, nesting + 1)
                    if inner is None:
                        return None
                    parts += inner
            waiting.extend(run.rows[:titles])
            found += self._with_titles(parts, waiting, low, high)
            waiting = []
            if len(found) > _MAX_TABLES:
                return None
        return found

    def _runs(self, rows: array, low: int, high: int) -> List[_Run]:
        numbers, merges = self.grid.rows, self.grid.merges
        runs: List[_Run] = []
        start = reach = pointer = 0
        for end in range(1, len(rows) + 1):
            if end % 4096 == 0:
                self.check()
            blank = 2
            if end < len(rows):
                above, below = numbers[rows[end - 1]], numbers[rows[end]]
                if below - above == 1:
                    continue
                # A merged range that starts above the gap and reaches into it holds the rows together
                while pointer < len(merges) and merges[pointer].first_row <= above:
                    if merges[pointer].first_column <= high and merges[pointer].last_column >= low:
                        reach = max(reach, merges[pointer].last_row)
                    pointer += 1
                blank = below - max(above, reach) - 1
                if blank <= 0:
                    continue
            runs.append(self._run(rows[start:end], low, high, blank))
            start = end
        joined: List[_Run] = []
        for run in runs:
            if joined and joined[-1].gap == 1 and self._continues(joined[-1], run):
                above_run = joined[-1]
                above_run.rows.extend(run.rows)
                above_run.columns |= run.columns
                for column, families in self._families(run.rows, low, high).items():
                    above_run.families[column] = above_run.families.get(column, 0) | families
                above_run.gap = run.gap
            else:
                joined.append(run)
        return joined

    def _run(self, rows: array, low: int, high: int, gap: int) -> _Run:
        leading = 0
        while leading < min(len(rows), 4) and \
                all(kind in _LABELS for _, kind in self.grid.cells(rows[leading], low, high)):
            leading += 1
        families = self._families(rows[leading:], low, high)
        columns = {column for index in rows[:leading] for column, _ in self.grid.cells(index, low, high)}
        return _Run(rows, columns | set(families), families, leading > 0, gap)

    def _families(self, rows: Sequence[int], low: int, high: int) -> Dict[int, int]:
        families: Dict[int, int] = {}
        for shape in self.grid.shapes(rows):
            for column, kind in self.grid.pattern(shape, low, high):
                families[column] = families.get(column, 0) | FAMILY[kind]
        return families

    def _continues(self, above: _Run, below: _Run) -> bool:
        """Whether the rows after one blank row carry on the table above it."""
        if not above.families:  # only text so far: it may be the header of what follows
            if below.starts_with_text and any(families & ~_TEXT for families in below.families.values()):
                return False  # which has a header of its own
            if len(above.columns) >= 2 and above.columns <= below.columns:
                return True
        if not below.columns <= above.columns or (len(below.columns) < 2 <= len(above.columns)):
            return False
        first = {column: FAMILY[kind] for column, kind in
                 self.grid.cells(below.rows[0], min(above.columns), max(above.columns))}
        for found in (first, below.families):
            for column, families in found.items():
                expected = above.families.get(column, 0)
                if families and expected and not families & expected:
                    return False
        return True

    def _column_groups(self, rows: array, low: int, high: int) -> List[Tuple[int, int]]:
        """The columns in use, split at the blank ones."""
        used = {code >> 4 for shape in self.grid.shapes(rows) for code in self.grid.codes(shape)}
        spans = [(column, column) for column in used if low <= column <= high]
        first, last = self.grid.rows[rows[0]], self.grid.rows[rows[-1]]
        spans += [(merge.first_column, min(merge.last_column, high))
                  for merge in self.grid.merges_from(first, last, low, high)]
        groups: List[Tuple[int, int]] = []
        for left, right in sorted(spans):
            if groups and left <= groups[-1][1] + 1:
                groups[-1] = (groups[-1][0], max(groups[-1][1], right))
            else:
                groups.append((left, right))
        # Merged cells hold columns together, but a table ends at its last column with content of its own: a
        # title merged across empty columns does not widen it
        own = sorted(column for column in used if low <= column <= high)
        trimmed = []
        for left, right in groups:
            inside = own[bisect.bisect_left(own, left):bisect.bisect_right(own, right)]
            trimmed.append((inside[0], inside[-1]) if inside else (left, right))
        return trimmed

    def _rows_with_content(self, rows: array, low: int, high: int) -> array:
        known: Dict[int, bool] = {}
        kept = array("I")
        for index in rows:
            shape = self.grid.shape(index)
            if shape not in known:
                known[shape] = any(low <= code >> 4 <= high for code in self.grid.codes(shape))
            if known[shape]:
                kept.append(index)
        self.check()
        return kept

    # ----------------------------------------------------------------------- titles

    def _is_title(self, run: _Run, low: int, high: int) -> bool:
        """Whether a whole run of rows is a title: up to three rows (any number when merged) of one text."""
        if len(run.rows) > _MAX_TITLE_ROWS:
            return False
        for index in run.rows:
            cells = self.grid.cells(index, low, high)
            if len(cells) != 1 or cells[0][1] not in _HEADER_KINDS:
                return False
            if len(run.rows) > 3 and self._wide_merge(index, cells[0][0]) is None:
                return False
        return True

    def _wide_merge(self, index: int, column: int) -> Optional[Merge]:
        """The range merged across columns that starts at this cell."""
        row = self.grid.rows[index]
        for merge in self.grid.merges_from(row, row, column, column):
            if merge.last_column > merge.first_column:
                return merge
        return None

    def count_titles(self, rows: Sequence[int], low: int, high: int) -> int:
        """How many rows at the top are titles: those above the first row that can be a header."""
        for position in range(1, min(len(rows), _MAX_TITLE_ROWS + 1)):
            header = self.grid.cells(rows[position], low, high)
            if not self._can_be_title(rows[position - 1], low, high):
                return 0
            if len(header) >= 2 and _header_like(header):
                above = rows[:position]
                return position if all(self._is_title_above(index, rows[position], low, high) for index in above) else 0
        return 0

    def _can_be_title(self, index: int, low: int, high: int) -> bool:
        cells = self.grid.cells(index, low, high)
        return 1 <= len(cells) <= 2 and all(kind in _HEADER_KINDS for _, kind in cells)

    def _is_title_above(self, index: int, header: int, low: int, high: int) -> bool:
        cells = self.grid.cells(index, low, high)
        columns = [column for column, _ in self.grid.cells(header, low, high)]
        if len(cells) == 1:
            merge = self._wide_merge(index, cells[0][0])
            # A merged cell over a few columns in the middle is the label of those columns
            return merge is None or merge.first_column <= columns[0] or \
                2 * sum(merge.first_column <= column <= merge.last_column for column in columns) >= len(columns)
        return len(columns) >= 4 and not self._ties_header([index], header, low, high)

    def _with_titles(self, blocks: List[_Block], titles: List[int], low: int, high: int) -> List[_Block]:
        """Give title rows to the tables below them: those they reach over, else the first one."""
        if not titles or not blocks:
            return blocks
        highest = [block for block in blocks if not any(
            other.rows[0] < block.rows[0] and other.low <= block.high and block.low <= other.high
            for other in blocks)]
        for index in titles:
            column = self.grid.cells(index, low, high)[0][0]
            merge = self._wide_merge(index, column)
            right = merge.last_column if merge else column
            for block in [block for block in highest if block.low <= right and column <= block.high] or blocks[:1]:
                block.titles.append((index, low, high))
        return blocks

    # ----------------------------------------------------------------------- the header

    def _ties_header(self, above: Sequence[int], below: int, low: int, high: int) -> bool:
        """Whether row ``below`` is one more row of the header rows ``above`` it."""
        grid = self.grid
        last, row = grid.rows[above[-1]], grid.rows[below]
        if row != last + 1:
            return False
        cells = grid.cells(below, low, high)
        merges = grid.merges_from(grid.rows[above[0]], last, low, high)
        tall = any(merge.last_row >= row and merge.last_row - merge.first_row < _MAX_HEADER_ROWS for merge in merges)
        labels = [merge for merge in merges if merge.last_row == last and merge.last_column > merge.first_column
                  and sum(merge.first_column <= column <= merge.last_column for column, _ in cells) >= 2]
        if tall and labels:
            return True
        if not _header_like(cells):
            return False
        if tall:
            return True
        if not labels:
            return False
        # Under merged labels only: a cell below a plain header cell would be data
        named = {column for column, _ in grid.cells(above[-1], low, high)}
        return all(column not in named or any(merge.first_column <= column <= merge.last_column for merge in labels)
                   for column, _ in cells)

    # ----------------------------------------------------------------------- one table

    def plan(self, block: _Block) -> TablePlan:
        self.check()
        grid, (rows, low, high, titles) = self.grid, block
        band = 1
        while band < min(len(rows), _MAX_HEADER_ROWS) and self._ties_header(rows[:band], rows[band], low, high):
            band += 1
        header, data = rows[:band], rows[band:]
        plan = TablePlan(low, high,
                         [(grid.rows[index], [column for column, _ in grid.cells(index, left, right)])
                          for index, left, right in titles],
                         [grid.rows[index] for index in header])
        plan.header_merges = grid.merges_from(plan.header_rows[0], plan.header_rows[-1], low, high)
        plan.row_count = len(data)
        if len(data):
            plan.first_row, plan.last_row = grid.rows[data[0]], grid.rows[data[-1]]
            plan.sample_rows = [grid.rows[index] for index in data[:3]]
        merges = grid.merges_from(plan.first_row, plan.last_row, low, high) if len(data) else []
        plan.summary_rows = self._summary_rows(plan, merges, len(data))
        counts: Counter = Counter()  # (column << 4 | kind) -> cells, summary rows left out
        for shape, count in grid.shapes(index for index in data if grid.rows[index] not in plan.summary_rows).items():
            for code in grid.codes(shape):
                counts[code] += count
        self._columns(plan, counts, merges)
        for shape, count in grid.shapes(rows).items():
            plan.uncached += count * sum(kind == k.UNCACHED for _, kind in grid.pattern(shape, low, high))
        return plan

    def _summary_rows(self, plan: TablePlan, merges: List[Merge], row_count: int) -> Set[int]:
        grid, width = self.grid, plan.high - plan.low + 1
        wide = [merge for merge in merges if merge.last_column > merge.first_column]
        shapes = Counter((merge.first_column, merge.last_column) for merge in wide)
        # Columns merged in the header too, or in most rows, are one column to the reader
        paired = {(merge.first_column, merge.last_column) for merge in plan.header_merges
                  if merge.last_row >= plan.header_rows[-1]}
        paired |= {shape for shape, count in shapes.items() if count > 2 and 2 * count > row_count}
        found = set()
        rows: Dict[int, Cells] = {}
        for count, merge in enumerate(wide):
            if count % 256 == 0:
                self.check()
            if (merge.first_column, merge.last_column) in paired:
                continue
            if merge.first_row not in rows:
                if len(rows) >= 64:
                    rows.clear()
                rows[merge.first_row] = grid.cells(grid.index_of(merge.first_row), plan.low, plan.high)
            cells = rows[merge.first_row]
            label = next(kind for column, kind in cells if column == merge.first_column)
            others = [(column, kind) for column, kind in cells
                      if not merge.first_column <= column <= merge.last_column]
            if label not in _LABELS:
                continue
            if others:
                covers = min(merge.last_column, plan.high) - merge.first_column + 1
                if others[0][0] < merge.first_column or any(kind in _LABELS for _, kind in others):
                    continue
                if label != k.TOTAL and (2 * covers < width or merge.last_row > merge.first_row):
                    continue
            found.add(merge.first_row)
        return found

    def _columns(self, plan: TablePlan, counts: Counter, merges: List[Merge]) -> None:
        """The type of every column, and the columns each merged range fills."""
        families: Dict[int, Counter] = {}
        kinds: Dict[int, Set[int]] = {}
        for code, count in counts.items():
            column, kind = code >> 4, code & 15
            if FAMILY[kind]:
                families.setdefault(column, Counter())[FAMILY[kind]] += count
                kinds.setdefault(column, set()).add(kind)
        main = plan.families = {column: counter.most_common(1)[0][0] for column, counter in families.items()}
        # A merged value counts towards the type of the columns it fills. Ranges are a few numbers: count the
        # columns each kind of value covers with a running sum instead of listing them range by range.
        width = plan.high - plan.low + 1
        starts: Dict[int, List[int]] = {}
        for count, merge in enumerate(merges):
            if count % 256 == 0:
                self.check()
            kind = self.grid.kind_at(self.grid.index_of(merge.first_row), merge.first_column)
            if kind == k.UNCACHED:
                continue
            plan.fills.append((merge, FAMILY[kind]))
            if FAMILY[kind] and merge.first_row not in plan.summary_rows:
                marks = starts.setdefault(kind, [0] * (width + 1))
                marks[merge.first_column - plan.low] += 1
                marks[min(merge.last_column, plan.high) - plan.low + 1] -= 1
        for kind, marks in starts.items():
            self.check()
            covered, family = 0, FAMILY[kind]
            for offset in range(width):
                covered += marks[offset]
                column = plan.low + offset
                if covered and main.get(column, family) == family:
                    kinds.setdefault(column, set()).add(kind)
        plan.types = [_type_of(kinds.get(column, set())) for column in range(plan.low, plan.high + 1)]


def _header_like(cells: Cells) -> bool:
    return all(kind in _HEADER_KINDS for _, kind in cells) and any(kind in _LABELS for _, kind in cells)


_TYPES = [({k.TEXT, k.TOTAL}, "text"), ({k.INTEGER, k.YEAR}, "integer"), ({k.INTEGER, k.YEAR, k.FLOAT}, "float"),
          ({k.BOOLEAN}, "boolean"), ({k.DATE}, "date"), ({k.DATE, k.DATETIME}, "datetime"), ({k.TIME}, "time"),
          ({k.DURATION}, "duration")]


def _type_of(kinds: Set[int]) -> str:
    if not kinds:
        return "unknown"
    return next((name for members, name in _TYPES if kinds <= members), "mixed")
