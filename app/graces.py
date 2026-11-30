"""Grace notes: put before a note, changed, joined to groups, struck through, tied or slurred into their note, taken out."""

import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from . import edit
from .edit import Bar, EditError, Event, Place

KINDS = ("eighth", "16th", "32nd", "quarter")


def chords(graces: list[ET.Element]) -> list[list[ET.Element]]:
    """Grace notes that are played together."""
    groups: list[list[ET.Element]] = []
    for note in graces:
        if note.find("chord") is not None and groups:
            groups[-1].append(note)
        else:
            groups.append([note])
    return groups


def beam(graces: list[ET.Element]) -> None:
    """One beam over a group; a grace note alone has a flag."""
    groups = chords(graces)
    for note in graces:
        for element in note.findall("beam"):
            note.remove(element)
    if len(groups) < 2 or any(g[0].findtext("type") not in edit._BEAMS for g in groups):
        return
    edit._write_beams([Event(0, 0, "", "", g) for g in groups])


def _slash(note: ET.Element) -> bool:
    grace = note.find("grace")
    return grace is not None and grace.get("slash") == "yes"


def _set_slash(graces: list[ET.Element], on: bool) -> None:
    for note in graces:
        grace = note.find("grace")
        if grace is not None:
            grace.attrib.pop("slash", None)
            if on:
                grace.set("slash", "yes")
                grace.attrib.pop("steal-time-following", None)


def _new(step: str, octave: int, alter: int, kind: str, staff: str, voice: str, slash: bool) -> ET.Element:
    edit._check_range(step, octave, alter)
    note = ET.Element("note", id=edit._new_id())
    ET.SubElement(note, "grace")
    edit._set_pitch(note, step, octave, alter)
    ET.SubElement(note, "voice").text = voice
    ET.SubElement(note, "type").text = kind
    ET.SubElement(note, "staff").text = staff
    _set_slash([note], slash)
    return note


def _set_kind(graces: list[ET.Element], kind: str) -> None:
    for note in graces:
        for element in note.findall("type"):
            note.remove(element)
        ET.SubElement(note, "type").text = kind


def add(event: Event, note: ET.Element, at: int | None = None) -> None:
    """Put a grace note into the group before a note. Two or more are sixteenths without a stroke, unless chosen otherwise."""
    if event.is_rest:
        raise EditError("A grace note leads to a note, not to a rest.")
    alone = len(chords(event.graces)) == 1
    event.graces.insert(len(event.graces) if at is None else at, note)
    if alone:
        if event.graces[0].findtext("type") == "eighth" and note.findtext("type") == "eighth":
            _set_kind(event.graces, "16th")
        _set_slash(event.graces, False)
    elif len(event.graces) > 1:
        _set_kind([note], event.graces[0 if at != 0 else 1].findtext("type") or "16th")
        _set_slash([note], False)
    beam(event.graces)


def before(place: Place, value: Any) -> str:
    """A grace note before this note, a step above it; after a grace note, another one."""
    event = place.event
    model = place.note if place.grace else event.notes[0]
    pitch = edit._pitch(model)
    if pitch is None:
        raise EditError("A grace note leads to a note, not to a rest.")
    octave, number = divmod(7 * pitch[1] + edit._STEPS.index(pitch[0]) + 1, 7)
    step = edit._STEPS[number]
    alter = edit.key_alters(edit.fifths_at(place.part, place.index)).get(step, 0)
    note = _new(step, octave, alter, "eighth", event.staff, event.voice, slash=not place.grace and value != "long")
    if value == "long" and not place.grace:
        grace = note.find("grace")
        if grace is not None:
            grace.set("steal-time-following", "50")  # played long: see gracetime
    add(event, note, _after(event, place.note) if place.grace else None)
    _finish(place)
    return note.get("id") or ""


def _after(event: Event, note: ET.Element) -> int:
    """The place in the list behind a grace note and its chord."""
    group = next(g for g in chords(event.graces) if note in g)
    return event.graces.index(group[-1]) + 1


def put(part: ET.Element, index: int, bar: Bar, staff: str, voice: str, onset: int, step: str, octave: int) -> str:
    """A grace note at a place of the staff, before the note of a voice at a time."""
    event = next((e for e in bar.events if e.key == (staff, voice) and e.onset == onset and not e.is_rest), None)
    if event is None:
        raise EditError("A grace note leads to a note of its voice. Click just before one.")
    alter = edit.key_alters(edit.fifths_at(part, index)).get(step, 0)
    note = _new(step, octave, alter, "eighth", staff, voice, slash=not event.graces)
    add(event, note)
    edit.show_accidentals(part, index, bar, staff)
    edit.write_bar(bar)
    return note.get("id") or ""


def _finish(place: Place) -> None:
    edit.show_accidentals(place.part, place.index, place.bar, place.event.staff)
    edit.write_bar(place.bar)


# ---------- what can be done to a grace note ----------


