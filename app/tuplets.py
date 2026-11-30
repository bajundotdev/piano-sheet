"""
Triplets and duplets: made of notes that were read without one, or in the time of one note, and kept together when one
of their notes changes.
"""

import xml.etree.ElementTree as ET
from collections.abc import Callable
from fractions import Fraction
from typing import Any

from . import edit
from .edit import Bar, EditError, Event, Place

# So many notes in the time of so many
RATIOS = {3: 2, 2: 3}
NAMES = {3: "triplet", 2: "duplet"}


def written(event: Event) -> Fraction:
    """The value as it is printed, without the tuplet."""
    note = event.notes[0]
    if note.findtext("type") not in edit.TYPES:
        raise EditError("This has no plain value. Choose its length first.")
    return edit.value(note)


def group_of(bar: Bar, event: Event) -> list[Event] | None:
    """The notes and rests of the tuplet an event is in."""
    return next((g for g in edit.tuplet_groups(bar, event.key) if event in g), None)


def _simple(group: list[Event]) -> None:
    for event in group:
        if any(len(list(n.iter("tuplet"))) > 1 or any(t.get("number", "1") != "1" for t in n.iter("tuplet")) for n in event.notes):
            raise EditError("A tuplet inside of another can't be changed yet.")


def complete(events: list[Event], actual: int) -> bool:
    """Whether notes fill a tuplet: as many of one of their values as it has notes."""
    total = sum((written(e) for e in events), Fraction(0))
    return any(total == actual * Fraction(edit.TYPES[e.notes[0].findtext("type") or ""]) for e in events)


# ---------- marks ----------


def _modify(event: Event, ratio: tuple[int, int] | None) -> None:
    for note in event.notes:
        for element in note.findall("time-modification"):
            note.remove(element)
        edit._strip(note, "tuplet")
        if ratio:
            element = ET.SubElement(note, "time-modification")
            for tag, number in zip(("actual-notes", "normal-notes"), ratio):
                ET.SubElement(element, tag).text = str(number)


def mark(group: list[Event]) -> None:
    """A tuplet starts at its first note and stops at its last."""
    for event in group:
        for note in event.notes:
            edit._strip(note, "tuplet")
    if len(group) < 2:
        return
    for event, kind in ((group[0], "start"), (group[-1], "stop")):
        note = event.notes[0]
        notations = note.find("notations")
        if notations is None:
            notations = ET.SubElement(note, "notations")
        ET.SubElement(notations, "tuplet", type=kind)


def _ratio(event: Event) -> tuple[int, int]:
    ratio = edit.tuplet_ratio(event)
    if ratio is None:
        raise EditError("This isn't in a tuplet.")
    return ratio


# ---------- rests and times ----------


def _rests(amount: Fraction, like: Event, ratio: tuple[int, int] | None) -> list[Event]:
    """Rests of a written length, in a tuplet or not. Their times are given later."""
    result = []
    for kind, quarters in edit.TYPES.items():
        while amount >= quarters:
            note = ET.Element("note", id=edit._new_id())
            ET.SubElement(note, "rest")
            for tag, text in (("duration", "0"), ("voice", like.voice), ("type", kind), ("staff", like.staff)):
                ET.SubElement(note, tag).text = text
            event = Event(0, 0, like.staff, like.voice, [note])
            if ratio:
                _modify(event, ratio)
            result.append(event)
            amount -= quarters
    if amount:
        raise EditError("That leaves a rest too short to write.")
    return result


def _finer(place: Place, events: list[Event], extra: Fraction = Fraction(0)) -> int:
    """Divisions in which all lengths are whole numbers. The bar is written and read again if they change."""
    divisions = edit.divisions_at(place.part, place.index)
    lengths = [edit._quarters(e.notes[0]) for e in events] + [extra]
    factor = 1
    while any((q * divisions * factor).denominator != 1 for q in lengths):
        factor += 1
        if factor > 64:
            raise EditError("These lengths can't be written together.")
    if factor > 1:
        edit._scale(place.part, factor)
        for event in place.bar.events:
            event.onset *= factor
            event.duration *= factor
            for note in event.notes:
                element = note.find("duration")
                # those taken out of their bar aren't reached by _scale
                if element is not None:
                    element.text = str(event.duration)
        place.bar.others = [(t * factor, o) for t, o in place.bar.others]
    return divisions * factor


