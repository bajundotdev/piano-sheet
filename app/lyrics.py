"""
Lyrics of a scanned score: found on the page, matched to the notes and written into homr's MusicXML.

homr doesn't read text. Its note positions come from attention, which is good enough to tell the system, the part and
the bar of a note, but not which syllable stands below it. The page itself is exact, so staves, barlines and noteheads
are found there, homr's notes are matched to the noteheads in order, and a syllable belongs to the notehead it is
printed below. The text comes from the PDF itself when it has any, and from OCR otherwise.
"""

import logging
import re
import statistics
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("uvicorn.error")

_IMGPOS = re.compile(r"imgpos:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)")
_PAGE = re.compile(r"^\s*page:\s*(\d+)\s*$")
_DASHES = "-‐‑‒–—−"

# Words between the staves which aren't sung
_NOT_SUNG = re.compile(
    r"^(?:[pmfsrz]{1,4}|[pm]f|f{1,4}|p{1,4}|sfz|rfz|fz|fp|unis|div|divisi|solo|soli|tutti|rit|ritard|ritardando|rall|"
    r"accel|accelerando|cresc|dim|decresc|poco|molto|sempre|tempo|legato|dolce|espress|espressivo|simile|rubato|"
    r"mosso|ped|opt|optional|cue|notes|only|echo|spoken|sop|alto|ten|bass|all|gliss|ritenuto|fine|coda|d\.?c|d\.?s|chorus|verse|bridge|refrain|intro|outro|interlude|ad|lib|faster|slower|broadly|slowly|freely)\.?$",
    re.IGNORECASE,
)
# Also sung, so on their own row only: "all" and the like don't make a row of directions by themselves
_MAYBE_SUNG = re.compile(r"^(?:all|only|echo|notes|solo|fine|poco|bass|alto|ten|p|f|s|m|r|z)\.?$", re.IGNORECASE)
_MUSIC_FONT = re.compile(
    r"maestro|opus|bravura|leland|emmentaler|feta|petaluma|sonata|helsinki|inkpen|jazz|engraver|finale|gonville|"
    r"profondo|norfolk|reprise|chaconne|seville|tamburo|petrucci|music|leipzig|november",
    re.IGNORECASE,
)
_CHORD = re.compile(
    r"^(?:N\.?C\.?|[A-G][#b♯♭]?(?:maj|min|m|M|dim|aug|sus|add|°|ø|Δ|\+)*\d{0,2}(?:sus\d?|add\d+|[#b♯♭]\d+|\(.*\))*"
    r"(?:/[A-G][#b♯♭]?)?)$"
)


@dataclass
class Staff:
    top: float
    bottom: float
    unit: float
    left: float
    right: float

    @property
    def center(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass
class Word:
    text: str
    x1: float
    x2: float
    y1: float
    y2: float

    @property
    def y(self) -> float:
        return (self.y1 + self.y2) / 2


@dataclass
class Syllable:
    text: str
    x1: float
    x2: float
    hyphen: bool = False  # the word goes on after it
    extend: bool = False  # a line shows that it is held

    @property
    def x(self) -> float:
        return (self.x1 + self.x2) / 2


@dataclass
class Column:
    """The notes of one staff which start together."""

    measure: int
    onset: int
    notes: list[ET.Element]
    guess: float | None  # from homr
    tied: bool  # held from the note before
    x: float | None = None  # on the page


@dataclass
class Line:
    """A staff of one system: the notes of one part on one staff line."""

    page: int
    system: int
    part: int
    staff: int
    columns: list[Column] = field(default_factory=list)
    y: float = 0.0
    on_page: Staff | None = None


# ---------- the page ----------


def _ink(gray: Any) -> Any:
    import cv2

    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return binary


def find_staves(gray: Any) -> list[Staff]:
    """Groups of five evenly spaced long lines."""
    import cv2
    import numpy as np

    ink = _ink(gray)
    width = gray.shape[1]
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, width // 25), 1))
    lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel)
    covered = (lines > 0).sum(axis=1)
    rows: list[list[int]] = []
    for y in np.where(covered > 0.2 * width)[0]:
        if rows and y - rows[-1][-1] <= 2:
            rows[-1].append(int(y))
        else:
            rows.append([int(y)])
    ys = [statistics.mean(r) for r in rows]
    staves: list[Staff] = []
    i = 0
    while i + 5 <= len(ys):
        gaps = np.diff(ys[i : i + 5])
        unit = float(np.median(gaps))
        if unit >= 5 and (abs(gaps - unit) <= max(2.0, 0.18 * unit)).all():
            top, bottom = ys[i], ys[i + 4]
            xs = np.where((lines[int(top) - 1 : int(bottom) + 2] > 0).sum(axis=0) >= 4)[0]
            if len(xs):
                staves.append(Staff(top, bottom, unit, float(xs[0]), float(xs[-1])))
            i += 5
        else:
            i += 1
    return staves


