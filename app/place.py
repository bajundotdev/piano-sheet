"""
Corrections which are more than a change to one note: notes put on a place of the staff, chords, a second voice with
its own stems, beams, and the clef or key of a stretch of bars.
"""

import xml.etree.ElementTree as ET
from fractions import Fraction
from typing import Any

from . import edit, graces, marks, slurs, tuplets
from .edit import Bar, EditError, Event, Place

# Sign, line and octave change of the clefs that can be chosen
CLEFS = {
    "treble": ("G", 2, 0),
    "treble8vb": ("G", 2, -1),
    "bass": ("F", 4, 0),
    "alto": ("C", 3, 0),
    "tenor": ("C", 4, 0),
}
_REFERENCE = {"G": 7 * 4 + 4, "F": 7 * 3 + 3, "C": 7 * 4}
Clef = tuple[str, int, int]


# ---------- staves and voices ----------


def staves_of(part: ET.Element) -> int:
    named = [edit._int(a, "staves") for a in part.iter("attributes")]
    used = [edit._int(n, "staff") for n in part.iter("note")]
    return max([1, *named, *used])


def part_of(root: ET.Element, staff: int) -> tuple[ET.Element, str]:
    """The part and its own number of a staff of the whole score, counted from the top."""
    left = staff
    for part in root.findall("part"):
        count = staves_of(part)
        if left <= count:
            return part, str(left)
        left -= count
    raise EditError("There is no such staff.")


def _voice_number(text: str) -> int:
    return int(text) if text.isdigit() else 99


def voice_names(part: ET.Element, staff: str) -> tuple[str, str]:
    """What the upper and lower voice of a staff are called."""
    first = 4 * (int(staff) - 1) + 1 if staff.isdigit() else 1
    count: dict[str, int] = {}
    others: set[str] = set()
    for note in part.iter("note"):
        voice = note.findtext("voice") or "1"
        if (note.findtext("staff") or "1") == staff:
            count[voice] = count.get(voice, 0) + 1
        else:
            others.add(voice)
    names = sorted(count, key=_voice_number)
    upper = names[0] if names else str(first)
    if len(names) > 1:
        return upper, names[1]
    lower = _voice_number(upper) + 1
    while str(lower) in others:
        lower += 1
    return upper, str(lower)


def is_second(part: ET.Element, event: Event) -> bool:
    return event.voice != voice_names(part, event.staff)[0]


def _voice_of(part: ET.Element, staff: str, which: int) -> str:
    if which not in (1, 2):
        raise EditError("A staff has two voices.")
    return voice_names(part, staff)[which - 1]


# ---------- clefs ----------


def _clef(element: ET.Element) -> Clef | None:
    sign = element.findtext("sign") or ""
    if sign not in _REFERENCE:
        return None
    line = edit._int(element, "line") or {"G": 2, "F": 4, "C": 3}[sign]
    return sign, line, edit._int(element, "clef-octave-change")


def bottom_line(clef: Clef) -> int:
    """The lowest line of a staff, in steps from the C of octave 0."""
    sign, line, octave = clef
    return _REFERENCE[sign] - 2 * (line - 1) + 7 * octave


def clefs_in(measure: ET.Element, staff: str) -> list[tuple[int, Clef]]:
    """The clefs a bar changes to on a staff, with their time."""
    position, found = 0, []
    for item in measure:
        if item.tag == "backup":
            position -= edit._int(item, "duration")
        elif item.tag == "forward" or (item.tag == "note" and item.find("chord") is None and item.find("grace") is None):
            position += edit._int(item, "duration")
        elif item.tag == "attributes":
            for element in item.findall("clef"):
                if (element.get("number") or "1") == staff and (clef := _clef(element)):
                    found.append((position, clef))
    return found


def clef_at(part: ET.Element, index: int, staff: str, time: int | None = None) -> Clef:
    """The clef of a staff at a time of a bar, or at the end of the bar before if there is no time."""
    result = CLEFS["treble"]
    for i, measure in enumerate(part.findall("measure")[: index + 1]):
        for at, clef in clefs_in(measure, staff):
            if i < index or (time is not None and at <= time):
                result = clef
    return result


