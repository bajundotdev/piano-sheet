"""Slurs: put over notes, taken off, and kept on the notes that are left when one of their ends goes."""

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction

from . import edit, graces
from .edit import EditError, Event, Place


@dataclass
class End:
    """Where a slur starts or stops."""

    index: int
    time: Fraction
    event: Event
    note: ET.Element
    mark: ET.Element

    @property
    def number(self) -> str:
        return self.mark.get("number", "1")


def _ends(part: ET.Element) -> list[End]:
    found = []
    for index, measure in enumerate(part.findall("measure")):
        if measure.find("note/notations/slur") is None:
            continue
        for event in edit.read_bar_safely(measure).events:
            for note in [*event.graces, *event.notes]:
                found += [End(index, _time(event, note), event, note, m) for m in note.iter("slur") if m.get("type") in ("start", "stop")]
    return found


def _time(event: Event, note: ET.Element) -> Fraction:
    """When a note comes; grace notes one after the other just before theirs."""
    before = next((len(event.graces) - i for i, g in enumerate(event.graces) if g is note), 0)
    return event.onset - Fraction(before, 1000)


def pairs(part: ET.Element) -> list[tuple[End, End]]:
    """The slurs that have both ends. A scan often has only one of them read."""
    open_: list[End] = []
    found = []
    # By time: a slur from a lower voice to the upper one stops before it starts in the file
    for end in sorted(_ends(part), key=lambda e: (e.index, e.time, e.mark.get("type") != "stop")):
        if end.mark.get("type") == "start":
            open_.append(end)
            continue
        fits = [o for o in open_ if o.number == end.number and (o.index, o.time) < (end.index, end.time)]
        own = [o for o in fits if o.event.key == end.event.key] or [o for o in fits if o.event.staff == end.event.staff] or fits
        if own:
            open_.remove(own[-1])
            found.append((own[-1], end))
    return found


def _remove(note: ET.Element, mark: ET.Element) -> None:
    for notations in note.findall("notations"):
        if mark in list(notations):
            notations.remove(mark)
        if len(notations) == 0:
            note.remove(notations)


def _add(note: ET.Element, mark: ET.Element) -> None:
    notations = note.find("notations")
    if notations is None:
        notations = ET.Element("notations")
        # like edit._tidy: after the beams, before the lyrics and comments
        at = next((i for i, c in enumerate(note) if not isinstance(c.tag, str) or c.tag in ("lyric", "play", "listen")), len(note))
        note.insert(at, notations)
    notations.append(mark)


def _place(part: ET.Element, note_id: str) -> tuple[int, Event, ET.Element]:
    for index, measure in enumerate(part.findall("measure")):
        if any(n.get("id") == note_id for n in measure.findall("note")):
            for event in edit.read_bar_safely(measure).events:
                for note in [*event.graces, *event.notes]:
                    if note.get("id") == note_id:
                        return index, event, note
    raise EditError("A slur ends in the part it starts in.")


def slur(_: ET.Element, place: Place, value: object) -> str:
    """Take off the slur that starts here or, with the id of another note, put one up to that note."""
    part = place.part
    mine = [p for p in pairs(part) if p[0].note in _together(place.event, place.note)]
    selected = place.note.get("id") or ""
    if value is None:
        if not mine:
            raise EditError("No slur starts here.")
        for start, stop in mine:
            _remove(start.note, start.mark)
            _remove(stop.note, stop.mark)
        return selected
    ends = [_place(part, selected), _place(part, str(value))]
    if any(e.is_rest and n in e.notes for _, e, n in ends):
        raise EditError("A slur goes from note to note.")
    ends.sort(key=lambda e: (e[0], _time(e[1], e[2])))
    (first, one_event, one_note), (last, two_event, two_note) = ends
    one, two = _together(one_event, one_note), _together(two_event, two_note)
    if one == two:
        raise EditError("A slur needs a later note to end on.")
    if any(a.index == first and a.note in one and b.index == last and b.note in two for a, b in pairs(part)):
        raise EditError("These notes have a slur already.")
    paired = {id(m) for p in pairs(part) for m in (p[0].mark, p[1].mark)}
    for notes, kind in ((one, "start"), (two, "stop")):
        for note in notes:  # half of a slur, which isn't drawn
            for mark in [m for m in note.iter("slur") if m.get("type") == kind and id(m) not in paired]:
                _remove(note, mark)
    # Not a number that is used by what it goes over, or by half a slur before or after
    used = {e.number for e in _ends(part) if first <= e.index <= last}
    used |= {a.number for a, b in pairs(part) if a.index <= last and b.index >= first}
    whole = {id(m) for p in pairs(part) for m in (p[0].mark, p[1].mark)}
    used |= {e.number for e in _ends(part) if id(e.mark) not in whole}
    number = next((str(k) for k in range(1, 17) if str(k) not in used), None)
    if number is None:
        raise EditError("There are too many slurs here.")
    _add(one[0], ET.Element("slur", type="start", number=number))
    _add(two[0], ET.Element("slur", type="stop", number=number))
    return selected


