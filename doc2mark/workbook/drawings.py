"""Pictures and charts of a sheet."""

from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

from openpyxl.utils import get_column_letter

from doc2mark.utils.image_utils import FORMAT_TO_MIME, detect_image_format
from doc2mark.workbook.cells import to_number
from doc2mark.workbook.model import ChartSeries, SheetChart, SheetImage, WorkbookError
from doc2mark.workbook.package import MAX_COLUMN, MAX_ROW, Package

_ANCHORS = ("twoCellAnchor", "oneCellAnchor", "absoluteAnchor")
_HEAD = 512  # bytes of a picture that tell its format
_MAX_POINTS = 5_000  # cached values kept per series
_MAX_SERIES = 255  # Excel's own limit


def image_mime_type(head: bytes) -> str:
    """The MIME type of a picture, from its first bytes."""
    known = FORMAT_TO_MIME.get(detect_image_format(head))
    if known:
        return known
    return "image/svg+xml" if b"<svg" in head else "application/octet-stream"


def read_drawing(package: Package, part: str, sheet: str, read_media: Callable[[str], bytes]
                 ) -> Tuple[List[SheetImage], List[SheetChart]]:
    """The pictures and charts of a drawing part, in the order they are stored."""
    rels = package.relationships(part)
    images: List[SheetImage] = []
    charts: List[SheetChart] = []
    path: List[str] = []
    corners: Dict[str, Dict[str, str]] = {}
    description: List[Optional[str]] = [None]
    fallback = [0]  # inside mc:Fallback, which repeats what mc:Choice shows

    def start(tag, attributes):
        path.append(tag)
        if tag in _ANCHORS:
            corners.clear()
        elif tag == "Fallback":
            fallback[0] += 1
        elif fallback[0]:
            return
        elif tag == "pic":
            description[0] = None
        elif tag == "cNvPr" and "pic" in path:
            description[0] = attributes.get("descr") or None
        elif tag == "blip" and "pic" in path:
            rel = rels.get(attributes.get("r:embed", ""))
            if rel is not None and not rel.external and rel.target in package and rel.kind == "image":
                images.append(_image(package, rel.target, sheet, _corner(corners, "from"), _corner(corners, "to"),
                                     description[0], read_media))
        elif tag == "chart" and "graphicFrame" in path:
            rel = rels.get(attributes.get("r:id", ""))
            if rel is not None and not rel.external and rel.target in package:
                charts.append(_chart(package, rel.target, sheet, corners))

    def end(tag, text):
        path.pop()
        if tag == "Fallback":
            fallback[0] -= 1
        elif tag in ("col", "row") and path and path[-1] in ("from", "to"):
            corners.setdefault(path[-1], {})[tag] = text.strip()

    package.walk(part, start, end)
    return images, charts


def _corner(corners: Dict[str, Dict[str, str]], name: str) -> Optional[str]:
    """The cell of an anchor's corner, None when it has none or a nonsensical one."""
    corner = corners.get(name, {})
    row, column = corner.get("row", ""), corner.get("col", "")
    if not (row.isdecimal() and column.isdecimal() and len(row) < 8 and len(column) < 6):
        return None
    if int(row) >= MAX_ROW or int(column) >= MAX_COLUMN:
        return None
    return f"{get_column_letter(int(column) + 1)}{int(row) + 1}"


def _image(package: Package, part: str, sheet: str, first: Optional[str], last: Optional[str],
           description: Optional[str], read_media: Callable[[str], bytes]) -> SheetImage:
    try:
        with package.open(part) as stream:
            mime_type = image_mime_type(stream.read(_HEAD))
    except (WorkbookError, OSError, ValueError, EOFError):  # a damaged picture does not make the data unreadable
        mime_type = "application/octet-stream"
    return SheetImage(sheet, first, last, mime_type, package.size(part), description, lambda: read_media(part))


# --------------------------------------------------------------------------- charts


def _chart(package: Package, part: str, sheet: str, corners: Dict[str, Dict[str, str]]) -> SheetChart:
    """The chart of a chart part (``c:chartSpace``; ``cx:chartSpace`` charts give their type and title)."""
    path: List[str] = []
    types: List[str] = []
    title: List[str] = []
    series: List[dict] = []

    def start(tag, attributes):
        path.append(tag)
        if tag == "ser" and path[-2].endswith("Chart") and len(series) < _MAX_SERIES:
            series.append({})
            kind = path[-2][:-5].lower()
            if kind not in types:
                types.append(kind)
        elif tag == "series" and "layoutId" in attributes:  # cx:
            if attributes["layoutId"] not in types:
                types.append(attributes["layoutId"])
        elif tag == "pt" and "ser" in path:
            index = attributes.get("idx", "")
            if series:
                series[-1]["point"] = int(index) if index.isdecimal() and len(index) < 6 else None
        elif tag.endswith("Chart") and path[-2:-1] == ["plotArea"]:
            kind = tag[:-5].lower()
            if kind not in types:
                types.append(kind)

    def end(tag, text):
        path.pop()
        if "title" in path and "plotArea" not in path and "legend" not in path:
            if tag in ("t", "v"):
                title.append(text)
            elif tag == "p":
                title.append(" ")
        elif "ser" in path and series:
            _series_value(series[-1], path[path.index("ser") + 1:], tag, text)

    package.walk(part, start, end)
    return SheetChart(sheet, "+".join(types) or "unknown", " ".join("".join(title).split()) or None,
                      _corner(corners, "from"), _corner(corners, "to"), tuple(_series(item) for item in series))


_ROLES = {"tx": "name", "cat": "categories", "xVal": "categories", "val": "values", "yVal": "values"}


def _series_value(series: dict, path: List[str], tag: str, text: str) -> None:
    """One ``<f>`` (a range) or ``<v>`` (a cached value) of a series."""
    role = _ROLES.get(path[0]) if path else None
    if role is None or (tag == "v" and path.count("lvl") and series.get(role + "_lvl_done")):
        return
    if tag == "f":
        series.setdefault(role + "_range", text.strip())
    elif tag == "v":
        if "pt" in path:
            point = series.get("point")
            if point is not None and point < _MAX_POINTS:
                series.setdefault(role, {}).setdefault(point, text)
        else:  # a literal name
            series.setdefault(role, {}).setdefault(0, text)


def _series(found: dict) -> ChartSeries:
    def points(role: str) -> tuple:
        cached = found.get(role, {})
        return tuple(_point(cached.get(index)) for index in range(max(cached) + 1)) if cached else ()

    name = found.get("name", {}).get(0)
    return ChartSeries(name=name or None, categories_range=found.get("categories_range"),
                       values_range=found.get("values_range"), categories=points("categories"),
                       values=points("values"), name_range=found.get("name_range"))


def _point(text: Optional[str]):
    if text is None:
        return None
    number = to_number(text)
    return text if number is None else number