def _without_staff_lines(ink: Any, staff: Staff) -> Any:
    """Ink of a staff and its surroundings, without the five lines."""
    import cv2
    import numpy as np

    thickness = max(2, round(0.18 * staff.unit))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, thickness + 2))
    return cv2.morphologyEx(ink.astype(np.uint8), cv2.MORPH_OPEN, kernel)


def find_noteheads(gray: Any, staff: Staff, y1: float, y2: float) -> list[float]:
    """The x of the noteheads of a staff between two heights. Other blobs can be among them."""
    import cv2
    import numpy as np

    u = staff.unit
    a, b = max(0, int(y1)), min(gray.shape[0], int(y2))
    ink = _ink(gray)[a:b].copy()
    # Hollow heads: fill what they enclose, which a staff line can split in two. Unlike what stems and lines enclose,
    # it isn't a rectangle.
    contours, hierarchy = cv2.findContours(ink.copy(), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    for contour, (_, _, _, parent) in zip(contours, hierarchy[0] if hierarchy is not None else []):
        if parent < 0:
            continue
        _, _, w, h = cv2.boundingRect(contour)
        if not (0.25 * u <= w <= 1.5 * u and 0.1 * u <= h <= 1.0 * u):
            continue
        area = cv2.contourArea(contour)
        if 0.03 * u * u < area < 0.82 * w * h:
            cv2.drawContours(ink, [contour], -1, 255, thickness=cv2.FILLED)
    ink = _without_staff_lines(ink, staff)
    shape = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(3, round(0.95 * u)), max(3, round(0.68 * u))))
    heads = cv2.morphologyEx(ink, cv2.MORPH_OPEN, shape)
    count, _, stats, _ = cv2.connectedComponentsWithStats(heads)
    xs = []
    for k in range(1, count):
        x, _, w, h, area = stats[k]
        if 0.8 * u <= w <= 2.6 * u and h <= 6 * u and area >= 0.4 * u * u and x >= staff.left:
            xs.append(float(x + w / 2))
    xs.sort()
    merged: list[list[float]] = []
    for x in xs:
        if merged and x - statistics.mean(merged[-1]) < 0.75 * u:
            merged[-1].append(x)
        else:
            merged.append([x])
    return [float(np.mean(m)) for m in merged]


def find_barlines(gray: Any, staves: list[Staff]) -> list[float]:
    """The x of the lines which cross every staff of a system from its top to its bottom line."""
    import numpy as np

    ink = _ink(gray) > 0
    left, right = max(s.left for s in staves), min(s.right for s in staves)
    hit = np.ones(gray.shape[1], dtype=bool)
    for s in staves:
        a, b = int(s.top), int(s.bottom) + 1
        column = ink[a:b].mean(axis=0) > 0.97
        # Just above and below there is no ink: a stem or a brace would go on there, or stop short
        hit &= np.convolve(column, np.ones(3), "same") > 0
    xs: list[list[int]] = []
    for x in np.where(hit)[0]:
        if x < left or x > right + 3:
            continue
        if xs and x - xs[-1][-1] <= 1.6 * staves[0].unit:
            xs[-1].append(int(x))
        else:
            xs.append([int(x)])
    return [statistics.mean(x) for x in xs]


# ---------- homr's notes ----------


def _number(text: str | None) -> int:
    try:
        return int(text or 0)
    except ValueError:
        return 0


