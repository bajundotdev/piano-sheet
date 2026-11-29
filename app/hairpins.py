"""
Crescendo and decrescendo hairpins of a page of sheet music.

A hairpin is two thin straight lines which meet at one end. Slurs and ties are curved, beams are thick, extender lines
and brackets run parallel, and all of them are told apart by just that. Only the space outside of the staves is looked
at, since that is where hairpins are printed.
"""

from dataclasses import dataclass
from typing import Any

from .lyrics import Staff

# In staff spaces (the distance between two staff lines)
MIN_LENGTH = 2.2
MAX_OPENING = 3.0
MIN_OPENING = 0.45
MAX_CLOSED = 0.55
STRAIGHT = 0.13


@dataclass
class Hairpin:
    kind: str  # "crescendo" or "diminuendo"
    x1: float
    x2: float
    y: float
    opening: float

    def overlaps(self, other: "Hairpin", unit: float) -> bool:
        shared = min(self.x2, other.x2) - max(self.x1, other.x1)
        return shared > 0.5 * min(self.x2 - self.x1, other.x2 - other.x1) and abs(self.y - other.y) < unit


@dataclass
class _Line:
    """A straight stroke: y = slope * x + base, from x1 to x2."""

    x1: float
    x2: float
    slope: float
    base: float

    def at(self, x: float) -> float:
        return self.slope * x + self.base


def _thin(ink: Any, unit: float) -> Any:
    """Only strokes which are thin from top to bottom: no stems, noteheads, beams or barlines."""
    import cv2
    import numpy as np

    limit = max(3, round(0.3 * unit))
    thick = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((limit + 1, 1), np.uint8))
    thin = cv2.subtract(ink, thick)
    # A line goes on behind the stem or barline that crosses it
    return cv2.morphologyEx(thin, cv2.MORPH_CLOSE, np.ones((1, max(5, round(0.5 * unit))), np.uint8))


def _fit(xs: Any, ys: Any, unit: float) -> _Line | None:
    """A straight line through most of the points, or nothing if they don't lie on one."""
    import numpy as np

    if len(xs) < MIN_LENGTH * unit * 0.6:
        return None
    keep = np.ones(len(xs), dtype=bool)
    slope = base = 0.0
    for _ in range(3):
        slope, base = np.polyfit(xs[keep], ys[keep], 1)
        off = np.abs(ys - (slope * xs + base))
        keep = off <= max(1.6, STRAIGHT * unit)
        if keep.sum() < 0.86 * len(xs):
            return None
    return _Line(float(xs[keep].min()), float(xs[keep].max()), float(slope), float(base))


def _strokes(mask: Any, unit: float) -> list[_Line]:
    """The straight strokes of the thin ink. The two sides of a hairpin which touch count as two."""
    import cv2
    import numpy as np

    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    found: list[_Line] = []
    for k in range(1, count):
        x, y, w, h, _ = stats[k]
        if w < MIN_LENGTH * unit * 0.8 or h > (MAX_OPENING + 1) * unit:
            continue
        part = labels[y : y + h, x : x + w] == k
        columns = np.where(part.any(axis=0))[0]
        top = part.argmax(axis=0).astype(float)
        bottom = (h - 1 - part[::-1].argmax(axis=0)).astype(float)
        spread = (bottom - top)[columns]
        two = columns[spread > 0.3 * unit]
        if len(two) > 0.5 * len(columns):
            for edge in (top, bottom):
                line = _fit(columns.astype(float) + x, edge[columns] + y, unit)
                if line:
                    found.append(line)
        else:
            line = _fit(columns.astype(float) + x, (top + bottom)[columns] / 2 + y, unit)
            if line:
                found.append(line)
    return found


def _join(lines: list[_Line], unit: float) -> list[_Line]:
    """Strokes which continue each other, e.g. where a letter or a notehead interrupts a line."""
    lines = sorted(lines, key=lambda s: s.x1)
    joined: list[_Line] = []
    for line in lines:
        for k, before in enumerate(joined):
            gap = line.x1 - before.x2
            if -0.5 * unit <= gap <= 2.5 * unit and abs(line.slope - before.slope) < 0.03:
                middle = (line.x1 + before.x2) / 2
                if abs(before.at(middle) - line.at(middle)) < 0.2 * unit:
                    x1, x2 = min(before.x1, line.x1), max(before.x2, line.x2)
                    slope = (line.at(x2) - before.at(x1)) / max(1.0, x2 - x1)
                    joined[k] = _Line(x1, x2, slope, before.at(x1) - slope * x1)
                    break
        else:
            joined.append(line)
    return joined