# ---------- rests ----------


def _rest(part: ET.Element, duration: int, divisions: int, staff: str, voice: str, onset: int) -> list[Event]:
    """Rests that fill a time, the longest first."""
    result = []
    values = [(int(q * divisions), kind) for kind, q in edit.TYPES.items() if (Fraction(q) * divisions).denominator == 1]
    while duration > 0:
        length, kind = next(((v, k) for v, k in values if v <= duration), (duration, ""))
        note = ET.Element("note", id=edit._new_id())
        ET.SubElement(note, "rest")
        for tag, text in (("duration", str(length)), ("voice", voice), ("type", kind), ("staff", staff)):
            if text:
                ET.SubElement(note, tag).text = text
        result.append(Event(onset, length, staff, voice, [note]))
        onset += length
        duration -= length
    return result


def _fill(part: ET.Element, index: int, bar: Bar, key: tuple[str, str], until: int) -> None:
    """Rests where the first voice of a staff has nothing up to a time."""
    divisions = edit.divisions_at(part, index)
    position = 0
    for event in sorted((e for e in bar.events if e.key == key), key=lambda e: e.onset):
        if event.onset > position:
            bar.events.extend(_rest(part, event.onset - position, divisions, *key, position))
        position = max(position, event.end)
    if position < until:
        bar.events.extend(_rest(part, until - position, divisions, *key, position))


# ---------- stems ----------


def two_voices(part: ET.Element, bar: Bar, staff: str) -> None:
    """Stems up for the upper voice and down for the lower one, if both play in this bar."""
    upper, lower = voice_names(part, staff)
    playing = {e.voice for e in bar.events if e.staff == staff and not e.is_rest}
    if not {upper, lower} <= playing:
        return
    for event in bar.events:
        if event.staff == staff and not event.is_rest and event.voice in (upper, lower):
            _set_stem(event, "up" if event.voice == upper else "down")


def _set_stem(event: Event, way: str) -> None:
    for note in event.notes:
        for stem in note.findall("stem"):
            note.remove(stem)
        if way:
            ET.SubElement(note, "stem").text = way


# ---------- putting a note somewhere ----------


def _inherited_alter(part: ET.Element, index: int, bar: Bar, staff: str, onset: int, step: str, octave: int) -> int:
    alter = edit.key_alters(edit.fifths_at(part, index)).get(step, 0)
    for event in sorted((e for e in bar.events if e.staff == staff and e.onset < onset), key=lambda e: e.onset):
        for note in event.notes:
            pitch = edit._pitch(note)
            if pitch and pitch[:2] == (step, octave):
                alter = pitch[2]
    return alter


def _new_note(step: str, octave: int, alter: int, duration: int, kind: str, dots: int, staff: str, voice: str) -> ET.Element:
    note = ET.Element("note", id=edit._new_id())
    edit._set_pitch(note, step, octave, alter)
    ET.SubElement(note, "duration").text = str(duration)
    ET.SubElement(note, "voice").text = voice
    edit._set_type(note, kind, dots)
    ET.SubElement(note, "staff").text = staff
    return note