def read_lines(root: ET.Element) -> list[Line]:
    """homr's notes by page, system, part and staff. Needs the comments homr leaves in its MusicXML."""
    lines: dict[tuple[int, int, int, int], Line] = {}
    starts = _system_starts(root)
    for part_no, part in enumerate(root.findall("part")):
        page = 0
        for index, measure in enumerate(part.findall("measure")):
            if index and measure.find("print[@new-page='yes']") is not None:
                page += 1
            for child in measure:
                if child.tag is ET.Comment and (match := _PAGE.match(child.text or "")):
                    page = int(match[1])
            system = sum(1 for s in starts if s <= index)
            columns: dict[tuple[int, int], Column] = {}
            position = last = 0
            for item in measure:
                if item.tag == "backup":
                    position -= _number(item.findtext("duration"))
                elif item.tag == "forward":
                    position += _number(item.findtext("duration"))
                elif item.tag == "note" and item.find("grace") is None:
                    if item.find("chord") is None:
                        last = position
                        position += _number(item.findtext("duration"))
                    if item.find("pitch") is None:
                        continue
                    staff = _number(item.findtext("staff") or "1")
                    tied = any(t.get("type") == "stop" for t in item.findall("tie"))
                    x = next((float(m[1]) for c in item if c.tag is ET.Comment and (m := _IMGPOS.search(c.text or ""))), None)
                    column = columns.get((staff, last))
                    if column is None:
                        columns[staff, last] = Column(index, last, [item], x, tied)
                    else:
                        column.notes.append(item)
                        column.tied &= tied
                        column.guess = x if column.guess is None else column.guess
            for (staff, _), column in sorted(columns.items()):
                key = (page, system, part_no, staff)
                lines.setdefault(key, Line(*key)).columns.append(column)
    for line in lines.values():
        ys = [
            float(m[2])
            for c in line.columns
            for n in c.notes
            for k in n
            if k.tag is ET.Comment and (m := _IMGPOS.search(k.text or ""))
        ]
        line.y = statistics.median(ys) if ys else 0.0
        line.columns.sort(key=lambda c: (c.measure, c.onset))
    return [line for line in lines.values() if line.y]


def _system_starts(root: ET.Element) -> list[int]:
    """
    The bars at which a new system starts: where the notes of most parts that play there jump back to the left or
    down, or a page starts. In a piano introduction only the piano has a say.
    """
    votes: dict[int, int] = {}
    asked: dict[int, int] = {}
    pages: set[int] = set()
    for part in root.findall("part"):
        previous: tuple[float, float] | None = None
        for index, measure in enumerate(part.findall("measure")):
            at = [m for c in measure.iter() if c.tag is ET.Comment and (m := _IMGPOS.search(c.text or ""))]
            new_page = measure.find("print[@new-page='yes']") is not None
            if new_page or any(c.tag is ET.Comment and _PAGE.match(c.text or "") for c in measure):
                pages.add(index)
            if not at:
                continue
            x, y = statistics.median(float(m[1]) for m in at), statistics.median(float(m[2]) for m in at)
            if previous is not None:  # a part which starts here can't tell
                asked[index] = asked.get(index, 0) + 1
            if previous is not None and (x < previous[0] - 100 or y > previous[1] + 250):
                votes[index] = votes.get(index, 0) + 1
            previous = x, y
    return sorted({0, *pages, *(i for i, v in votes.items() if v * 2 > asked[i])})


def _place_lines(lines: list[Line], staves: list[Staff]) -> None:
    """Match the lines of one page to its staves, from top to bottom."""
    ordered = sorted(lines, key=lambda line: (line.system, line.part, line.staff))
    if len(ordered) == len(staves):
        for line, staff in zip(ordered, staves):
            line.on_page = staff
        return
    for line in ordered:  # some staves hold no notes: take the one at the notes' height
        near = min(staves, key=lambda s: abs(s.center - line.y), default=None)
        if near is not None and abs(near.center - line.y) < 4 * near.unit:
            line.on_page = near


# ---------- matching in order ----------


def _align(n: int, m: int, cost: Callable[[int, int], float], skip_a: Callable[[int], float], skip_b: float) -> list[tuple[int, int]]:
    """The cheapest way to pair two sequences in order, leaving some of either out."""
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            if i == j == 0:
                continue
            options = []
            if i and j:
                options.append((best[i - 1][j - 1] + cost(i - 1, j - 1), 0))
            if i:
                options.append((best[i - 1][j] + skip_a(i - 1), 1))
            if j:
                options.append((best[i][j - 1] + skip_b, 2))
            best[i][j], step[i][j] = min(options)
    pairs = []
    i, j = n, m
    while i or j:
        if step[i][j] == 0:
            i, j = i - 1, j - 1
            pairs.append((i, j))
        elif step[i][j] == 1:
            i -= 1
        else:
            j -= 1
    return pairs[::-1]