def _to_the_tip(pin: Hairpin, a: _Line, b: _Line, band: Any, unit: float) -> Hairpin:
    """Where its sides touch they look like one thick line, so the tip is found from where they meet."""
    if abs(a.slope - b.slope) < 1e-6:
        return pin
    tip = (b.base - a.base) / (a.slope - b.slope)
    before, after = (tip, pin.x1) if pin.kind == "crescendo" else (pin.x2, tip)
    if not 0 < after - before < 0.4 * (pin.x2 - pin.x1) + unit:
        return pin
    reached = 0
    steps = range(int(after) - 1, int(before), -1) if pin.kind == "crescendo" else range(int(before) + 1, int(after))
    gap = 0
    for x in steps:
        y = (a.at(x) + b.at(x)) / 2
        top, bottom = max(0, int(y - 0.35 * unit)), int(y + 0.35 * unit) + 1
        inside = 0 <= x < band.shape[1] and bool(band[top:bottom, x].any())
        gap = 0 if inside else gap + 1
        if gap > 0.4 * unit:
            break
        if inside:
            reached = x
    if not reached:
        return pin
    if pin.kind == "crescendo":
        return Hairpin(pin.kind, float(reached), pin.x2, pin.y, pin.opening)
    return Hairpin(pin.kind, pin.x1, float(reached), pin.y, pin.opening)


def _pair(a: _Line, b: _Line, unit: float) -> Hairpin | None:
    x1, x2 = max(a.x1, b.x1), min(a.x2, b.x2)
    length = x2 - x1
    if length < MIN_LENGTH * unit or length < 0.75 * max(a.x2 - a.x1, b.x2 - b.x1):
        return None
    left, right = b.at(x1) - a.at(x1), b.at(x2) - a.at(x2)
    if left < -0.15 * unit or right < -0.15 * unit:
        return None
    closed, opening = min(left, right), max(left, right)
    if closed > MAX_CLOSED * unit or not MIN_OPENING * unit <= opening <= MAX_OPENING * unit or opening - closed < 0.4 * unit:
        return None
    # Both sides lean: a line of an 8va or an extender below one side of something else doesn't
    if a.slope * b.slope > 0 and min(abs(a.slope), abs(b.slope)) > 0.35 * max(abs(a.slope), abs(b.slope)):
        return None
    if max(abs(a.slope), abs(b.slope)) > 0.35:
        return None
    y = (a.at((x1 + x2) / 2) + b.at((x1 + x2) / 2)) / 2
    # Their lines meet: at the end, or not far beyond it
    first, last = max(min(a.x1, b.x1), x1 - unit), min(max(a.x2, b.x2), x2 + unit)
    return Hairpin("crescendo" if left < right else "diminuendo", first, last, y, opening)


def find_hairpins(gray: Any, staves: list[Staff]) -> list[Hairpin]:
    """The hairpins between, above and below the staves of a page, from top to bottom."""
    import cv2
    import numpy as np

    if not staves:
        return []
    ordered = sorted(staves, key=lambda s: s.top)
    unit = float(np.median([s.unit for s in ordered]))
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    found: list[Hairpin] = []
    for i in range(-1, len(ordered)):
        y1 = ordered[i].bottom + 0.3 * unit if i >= 0 else max(0.0, ordered[0].top - 8 * unit)
        y2 = ordered[i + 1].top - 0.3 * unit if i + 1 < len(ordered) else min(gray.shape[0], ordered[-1].bottom + 8 * unit)
        if y2 - y1 < unit:
            continue
        near = ordered[max(i, 0)]
        left, right = max(0, int(near.left - unit)), int(near.right + 2 * unit)
        band = ink[int(y1) : int(y2), left:right]
        lines = _join(_strokes(_thin(band, unit), unit), unit)
        pairs = []
        for a in lines:
            for b in lines:
                middle = (max(a.x1, b.x1) + min(a.x2, b.x2)) / 2
                if a is b or a.at(middle) > b.at(middle):
                    continue
                pair = _pair(a, b, unit)
                if pair:
                    pairs.append(_to_the_tip(pair, a, b, band, unit))
        pairs.sort(key=lambda p: p.x1 - p.x2)  # the longest first
        kept: list[Hairpin] = []
        for p in pairs:
            if not any(p.overlaps(k, unit) for k in kept):
                kept.append(p)
        found += [Hairpin(p.kind, p.x1 + left, p.x2 + left, p.y + int(y1), p.opening) for p in kept]
    return sorted(found, key=lambda p: (p.y, p.x1))


# ---------- placing them in the score ----------


@dataclass
class _Point:
    """A place in the music that is known on the page."""

    x: float
    measure: int
    share: float  # of the bar, 0 at its start


def _time_at(points: list[_Point], x: float, unit: float) -> tuple[int, float] | None:
    """The bar and the share of it at an x: that of a note or barline close by, or in between."""
    if not points:
        return None
    nearest = min(points, key=lambda p: abs(p.x - x))
    if abs(nearest.x - x) <= 1.3 * unit:
        return nearest.measure, nearest.share
    before = max((p for p in points if p.x <= x), key=lambda p: p.x, default=None)
    after = min((p for p in points if p.x > x), key=lambda p: p.x, default=None)
    if before and after and before.measure == after.measure and after.x > before.x:
        return before.measure, before.share + (after.share - before.share) * (x - before.x) / (after.x - before.x)
    if before and after:
        # Across a barline that isn't known: the end of the earlier bar is in between
        return (before.measure, (before.share + 1) / 2) if x - before.x <= after.x - x else (after.measure, after.share)
    return nearest.measure, nearest.share