def put(
    root: ET.Element,
    index: int,
    staff: int,
    onset: Fraction,
    position: int,
    kind: str,
    dots: int = 0,
    voice: int = 1,
    tuplet: int = 0,
    grace: bool = False,
    rest: bool = False,
) -> str:
    """
    A note on a staff: onset in quarters from the start of the bar, position in steps from the lowest line. On a note
    of the same voice it becomes part of a chord, on a rest of a tuplet it takes its length. With a tuplet (3 or 2) the
    first note of a new one is put there; a grace note is put before the note of that time. A rest takes the place of
    the rests it covers, wherever it is put on the staff. Returns its id.
    """
    if kind not in edit.TYPES or dots not in (0, 1, 2) or tuplet not in (0, *tuplets.RATIOS):
        raise EditError("Unknown note value.")
    if rest:
        return _put_rest(root, index, staff, onset, kind, dots, voice)
    part, own_staff = part_of(root, staff)
    measures = part.findall("measure")
    if not 0 <= index < len(measures) or onset < 0:
        raise EditError("There is no such bar.")
    quarters = tuplets.span(kind, tuplet) if tuplet else Fraction(edit.TYPES[kind]) * (2 - Fraction(1, 2**dots))
    divisions = edit.divisions_at(part, index)
    factor = 1
    while any((x * divisions * factor).denominator != 1 for x in (quarters, quarters / (tuplet or 1), onset)):
        factor += 1
        if factor > 64:
            raise EditError("A note can't start there.")
    if factor > 1:
        edit._scale(part, factor)
        divisions *= factor
    at, duration = int(onset * divisions), int(quarters * divisions)
    if at >= edit.bar_length(part, index):
        raise EditError("That is beyond the end of the bar.")
    clef = clef_at(part, index, own_staff, at)
    octave, number = divmod(bottom_line(clef) + position, 7)
    step = edit._STEPS[number]
    name = _voice_of(part, own_staff, voice)
    bar = edit.read_bar(measures[index])
    if grace:
        return graces.put(part, index, bar, own_staff, name, at, step, octave)
    alter = _inherited_alter(part, index, bar, own_staff, at, step, octave)
    edit._check_range(step, octave, alter)
    same = [e for e in bar.events if e.key == (own_staff, name)]
    here = next((e for e in same if e.onset == at and not e.is_rest), None)
    slot = next((e for e in same if e.onset == at and e.is_rest and edit.tuplet_ratio(e) and e.notes[0].find("type") is not None), None)
    if here is not None:
        kind_here, dots_here = here.notes[0].findtext("type") or kind, len(here.notes[0].findall("dot"))
        note = _new_note(step, octave, alter, here.duration, kind_here, dots_here, own_staff, name)
        _join(here, note)
    elif slot is not None and not (tuplet and all(e.is_rest for e in tuplets.group_of(bar, slot) or [])):
        note = _new_note(step, octave, alter, slot.duration, kind, dots, own_staff, name)
        tuplets.place_in(bar, slot, note)
    else:
        note = _new_note(step, octave, alter, duration, kind, 0 if tuplet else dots, own_staff, name)
        event = Event(at, duration, own_staff, name, [note])
        _make_room(part, index, bar, event, main=voice == 1)
        bar.events.append(event)
        if voice == 1:
            _fill(part, index, bar, event.key, event.end)
        if tuplet:
            bar.events.remove(event)
            bar.events.extend(tuplets.fill(event, kind, tuplet))
    _finish(part, index, bar, own_staff, {name})
    return note.get("id") or ""


def _put_rest(root: ET.Element, index: int, staff: int, onset: Fraction, kind: str, dots: int, voice: int) -> str:
    """A rest of a value at a time of a bar, in place of the rests there."""
    part, own_staff = part_of(root, staff)
    measures = part.findall("measure")
    if not 0 <= index < len(measures) or onset < 0:
        raise EditError("There is no such bar.")
    quarters = Fraction(edit.TYPES[kind]) * (2 - Fraction(1, 2**dots))
    divisions = edit.divisions_at(part, index)
    factor = 1
    while any((x * divisions * factor).denominator != 1 for x in (quarters, onset)):
        factor += 1
        if factor > 64:
            raise EditError("A rest can't start there.")
    if factor > 1:
        edit._scale(part, factor)
        divisions *= factor
    at, duration = int(onset * divisions), int(quarters * divisions)
    if at >= edit.bar_length(part, index):
        raise EditError("That is beyond the end of the bar.")
    name = _voice_of(part, own_staff, voice)
    bar = edit.read_bar(measures[index])
    note = ET.Element("note", id=edit._new_id())
    ET.SubElement(note, "rest")
    ET.SubElement(note, "duration").text = str(duration)
    ET.SubElement(note, "voice").text = name
    edit._set_type(note, kind, dots)
    ET.SubElement(note, "staff").text = own_staff
    event = Event(at, duration, own_staff, name, [note])
    try:
        _make_room(part, index, bar, event, main=voice == 1)
    except EditError as exc:
        if "tuplet" in str(exc):
            raise
        raise EditError("A note is in the way. Choose it and press Rest to make it one.") from exc
    bar.events.append(event)
    if voice == 1:
        _fill(part, index, bar, event.key, event.end)
    _finish(part, index, bar, own_staff, {name})
    return note.get("id") or ""