def place_columns(columns: list[Column], heads: list[float], bars: list[float], first: int, unit: float) -> None:
    """Give every column the x of its notehead. bars are the borders of the system's bars from bar first on, if known."""
    groups: list[tuple[list[Column], list[float]]] = []
    if bars:
        for k, (a, b) in enumerate(zip(bars, bars[1:])):
            groups.append(([c for c in columns if c.measure == first + k], [x for x in heads if a < x < b]))
    else:
        groups.append((columns, heads))
    for group, xs in groups:
        if len(group) == len(xs):
            for column, x in zip(group, xs):
                column.x = x
            continue

        def cost(i: int, j: int, group: list[Column] = group, xs: list[float] = xs) -> float:
            guess = group[i].guess
            return 0.5 if guess is None else min(3.0, 0.12 * abs(guess - xs[j]) / unit)

        for i, j in _align(len(group), len(xs), cost, lambda _: 2.0, 0.6):
            group[i].x = xs[j]


# ---------- text ----------


def words_from_pdf(page: Any, scale: float, offset: tuple[float, float]) -> list[Word]:
    """The words of a PDF page in pixels of its image. Empty if the page is a picture."""
    import pypdfium2.raw as raw

    text = page.get_textpage()
    height = page.get_size()[1]
    chars: list[tuple[float, float, float, float, str]] = []  # baseline, x1, x2, size, character
    for i in range(text.count_chars()):
        char = chr(raw.FPDFText_GetUnicode(text.raw, i) or 32)  # get_text_range counts differently
        if not char.strip() or not (char.isalnum() or char in "'’‘“”\".,;:!?()&" + _DASHES + "_"):
            continue
        font = _font(raw, text, i)
        if not font or _MUSIC_FONT.search(font):
            continue  # the music font uses letters for its signs
        left, bottom, right, _ = text.get_charbox(i)
        origin = _baseline(raw, text, i)
        base = (height - (bottom if origin is None else origin)) * scale - offset[1]
        size = raw.FPDFText_GetFontSize(text.raw, i) * scale
        chars.append((base, left * scale - offset[0], right * scale - offset[0], size, char))
    # A PDF can draw its letters in any order, so words are found by where the letters stand
    rows: list[list[tuple[float, float, float, float, str]]] = []
    for char in sorted(chars):
        if rows and char[0] - rows[-1][0][0] < 0.15 * char[3]:
            rows[-1].append(char)
        else:
            rows.append([char])
    words: list[Word] = []
    for row in rows:
        end: float | None = None
        for base, x1, x2, size, char in sorted(row, key=lambda c: c[1]):
            if end is not None and x1 - end < 0.16 * size:
                words[-1].text += char
                words[-1].x2 = max(words[-1].x2, x2)
            else:
                # The whole height of the line, so that short letters and hyphens don't make rows of their own
                words.append(Word(char, x1, x2, base - 0.7 * size, base))
            end = x2
    return words


def _font(raw: Any, text: Any, i: int) -> str:
    import ctypes

    buffer = ctypes.create_string_buffer(128)
    raw.FPDFText_GetFontInfo(text.raw, i, buffer, 128, ctypes.c_int())
    return buffer.value.decode("utf-8", errors="replace")


def _baseline(raw: Any, text: Any, i: int) -> float | None:
    import ctypes

    x, y = ctypes.c_double(), ctypes.c_double()
    return y.value if raw.FPDFText_GetCharOrigin(text.raw, i, x, y) else None


def _thin_lines(band: Any, unit: float) -> list[tuple[int, int, int, int]]:
    """Hyphens and extender lines of a band of text: (x, y, width, height)."""
    import cv2

    ink = _ink(band)
    count, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    return [
        (int(x), int(y), int(w), int(h))
        for x, y, w, h, _ in stats[1:count]
        if h <= 0.35 * unit and w >= 0.35 * unit and w >= 2.2 * h
    ]