def _settle(place: Place, start: int, end: int, events: list[Event]) -> None:
    """
    Give events, which took the time from start to end, the lengths they say they have. Rests after them make up for
    the difference if the voice filled its bar; otherwise what follows moves, as after any change of a length.
    """
    bar, key = place.bar, events[0].key
    before = edit.divisions_at(place.part, place.index)
    divisions = _finer(place, events)
    start, end = start * divisions // before, end * divisions // before
    outside = [e for e in bar.events if e.key == key and e not in events]
    exact = max([end, *(e.end for e in outside)]) == edit.bar_length(place.part, place.index)
    position = start
    for event in events:
        event.onset, event.duration = position, int(edit._quarters(event.notes[0]) * divisions)
        for note in event.notes:
            element = note.find("duration")
            if element is None:
                element = ET.SubElement(note, "duration")
            element.text = str(event.duration)
        position = event.end
    bar.events = [e for e in bar.events if e not in events] + events
    if exact and _absorb(place, key, end, position, divisions):
        return
    if edit._is_second(Place(place.part, place.index, bar, events[0], events[0].notes[0])):
        for other in sorted((e for e in outside if e.onset >= end), key=lambda e: e.onset):
            if other.onset >= position:
                break
            other.onset = position
            position = other.end
    else:
        for other in outside:
            if other.onset >= end:
                other.onset += position - end


def _absorb(place: Place, key: tuple[str, str], old_end: int, new_end: int, divisions: int) -> bool:
    """Let the rests that follow become longer or shorter. Whether they could."""
    if old_end == new_end:
        return True
    bar = place.bar
    rests, at = [], old_end
    while True:
        rest = next((e for e in bar.events if e.key == key and e.onset == at and e.is_rest and e.duration), None)
        if rest is None or edit.tuplet_ratio(rest) or rest in rests:
            break
        rests.append(rest)
        at = rest.end
        if at >= new_end:
            break
    if not rests or at < new_end or any(r.graces for r in rests):
        return False
    left = Fraction(at - new_end, divisions)
    try:
        fresh = _rests(left, rests[0], None)
    except EditError:
        return False
    if any((edit._quarters(e.notes[0]) * divisions).denominator != 1 for e in fresh):
        return False
    bar.events = [e for e in bar.events if e not in rests]
    position = new_end
    for event in reversed(fresh) if new_end % max(1, divisions) else fresh:  # short ones first up to the beat
        event.onset, event.duration = position, int(edit._quarters(event.notes[0]) * divisions)
        for note in event.notes:
            element = note.find("duration")
            if element is not None:
                element.text = str(event.duration)
        position = event.end
        bar.events.append(event)
    return True


def _finish(place: Place, key: tuple[str, str]) -> None:
    edit.show_accidentals(place.part, place.index, place.bar, key[0])
    edit.rebeam(place.part, place.index, place.bar, key)
    edit.write_bar(place.bar)


# ---------- making one and taking it off ----------


def toggle(_: ET.Element, place: Place, value: Any) -> str:
    """Make a tuplet of this note and those after it, or in the time of this note; or take its tuplet off."""
    actual = int(value)
    if actual not in RATIOS:
        raise EditError("Only triplets and duplets can be made.")
    group = group_of(place.bar, place.event)
    selected = place.note.get("id") or ""
    if group:
        _simple(group)
        selected = _take_off(place, group)
    else:
        members = _members(place, actual)
        if members:
            start, end = members[0].onset, members[-1].end
            for event in members:
                _modify(event, (actual, RATIOS[actual]))
            mark(members)
            _settle(place, start, end, members)
        else:
            _split(place, actual)
    _finish(place, place.event.key)
    return selected