def _together(event: Event, note: ET.Element) -> list[ET.Element]:
    """The notes that are played with a note: its chord."""
    return next((g for g in graces.chords(event.graces) if note in g), event.notes)


def starting_in(part: ET.Element, index: int) -> dict[str, str]:
    """The notes of a bar that have a slur start on them, and where it stops. Any note of a chord counts."""
    found = {}
    for start, stop in pairs(part):
        if start.index == index:
            for note in _together(start.event, start.note):
                found[note.get("id") or ""] = stop.note.get("id") or ""
    return found


def _neighbour(part: ET.Element, index: int, event: Event, step: int) -> tuple[int, Event] | None:
    """The next note of the voice in a direction, over rests."""
    measures = part.findall("measure")
    at = index
    while 0 <= at < len(measures):
        events = [e for e in edit.read_bar_safely(measures[at]).events if e.key == event.key and not e.is_rest]
        if at == index:
            events = [e for e in events if (e.onset - event.onset) * step > 0]
        if events:
            events.sort(key=lambda e: e.onset * step)
            return at, events[0]
        at += step
    return None


def _next_note(place: Place, end: End, step: int) -> tuple[int, Fraction, ET.Element] | None:
    """The note before or after one that goes: grace notes of the same note first."""
    event = end.event
    if place.grace:
        groups = [*graces.chords(event.graces), event.notes]
        at = next(i for i, g in enumerate(groups) if end.note in g) + step
        if 0 <= at < len(groups) and not (at == len(groups) - 1 and event.is_rest):
            return end.index, _time(event, groups[at][0]), groups[at][0]
    near = _neighbour(place.part, end.index, event, step)
    return (near[0], Fraction(near[1].onset), near[1].notes[0]) if near else None


def make_way(place: Place, whole: bool) -> None:
    """
    Before a note goes, or its whole chord: the slurs that start or stop on it go to the next or last note under them,
    or go as well.
    """
    if place.event.is_rest and not place.grace:
        return
    together = _together(place.event, place.note)
    if len(together) > 1 and not whole:
        other = next(n for n in together if n is not place.note)
        for mark in list(place.note.iter("slur")):
            _remove(place.note, mark)
            _add(other, mark)
        return
    for start, stop in pairs(place.part):
        for end, far, step in ((start, stop, 1), (stop, start, -1)):
            if end.note not in together:
                continue
            near = _next_note(place, end, step)
            _remove(end.note, end.mark)
            there, limit = near[:2] if near else None, (far.index, far.time)
            if near and there and (there < limit if step > 0 else there > limit):
                _add(near[2], end.mark)
            else:
                _remove(far.note, far.mark)
    for note in together:
        for mark in list(note.iter("slur")):
            _remove(note, mark)


def outside(part: ET.Element, index: int) -> list[End]:
    """The ends in other bars of slurs that start or stop in a bar."""
    return [far for a, b in pairs(part) for near, far in ((a, b), (b, a)) if near.index == index != far.index]


def mend(part: ET.Element, ends: list[End]) -> None:
    """Take off the ends that have lost their other end."""
    if not ends:
        return
    now = _ends(part)
    whole = {id(m) for p in pairs(part) for m in (p[0].mark, p[1].mark)}
    lost = {id(e.mark) for e in ends} - whole
    for end in now:  # where they are now: an end may have gone to another note
        if id(end.mark) in lost:
            _remove(end.note, end.mark)