def _op_bar_rest(root: ET.Element, place: Place, _: Any) -> str:
    """The whole bar a rest, in the voice of this note or rest."""
    part, index, key = place.part, place.index, place.event.key
    for event in [e for e in place.bar.events if e.key == key and not e.is_rest]:
        for note in event.notes:
            here = edit.find(root, note.get("id") or "", edit.read_bar_safely)
            slurs.make_way(here, whole=True)
            edit._drop_ties(here, here.note)
    measure = part.findall("measure")[index]
    bar = edit.read_bar(measure)
    length = edit.bar_length(part, index)
    reach = max((e.end for e in bar.events), default=0)
    if index == 0 and 0 < reach < length:  # a pickup stays as short as it is
        length = reach
    bar.events = [e for e in bar.events if e.key != key]
    if bar.trailing:
        bar.trailing = [g for g in bar.trailing if ((g.findtext("staff") or "1"), (g.findtext("voice") or "1")) != key]
    rest = ET.Element("note", id=edit._new_id())
    ET.SubElement(rest, "rest", measure="yes")
    for tag, text in (("duration", str(length)), ("voice", key[1]), ("staff", key[0])):
        ET.SubElement(rest, tag).text = text
    bar.events.append(Event(0, length, *key, [rest]))
    _finish(part, index, bar, key[0], {key[1]})
    return rest.get("id") or ""


def _join(event: Event, note: ET.Element) -> None:
    """Make a note part of a chord."""
    pitch = edit._pitch(note)
    for other in event.notes:
        if edit._pitch(other) == pitch:
            raise EditError("This note is already there.")
    model = event.notes[0]
    for tag in ("chord", "beam", "time-modification", "stem", "duration", "voice", "type", "dot", "staff"):
        for element in note.findall(tag):
            note.remove(element)
    ET.SubElement(note, "chord")
    for element in model:
        if element.tag in ("time-modification", "stem", "duration", "voice", "type", "dot", "staff"):
            note.append(edit._copy(element))
    event.notes.append(note)


def _make_room(part: ET.Element, index: int, bar: Bar, event: Event, main: bool) -> None:
    """Rests give way to a note; other notes don't."""
    divisions = edit.divisions_at(part, index)
    for group in edit.tuplet_groups(bar, event.key):
        if any(e.onset < event.end and e.end > event.onset for e in group) and any(not e.is_rest for e in group):
            raise EditError("A tuplet is in the way. Click on one of its rests, or take it off first.")
    for group in edit.tuplet_groups(bar, event.key):  # empty ones are rests like others
        if any(e.onset < event.end and e.end > event.onset for e in group):
            bar.events = [e for e in bar.events if e not in group]
            first = group[0]
            bar.events.extend(_rest(part, group[-1].end - first.onset, divisions, *event.key, first.onset))
    for other in [e for e in bar.events if e.key == event.key and e.onset < event.end and e.end > event.onset]:
        if not other.is_rest:
            if other.onset < event.onset:
                raise EditError("The note before it lasts longer in this voice. Use the other voice, or shorten that note.")
            raise EditError("There isn't room for this length before the next note. Choose a shorter one, or the other voice.")
        bar.events.remove(other)
        event.graces = other.graces + event.graces
        if main:
            bar.events.extend(_rest(part, event.onset - other.onset, divisions, *event.key, other.onset))
            bar.events.extend(_rest(part, other.end - event.end, divisions, *event.key, event.end))