def add_hairpins(root: Any, pages: list[Any]) -> int:
    """Write the hairpins of the pages into homr's MusicXML. Returns how many were placed."""
    import cv2

    from . import lyrics

    parts = root.findall("part")
    part_staves = [max((lyrics._number(n.findtext("staff") or "1") for n in p.iter("note")), default=1) for p in parts]
    lengths = [_bar_lengths(p) for p in parts]
    by_page: dict[int, list[lyrics.Line]] = {}
    for line in lyrics.read_lines(root):
        by_page.setdefault(line.page, []).append(line)
    placed = 0
    for page_no, lines in sorted(by_page.items()):
        if page_no >= len(pages):
            continue
        gray = cv2.cvtColor(pages[page_no], cv2.COLOR_BGR2GRAY) if pages[page_no].ndim == 3 else pages[page_no]
        staves = lyrics.find_staves(gray)
        found = find_hairpins(gray, staves)
        if not found:
            continue
        lyrics._place_lines(lines, staves)
        points: dict[int, list[_Point]] = {}
        for system in {line.system for line in lines}:
            points[system] = _points([g for g in lines if g.system == system and g.on_page], gray, lengths)
        for pin in found:
            line = _line_of(pin, [g for g in lines if g.on_page])
            if line is None or line.on_page is None:
                continue
            known = points[line.system]
            start, stop = _time_at(known, pin.x1, line.on_page.unit), _time_at(known, pin.x2, line.on_page.unit)
            if start is None or stop is None:
                continue
            if start[1] > 0.99 and start[0] + 1 < len(lengths[line.part]):
                start = start[0] + 1, 0.0  # from a barline on: from the next bar on
            if stop[1] < 0.01 and stop[0] > start[0]:
                stop = stop[0] - 1, 1.0
            if stop[1] > 0.88 and not any(p.measure == stop[0] and stop[1] < p.share < 1 for p in known):
                stop = stop[0], 1.0  # hairpins end a little before the barline
            if stop <= start:
                stop = start[0], 1.0
            above = pin.y < line.on_page.center
            _write(parts[line.part], lengths[line.part], pin.kind, start, stop, 1 + placed % 6, above, line.staff, part_staves[line.part])
            placed += 1
    return placed


def _bar_lengths(part: Any) -> list[int]:
    """The length of every bar in its own divisions."""
    result = []
    for measure in part.findall("measure"):
        position = end = 0
        for item in measure:
            if item.tag == "backup":
                position -= int(item.findtext("duration") or 0)
            elif item.tag in ("note", "forward") and item.find("chord") is None and item.find("grace") is None:
                position += int(item.findtext("duration") or 0)
            end = max(end, position)
        result.append(end)
    return result


def _points(group: list[Any], gray: Any, lengths: list[list[int]]) -> list[_Point]:
    """The notes and barlines of a system, with their places on the page."""
    from . import lyrics

    staves = [line.on_page for line in group]
    if not staves:
        return []
    count = len({c.measure for line in group for c in line.columns})
    bars = lyrics._bar_ranges(gray, staves, count, group)
    first = min(c.measure for line in group for c in line.columns)
    points: list[_Point] = []
    for line in group:
        staff = line.on_page
        heads = lyrics.find_noteheads(gray, staff, staff.top - 3 * staff.unit, staff.bottom + 2 * staff.unit)
        lyrics.place_columns(line.columns, heads, bars, first, staff.unit)
        for column in line.columns:
            total = lengths[line.part][column.measure]
            if column.x is not None and total:
                points.append(_Point(column.x, column.measure, column.onset / total))
    for k, x in enumerate(bars[1:]):
        points.append(_Point(x, first + k, 1.0))
    return points


def _line_of(pin: Hairpin, lines: list[Any]) -> Any:
    """The staff a hairpin belongs to: the nearer one, above or below it."""
    unit = lines[0].on_page.unit if lines else 1.0
    best, least = None, 7 * unit
    for line in lines:
        staff = line.on_page
        away = max(staff.top - pin.y, pin.y - staff.bottom, 0.0)
        if away < least:
            best, least = line, away
    return best


def _write(
    part: Any,
    lengths: list[int],
    kind: str,
    start: tuple[int, float],
    stop: tuple[int, float],
    number: int,
    above: bool,
    staff: int,
    staves: int,
) -> None:
    import xml.etree.ElementTree as ET

    from .annotate import _insert_direction_at_offset

    measures = part.findall("measure")
    for wedge, (measure, share) in ((kind, start), ("stop", stop)):
        direction = ET.Element("direction", placement="above" if above else "below")
        ET.SubElement(ET.SubElement(direction, "direction-type"), "wedge", type=wedge, number=str(number))
        offset = round(share * lengths[measure])
        _insert_direction_at_offset(
            measures[measure],
            direction,
            offset,
            staff=staff,
            emit_staff=staves > 1,
            end_of_measure=wedge == "stop" and offset >= lengths[measure],
        )
