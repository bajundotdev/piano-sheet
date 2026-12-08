"""The guesses in a handwritten reading: what the reader wasn't sure of, for the admin to confirm or correct.

homr writes them as comments in the MusicXML of a handwritten reading: `confidence: x` in a note or a time signature,
and `stem: none` in a note it found no stem for. Nothing here changes the music; a suggestion is applied only on a click.
"""

import re
import xml.etree.ElementTree as ET
from copy import deepcopy
from fractions import Fraction
from typing import Any

from . import barcheck, edit

UNSURE = 0.6  # a note or a time signature below this confidence is a guess
BEAT_TYPES = (1, 2, 4, 8, 16, 32)
MAX_BEATS = 12
# What a stemless note is tried as, in this order: the first that fills the bar is suggested
_TRIES = (("quarter", Fraction(1)), ("eighth", Fraction(1, 2)), ("half", Fraction(2)), ("16th", Fraction(1, 4)))
_ORDER = {"meter": 0, "stem": 1, "unsure": 2}
_CONFIDENCE = re.compile(r"^\s*confidence:\s*([0-9]*\.?[0-9]+)\s*$")
_STEMLESS = re.compile(r"^\s*stem:\s*none\s*$")


def _comments(element: ET.Element) -> list[str]:
    return [c.text or "" for c in element if not isinstance(c.tag, str)]


def _confidence(element: ET.Element) -> float | None:
    for text in _comments(element):
        if found := _CONFIDENCE.match(text):
            return float(found.group(1))
    return None


def _stemless(note: ET.Element) -> bool:
    return any(_STEMLESS.match(text) for text in _comments(note))


def clear(note: ET.Element) -> None:
    """Forget the reader's doubts about a note: it has been corrected."""
    for comment in [c for c in note if not isinstance(c.tag, str)]:
        if _CONFIDENCE.match(comment.text or "") or _STEMLESS.match(comment.text or ""):
            note.remove(comment)


def _odd_meter(time: ET.Element) -> bool:
    confidence = _confidence(time)
    if confidence is None:  # not written by the reader (printed, or set by the admin): trust it
        return False
    if confidence < UNSURE:
        return True
    beats = [int(b) for b in re.findall(r"\d+", time.findtext("beats", ""))]
    beat_type = time.findtext("beat-type", "").strip()
    return not beat_type.isdigit() or int(beat_type) not in BEAT_TYPES or sum(beats) > MAX_BEATS or not beats


def _fills(measure: ET.Element, divisions: int, stemless: list[ET.Element], quarters: Fraction) -> Fraction:
    """The length of a bar, in whole notes, if its stemless notes were all of one value."""
    copy = deepcopy(measure)
    originals = list(measure.iter("note"))
    for item in copy.iter():  # four times finer, so that a 16th is a whole number
        if item.tag in ("note", "backup", "forward") and item.find("duration") is not None:
            duration = item.find("duration")
            duration.text = str(int(duration.text or 0) * 4)  # type: ignore[union-attr]
    for note, original in zip(copy.iter("note"), originals):
        if any(original is s for s in stemless) and note.find("duration") is not None:
            note.find("duration").text = str(int(quarters * divisions * 4))  # type: ignore[union-attr]
    return barcheck._length(copy, divisions * 4)


def _suggestion(part: ET.Element, index: int, measure: ET.Element, stemless: list[ET.Element]) -> dict[str, Any]:
    divisions = edit.divisions_at(part, index)
    wanted = Fraction(edit.bar_length(part, index), 4 * divisions)
    for kind, quarters in _TRIES:
        if _fills(measure, divisions, stemless, quarters) == wanted:
            return {"type": kind, "dots": 0}
    return {"type": "quarter", "dots": 0, "fits": False}


def find(root: ET.Element) -> list[dict[str, Any]]:
    """Every guess of a reading: wrong-looking time signatures first, then stemless notes, then unsure ones."""
    found: list[dict[str, Any]] = []
    for part_number, part in enumerate(root.findall("part"), 1):
        for index, measure in enumerate(part.findall("measure")):
            where = {"bar": index + 1, "index": index, "part": part_number}
            if any(_odd_meter(time) for attributes in measure.findall("attributes") for time in attributes.findall("time")):
                found.append({"id": None, **where, "reason": "meter", "suggest": None})
            stemless = [n for n in measure.findall("note") if _stemless(n) and n.find("grace") is None]  # edit.apply refuses grace notes: that guess could never be cleared
            suggest = _suggestion(part, index, measure, stemless) if stemless else None
            for note in measure.findall("note"):
                if note in stemless:
                    found.append({"id": note.get("id"), **where, "reason": "stem", "suggest": dict(suggest or {})})
                else:
                    confidence = _confidence(note)
                    if confidence is not None and confidence < UNSURE:
                        found.append({"id": note.get("id"), **where, "reason": "unsure", "suggest": None})
    return sorted(found, key=lambda g: (_ORDER[g["reason"]], g["bar"]))