def _finish(part: ET.Element, index: int, bar: Bar, staff: str, voices: set[str]) -> None:
    two_voices(part, bar, staff)
    edit.show_accidentals(part, index, bar, staff)
    for voice in voices:
        edit.rebeam(part, index, bar, (staff, voice))
    edit.write_bar(bar)


# ---------- what can be done to a note ----------


def apply(root: ET.Element, note_id: str, op: str, value: Any = None) -> str:
    """Like edit.apply, with the corrections of this module."""
    whole = [(part, [end for pair in slurs.pairs(part) for end in pair]) for part in root.findall("part")]
    selected = _apply(root, note_id, op, value)
    for part, ends in whole:  # a note moved past the other end of its slur
        slurs.mend(part, ends)
    return selected


def _apply(root: ET.Element, note_id: str, op: str, value: Any) -> str:
    here = edit.find(root, note_id, edit.read_bar_safely)
    if op == "grace":
        return graces.before(edit.find(root, note_id), value)
    if here.grace and op != "slur":
        if op == "delete":
            slurs.make_way(here, whole=False)
        return graces.apply(edit.find(root, note_id), op, value)
    action = _OPS.get(op)
    if action is not None:
        return action(root, edit.find(root, note_id), value)
    now = edit.find(root, note_id, edit.read_bar_safely)
    if op == "delete":
        marks.hand_over(now)
    if op in ("delete", "rest"):
        slurs.make_way(now, whole=op == "rest")
    if tuplets.handles(now, op):
        return tuplets.apply(edit.find(root, note_id), op, value)
    return edit.apply(root, note_id, op, value)


def _op_chord(_: ET.Element, place: Place, value: Any) -> str:
    """Another note above or below it, by steps."""
    pitch = edit._pitch(place.note)
    if pitch is None:
        raise EditError("A rest can't be a chord.")
    steps = int(value)
    if not 1 <= abs(steps) <= 14:
        raise EditError("That is too far for a chord.")
    octave, number = divmod(7 * pitch[1] + edit._STEPS.index(pitch[0]) + steps, 7)
    step = edit._STEPS[number]
    event = place.event
    alter = _inherited_alter(place.part, place.index, place.bar, event.staff, event.onset, step, octave)
    edit._check_range(step, octave, alter)
    note = _new_note(step, octave, alter, event.duration, "quarter", 0, event.staff, event.voice)
    _join(event, note)
    edit.show_accidentals(place.part, place.index, place.bar, event.staff)
    edit.write_bar(place.bar)
    return note.get("id") or ""


def _op_voice(_: ET.Element, place: Place, value: Any) -> str:
    """Move it to the upper (1) or lower (2) voice. Of a chord, only this note moves."""
    part, bar, event, note = place.part, place.bar, place.event, place.note
    name = _voice_of(part, event.staff, int(value))
    if name == event.voice:
        return note.get("id") or ""
    if event.is_rest:
        raise EditError("Choose a note: rests stay in their voice.")
    if note.find("time-modification") is not None:
        raise EditError("Notes of a tuplet can't change voice yet.")
    old_key = event.key
    main = voice_names(part, event.staff)[0]
    there = next((e for e in bar.events if e.key == (event.staff, name) and e.onset == event.onset and not e.is_rest), None)
    if there is not None and there.duration != event.duration:
        raise EditError("A note of another length is already there in that voice.")
    edit._drop_ties(place, note)
    if len(event.notes) > 1:
        event.notes.remove(note)
        for first in event.notes[0].findall("chord"):
            event.notes[0].remove(first)
        led: list[ET.Element] = []
    else:
        bar.events.remove(event)
        led = event.graces
        for grace in led:
            own = grace.find("voice")
            if own is not None:
                own.text = name
    for tag in ("chord", "beam"):
        for element in note.findall(tag):
            note.remove(element)
    voice = note.find("voice")
    if voice is None:
        voice = ET.SubElement(note, "voice")
    voice.text = name
    if there is not None:
        _join(there, note)
    else:
        moved = Event(event.onset, event.duration, event.staff, name, [note], led)
        _make_room(part, place.index, bar, moved, main=name == main)
        bar.events.append(moved)
        if name == main:
            _fill(part, place.index, bar, moved.key, moved.end)
    if old_key[1] == main:
        _fill(part, place.index, bar, old_key, max((e.end for e in bar.events if e.staff == event.staff), default=0))
    _finish(part, place.index, bar, event.staff, {name, old_key[1]})
    return note.get("id") or ""


