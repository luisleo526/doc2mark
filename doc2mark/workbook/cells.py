"""What a stored cell means: its kind (for the first scan) and its value."""

from __future__ import annotations

import datetime
import math
import re
from typing import Dict, Optional, Union

from openpyxl.styles.numbers import BUILTIN_FORMATS, is_timedelta_format
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel, from_ISO8601

from doc2mark.workbook.model import CellError, CellValue, InvalidWorkbookError
from doc2mark.workbook.package import Package, SharedStrings, unescape

# Kinds. BLANK is 0: a blank cell is not content.
BLANK, TEXT, TOTAL, INTEGER, YEAR, FLOAT, BOOLEAN, DATE, DATETIME, TIME, DURATION, ERROR, UNCACHED = range(13)
# TOTAL is a text such as "Total" or "合計"; YEAR an integer from 1900 to 2100 (it may be a column header);
# UNCACHED a formula without a stored value.

_TOTAL_WORDS = frozenset("""total totals subtotal sub-total grandtotal sum
合計 合计 總計 总计 小計 小计 總和 总和 共計 共计 總額 总额""".split())
_SPACES = re.compile(r"\s+")


def text_kind(text: str) -> int:
    """BLANK, TEXT or TOTAL."""
    if len(text) <= 24:
        if not text or text.isspace():
            return BLANK
        if _SPACES.sub("", text).strip(":：").casefold() in _TOTAL_WORDS:
            return TOTAL
        return TEXT
    return TEXT if not text.isspace() else BLANK


def is_year(number: int) -> bool:
    return 1900 <= number <= 2100


def value_kind(value: CellValue) -> int:
    """The kind of a Python value."""
    if value is None:
        return BLANK
    if isinstance(value, str):
        return text_kind(value)
    if isinstance(value, bool):
        return BOOLEAN
    if isinstance(value, int):
        return YEAR if is_year(value) else INTEGER
    if isinstance(value, float):
        return FLOAT
    if isinstance(value, datetime.datetime):
        return DATETIME
    if isinstance(value, datetime.date):
        return DATE
    if isinstance(value, datetime.time):
        return TIME
    if isinstance(value, datetime.timedelta):
        return DURATION
    return ERROR


_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)


def to_number(text: str) -> Union[int, float, None]:
    """The number a ``<v>`` holds at full precision, or None when it is not one."""
    text = text.strip()
    if _NUMBER.fullmatch(text) is None:
        return None
    if len(text) <= 20 and "." not in text and "e" not in text and "E" not in text:
        return int(text)
    number = float(text)
    return number if math.isfinite(number) else None


# --------------------------------------------------------------------------- number formats

_NOT_TOKENS = re.compile(r'"[^"]*"|\\.|_.|\*.|\[(?!h+\]|m+\]|s+\])[^\]]*\]', re.IGNORECASE)


def temporal_kind(number_format: Optional[str]) -> int:
    """DATE, DATETIME, TIME or DURATION for a date or time format, else BLANK."""
    if not number_format or number_format == "General":
        return BLANK
    section = _NOT_TOKENS.sub("", number_format.split(";")[0]).lower()
    if is_timedelta_format(section):
        return DURATION
    day = "y" in section or "d" in section
    clock = "h" in section or "s" in section
    if "m" in section and not clock:
        day = True  # months; minutes always come with hours or seconds
    if day and clock:
        return DATETIME
    return DATE if day else TIME if clock else BLANK


# Built-in formats that depend on the language of the Excel that wrote the file (ECMA-376 18.8.30: Chinese,
# Japanese and Korean dates and times); the file does not spell them out. The Traditional Chinese ones stand for
# them all: what matters here is which are dates and which are times.
_EAST_ASIAN_FORMATS = {
    27: "[$-404]e/m/d", 28: '[$-404]e"年"m"月"d"日"', 29: '[$-404]e"年"m"月"d"日"', 30: "m/d/yy",
    31: 'yyyy"年"m"月"d"日"', 32: 'hh"時"mm"分"', 33: 'hh"時"mm"分"ss"秒"', 34: '上午/下午hh"時"mm"分"',
    35: '上午/下午hh"時"mm"分"ss"秒"', 36: "[$-404]e/m/d", 50: "[$-404]e/m/d", 51: '[$-404]e"年"m"月"d"日"',
    52: '上午/下午hh"時"mm"分"', 53: '上午/下午hh"時"mm"分"ss"秒"', 54: '[$-404]e"年"m"月"d"日"',
    55: '上午/下午hh"時"mm"分"', 56: '上午/下午hh"時"mm"分"ss"秒"', 57: "[$-404]e/m/d", 58: '[$-404]e"年"m"月"d"日"',
}
_MAX_STYLES = 100_000  # Excel allows 64,000 cell formats