def _members(place: Place, actual: int) -> list[Event] | None:
    """The notes from this one on that make a tuplet, unless the bar adds up as it is."""
    bar, key = place.bar, place.event.key
    voice = sorted((e for e in bar.events if e.key == key), key=lambda e: e.onset)
    run: list[Event] = []
    for event in voice[voice.index(place.event) :]:
        if (run and event.onset != run[-1].end) or edit.tuplet_ratio(event) or event.notes[0].findtext("type") not in edit.TYPES:
            break
        run.append(event)
    options = []
    if len(run) >= actual and len({e.notes[0].findtext("type") for e in run[:actual]}) == 1 and complete(run[:actual], actual):
        options.append(run[:actual])
    options += [run[:k] for k in range(2, min(len(run), 2 * actual) + 1) if complete(run[:k], actual) and run[:k] not in options]
    options = [o for o in options if sum(not e.is_rest for e in o) > 1]
    if not options:
        return None
    divisions = edit.divisions_at(place.part, place.index)
    total, wanted = max(e.end for e in voice), edit.bar_length(place.part, place.index)

    def after(option: list[Event]) -> Fraction:
        length = sum((written(e) for e in option), Fraction(0))
        return total + length * divisions * (Fraction(RATIOS[actual], actual) - 1)

    exact = next((o for o in options if after(o) == wanted), None)
    if exact:
        return exact
    if total != wanted:
        return options[0]
    # The bar adds up already: rests may take or give the difference, notes may not
    for option in options:
        following = next((e for e in voice if e.onset == option[-1].end), None)
        if following is not None and following.is_rest:
            return option
    return None


def _split(place: Place, actual: int) -> None:
    """A tuplet in the time of this note, which becomes its first; the others are rests."""
    event = place.event
    normal = RATIOS[actual]
    part = written(event) / normal
    kind = next((k for k, q in edit.TYPES.items() if q == part), None)
    if kind is None:
        hint = "a plain value" if actual == 3 else "a dotted value"
        raise EditError(f"Choose the first of the notes of the {NAMES[actual]}, or one note of {hint} to divide.")
    for note in event.notes:
        if "start" in edit._tie_types(note):
            partner = edit.tie_partner(place, note, 1, "stop")
            edit._untie(note, "start")
            if partner is not None:
                edit._untie(partner[0], "stop")
        edit._set_type(note, kind, 0)
    start, end = event.onset, event.end
    ratio = (actual, normal)
    _modify(event, ratio)
    rest = [r for _ in range(actual - 1) for r in _rests(part, event, ratio)]
    members = [event, *rest]
    mark(members)
    _settle(place, start, end, members)


def _take_off(place: Place, group: list[Event]) -> str:
    start, end = group[0].onset, group[-1].end
    divisions = edit.divisions_at(place.part, place.index)
    whole = Fraction(end - start, divisions)
    plain = next(((k, d) for k, q in edit.TYPES.items() for d in (0, 1) if q * (2 - Fraction(1, 2**d)) == whole), None)
    if all(e.is_rest for e in group[1:]) and plain:  # nothing was put into it but its first note
        kept = group[0]
        _modify(kept, None)
        for note in kept.notes:
            edit._set_type(note, *plain)
        place.bar.events = [e for e in place.bar.events if e not in group[1:]]
        _settle(place, start, end, [kept])
        return kept.notes[0].get("id") or ""
    for event in group:
        _modify(event, None)
    _settle(place, start, end, group)
    return place.note.get("id") or ""


# ---------- notes of a tuplet ----------


def _op_type(place: Place, group: list[Event], value: Any) -> str:
    if value not in edit.TYPES:
        raise EditError("Unknown note value.")
    return _change(place, group, value, 0)


def _op_dot(place: Place, group: list[Event], _: Any) -> str:
    written(place.event)
    return _change(place, group, place.note.findtext("type") or "", 0 if place.note.findall("dot") else 1)


def _change(place: Place, group: list[Event], kind: str, dots: int) -> str:
    """Another length inside of the tuplet: its rests make room, or fill what is left."""
    event, ratio = place.event, _ratio(place.event)
    start, end = group[0].onset, group[-1].end
    was_complete = complete(group, ratio[0])
    old = written(event)
    for note in event.notes:
        edit._set_type(note, kind, dots)
    grown = written(event) - old
    i = group.index(event)
    members = list(group)
    if grown > 0:
        rests = []
        for other in group[i + 1 :]:
            if not other.is_rest or sum((written(r) for r in rests), Fraction(0)) >= grown:
                break
            rests.append(other)
        room = sum((written(r) for r in rests), Fraction(0))
        if rests and room >= grown:
            members[i + 1 : i + 1 + len(rests)] = _rests(room - grown, event, ratio)
    elif grown < 0 and was_complete:
        members[i + 1 : i + 1] = _rests(-grown, event, ratio)
    place.bar.events = [e for e in place.bar.events if e not in group]
    place.bar.events.extend(members)
    mark(members)
    _settle(place, start, end, members)
    return place.note.get("id") or ""


