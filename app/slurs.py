"""Slurs: put over notes, taken off, and kept on the notes that are left when one of their ends goes."""

import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import edit
from .edit import EditError, Event, Place


@dataclass
class End:
    """Where a slur starts or stops."""

    index: int
    time: int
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
            for note in event.notes:
                found += [End(index, event.onset, event, note, m) for m in note.iter("slur") if m.get("type") in ("start", "stop")]
    return found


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
                for note in event.notes:
                    if note.get("id") == note_id:
                        return index, event, note
    raise EditError("A slur ends in the part it starts in.")


def slur(_: ET.Element, place: Place, value: object) -> str:
    """Take off the slur that starts here or, with the id of another note, put one up to that note."""
    part = place.part
    mine = [p for p in pairs(part) if p[0].note in place.event.notes]
    selected = place.note.get("id") or ""
    if value is None:
        if not mine:
            raise EditError("No slur starts here.")
        for start, stop in mine:
            _remove(start.note, start.mark)
            _remove(stop.note, stop.mark)
        return selected
    ends = [_place(part, selected), _place(part, str(value))]
    if any(e.is_rest for _, e, _ in ends):
        raise EditError("A slur goes from note to note.")
    ends.sort(key=lambda e: (e[0], e[1].onset))
    (first, one, _), (last, two, _) = ends
    if (first, one.onset) == (last, two.onset):
        raise EditError("A slur needs a later note to end on.")
    if any(a.index == first and a.note in one.notes and b.index == last and b.note in two.notes for a, b in pairs(part)):
        raise EditError("These notes have a slur already.")
    paired = {id(m) for p in pairs(part) for m in (p[0].mark, p[1].mark)}
    for event, kind in ((one, "start"), (two, "stop")):
        for note in event.notes:  # half of a slur, which isn't drawn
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
    _add(one.notes[0], ET.Element("slur", type="start", number=number))
    _add(two.notes[0], ET.Element("slur", type="stop", number=number))
    return selected


def starting_in(part: ET.Element, index: int) -> dict[str, str]:
    """The notes of a bar that have a slur start on them, and where it stops. Any note of a chord counts."""
    found = {}
    for start, stop in pairs(part):
        if start.index == index:
            for note in start.event.notes:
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


def make_way(place: Place, whole: bool) -> None:
    """
    Before a note goes, or its whole chord: the slurs that start or stop on it go to the next or last note under them,
    or go as well.
    """
    if place.event.is_rest:
        return
    if len(place.event.notes) > 1 and not whole:
        other = next(n for n in place.event.notes if n is not place.note)
        for mark in list(place.note.iter("slur")):
            _remove(place.note, mark)
            _add(other, mark)
        return
    for start, stop in pairs(place.part):
        for end, far, step in ((start, stop, 1), (stop, start, -1)):
            if end.note not in place.event.notes:
                continue
            near = _neighbour(place.part, end.index, end.event, step)
            _remove(end.note, end.mark)
            there, limit = (near[0], near[1].onset) if near else None, (far.index, far.time)
            if near and there and (there < limit if step > 0 else there > limit):
                _add(near[1].notes[0], end.mark)
            else:
                _remove(far.note, far.mark)
    for note in place.event.notes:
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
