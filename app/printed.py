"""
Where each bar of a scan stands on its page, to show the print beside what was read from it.

The pages tell the systems and barlines, and homr's note positions tell which bars a system holds. Where the two agree
on the number of bars, a bar is exactly between two barlines. Where they don't, its borders follow the notes, and it is
marked as approximate.
"""

import io
import json
import logging
import statistics
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .lyrics import _IMGPOS, _PAGE, Line, Staff, _align, _number, _system_starts, find_barlines, find_staves, read_lines

log = logging.getLogger("uvicorn.error")

DPI = 300  # for finding the bars, as homr reads the pages
SHOW_DPI = 170
MAX_SIDE = 2400
VERSION = 1
COURTESY = 9  # staff spaces: wider than a key signature, narrower than a bar

_pdfium_lock = threading.Lock()  # pdfium isn't thread-safe


class NoPrint(Exception):
    """There is no print to show, and why."""


# ---------- pages ----------


def page_count(scan: Path) -> int:
    if scan.suffix.lower() != ".pdf":
        return 1
    import pypdfium2 as pdfium

    with _pdfium_lock:
        pdf = pdfium.PdfDocument(str(scan))
        try:
            return len(pdf)
        finally:
            pdf.close()


def page_image(scan: Path, page: int, dpi: float) -> Any:
    """A page as a gray PIL image."""
    from PIL import Image, ImageOps

    if scan.suffix.lower() != ".pdf":
        with Image.open(scan) as im:
            return ImageOps.grayscale(im.convert("RGB"))
    import pypdfium2 as pdfium

    with _pdfium_lock:
        pdf = pdfium.PdfDocument(str(scan))
        try:
            sheet = pdf[page]
            # A photo saved as a PDF can be a metre wide
            scale = min(dpi / 72, 6000 / max(*sheet.get_size(), 1))
            return sheet.render(scale=scale, grayscale=True).to_pil().convert("L")
        finally:
            pdf.close()


def page_jpeg(scan: Path, page: int) -> bytes:
    image = page_image(scan, page, SHOW_DPI)
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=80, optimize=True)
    return out.getvalue()


# ---------- systems ----------


def group_systems(gray: Any, staves: list[Staff]) -> list[list[Staff]]:
    """Staves joined by a line at their left end are one system."""
    import cv2

    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    systems: list[list[Staff]] = []
    for staff in sorted(staves, key=lambda s: s.top):
        before = systems[-1][-1] if systems else None
        if before is not None and _joined(ink, before, staff):
            systems[-1].append(staff)
        else:
            systems.append([staff])
    return systems


def _joined(ink: Any, upper: Staff, lower: Staff) -> bool:
    import numpy as np

    u = upper.unit
    if abs(upper.left - lower.left) > 3 * u:
        return False
    left = max(0, int(min(upper.left, lower.left) - 1.2 * u))
    between = ink[int(upper.bottom) : int(lower.top) + 1, left : int(max(upper.left, lower.left) + 1.2 * u)] > 0
    if between.size == 0:
        return False
    # A pixel to each side: a scan is never quite straight
    wide = between.copy()
    wide[:, 1:] |= between[:, :-1]
    wide[:, :-1] |= between[:, 1:]
    return bool((np.mean(wide, axis=0) > 0.93).any())


# ---------- bars ----------


def bar_borders(found: list[float], left: float, right: float, unit: float, count: int, guesses: list[float | None]) -> tuple[list[float], bool]:
    """
    The count + 1 borders of the bars of a system, and whether they are exact. guesses is where each inner border is by
    the notes.
    """
    inner = [x for x in found if left + 3 * unit < x < right - 1.5 * unit]
    if len(inner) == count and right - inner[-1] < COURTESY * unit:
        right = inner.pop()  # what follows is the next system's key or meter
    if len(inner) == count - 1:
        return [left, *inner, right], True
    width = (right - left) / max(1, count)
    wanted = [g if g is not None else left + width * (i + 1) for i, g in enumerate(guesses)]
    borders = list(wanted)
    reach = 8 * unit

    def cost(i: int, j: int) -> float:
        far = abs(wanted[i] - inner[j])
        return far / reach if far < reach else 100.0

    for i, j in _align(len(wanted), len(inner), cost, lambda _: 1.0, 1.0):
        borders[i] = inner[j]
    edges = [left]
    for x in borders:
        edges.append(min(max(x, edges[-1] + unit), right - unit))
    return [*edges, right], False


def _spans(root: ET.Element) -> dict[int, tuple[float, float]]:
    """The leftmost and rightmost note of every bar."""
    spans: dict[int, tuple[float, float]] = {}
    for part in root.findall("part"):
        for index, measure in enumerate(part.findall("measure")):
            xs = [float(m[1]) for c in measure.iter() if c.tag is ET.Comment and (m := _IMGPOS.search(c.text or ""))]
            if xs:
                a, b = spans.get(index, (min(xs), max(xs)))
                spans[index] = min(a, *xs), max(b, *xs)
    return spans


def _staff_of_parts(root: ET.Element) -> list[int]:
    return [max((_number(n.findtext("staff") or "1") for n in p.iter("note")), default=1) for p in root.findall("part")]