class Styles:
    """The number formats of a workbook's cell styles."""

    def __init__(self):
        self.formats: Dict[str, str] = {}  # style number, as written in the cell -> format
        self.temporal: Dict[str, int] = {}  # the styles that show a date or a time -> kind

    def load(self, package: Package, part: str) -> None:
        custom: Dict[str, str] = {}
        path, count = [], 0

        def start(tag, attributes):
            nonlocal count
            path.append(tag)
            if tag == "numFmt" and "dxf" not in path:
                if len(custom) >= _MAX_STYLES:
                    raise InvalidWorkbookError(f"{part}: more than {_MAX_STYLES:,} number formats")
                custom[attributes.get("numFmtId", "")] = attributes.get("formatCode", "")
            elif tag == "xf" and path[-2:-1] == ["cellXfs"]:
                if count >= _MAX_STYLES:
                    raise InvalidWorkbookError(f"{part}: more than {_MAX_STYLES:,} cell styles")
                number = attributes.get("numFmtId", "0")
                code = custom.get(number)
                if code is None and number.isdecimal() and len(number) < 6:
                    code = BUILTIN_FORMATS.get(int(number)) or _EAST_ASIAN_FORMATS.get(int(number))
                code = code or "General"
                self.formats[str(count)] = code
                kind = temporal_kind(code)
                if kind:
                    self.temporal[str(count)] = kind
                count += 1

        package.walk(part, start, lambda _tag, _text: path.pop())


# --------------------------------------------------------------------------- cells


class CellReader:
    """Reads the stored cells of one workbook: ``t`` (type), ``s`` (style) and ``<v>`` text."""

    def __init__(self, strings: SharedStrings, styles: Styles, date1904: bool,
                 pictures: Optional[Dict[str, str]] = None):
        self.strings, self.styles = strings, styles
        self.pictures = pictures or {}  # value-metadata index -> picture part, for pictures placed in cells
        self._temporal = styles.temporal
        self._epoch = CALENDAR_MAC_1904 if date1904 else CALENDAR_WINDOWS_1900
        self._dates: Dict[tuple, CellValue] = {}

    def value(self, ctype: Optional[str], style: Optional[str], text: Optional[str]) -> CellValue:
        """The cell's value; None for a blank one."""
        if text is None:
            return None
        if ctype == "s":
            if not text:
                return None
            index = int(text)
            if index < 0:
                raise IndexError("shared string index out of range")
            return self.strings[index] if self.strings.kinds[index] else None
        if ctype is None or ctype == "n":
            if style in self._temporal:
                return self._date(style, text)
            if text.isdecimal() and len(text) <= 20:
                return int(text)
            return self._number(text)
        if ctype == "str" or ctype == "inlineStr":
            return None if not text or text.isspace() else unescape(text)
        text = text.strip()
        if not text:
            return None
        if ctype == "b":
            return text in ("1", "true")
        if ctype == "e":
            return CellError(text)
        if ctype.startswith("vm"):  # an error value; Excel's stand-in for a picture placed in the cell
            return None if ctype[2:] in self.pictures else CellError(text)
        if ctype == "d":
            try:
                return from_ISO8601(text)
            except ValueError:
                return text
        raise InvalidWorkbookError(f"a cell has the unknown type {ctype!r}")

    def kind(self, ctype: Optional[str], style: Optional[str], text: Optional[str], formula: Optional[str]) -> int:
        """The kind of the cell, BLANK (0) when it holds nothing."""
        if text:
            if ctype == "s":
                index = int(text)
                if index < 0:
                    raise IndexError("shared string index out of range")
                kind = self.strings.kinds[index]
            elif (ctype is None or ctype == "n") and style not in self._temporal and text.isdecimal():
                kind = YEAR if len(text) == 4 and "1900" <= text <= "2100" else INTEGER
            elif ctype == "str" or ctype == "inlineStr":
                return text_kind(text)
            else:
                kind = value_kind(self.value(ctype, style, text))
            if kind:
                return kind
        # An empty <v> is a blank result only when the formula's result is a string
        return UNCACHED if formula is not None and not (ctype == "str" and text is not None) else BLANK

    def _number(self, text: str) -> CellValue:
        number = to_number(text)
        if number is None:
            return text if text.strip() else None
        return number

    def _date(self, style: str, text: str) -> CellValue:
        key = (style, text)
        if key in self._dates:
            return self._dates[key]
        number = to_number(text)
        if number is None:
            value = text if text.strip() else None
        else:
            value = self._from_serial(number, self._temporal[style])
        if len(self._dates) >= 50_000:
            self._dates.clear()
        self._dates[key] = value
        return value

    def _from_serial(self, number: Union[int, float], kind: int) -> CellValue:
        """The date or time of a serial number, or the number itself where no calendar has it."""
        try:
            if kind == DURATION:
                return from_excel(number, self._epoch, timedelta=True)
            if number < 0 or (number < 1 and kind != TIME):
                return number
            value = from_excel(number, self._epoch)
        except (ValueError, OverflowError):
            return number
        if kind == DATE and isinstance(value, datetime.datetime) and value.time() == datetime.time():
            return value.date()
        return value
