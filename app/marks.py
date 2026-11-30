"""Signs on notes: holds, breaths, articulations, ornaments and rolled chords."""

import xml.etree.ElementTree as ET
from typing import Any

from . import edit, slurs
from .edit import EditError, Place

# Where MusicXML keeps each sign; None for one that stands in the notations by itself
PARENT: dict[str, str | None] = {
    "fermata": None,
    "arpeggiate": None,
    **dict.fromkeys(("breath-mark", "caesura", "staccato", "staccatissimo", "tenuto", "accent", "strong-accent"), "articulations"),
    **dict.fromkeys(("trill-mark", "mordent", "inverted-mordent", "turn"), "ornaments"),
}
# Of these, a note has one
_EITHER = (
    {"breath-mark", "caesura"},
    {"staccato", "staccatissimo"},
    {"accent", "strong-accent"},
    {"trill-mark", "mordent", "inverted-mordent", "turn"},
)


def _found(note: ET.Element, name: str) -> list[tuple[ET.Element, ET.Element]]:
    """The sign on a note, with what it stands in."""
    parent = PARENT[name]
    holders = [h for n in note.findall("notations") for h in ([n] if parent is None else n.findall(parent))]
    return [(h, sign) for h in holders for sign in h.findall(name)]


def of(note: ET.Element) -> list[str]:
    return [name for name in PARENT if _found(note, name)]


def _take_off(note: ET.Element, name: str) -> None:
    for holder, sign in _found(note, name):
        holder.remove(sign)
        for notations in note.findall("notations"):
            if holder is not notations and holder in list(notations) and len(holder) == 0:
                notations.remove(holder)
            if len(notations) == 0:
                note.remove(notations)


def _put_on(note: ET.Element, name: str, sign: ET.Element | None = None) -> None:
    if sign is None:
        sign = ET.Element(name)
        if name == "fermata":
            sign.set("type", "upright")
        elif name == "breath-mark":
            sign.text = "comma"
    parent = PARENT[name]
    if parent is None:
        slurs._add(note, sign)
        return
    holder = note.find(f"notations/{parent}")
    if holder is None:
        holder = ET.Element(parent)
        slurs._add(note, holder)
    holder.append(sign)


def toggle(_: ET.Element, place: Place, value: Any) -> str:
    """Put a sign on a note or its chord, or take it off."""
    event, name = place.event, str(value)
    if name not in PARENT:
        raise EditError("Unknown sign.")
    if event.is_rest and name != "fermata":
        raise EditError("Only a fermata can stand on a rest.")
    if any(_found(n, name) for n in event.notes):
        for note in event.notes:
            _take_off(note, name)
    else:
        if name == "arpeggiate" and len(event.notes) < 2:
            raise EditError("Only a chord can be rolled.")
        for others in _EITHER:
            if name in others:
                for other in others - {name}:
                    for note in event.notes:
                        _take_off(note, other)
        for note in event.notes if name == "arpeggiate" else event.notes[:1]:
            _put_on(note, name)
    edit.write_bar(place.bar)
    return place.note.get("id") or ""


def hand_over(place: Place) -> None:
    """Before a note leaves its chord: the chord keeps its signs."""
    if place.grace or len(place.event.notes) < 2:
        return
    other = next(n for n in place.event.notes if n is not place.note)
    for name in of(place.note):
        if name != "arpeggiate" and not _found(other, name):
            sign = _found(place.note, name)[0][1]
            _take_off(place.note, name)
            _put_on(other, name, sign)