def words_from_ocr(gray: Any, staff: Staff, y1: float, y2: float, ocr: Any) -> list[Word]:
    """The words between two heights, with the hyphens and extender lines as words of their own."""
    import cv2

    a, b = max(0, int(y1)), min(gray.shape[0], int(y2))
    left = max(0, int(staff.left - 2 * staff.unit))
    band = gray[a:b, left : min(gray.shape[1], int(staff.right + 2 * staff.unit))]
    if band.size == 0 or b - a < staff.unit:
        return []
    lines = _thin_lines(band, staff.unit)
    clean = band.copy()
    for x, y, w, h in lines:
        if w > 1.6 * staff.unit:  # OCR reads an extender line into the word before it
            clean[max(0, y - 1) : y + h + 1, x : x + w] = 255
    out = ocr(cv2.cvtColor(clean, cv2.COLOR_GRAY2BGR), return_word_box=True)
    words = []
    for found in (getattr(out, "word_results", None) or ()) if getattr(out, "boxes", None) is not None else ():
        for entry in found or ():
            if not isinstance(entry, (tuple, list)) or len(entry) != 3 or entry[2] is None:
                continue
            text, score, box = entry
            if not text.strip() or score < 0.5:
                continue
            xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
            words.append(Word(text.strip(), min(xs) + left, max(xs) + left, min(ys) + a, max(ys) + a))
    for x, y, w, h in lines:
        inside = any(k.x1 - left - 2 <= x + w / 2 <= k.x2 - left + 2 for k in words)
        if not inside:
            words.append(Word("_" if w > 1.6 * staff.unit else "-", x + left, x + w + left, y + a, y + h + a))
    return words


def _rows(words: Iterable[Word], unit: float) -> list[list[Word]]:
    """Words on one line, and the thin lines which stand at its height."""
    rows: list[list[Word]] = []
    for word in sorted((w for w in words if w.text not in "-_"), key=lambda w: w.y2):
        for row in rows:
            if abs(statistics.median(w.y2 for w in row) - word.y2) < 0.6 * unit:
                row.append(word)
                break
        else:
            rows.append([word])
    for word in (w for w in words if w.text in "-_"):
        for row in rows:
            top, bottom = min(w.y1 for w in row), max(w.y2 for w in row)
            if top <= word.y <= bottom + 0.3 * unit:
                row.append(word)
                break
    return [sorted(r, key=lambda w: w.x1) for r in rows]


def _is_sung(row: list[Word]) -> bool:
    texts = [w.text.strip(".,;:!?()") for w in row if w.text not in "-_"]
    texts = [t for t in texts if re.search(r"[^\W\d_]", t)]
    if not texts:
        return False
    signs = sum(bool(_CHORD.match(t)) and t not in ("A", "I", "O") for t in texts)
    directions = sum(bool(_NOT_SUNG.match(t)) and not (len(texts) > 2 and _MAYBE_SUNG.match(t)) for t in texts)
    if signs * 2 >= len(texts) and not (len(texts) == 1 and texts[0] in ("A", "Am")):
        return False
    return directions * 2 < len(texts)


def syllables(row: list[Word]) -> list[Syllable]:
    """A row of words as syllables, with what the hyphens and lines between them say."""
    result: list[Syllable] = []
    for word in row:
        text = word.text
        if text and not text.strip(_DASHES):
            if result:
                result[-1].hyphen = True
            continue
        if text and not text.strip("_"):
            if result:
                result[-1].extend = True
            continue
        if _NOT_SUNG.match(text) and not _MAYBE_SUNG.match(text):
            continue
        if re.fullmatch(r"\(?\d+[.)]?", text):  # the number of a verse or a bar
            continue
        text = re.sub(r"^\d+\.\s*", "", text)
        width = (word.x2 - word.x1) / max(1, len(word.text))
        for match in re.finditer(rf"[^{_DASHES}_]+", text):
            start = word.x1 + width * (match.start() + len(word.text) - len(text))
            after = text[match.end() : match.end() + 1]
            result.append(
                Syllable(match[0], start, start + width * len(match[0]), bool(after) and after in _DASHES, after == "_")
            )
            if match.start() and len(result) > 1 and text[match.start() - 1] in _DASHES:
                result[-2].hyphen = True
    return [s for s in result if re.search(r"[^\W\d_]", s.text)]


def place_syllables(found: list[Syllable], columns: list[Column], unit: float) -> list[tuple[Syllable, Column]]:
    """Every syllable with the notes it is sung on."""
    usable = [c for c in columns if c.x is not None]

    def cost(i: int, j: int) -> float:
        x = usable[j].x or 0.0
        # Set below the middle of its note, or from its left side when it is held over several
        off = min(abs(found[i].x - x), abs(found[i].x1 + 0.6 * unit - x) + 0.4 * unit)
        if off >= 5.5 * unit:
            return 50.0
        # A held note seldom has a syllable of its own, but some arrangements change it there
        return off / unit + (0.9 if usable[j].tied else 0.0)

    pairs = _align(len(found), len(usable), cost, lambda _: 6.0, 0.3)
    return [(found[i], usable[j]) for i, j in pairs if cost(i, j) < 50]