def _groups(bar: Bar, key: tuple[str, str]) -> list[list[Event]]:
    """The notes of a voice as they are beamed."""
    groups: list[list[Event]] = []
    open_ = False
    for event in sorted((e for e in bar.events if e.key == key), key=lambda e: e.onset):
        state = next((b.text for b in event.notes[0].findall("beam") if b.get("number", "1") == "1"), None)
        if open_ and state in ("continue", "end"):
            groups[-1].append(event)
        else:
            groups.append([event])
        open_ = state in ("begin", "continue")
    return groups


def _op_slur(root: ET.Element, place: Place, value: Any) -> str:
    selected = slurs.slur(root, place, value)
    edit.write_bar(place.bar)
    return selected


def _op_beam(_: ET.Element, place: Place, __: Any) -> str:
    """Join its beam to the next note's, or split them."""
    groups = _groups(place.bar, place.event.key)
    i = next(k for k, g in enumerate(groups) if place.event in g)
    group = groups[i]
    at = group.index(place.event)
    if at + 1 < len(group):
        groups[i : i + 1] = [group[: at + 1], group[at + 1 :]]
    else:
        following = groups[i + 1] if i + 1 < len(groups) else []
        both = [place.event, *following[:1]]
        if len(both) < 2 or any(e.is_rest or e.notes[0].findtext("type") not in edit._BEAMS for e in both):
            raise EditError("Only eighths and shorter notes that follow each other can share a beam.")
        if following[0].onset != place.event.end:
            raise EditError("The next note doesn't follow directly.")
        groups[i : i + 2] = [group + following]
    _write_groups(groups)
    edit.write_bar(place.bar)
    return place.note.get("id") or ""


def _write_groups(groups: list[list[Event]]) -> None:
    for group in groups:
        for event in group:
            for note in event.notes:
                for beam in note.findall("beam"):
                    note.remove(beam)
        if len(group) > 1:
            edit._write_beams(group)
            ways = {w for e in group for w in [e.notes[0].findtext("stem")] if w}
            if len(ways) > 1:  # what shares a beam has its stems on one side
                for event in group:
                    _set_stem(event, "")


def _op_stem(_: ET.Element, place: Place, value: Any) -> str:
    """Stems up or down, for all notes of a beam."""
    if value not in ("up", "down"):
        raise EditError("Stems go up or down.")
    if place.event.is_rest:
        raise EditError("A rest has no stem.")
    group = next(g for g in _groups(place.bar, place.event.key) if place.event in g)
    for event in group:
        _set_stem(event, value)
    edit.write_bar(place.bar)
    return place.note.get("id") or ""


def _op_tie_all(_: ET.Element, place: Place, __: Any) -> str:
    """Tie every note of the chord to the next, or take all of its ties off."""
    event = place.event
    if event.is_rest:
        raise EditError("A rest can't be tied.")
    tied = [n for n in event.notes if "start" in edit._tie_types(n)]
    done = 0
    for note in tied or event.notes:
        try:
            edit._op_tie(Place(place.part, place.index, place.bar, event, note), None)
            done += 1
        except EditError:
            continue
    if not done:
        raise EditError("The next notes have other pitches, so nothing can be tied.")
    edit.write_bar(place.bar)
    return place.note.get("id") or ""


# ---------- the clef and key of a stretch of bars ----------


def _attributes_of(measure: ET.Element) -> ET.Element:
    """The attributes at the start of a bar."""
    for item in measure:
        if item.tag == "attributes":
            return item
        if item.tag in ("note", "backup", "forward"):
            break
    element = ET.Element("attributes")
    at = next((i for i, c in enumerate(measure) if isinstance(c.tag, str) and c.tag not in ("print", "barline")), len(measure))
    measure.insert(at, element)
    return element