def _untie(place: Place) -> None:
    """Its tie into its note goes with its pitch."""
    pitch = edit._pitch(place.note)
    if "start" not in edit._tie_types(place.note):
        return
    edit._untie(place.note, "start")
    for note in place.event.notes:
        others = [g for g in place.event.graces if edit._pitch(g) == pitch and "start" in edit._tie_types(g)]
        if edit._pitch(note) == pitch and not others:
            edit._untie(note, "stop")


def _to(place: Place, step: str, octave: int, alter: int) -> str:
    edit._check_range(step, octave, alter)
    if edit._pitch(place.note) != (step, octave, alter):
        _untie(place)
        edit._set_pitch(place.note, step, octave, alter)
    return place.note.get("id") or ""


def _pitch(place: Place) -> tuple[str, int, int]:
    pitch = edit._pitch(place.note)
    if pitch is None:
        raise EditError("This grace note has no pitch.")
    return pitch


def _op_step(place: Place, value: Any) -> str:
    step, octave, _ = _pitch(place)
    octave, number = divmod(7 * octave + edit._STEPS.index(step) + int(value), 7)
    step = edit._STEPS[number]
    return _to(place, step, octave, edit.key_alters(edit.fifths_at(place.part, place.index)).get(step, 0))


def _op_midi(place: Place, value: Any) -> str:
    return _to(place, *edit.spell(int(value), edit.fifths_at(place.part, place.index)))


def _op_alter(place: Place, value: Any) -> str:
    step, octave, _ = _pitch(place)
    return _to(place, step, octave, max(-2, min(2, int(value))))


def _op_type(place: Place, value: Any) -> str:
    """Another value, for its whole group: they share a beam."""
    if value not in KINDS:
        raise EditError("A grace note is a quarter, an eighth, a sixteenth or a thirty-second.")
    _set_kind(place.event.graces, value)
    if value != "eighth":
        _set_slash(place.event.graces, False)
    beam(place.event.graces)
    return place.note.get("id") or ""


def _op_slash(place: Place, _: Any) -> str:
    """The stroke through the stem of a short grace note."""
    graces = place.event.graces
    if any(g.findtext("type") not in edit._BEAMS for g in graces):
        raise EditError("Only a grace note with a flag or a beam is struck through.")
    _set_slash(graces, not _slash(place.note))
    return place.note.get("id") or ""


def _op_chord(place: Place, value: Any) -> str:
    steps = int(value)
    if not 1 <= abs(steps) <= 14:
        raise EditError("That is too far for a chord.")
    step, octave, _ = _pitch(place)
    octave, number = divmod(7 * octave + edit._STEPS.index(step) + steps, 7)
    step = edit._STEPS[number]
    alter = edit.key_alters(edit.fifths_at(place.part, place.index)).get(step, 0)
    group = next(g for g in chords(place.event.graces) if place.note in g)
    if any(edit._pitch(n) == (step, octave, alter) for n in group):
        raise EditError("This note is already there.")
    note = _new(step, octave, alter, place.note.findtext("type") or "eighth", place.event.staff, place.event.voice, _slash(place.note))
    ET.SubElement(note, "chord")
    place.event.graces.insert(_after(place.event, place.note), note)
    beam(place.event.graces)
    return note.get("id") or ""


def _op_delete(place: Place, _: Any) -> str:
    graces = place.event.graces
    _untie(place)
    group = next(g for g in chords(graces) if place.note in g)
    at = graces.index(place.note)
    graces.remove(place.note)
    if len(group) > 1 and group[0] is place.note:
        for element in group[1].findall("chord"):
            group[1].remove(element)
    beam(graces)
    left = graces[min(at, len(graces) - 1)] if graces else place.event.notes[0]
    return left.get("id") or ""


def _op_tie(place: Place, _: Any) -> str:
    """Hold it into its note, or not."""
    pitch = _pitch(place)
    if "start" in edit._tie_types(place.note):
        _untie(place)
        return place.note.get("id") or ""
    note = next((n for n in place.event.notes if edit._pitch(n) == pitch and "stop" not in edit._tie_types(n)), None)
    if note is None:
        raise EditError("Its note has another pitch, so it can't be tied.")
    edit._tie(place.note, "start")
    edit._tie(note, "stop")
    return place.note.get("id") or ""


_OPS: dict[str, Callable[[Place, Any], str]] = {
    "step": _op_step,
    "midi": _op_midi,
    "alter": _op_alter,
    "type": _op_type,
    "slash": _op_slash,
    "chord": _op_chord,
    "delete": _op_delete,
    "tie": _op_tie,
    "insert": before,
}


def apply(place: Place, op: str, value: Any) -> str:
    action = _OPS.get(op)
    if action is None:
        raise EditError("That isn't done with a grace note.")
    selected = action(place, value)
    for note in place.event.graces:
        edit._tidy(note)
    _finish(place)
    return selected