# ---------- writing ----------


def _write(note: ET.Element, verse: int, syllable: Syllable, starts: bool, above: bool) -> None:
    lyric = ET.Element("lyric", number=str(verse))
    if above:
        lyric.set("placement", "above")
    kind = ("begin" if syllable.hyphen else "single") if starts else ("middle" if syllable.hyphen else "end")
    ET.SubElement(lyric, "syllabic").text = kind
    ET.SubElement(lyric, "text").text = syllable.text
    if syllable.extend and not syllable.hyphen:
        ET.SubElement(lyric, "extend")
    index = max((i for i, c in enumerate(note) if c.tag is not ET.Comment and c.tag not in ("play", "listen")), default=-1)
    note.insert(index + 1, lyric)


def _write_all(pairs: list[tuple[Syllable, Column]], verse: int, above: bool, goes_on: bool) -> bool:
    """Returns whether the last word goes on after these syllables."""
    for syllable, column in pairs:
        _write(_first_note(column), verse, syllable, not goes_on, above)
        goes_on = syllable.hyphen
    return goes_on


def _first_note(column: Column) -> ET.Element:
    """Of the notes which start together, the one of the first voice and without <chord/>."""
    return min(column.notes, key=lambda n: (_number(n.findtext("voice") or "1"), n.find("chord") is not None))


def add_lyrics(root: ET.Element, pages: list[Any], texts: list[list[Word]], ocr: Any = None) -> dict[str, int]:
    """
    Write the lyrics of the pages into homr's MusicXML. texts are the words of each page, empty where the page is a
    picture: those are read with OCR. Returns how many syllables were placed and how many were not.
    """
    import cv2

    placed = missed = 0
    part_staves = [max((_number(n.findtext("staff") or "1") for n in p.iter("note")), default=1) for p in root.findall("part")]
    by_page: dict[int, list[Line]] = {}
    for line in read_lines(root):
        by_page.setdefault(line.page, []).append(line)
    open_words: dict[tuple[int, int, bool], bool] = {}  # (part, verse, above): a word goes on into the next system
    for page_no in sorted(by_page):
        if page_no >= len(pages):
            continue
        gray = cv2.cvtColor(pages[page_no], cv2.COLOR_BGR2GRAY) if pages[page_no].ndim == 3 else pages[page_no]
        staves = find_staves(gray)
        lines = by_page[page_no]
        _place_lines(lines, staves)
        page_words = texts[page_no] if page_no < len(texts) else []
        rows_of, limits_of = _rows_by_line(gray, staves, lines, page_words, part_staves, ocr)
        for system in sorted({line.system for line in lines}):
            group = [line for line in lines if line.system == system and line.on_page]
            if not group:
                continue
            count = len({c.measure for line in group for c in line.columns})
            first = min(c.measure for line in group for c in line.columns)
            bars = _bar_ranges(gray, [line.on_page for line in group if line.on_page], count, group)
            for line in group:
                staff = line.on_page
                limits = limits_of.get(id(line))
                if staff is not None and limits is not None:
                    heads = find_noteheads(gray, staff, *limits)
                    place_columns(line.columns, heads, bars, first, staff.unit)
            for line in sorted(group, key=lambda g: g.part):
                rows = rows_of.get(id(line))
                staff = line.on_page
                if not rows or staff is None:
                    continue
                verses = {False: 0, True: 0}
                read = [(syllables(row), above, other) for row, above, other in rows]
                most = max((len(found) for found, _, _ in read), default=0)
                for found, above, other in read:
                    if not found or len(found) * 4 < most:
                        continue  # next to a line of lyrics, a word or two are a direction
                    verses[above] += 1
                    verse = verses[above] if not above else 1 + verses[False] + verses[True]
                    pairs = place_syllables(found, line.columns, staff.unit)
                    key = (line.part, verses[above], above)
                    open_words[key] = _write_all(pairs, verse, above, open_words.get(key, False))
                    placed += len(pairs)
                    done = {id(s) for s, _ in pairs}
                    rest = [s for s in found if id(s) not in done]
                    if other is not None and other.on_page is not None and len(rest) > 1:
                        # Words between two voices which the upper one doesn't sing
                        pairs = place_syllables(rest, other.columns, staff.unit)
                        _write_all(pairs, 1, True, False)
                        placed += len(pairs)
                        rest = rest[len(pairs) :]
                    missed += len(rest)
    return {"placed": placed, "missed": missed}


