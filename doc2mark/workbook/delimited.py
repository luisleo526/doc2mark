"""CSV and TSV files: the same tables as a worksheet, from text."""

from __future__ import annotations

import codecs
import csv
import datetime
import io
import re
import threading
from typing import Callable, Iterator, List, Optional, Tuple

from doc2mark.workbook import cells as k
from doc2mark.workbook.model import CellError, InvalidWorkbookError, WorkbookLimitError, WorkbookLimits
from doc2mark.workbook.package import Clock

_MAX_LINE = 4 << 20  # characters
_SAMPLE = 64 << 10
_ERRORS = frozenset(("#N/A", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!",
                     "#GETTING_DATA"))
_INTEGER = re.compile(r"-?(?:0|[1-9][0-9]{0,17})", re.ASCII)
_FLOAT = re.compile(r"-?(?:0|[1-9][0-9]*)\.[0-9]+", re.ASCII)
_DATE = re.compile(r"([0-9]{4})([-/])([0-9]{1,2})\2([0-9]{1,2})"
                   r"(?:[ T]([0-9]{1,2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{1,6}))?)?)?", re.ASCII)
_ENCODINGS = {"big5": "cp950", "gb2312": "gb18030", "gbk": "gb18030", "shift_jis": "cp932", "euc-kr": "cp949",
              "iso-8859-1": "cp1252", "ascii": "utf-8", "windows-1252": "cp1252"}


def text_kind(text: str) -> int:
    """The kind of value a CSV field spells: only spellings that convert back to the same text count as
    numbers, so a code such as ``007`` stays text."""
    if not text or text.isspace():
        return k.BLANK
    first = text[0]
    if first.isdigit() or first == "-":
        if _INTEGER.fullmatch(text):
            return k.YEAR if len(text) == 4 and k.is_year(int(text)) else k.INTEGER
        if len(text) <= 18 and _FLOAT.fullmatch(text):
            return k.FLOAT
        if _DATE.fullmatch(text) and _date(text) is not None:
            return k.DATETIME if " " in text or "T" in text else k.DATE
    elif first == "#" and text in _ERRORS:
        return k.ERROR
    elif text.lower() in ("true", "false"):
        return k.BOOLEAN
    return k.text_kind(text)


def _date(text: str):
    match = _DATE.fullmatch(text)
    year, _, month, day, hour, minute, second, fraction = match.groups()
    try:
        if hour is None:
            return datetime.date(int(year), int(month), int(day))
        return datetime.datetime(int(year), int(month), int(day), int(hour), int(minute), int(second or 0),
                                 int((fraction or "0").ljust(6, "0")))
    except ValueError:
        return None


def caster(column_type: str) -> Optional[Callable[[str], object]]:
    """How the text of a column of that type becomes a value; None for text."""
    def safe(convert):
        def cast(text):
            if text in _ERRORS:
                return CellError(text)
            try:
                return convert(text)
            except (ValueError, AttributeError):
                return text  # a summary row's label in a number column stays text
        return cast

    if column_type == "integer":
        return safe(int)
    if column_type == "float":
        return safe(lambda text: int(text) if _INTEGER.fullmatch(text) else float(text))
    if column_type in ("date", "datetime"):
        def as_date(text):
            value = _date(text)
            if value is None:
                raise ValueError(text)
            if column_type == "datetime" and not isinstance(value, datetime.datetime):
                return datetime.datetime(value.year, value.month, value.day)
            return value
        return safe(as_date)
    if column_type == "boolean":
        return safe(lambda text: {"true": True, "false": False}[text.lower()] if text.lower() in ("true", "false")
                    else text)
    return None


class _View(io.RawIOBase):
    """A reading position of its own in a stream that other readers share."""

    def __init__(self, stream, lock: threading.Lock, start: int):
        super().__init__()
        self._stream, self._lock, self._at = stream, lock, start

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        with self._lock:
            self._stream.seek(self._at)
            data = self._stream.read(len(buffer))
        buffer[:len(data)] = data
        self._at += len(data)
        return len(data)