_ATTRIBUTES = "footnote level divisions key time staves part-symbol instruments clef staff-details transpose".split()


def _add_attribute(attributes: ET.Element, child: ET.Element) -> None:
    rank = {tag: i for i, tag in enumerate(_ATTRIBUTES)}
    attributes.append(child)
    attributes[:] = sorted(attributes, key=lambda c: rank.get(c.tag, 99) if isinstance(c.tag, str) else 99)


def _drop_if_empty(measure: ET.Element, attributes: ET.Element) -> None:
    if len(attributes) == 0:
        measure.remove(attributes)


def _repitch(part: ET.Element, bars: dict[int, Any], change: Any) -> None:
    """Write bars anew with their pitches changed, and take off ties at the edges which don't fit any more."""
    measures = part.findall("measure")
    for index, accepts in bars.items():
        bar = edit.read_bar(measures[index])
        staves = set()
        for event in bar.events:
            if not accepts(event.staff, event.onset):
                continue
            staves.add(event.staff)
            for note in [*event.graces, *event.notes, *event.tail]:
                pitch = edit._pitch(note)
                if pitch:
                    edit._set_pitch(note, *change(pitch))
        for staff in staves:
            edit.show_accidentals(part, index, bar, staff)
        edit.write_bar(bar)
    for index in bars:
        _check_ties(part, index)


def _check_ties(part: ET.Element, index: int) -> None:
    measure = part.findall("measure")[index]
    bar = edit.read_bar_safely(measure)
    for event in bar.events:
        for note in event.notes:
            place = Place(part, index, bar, event, note)
            for kind, opposite, step in (("start", "stop", 1), ("stop", "start", -1)):
                if kind in edit._tie_types(note) and not edit.tie_partner(place, note, step, opposite):
                    edit._untie(note, kind)
                    # its other end has kept the old pitch
                    for other, _ in edit.tie_candidates(place, step):
                        if opposite in edit._tie_types(other) and not _has_partner(part, other, -step, kind):
                            edit._untie(other, opposite)


def _has_partner(part: ET.Element, note: ET.Element, step: int, opposite: str) -> bool:
    for index, measure in enumerate(part.findall("measure")):
        if note in list(measure):
            bar = edit.read_bar_safely(measure)
            event = next(e for e in bar.events if note in e.notes)
            return edit.tie_partner(Place(part, index, bar, event, note), note, step, opposite) is not None
    return False


def _op_clef(_: ET.Element, place: Place, value: Any) -> str:
    """
    Another clef for this staff from this bar to the next clef. What was read keeps its place on the staff, so its
    pitches change.
    """
    if value not in CLEFS:
        raise EditError("Unknown clef.")
    wanted = CLEFS[value]
    part, first, staff = place.part, place.index, place.event.staff
    measures = part.findall("measure")
    before = clef_at(part, first, staff)
    own = [c for at, c in clefs_in(measures[first], staff) if at == 0]
    old = own[-1] if own else before
    if old == wanted:
        raise EditError("This is already its clef.")
    bars: dict[int, Any] = {}
    last = len(measures)
    for index in range(first, len(measures)):
        changes = [at for at, _ in clefs_in(measures[index], staff) if index > first or at > 0]
        if changes and changes[0] == 0:
            last = index
            break
        stop = changes[0] if changes else None
        bars[index] = lambda s, t, stop=stop: s == staff and (stop is None or t < stop)
        if changes:
            last = -1
            break
    attributes = _attributes_of(measures[first])
    for element in [c for c in attributes.findall("clef") if (c.get("number") or "1") == staff]:
        attributes.remove(element)
    if wanted != before or first == 0:
        clef = ET.Element("clef", number=staff)
        ET.SubElement(clef, "sign").text = wanted[0]
        ET.SubElement(clef, "line").text = str(wanted[1])
        if wanted[2]:
            ET.SubElement(clef, "clef-octave-change").text = str(wanted[2])
        _add_attribute(attributes, clef)
    _drop_if_empty(measures[first], attributes)
    if 0 < last < len(measures):  # the next clef may be this one, which needn't be printed
        following = _attributes_of(measures[last])
        for element in [c for c in following.findall("clef") if (c.get("number") or "1") == staff and _clef(c) == wanted]:
            following.remove(element)
        _drop_if_empty(measures[last], following)
    shift = bottom_line(wanted) - bottom_line(old)

    def change(pitch: tuple[str, int, int], fifths: int) -> tuple[str, int, int]:
        key = edit.key_alters(fifths)
        octave, number = divmod(7 * pitch[1] + edit._STEPS.index(pitch[0]) + shift, 7)
        step = edit._STEPS[number]
        return step, octave, key.get(step, 0) if pitch[2] == key.get(pitch[0], 0) else pitch[2]

    for index, accepts in bars.items():
        fifths = edit.fifths_at(part, index)
        _repitch(part, {index: accepts}, lambda p, f=fifths: change(p, f))
    for index in bars:
        _check_ties(part, index)
    return place.note.get("id") or ""