def _pages_of(root: ET.Element, total: int) -> list[int]:
    """The page of every bar."""
    part = root.find("part")
    page = 0
    pages: list[int] = []
    for index, measure in enumerate(part.findall("measure") if part is not None else []):
        if index and measure.find("print[@new-page='yes']") is not None:
            page += 1
        for child in measure:
            if child.tag is ET.Comment and (match := _PAGE.match(child.text or "")):
                page = int(match[1])
        pages.append(min(page, total - 1))
    return pages


def _rows(system: list[Staff], part_staves: list[int], lines: list[Line]) -> list[int | None]:
    """
    For every staff of the score (a piano has two), which staff of the system it is, if it is printed there. Parts
    which rest are often left out, and others are printed but have no notes.
    """
    keys = [(p, s) for p, n in enumerate(part_staves) for s in range(1, n + 1)]
    if len(system) == len(keys):
        return list(range(len(keys)))
    rows: list[int | None] = [None] * len(keys)
    playing = sorted({(line.part, line.staff) for line in lines})
    # Both hands of a piano are printed, even when one rests
    playing = sorted({(p, s) for p, _ in playing for s in range(1, part_staves[p] + 1)})
    if len(playing) == len(system):
        for row, key in enumerate(playing):
            rows[keys.index(key)] = row
    return rows


def locate(root: ET.Element, scan: Path) -> dict[str, Any]:
    """
    Where every bar is: {"pages": [[width, height]…], "systems": […], "bars": [{"system", "x1", "x2", "exact"} or None]}.
    Positions are parts of the page's width and height.
    """
    import numpy as np

    if next((c for c in root.iter() if c.tag is ET.Comment and _IMGPOS.search(c.text or "")), None) is None:
        raise NoPrint("This scan was read before the app kept where its notes are. Scan it again to see the print.")
    total = page_count(scan)
    starts = _system_starts(root)
    page_of = _pages_of(root, total)
    count = len(page_of)
    spans = _spans(root)
    part_staves = _staff_of_parts(root)
    lines = read_lines(root)
    bars: list[dict[str, Any] | None] = [None] * count
    systems: list[dict[str, Any]] = []
    sizes = []
    for page in range(total):
        gray = np.array(page_image(scan, page, DPI))
        height, width = gray.shape
        sizes.append([width, height])
        ranges = [
            (a, b) for a, b in zip(starts, [*starts[1:], count]) if a < count and page_of[a] == page
        ]
        if not ranges:
            continue
        staves = find_staves(gray)
        if not staves:
            continue
        printed = group_systems(gray, staves)
        # homr leaves out what it takes for no music: without one system each, the notes' heights tell them apart
        pairs = _pair_systems(printed, ranges, lines, page, starts)
        for system, (first, end) in pairs:
            number = len(systems)
            unit = statistics.median(s.unit for s in system)
            left, right = min(s.left for s in system), max(s.right for s in system)
            mine = [line for line in lines if line.page == page and starts[line.system - 1] == first]
            top, bottom = system[0].top, system[-1].bottom
            systems.append({
                "page": page,
                "y1": round(top / height, 5),
                "y2": round(bottom / height, 5),
                "unit": round(unit / height, 5),
                "staves": [[round(s.top / height, 5), round(s.bottom / height, 5)] for s in system],
                "rows": _rows(system, part_staves, mine),
            })
            guesses: list[float | None] = []
            for k in range(first, end - 1):
                a, b = spans.get(k), spans.get(k + 1)
                guesses.append((a[1] + b[0]) / 2 + unit if a and b else None)
            borders, exact = bar_borders(find_barlines(gray, system), left, right, unit, end - first, guesses)
            for k in range(first, end):
                x1, x2 = borders[k - first], borders[k - first + 1]
                bars[k] = {"system": number, "x1": round(x1 / width, 5), "x2": round(x2 / width, 5), "exact": exact}
    return {"version": VERSION, "pages": sizes, "systems": systems, "bars": bars}


def _pair_systems(
    printed: list[list[Staff]], ranges: list[tuple[int, int]], lines: list[Line], page: int, starts: list[int]
) -> list[tuple[list[Staff], tuple[int, int]]]:
    if len(printed) == len(ranges):
        return list(zip(printed, ranges))
    heights = []
    for first, _ in ranges:
        ys = [line.y for line in lines if line.page == page and starts[line.system - 1] == first]
        heights.append(statistics.mean(ys) if ys else None)
    middles = [(s[0].top + s[-1].bottom) / 2 for s in printed]

    def cost(i: int, j: int) -> float:
        height = heights[i]
        return 1.0 if height is None else abs(height - middles[j]) / 400

    return [(printed[j], ranges[i]) for i, j in _align(len(ranges), len(printed), cost, lambda _: 5.0, 0.5)]


def load(cache: Path, root: ET.Element, scan: Path) -> dict[str, Any]:
    """locate(), kept in a file since it looks at every page."""
    try:
        known = json.loads(cache.read_text(encoding="utf-8"))
        if known.get("version") == VERSION:
            return known
    except (OSError, ValueError):
        pass
    answer = locate(root, scan)
    cache.parent.mkdir(exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps(answer, separators=(",", ":")), encoding="utf-8")
    tmp.replace(cache)
    return answer