class Delimited:
    """A CSV or TSV file. Its rows are read again for each pass, from the caller's stream or file."""

    def __init__(self, stream, tab: bool, limits: WorkbookLimits, clock: Clock):
        self._stream, self._limits, self._lock = stream, limits, threading.Lock()
        size = stream.seek(0, 2)
        if size > limits.max_total_bytes:
            raise WorkbookLimitError("max_total_bytes", limits.max_total_bytes, f"{size:,} bytes")
        self._start, self.encoding = self._find_encoding(clock)
        with self._text() as text:
            sample = text.read(_SAMPLE).replace("\0", "")
        self._skip = 0
        first = sample.split("\n", 1)[0].strip()
        if not tab and re.fullmatch(r"sep=.", first):  # a line Excel writes to name the delimiter
            self.delimiter, self._skip = first[4], 1
        else:
            self.delimiter = "\t" if tab else self._find_delimiter(sample)
        self._quoting = csv.QUOTE_NONE if tab else csv.QUOTE_MINIMAL

    def _find_encoding(self, clock: Clock) -> Tuple[int, str]:
        """Where the text starts (after a byte order mark), and its encoding."""
        stream = self._stream
        with self._lock:
            stream.seek(0)
            head = stream.read(4)
        for mark, name in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                           (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
            if head.startswith(mark):
                return (len(mark) if name == "utf-8" else 0), name
        with self._lock:
            stream.seek(0)
            start = stream.read(4096)
        if start.count(0) * 4 > len(start):  # UTF-16 without a byte order mark: every other byte is zero
            return 0, "utf-16-le" if start[1::2].count(0) > start[0::2].count(0) else "utf-16-be"
        decoder = codecs.getincrementaldecoder("utf-8")()
        view = _View(stream, self._lock, 0)
        sample = b""
        while True:
            clock.check()
            chunk = view.read(1 << 20)
            if not sample:
                sample = chunk[:_SAMPLE]
            try:
                decoder.decode(chunk, final=not chunk)
            except UnicodeDecodeError as error:
                window = chunk[max(0, error.start - _SAMPLE // 2):error.start + _SAMPLE // 2]
                if error.start > _SAMPLE // 2 and b"\n" in window:  # start at a line, not inside a character
                    window = window[window.index(b"\n") + 1:]
                return 0, self._guess(window or sample)
            if not chunk:
                return 0, "utf-8"

    @staticmethod
    def _guess(sample: bytes) -> str:
        import chardet

        found = (chardet.detect(sample).get("encoding") or "").lower()
        for name in (_ENCODINGS.get(found, found), "cp950", "gb18030", "cp932", "cp1252"):
            if not name:
                continue
            try:  # not final: the sample may end inside a character
                codecs.getincrementaldecoder(name)().decode(sample, final=False)
                return name
            except (UnicodeDecodeError, LookupError):
                continue
        return "cp1252"

    def _text(self) -> io.TextIOWrapper:
        raw = io.BufferedReader(_View(self._stream, self._lock, self._start), 1 << 16)
        return io.TextIOWrapper(raw, encoding=self.encoding, errors="replace", newline="")

    def _find_delimiter(self, sample: str) -> str:
        lines = [line for line in sample.splitlines()[:50] if line.strip()][:-1] or sample.splitlines()[:1]
        best, score = ",", (0, 0)
        for candidate in (",", ";", "\t", "|"):
            widths = [len(row) for row in csv.reader(lines, delimiter=candidate) if row]
            if not widths:
                continue
            common = max(set(widths), key=widths.count)
            found = (widths.count(common) if common > 1 else 0, common)
            if found > score:
                best, score = candidate, found
        return best

    def rows(self, clock: Clock) -> Iterator[Tuple[int, bool, List[int], List[str], None]]:
        """``(row number, False, columns, texts, None)`` of every row with content."""
        limit = self._limits.max_value_bytes
        long_text = limit // 4
        text = self._text()
        try:
            reader = csv.reader(self._lines(text, clock), delimiter=self.delimiter, quoting=self._quoting)
            number = 0
            while True:
                try:
                    fields = next(reader)
                except StopIteration:
                    return
                except csv.Error as error:
                    if "field larger" in str(error):
                        raise WorkbookLimitError("max_value_bytes", min(limit, csv.field_size_limit())) from error
                    raise InvalidWorkbookError(f"line {reader.line_num}: {error}") from error
                number += 1
                if number <= self._skip:
                    continue
                if len(fields) > self._limits.max_columns:
                    raise WorkbookLimitError("max_columns", self._limits.max_columns, f"row {number - self._skip}")
                columns, values = [], []
                for column, field in enumerate(fields, 1):
                    if field and not field.isspace():
                        if len(field) > long_text and len(field.encode("utf-8", "replace")) > limit:
                            raise WorkbookLimitError("max_value_bytes", limit)
                        columns.append(column)
                        values.append(field)
                if columns:
                    yield number - self._skip, False, columns, values, None
        finally:
            text.close()

    @staticmethod
    def _lines(text: io.TextIOWrapper, clock: Clock) -> Iterator[str]:
        count = 0
        while True:
            line = text.readline(_MAX_LINE)
            if not line:
                return
            if len(line) == _MAX_LINE and not line.endswith(("\n", "\r")):
                raise InvalidWorkbookError(f"a line is longer than {_MAX_LINE:,} characters")
            count += 1
            if count % 1024 == 0:
                clock.check()
            yield line.replace("\0", "") if "\0" in line else line  # Python 3.10's csv refuses NUL