def _bar_ranges(gray: Any, staves: list[Staff], count: int, group: list[Line]) -> list[float]:
    """The borders of the bars of a system, or nothing if they don't agree with homr's number of bars."""
    found = find_barlines(gray, staves)
    left, right = min(s.left for s in staves), max(s.right for s in staves)
    unit = staves[0].unit
    inner = [x for x in found if left + 3 * unit < x < right - 1.5 * unit]
    first = min(c.measure for line in group for c in line.columns)
    last = max(c.measure for line in group for c in line.columns)
    count = max(count, last - first + 1)
    return [left, *inner, right + unit] if len(inner) == count - 1 else []


def _rows_by_line(
    gray: Any, staves: list[Staff], lines: list[Line], page_words: list[Word], part_staves: list[int], ocr: Any
) -> tuple[dict[int, list[tuple[list[Word], bool, Line | None]]], dict[int, tuple[float, float]]]:
    """
    The sung rows of every line of a voice: (row, whether it stands above the staff, the voice on its other side), and
    the heights between which its notes are, which end where the words begin.
    """
    by_staff = {id(line.on_page): line for line in lines if line.on_page}

    def voice(staff: Staff | None) -> Line | None:
        line = by_staff.get(id(staff)) if staff else None
        return line if line and part_staves[line.part] == 1 else None

    result: dict[int, list[tuple[list[Word], bool, Line | None]]] = {}
    limits: dict[int, tuple[float, float]] = {}
    for line in by_staff.values():
        if voice(line.on_page) and line.on_page:
            limits[id(line)] = (line.on_page.top - 4 * line.on_page.unit, line.on_page.bottom + 4 * line.on_page.unit)
    ordered = sorted(staves, key=lambda s: s.top)
    for i in range(-1, len(ordered)):
        upper = ordered[i] if i >= 0 else None
        lower = ordered[i + 1] if i + 1 < len(ordered) else None
        if voice(upper) is None and voice(lower) is None:
            continue
        near = upper or lower
        assert near is not None
        y1 = upper.bottom + 0.4 * upper.unit if upper else max(0.0, near.top - 7 * near.unit)
        y2 = lower.top - 0.4 * lower.unit if lower else min(float(gray.shape[0]), near.bottom + 12 * near.unit)
        y2 = min(y2, y1 + 24 * near.unit) if voice(upper) and not voice(lower) else y2
        if page_words:
            words = [w for w in page_words if y1 <= w.y <= y2]
        elif ocr is not None:
            words = words_from_ocr(gray, near, y1, y2, ocr)
        else:
            words = []
        for row in _rows(words, near.unit):
            if not _is_sung(row):
                continue
            y = statistics.median(w.y for w in row)
            to_upper = y - upper.bottom if upper else float("inf")
            to_lower = lower.top - y if lower else float("inf")
            above = voice(lower) is not None and (voice(upper) is None or to_lower < 0.5 * to_upper)
            line, distance = (voice(lower), to_lower) if above else (voice(upper), to_upper)
            if line is None or distance > (5 if above else 9) * near.unit:
                continue
            if above and sum(len(s.text) > 1 for s in syllables(row)) < 2:
                continue  # a direction, or the letter of a section
            other = None if above else voice(lower)
            result.setdefault(id(line), []).append((row, above, other))
            top, bottom = min(w.y1 for w in row), max(w.y2 for w in row)
            for side, is_lower in ((voice(upper), False), (voice(lower), True)):
                if side is not None:
                    a, b = limits[id(side)]
                    limits[id(side)] = (max(a, bottom), b) if is_lower else (a, min(b, top))
    return result, limits


def texts_of(scan: Path, dpi: float, offsets: list[tuple[float, float]]) -> list[list[Word]]:
    """The words of every page of a PDF, empty lists for pictures."""
    if scan.suffix.lower() != ".pdf":
        return []
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(scan))
    try:
        result = []
        for i, page in enumerate(pdf):
            words = words_from_pdf(page, dpi / 72.0, offsets[i] if i < len(offsets) else (0.0, 0.0))
            # A stamp on a scanned page isn't its lyrics
            result.append(words if sum(len(w.text) for w in words) >= 30 else [])
        return result
    finally:
        pdf.close()