def _op_key(_: ET.Element, place: Place, value: Any) -> str:
    """Another key for this part from this bar to the next key. Notes without an accidental follow it."""
    fifths = int(value)
    if not -7 <= fifths <= 7:
        raise EditError("Unknown key.")
    part, first = place.part, place.index
    measures = part.findall("measure")
    old = edit.fifths_at(part, first)
    if old == fifths:
        raise EditError("This is already its key.")
    before = edit.fifths_at(part, first - 1) if first else None
    last = next((i for i in range(first + 1, len(measures)) if measures[i].find("attributes/key/fifths") is not None), len(measures))
    attributes = _attributes_of(measures[first])
    for owner in measures[first].findall("attributes"):
        for element in owner.findall("key"):
            owner.remove(element)
    if fifths != before:
        key = ET.Element("key")
        ET.SubElement(key, "fifths").text = str(fifths)
        _add_attribute(attributes, key)
    _drop_if_empty(measures[first], attributes)
    if last < len(measures):
        for owner in measures[last].findall("attributes"):
            for element in [k for k in owner.findall("key") if (k.findtext("fifths") or "") == str(fifths)]:
                owner.remove(element)
            _drop_if_empty(measures[last], owner)
    was, now = edit.key_alters(old), edit.key_alters(fifths)

    def change(pitch: tuple[str, int, int]) -> tuple[str, int, int]:
        step, octave, alter = pitch
        return step, octave, now.get(step, 0) if alter == was.get(step, 0) else alter

    _repitch(part, {i: lambda s, t: True for i in range(first, last)}, change)
    return place.note.get("id") or ""


_OPS = {
    "chord": _op_chord,
    "voice": _op_voice,
    "beam": _op_beam,
    "slur": _op_slur,
    "mark": marks.toggle,
    "tuplet": tuplets.toggle,
    "stem": _op_stem,
    "tie-all": _op_tie_all,
    "bar-rest": _op_bar_rest,
    "clef": _op_clef,
    "key": _op_key,
}


def layout(root: ET.Element, index: int) -> dict[str, Any]:
    """The times of the notes and rests of a bar, in quarters, for putting another one between them; its slurs and signs."""
    slurred: dict[str, str] = {}
    signs: dict[str, list[str]] = {}
    notes: dict[str, float] = {}
    length = Fraction(0)
    for part in root.findall("part"):
        measures = part.findall("measure")
        if not 0 <= index < len(measures):
            raise EditError("There is no such bar.")
        slurred |= slurs.starting_in(part, index)
        divisions = edit.divisions_at(part, index)
        length = max(length, Fraction(edit.bar_length(part, index), divisions))
        for event in edit.read_bar_safely(measures[index]).events:
            for note in event.notes:
                notes[note.get("id") or ""] = event.onset / divisions
                if found := [m for n in event.notes for m in marks.of(n)]:
                    signs[note.get("id") or ""] = sorted(set(found))
    return {"length": float(length), "notes": notes, "slurs": slurred, "marks": signs}