def _op_delete(place: Place, group: list[Event], _: Any) -> str:
    """A note out of a tuplet leaves a rest, unless the tuplet has too much in it."""
    event = place.event
    if len(event.notes) > 1:
        edit._drop_ties(place, place.note)
        event.notes.remove(place.note)
        for element in event.notes[0].findall("chord"):
            event.notes[0].remove(element)
        mark(group)
        return event.notes[0].get("id") or ""
    actual = _ratio(event)[0]
    left = [e for e in group if e is not event]
    if not event.is_rest and not complete(left, actual):
        return edit._op_rest(place, None)
    if event.is_rest and not any(not e.is_rest for e in group):  # an empty tuplet is a rest
        return _take_off(place, group)
    start, end = group[0].onset, group[-1].end
    edit._drop_ties(place, place.note)
    place.bar.events.remove(event)
    if event.graces:
        left[min(group.index(event), len(left) - 1)].graces[:0] = event.graces
    mark(left)
    if len(left) == 1:
        _modify(left[0], None)
    _settle(place, start, end, left)
    return left[min(group.index(event), len(left) - 1)].notes[0].get("id") or ""


def _op_insert(place: Place, group: list[Event], _: Any) -> str:
    """Another note like this one: in the tuplet if that isn't full yet, else after it."""
    event, ratio = place.event, _ratio(place.event)
    full = complete(group, ratio[0])
    new = ET.Element("note", id=edit._new_id())
    for child in place.note:
        if child.tag in ("pitch", "rest", "duration", "voice", "type", "dot", "staff"):
            new.append(edit._copy(child))
    added = Event(0, 0, event.staff, event.voice, [new])
    if "start" in edit._tie_types(place.note):
        edit._drop_ties(place, place.note)
    start, end = group[0].onset, group[-1].end
    if full:
        start = end
        members = [added]
    else:
        _modify(added, ratio)
        i = group.index(event) + 1
        members = [*group[:i], added, *group[i:]]
        mark(members)
    place.bar.events.append(added)
    _settle(place, start, end, members)
    return new.get("id") or ""


_OPS: dict[str, Callable[[Place, list[Event], Any], str]] = {
    "type": _op_type,
    "dot": _op_dot,
    "delete": _op_delete,
    "insert": _op_insert,
}


def handles(place: Place, op: str) -> bool:
    group = group_of(place.bar, place.event) if op in _OPS else None
    return group is not None and len(group) > 1 and all(e.notes[0].findtext("type") in edit.TYPES for e in group)


def apply(place: Place, op: str, value: Any) -> str:
    """A correction of a note in a tuplet."""
    group = group_of(place.bar, place.event) or []
    _simple(group)
    key = place.event.key
    selected = _OPS[op](place, group, value)
    _finish(place, key)
    return selected


# ---------- placing ----------


def place_in(bar: Bar, rest: Event, note: ET.Element) -> Event:
    """A note in the place of a rest of a tuplet, with its length."""
    for tag in ("duration", "type", "dot", "time-modification"):
        for element in note.findall(tag):
            note.remove(element)
        for element in rest.notes[0].findall(tag):
            note.append(edit._copy(element))
    group = group_of(bar, rest) or [rest]
    event = Event(rest.onset, rest.duration, rest.staff, rest.voice, [note], rest.graces)
    bar.events[bar.events.index(rest)] = event
    mark([event if e is rest else e for e in group])
    return event


def span(kind: str, actual: int) -> Fraction:
    """The time of a whole tuplet of this value."""
    return Fraction(edit.TYPES[kind]) * RATIOS[actual]


def fill(event: Event, kind: str, actual: int) -> list[Event]:
    """A new note that stands for the time of a tuplet, as its first note and rests."""
    ratio = (actual, RATIOS[actual])
    for note in event.notes:
        edit._set_type(note, kind, 0)
    _modify(event, ratio)
    members = [event, *(r for _ in range(actual - 1) for r in _rests(Fraction(edit.TYPES[kind]), event, ratio))]
    mark(members)
    at, duration = event.onset, event.duration // actual
    for i, member in enumerate(members):
        member.onset, member.duration = at + duration * i, duration
        for note in member.notes:
            element = note.find("duration")
            if element is not None:
                element.text = str(duration)
    return members
