"""
Corrections to a score: one note or rest at a time, in its MusicXML.

Only the bar that is changed is written anew, voice by voice, so everything else stays as it was read. Notes have ids
which Verovio keeps in its drawing, so a note that is clicked on the sheet can be found here.
"""

import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any


class EditError(Exception):
    """Something that can't be done, said for the user."""


TYPES = {"whole": 4, "half": 2, "quarter": 1, "eighth": Fraction(1, 2), "16th": Fraction(1, 4), "32nd": Fraction(1, 8)}
_BEAMS = {"eighth": 1, "16th": 2, "32nd": 3, "64th": 4}
_STEPS = "CDEFGAB"
_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_ACCIDENTALS = {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}
# The order the MusicXML schema asks for; comments (homr's note positions) go last
_ORDER = (
    "grace chord pitch unpitched rest duration tie instrument voice type dot accidental time-modification stem "
    "notehead staff beam notations lyric play listen"
).split()


# ---------- reading ----------


@dataclass
class Event:
    """What one voice does at one time: a note, a chord or a rest, with the grace notes before it."""

    onset: int
    duration: int
    staff: str
    voice: str
    notes: list[ET.Element]
    graces: list[ET.Element] = field(default_factory=list)
    # Grace notes after the last note of a voice
    tail: list[ET.Element] = field(default_factory=list)

    @property
    def end(self) -> int:
        return self.onset + self.duration

    @property
    def key(self) -> tuple[str, str]:
        return self.staff, self.voice

    @property
    def is_rest(self) -> bool:
        return self.notes[0].find("rest") is not None


@dataclass
class Bar:
    element: ET.Element
    head: list[ET.Element] = field(default_factory=list)
    foot: list[ET.Element] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    # Directions, clef changes and the like, with their time
    others: list[tuple[int, ET.Element]] = field(default_factory=list)
    trailing: list[ET.Element] = field(default_factory=list)  # grace notes after the last note


def _int(element: ET.Element, tag: str) -> int:
    try:
        return int(element.findtext(tag) or 0)
    except ValueError:
        return 0


def read_bar(measure: ET.Element) -> Bar:
    bar = Bar(measure)
    position = last = 0
    graces: list[ET.Element] = []
    seen_note = False
    for item in measure:
        if item.tag == "backup":
            graces = _end_voice(bar, graces)
            position -= _int(item, "duration")
        elif item.tag == "forward":
            position += _int(item, "duration")
        elif item.tag == "note":
            seen_note = True
            if item.find("grace") is not None:
                graces.append(item)
                continue
            if item.find("chord") is not None and bar.events:
                bar.events[-1].notes.append(item)
                continue
            last = position
            duration = _int(item, "duration")
            staff, voice = item.findtext("staff") or "1", item.findtext("voice") or "1"
            bar.events.append(Event(last, duration, staff, voice, [item], graces))
            graces = []
            position += duration
        elif item.tag == "barline" and item.get("location", "right") == "right":
            bar.foot.append(item)
        elif not seen_note and position == 0 and item.tag not in ("direction", "harmony"):
            bar.head.append(item)
        else:
            offset = item.find("offset")
            time = position
            if offset is not None and item.tag in ("direction", "harmony"):
                time += _int(item, "offset")
                item.remove(offset)
            bar.others.append((max(0, time), item))
    bar.trailing = _end_voice(bar, graces)
    return bar


def _end_voice(bar: Bar, graces: list[ET.Element]) -> list[ET.Element]:
    """Grace notes that no note follows belong to the last one of their voice. Returns those without any."""
    left = []
    for grace in graces:
        key = grace.findtext("staff") or "1", grace.findtext("voice") or "1"
        last = next((e for e in reversed(bar.events) if e.key == key), None)
        if last is not None:
            last.tail.append(grace)
        else:
            left.append(grace)
    return left


# ---------- writing ----------


def _tidy(note: ET.Element) -> None:
    rank = {tag: i for i, tag in enumerate(_ORDER)}
    note[:] = sorted(note, key=lambda c: rank.get(c.tag, len(rank)) if isinstance(c.tag, str) else len(rank) + 1)


def write_bar(bar: Bar) -> None:
    measure = bar.element
    for child in list(measure):
        measure.remove(child)
    measure.extend(bar.head)
    waiting = sorted(bar.others, key=lambda o: o[0])
    position = 0
    voices = list(dict.fromkeys(e.key for e in bar.events))
    for number, key in enumerate(voices):
        if position:
            _move(measure, "backup", position, key)
            position = 0
        events = sorted((e for e in bar.events if e.key == key), key=lambda e: e.onset)
        for event in events:
            if event.onset > position:
                _move(measure, "forward", event.onset - position, key)
                position = event.onset
            if number == 0:
                # What belongs inside of this note is written before it, with an offset
                for time, other in [w for w in waiting if w[0] < event.end and w[1].tag != "attributes"]:
                    waiting.remove((time, other))
                    _put(measure, other, time - position)
                for time, other in [w for w in waiting if w[0] <= position and w[1].tag == "attributes"]:
                    waiting.remove((time, other))
                    measure.append(other)
            for grace in event.graces:
                measure.append(grace)
            for note in event.notes:
                _tidy(note)
                measure.append(note)
            measure.extend(event.tail)
            position = event.end
    for time, other in waiting:
        if other.tag == "attributes" and time != position:
            _move(measure, "forward" if time > position else "backup", abs(time - position), None)
            position = time
            measure.append(other)
        else:
            _put(measure, other, time - position)
    for grace in bar.trailing:
        measure.append(grace)
    end = max((e.end for e in bar.events), default=0)
    if position < end:
        _move(measure, "forward", end - position, None)
    measure.extend(bar.foot)


def _move(measure: ET.Element, tag: str, duration: int, key: tuple[str, str] | None) -> None:
    move = ET.SubElement(measure, tag)
    ET.SubElement(move, "duration").text = str(duration)
    if tag == "forward" and key:
        ET.SubElement(move, "voice").text = key[1]
        ET.SubElement(move, "staff").text = key[0]


def _put(measure: ET.Element, other: ET.Element, offset: int) -> None:
    if offset and other.tag in ("direction", "harmony"):
        at = next((i for i, c in enumerate(other) if c.tag in ("footnote", "level", "voice", "staff", "sound", "listening")), len(other))
        element = ET.Element("offset")
        element.text = str(offset)
        other.insert(at, element)
    measure.append(other)


# ---------- the state of the music at a bar ----------


def add_ids(root: ET.Element) -> bool:
    """Give every note an id. Returns whether any was missing one."""
    added = False
    seen: set[str] = set()
    for note in root.iter("note"):
        if not note.get("id") or note.get("id") in seen:
            note.set("id", _new_id())
            added = True
        seen.add(note.get("id") or "")
    return added


def _new_id() -> str:
    return f"n{uuid.uuid4().hex[:12]}"


@dataclass
class Place:
    part: ET.Element
    index: int
    bar: Bar
    event: Event
    note: ET.Element
    grace: bool = False


def find(root: ET.Element, note_id: str, read: Callable[[ET.Element], Bar] = read_bar) -> Place:
    for part in root.findall("part"):
        for index, measure in enumerate(part.findall("measure")):
            if any(n.get("id") == note_id for n in measure.findall("note")):
                bar = read(measure)
                for event in bar.events:
                    for note in event.notes:
                        if note.get("id") == note_id:
                            return Place(part, index, bar, event, note)
                    for note in event.graces:
                        if note.get("id") == note_id:
                            return Place(part, index, bar, event, note, grace=True)
                raise EditError("A grace note after the last note of a bar can't be changed yet.")
    raise EditError("This note isn't in the score any more.")


def _attributes_until(part: ET.Element, index: int) -> Iterator[ET.Element]:
    for measure in part.findall("measure")[: index + 1]:
        yield from measure.findall("attributes")


def divisions_at(part: ET.Element, index: int) -> int:
    result = 1
    for attributes in _attributes_until(part, index):
        result = _int(attributes, "divisions") or result
    return result


def meter_at(part: ET.Element, index: int) -> tuple[int, int]:
    result = (4, 4)
    for attributes in _attributes_until(part, index):
        beats, beat_type = attributes.findtext("time/beats", ""), attributes.findtext("time/beat-type", "")
        if beats.isdigit() and beat_type.isdigit() and int(beats) and int(beat_type):
            result = int(beats), int(beat_type)
    return result


def bar_length(part: ET.Element, index: int) -> int:
    beats, beat_type = meter_at(part, index)
    return int(Fraction(4 * beats, beat_type) * divisions_at(part, index))


def fifths_at(part: ET.Element, index: int) -> int:
    result = 0
    for attributes in _attributes_until(part, index):
        text = attributes.findtext("key/fifths")
        if text and text.lstrip("-").isdigit():
            result = int(text)
    return result


def key_alters(fifths: int) -> dict[str, int]:
    """The sharps and flats of a key signature."""
    order = "FCGDAEB" if fifths > 0 else "BEADGCF"
    sign = 1 if fifths > 0 else -1
    return {step: sign for step in order[: min(7, abs(fifths))]}


def _scale(part: ET.Element, factor: int) -> None:
    """Finer divisions, for a value the present ones can't express."""
    for tag in ("divisions", "duration", "offset"):
        for element in part.iter(tag):
            if element.text and element.text.strip().lstrip("-").isdigit():
                element.text = str(int(element.text) * factor)


# ---------- pitch ----------


def _pitch(note: ET.Element) -> tuple[str, int, int] | None:
    pitch = note.find("pitch")
    if pitch is None:
        return None
    return pitch.findtext("step") or "C", _int(pitch, "octave"), round(float(pitch.findtext("alter") or 0))


def _set_pitch(note: ET.Element, step: str, octave: int, alter: int) -> None:
    pitch = note.find("pitch")
    if pitch is None:
        pitch = ET.SubElement(note, "pitch")
    for child in list(pitch):
        pitch.remove(child)
    ET.SubElement(pitch, "step").text = step
    if alter:
        ET.SubElement(pitch, "alter").text = str(alter)
    ET.SubElement(pitch, "octave").text = str(octave)


def _midi(step: str, octave: int, alter: int) -> int:
    return 12 * (octave + 1) + _SEMITONES[step] + alter


def spell(midi: int, fifths: int) -> tuple[str, int, int]:
    """A key of the piano as a note that fits the key signature."""
    key = key_alters(fifths)
    options = []
    for alter in (0, 1, -1):
        for step in _STEPS:
            octave, rest = divmod(midi - alter - _SEMITONES[step], 12)
            if rest == 0:
                wrong_way = alter and alter != (1 if fifths >= 0 else -1)
                options.append((key.get(step, 0) != alter, bool(wrong_way), abs(alter), step, octave - 1, alter))
    _, _, _, step, octave, alter = min(options)
    return step, octave, alter


def _check_range(step: str, octave: int, alter: int) -> None:
    if not 21 <= _midi(step, octave, alter) <= 108:
        raise EditError("That is beyond the piano's keys.")


def show_accidentals(part: ET.Element, index: int, bar: Bar, staff: str) -> None:
    """Print the accidentals a staff needs in this bar, and no others."""
    key = key_alters(fifths_at(part, index))
    now: dict[tuple[str, int], int] = {}
    for event in sorted((e for e in bar.events if e.staff == staff), key=lambda e: (e.onset, e.voice)):
        for note in [*event.graces, *event.notes]:
            pitch = _pitch(note)
            if pitch is None:
                continue
            step, octave, alter = pitch
            tied = any(t.get("type") == "stop" for t in note.findall("tie"))
            old = note.find("accidental")
            if now.get((step, octave), key.get(step, 0)) != alter and not (tied and event.onset == 0):
                text = _ACCIDENTALS.get(alter, "natural")
                if old is None:
                    old = ET.SubElement(note, "accidental")
                old.text = text
            elif old is not None and not old.get("parentheses"):
                note.remove(old)
            if not (tied and event.onset == 0):
                now[step, octave] = alter


# ---------- rhythm ----------


def value(note: ET.Element) -> Fraction:
    """The length a note has by its value and dots."""
    result = add = Fraction(TYPES.get(note.findtext("type") or "", 1))
    for _ in note.findall("dot"):
        add /= 2
        result += add
    return result


def _quarters(note: ET.Element) -> Fraction:
    """The length a note says it has by its value, dots and tuplet."""
    actual, normal = note.findtext("time-modification/actual-notes"), note.findtext("time-modification/normal-notes")
    if actual and normal and int(actual):
        return value(note) * Fraction(int(normal), int(actual))
    return value(note)


def tuplet_ratio(event: Event) -> tuple[int, int] | None:
    modification = event.notes[0].find("time-modification")
    if modification is None:
        return None
    ratio = _int(modification, "actual-notes"), _int(modification, "normal-notes")
    return ratio if all(ratio) and ratio[0] != ratio[1] else None


def tuplet_groups(bar: Bar, key: tuple[str, str]) -> list[list[Event]]:
    """The tuplets of a voice, by their marks or, where those weren't read, by what fills one."""
    groups: list[list[Event]] = []
    group: list[Event] = []
    for event in sorted((e for e in bar.events if e.key == key), key=lambda e: e.onset):
        ratio = tuplet_ratio(event)
        marks = {t.get("type") for n in event.notes for t in n.iter("tuplet")}
        if group and (ratio != tuplet_ratio(group[-1]) or "start" in marks or event.onset != group[-1].end):
            groups.append(group)
            group = []
        if ratio is None:
            continue
        group.append(event)
        marked = any(t.get("type") == "start" for n in group[0].notes for t in n.iter("tuplet"))
        total = sum((value(e.notes[0]) for e in group), Fraction(0))
        shortest = min(Fraction(TYPES.get(e.notes[0].findtext("type") or "", 1)) for e in group)
        if "stop" in marks or (not marked and (total / shortest) % ratio[0] == 0):
            groups.append(group)
            group = []
    return [*groups, group] if group else groups


def _set_length(place: Place, quarters: Fraction) -> None:
    """Change how long an event lasts; what follows in its voice moves."""
    divisions = divisions_at(place.part, place.index)
    if (quarters * divisions).denominator != 1:
        factor = (quarters * divisions).denominator
        write_bar(place.bar)  # so that its durations are scaled with the others
        _scale(place.part, factor)
        fresh = _again(place)
        place.bar, place.event, place.note = fresh.bar, fresh.event, fresh.note
        divisions *= factor
    duration = int(quarters * divisions)
    if _is_second(place):
        _push(place.bar, place.event, place.event.onset + duration)
    else:
        _shift(place.bar, place.event, duration - place.event.duration)
    place.event.duration = duration
    for note in place.event.notes:
        element = note.find("duration")
        if element is None:
            element = ET.SubElement(note, "duration")
        element.text = str(duration)


def _again(place: Place) -> Place:
    bar = read_bar(place.bar.element)
    for event in bar.events:
        for note in event.notes:
            if note is place.note:
                return Place(place.part, place.index, bar, event, note)
    raise EditError("This note isn't in the score any more.")


def _is_second(place: Place) -> bool:
    """A lower voice sounds only here and there, so its notes keep their times."""
    voices = {n.findtext("voice") or "1" for n in place.part.iter("note") if (n.findtext("staff") or "1") == place.event.staff}
    return place.event.voice != min(voices, key=lambda v: int(v) if v.isdigit() else 99)


def _push(bar: Bar, event: Event, end: int) -> None:
    """Make room up to a time, without moving what is out of the way already."""
    for other in sorted((e for e in bar.events if e.key == event.key and e is not event and e.onset >= event.onset), key=lambda e: e.onset):
        if other.onset >= end:
            break
        other.onset = end
        end = other.end


def _shift(bar: Bar, event: Event, by: int) -> None:
    for other in bar.events:
        if other is not event and other.key == event.key and other.onset >= event.end:
            other.onset = max(0, other.onset + by)


def _set_type(note: ET.Element, kind: str, dots: int) -> None:
    for tag in ("type", "dot"):
        for element in note.findall(tag):
            note.remove(element)
    ET.SubElement(note, "type").text = kind
    for _ in range(dots):
        ET.SubElement(note, "dot")
    rest = note.find("rest")
    if rest is not None:
        rest.attrib.pop("measure", None)


def _value_of(duration: int, divisions: int) -> tuple[str, int]:
    """The plain or dotted value nearest to a length."""
    wanted = Fraction(duration, divisions)
    options = [(abs(Fraction(q) * f - wanted), dots, kind) for kind, q in TYPES.items() for dots, f in ((0, 1), (1, Fraction(3, 2)))]
    _, dots, kind = min(options)
    return kind, dots


def rebeam(part: ET.Element, index: int, bar: Bar, key: tuple[str, str]) -> None:
    """Beam a voice anew, by the beat."""
    beats, beat_type = meter_at(part, index)
    divisions = divisions_at(part, index)
    compound = beat_type >= 8 and beats % 3 == 0
    beat = Fraction(4 * divisions, beat_type) * (3 if compound else 1)
    if beat_type > 4 and not compound:
        beat = Fraction(divisions)
    events = sorted((e for e in bar.events if e.key == key), key=lambda e: e.onset)
    tuplet = {id(e): number for number, g in enumerate(tuplet_groups(bar, key)) for e in g}
    half = 2 * beat if beat_type == 4 and beats % 2 == 0 else beat

    def unit(event: Event) -> Fraction:
        """Plain eighths share a beam for two beats of 4/4 and 2/4, anything shorter is beamed by the beat."""
        here = [e for e in events if e.onset // half == event.onset // half and not e.is_rest]
        plain = not any(tuplet_ratio(e) for e in here) and all((e.notes[0].findtext("type") == "eighth" and not e.notes[0].findall("dot")) or e.notes[0].findtext("type") in ("quarter", "half", "whole") for e in here)
        return Fraction(half if plain else beat)

    for event in events:
        for note in event.notes:
            for element in note.findall("beam"):
                note.remove(element)
    group: list[Event] = []

    def close() -> None:
        if len(group) > 1:
            _write_beams(group)
        group.clear()

    for event in events:
        kind = event.notes[0].findtext("type") or ""
        if event.is_rest or kind not in _BEAMS:
            close()
            continue
        if group:
            own, last = tuplet.get(id(event)), tuplet.get(id(group[-1]))
            beat_on = event.onset // unit(event) != group[0].onset // unit(event)
            # A tuplet has a beam of its own
            if event.onset != group[-1].end or own != last or (own is None and beat_on):
                close()
        group.append(event)
    close()


def _write_beams(group: list[Event]) -> None:
    levels = [_BEAMS[e.notes[0].findtext("type") or "eighth"] for e in group]
    for i, event in enumerate(group):
        for level in range(1, levels[i] + 1):
            before = i > 0 and levels[i - 1] >= level
            after = i + 1 < len(group) and levels[i + 1] >= level
            state = {(True, True): "continue", (False, True): "begin", (True, False): "end"}.get((before, after))
            if state is None:
                state = "forward hook" if i + 1 < len(group) else "backward hook"
            beam = ET.SubElement(event.notes[0], "beam", number=str(level))
            beam.text = state


# ---------- ties ----------


def _neighbour(place: Place, step: int) -> tuple[Event | None, ET.Element | None]:
    """The event before or after one in its voice, and the bar it is in."""
    events = sorted((e for e in place.bar.events if e.key == place.event.key), key=lambda e: e.onset)
    i = events.index(place.event) + step
    if 0 <= i < len(events):
        return events[i], place.bar.element
    measures = place.part.findall("measure")
    other = place.index + step
    if not 0 <= other < len(measures):
        return None, None
    bar = read_bar_safely(measures[other])
    events = sorted((e for e in bar.events if e.key == place.event.key), key=lambda e: e.onset)
    return (events[0 if step > 0 else -1], measures[other]) if events else (None, None)


def read_bar_safely(measure: ET.Element) -> Bar:
    """read_bar takes the offsets of directions off, which only a bar that is written again may lose."""
    offsets = [(d, list(d)) for d in measure if d.find("offset") is not None]
    bar = read_bar(measure)
    for direction, children in offsets:
        direction[:] = children
    return bar


def _tie_types(note: ET.Element) -> set[str]:
    return {t.get("type") or "" for t in note.findall("tie")}


def _untie(note: ET.Element, kind: str) -> None:
    for tie in [t for t in note.findall("tie") if t.get("type") == kind]:
        note.remove(tie)
    for notations in note.findall("notations"):
        for tied in [t for t in notations.findall("tied") if t.get("type") == kind]:
            notations.remove(tied)
        if len(notations) == 0:
            note.remove(notations)


def _tie(note: ET.Element, kind: str) -> None:
    ET.SubElement(note, "tie", type=kind)
    notations = note.find("notations")
    if notations is None:
        notations = ET.SubElement(note, "notations")
    notations.insert(0, ET.Element("tied", type=kind))


def tie_candidates(place: Place, step: int) -> list[tuple[ET.Element, ET.Element | None]]:
    """The notes that follow (or come before) directly, with their bar: of the same voice first, then of the other."""
    event, bar = place.event, place.bar
    near, measure = _neighbour(place, step)
    found: list[tuple[ET.Element, ET.Element | None]] = [(n, measure) for n in (near.notes if near else [])]
    if step < 0:  # grace notes can be held into the note they lead to
        found = [(g, bar.element) for g in event.graces] + found
    inside = [e for e in bar.events if e.staff == event.staff and e.key != event.key]
    inside = [e for e in inside if (e.onset == event.end if step > 0 else e.end == event.onset)]
    found += [(n, bar.element) for e in inside for n in e.notes]
    if not inside and 0 <= place.index + step < len(place.part.findall("measure")):
        end = max((e.end for e in bar.events), default=0)
        if event.end == end if step > 0 else event.onset == 0:
            other = place.part.findall("measure")[place.index + step]
            events = [e for e in read_bar_safely(other).events if e.staff == event.staff and e.key != event.key]
            limit = max((e.end for e in events), default=0)
            found += [(n, other) for e in events if (e.onset == 0 if step > 0 else e.end == limit) for n in e.notes]
    return found


def tie_partner(place: Place, note: ET.Element, step: int, kind: str) -> tuple[ET.Element, ET.Element | None] | None:
    """The other end of a tie."""
    pitch = _pitch(note)
    return next(((n, m) for n, m in tie_candidates(place, step) if _pitch(n) == pitch and kind in _tie_types(n)), None)


def _drop_ties(place: Place, note: ET.Element) -> None:
    """A note that changes can't stay tied: the other end goes too."""
    for kind, opposite, step in (("start", "stop", 1), ("stop", "start", -1)):
        if kind in _tie_types(note):
            partner = tie_partner(place, note, step, opposite)
            if partner is not None:
                _untie(partner[0], opposite)
            _untie(note, kind)


# ---------- what can be done ----------


def apply(root: ET.Element, note_id: str, op: str, value: Any = None) -> str:
    """Change the note with an id. Returns the id to select next."""
    place = find(root, note_id)
    if place.grace:
        raise EditError("That isn't done with a grace note.")
    action = _OPS.get(op)
    if action is None:
        raise EditError(f"Unknown correction: {op}")
    selected = action(place, value)
    from . import guesses  # which builds on this module

    if op in ("type", "dot", "rest", "delete"):  # these act on the whole chord
        for chord_note in place.event.notes:
            guesses.clear(chord_note)
    elif op not in ("insert", "tie"):  # those leave the note they start from as it was read
        guesses.clear(place.note)  # a corrected note is no longer a guess
    bar = place.bar
    show_accidentals(place.part, place.index, bar, place.event.staff)
    if op in ("type", "dot", "rest", "delete", "insert"):
        rebeam(place.part, place.index, bar, place.event.key)
    write_bar(bar)
    return selected


def _op_step(place: Place, value: Any) -> str:
    """Up or down by places on the staff, in the key."""
    pitch = _pitch(place.note)
    if pitch is None:
        raise EditError("A rest has no pitch.")
    step, octave, _ = pitch
    number = 7 * octave + _STEPS.index(step) + int(value)
    octave, step = number // 7, _STEPS[number % 7]
    alter = key_alters(fifths_at(place.part, place.index)).get(step, 0)
    return _to(place, step, octave, alter)


def _to(place: Place, step: str, octave: int, alter: int) -> str:
    _check_range(step, octave, alter)
    if _pitch(place.note) != (step, octave, alter):
        _drop_ties(place, place.note)
        _set_pitch(place.note, step, octave, alter)
    return place.note.get("id") or ""


def _op_midi(place: Place, value: Any) -> str:
    if place.event.is_rest:
        _op_rest(place, None)
    return _to(place, *spell(int(value), fifths_at(place.part, place.index)))


def _op_alter(place: Place, value: Any) -> str:
    pitch = _pitch(place.note)
    if pitch is None:
        raise EditError("A rest has no accidental.")
    return _to(place, pitch[0], pitch[1], max(-2, min(2, int(value))))


def _op_type(place: Place, value: Any) -> str:
    if value not in TYPES:
        raise EditError("Unknown note value.")
    for note in place.event.notes:
        _set_type(note, value, 0)
        for element in note.findall("time-modification"):
            note.remove(element)
        _strip(note, "tuplet")
    _set_length(place, _quarters(place.note))
    return place.note.get("id") or ""


def _strip(note: ET.Element, tag: str) -> None:
    for notations in note.findall("notations"):
        for element in notations.findall(tag):
            notations.remove(element)
        if len(notations) == 0:
            note.remove(notations)


def _op_dot(place: Place, _: Any) -> str:
    dots = 0 if place.note.findall("dot") else 1
    kind = place.note.findtext("type")
    if kind not in TYPES:
        kind, dots = _value_of(place.event.duration, divisions_at(place.part, place.index))
        dots = 1 - dots
    for note in place.event.notes:
        _set_type(note, kind, dots)
    _set_length(place, _quarters(place.note))
    return place.note.get("id") or ""


def _op_rest(place: Place, _: Any) -> str:
    """A rest for a note, a note for a rest."""
    event, note = place.event, place.note
    divisions = divisions_at(place.part, place.index)
    if event.is_rest:
        for rest in note.findall("rest"):
            note.remove(rest)
        near = [p for e in sorted(place.bar.events, key=lambda e: abs(e.onset - event.onset)) if e.key == event.key for p in [_pitch(e.notes[0])] if p]
        if not near:
            measures = place.part.findall("measure")
            around = [n for m in measures[max(0, place.index - 4) : place.index + 5] for n in m.findall("note")]
            near = [p for n in around if (n.findtext("staff") or "1") == event.staff for p in [_pitch(n)] if p]
        _set_pitch(note, *(near[0] if near else ("B", 4, 0)))
        if note.find("type") is None:
            kind, dots = _value_of(event.duration, divisions)
            _set_type(note, kind, dots)
            _set_length(place, _quarters(note))
        return note.get("id") or ""
    for other in event.notes:
        _drop_ties(place, other)
    event.notes = [event.notes[0]]
    kept = event.notes[0]
    for tag in ("pitch", "chord", "accidental", "stem", "beam", "lyric"):
        for element in kept.findall(tag):
            kept.remove(element)
    tuplets = [t for n in kept.findall("notations") for t in n.findall("tuplet")]
    for element in kept.findall("notations"):
        kept.remove(element)
    if tuplets:
        ET.SubElement(kept, "notations").extend(tuplets)
    ET.SubElement(kept, "rest")
    return kept.get("id") or ""


def _op_delete(place: Place, _: Any) -> str:
    """Take it out: the rest of the voice moves up. One note of a chord just leaves the chord."""
    event, bar = place.event, place.bar
    _drop_ties(place, place.note)
    if len(event.notes) > 1:
        event.notes.remove(place.note)
        for element in event.notes[0].findall("chord"):
            event.notes[0].remove(element)
        return event.notes[0].get("id") or ""
    voice = sorted((e for e in bar.events if e.key == event.key), key=lambda e: e.onset)
    i = voice.index(event)
    after = voice[i + 1] if i + 1 < len(voice) else (voice[i - 1] if i else None)
    if not _is_second(place):
        _shift(bar, event, -event.duration)
    bar.events.remove(event)
    if event.tail and i:
        voice[i - 1].tail = event.tail
    if after is not None:
        after.graces = event.graces + after.graces if voice.index(after) > i else after.graces
        return after.notes[0].get("id") or ""
    left = [e for e in bar.events if e.staff == event.staff]
    if left:
        return min(left, key=lambda e: abs(e.onset - event.onset)).notes[0].get("id") or ""
    # A bar without anything in it is a bar's rest
    beats, beat_type = meter_at(place.part, place.index)
    duration = int(Fraction(4 * beats, beat_type) * divisions_at(place.part, place.index))
    rest = ET.Element("note", id=_new_id())
    ET.SubElement(rest, "rest", measure="yes")
    for tag, text in (("duration", str(duration)), ("voice", event.voice), ("staff", event.staff)):
        ET.SubElement(rest, tag).text = text
    bar.events.append(Event(0, duration, event.staff, event.voice, [rest]))
    return rest.get("id") or ""


def _op_insert(place: Place, _: Any) -> str:
    """Another note like this one after it."""
    event = place.event
    new = ET.Element("note", id=_new_id())
    for child in place.note:
        if child.tag in ("pitch", "rest", "duration", "voice", "type", "dot", "staff"):
            new.append(_copy(child))
    rest = new.find("rest")
    if rest is not None:
        rest.attrib.pop("measure", None)
        if new.find("type") is None:
            raise EditError("This rest fills its bar. Give it a value first.")
    added = Event(event.end, event.duration, event.staff, event.voice, [new])
    if place.note.find("time-modification") is not None:
        # A note after a tuplet isn't part of it
        quarters = _quarters(new)
        duration = quarters * divisions_at(place.part, place.index)
        if duration.denominator != 1:
            raise EditError("A note of this value can't follow here.")
        added.duration = int(duration)
        element = new.find("duration")
        if element is not None:
            element.text = str(added.duration)
    if "start" in _tie_types(place.note):
        _drop_ties(place, place.note)
    if _is_second(place):
        _push(place.bar, added, added.end)
    else:
        for other in place.bar.events:
            if other.key == event.key and other is not event and other.onset >= event.end:
                other.onset += added.duration
    place.bar.events.append(added)
    return new.get("id") or ""


def _copy(element: ET.Element) -> ET.Element:
    return ET.fromstring(ET.tostring(element))  # noqa: S314 - our own element


def _op_tie(place: Place, _: Any) -> str:
    """Tie it to the next note, or take that tie off."""
    pitch = _pitch(place.note)
    if pitch is None:
        raise EditError("A rest can't be tied.")
    if "start" in _tie_types(place.note):
        partner = tie_partner(place, place.note, 1, "stop")
        _untie(place.note, "start")
        if partner is not None:
            _untie(partner[0], "stop")
        return place.note.get("id") or ""
    match, measure = next(
        ((n, m) for n, m in tie_candidates(place, 1) if _pitch(n) == pitch and "stop" not in _tie_types(n)), (None, None)
    )
    if match is None:
        raise EditError("The next note has another pitch, so it can't be tied.")
    else:
        _tie(place.note, "start")
        _tie(match, "stop")
        if measure is not None and measure is not place.bar.element:
            _tidy(match)
    return place.note.get("id") or ""


_OPS = {
    "step": _op_step,
    "midi": _op_midi,
    "alter": _op_alter,
    "type": _op_type,
    "dot": _op_dot,
    "rest": _op_rest,
    "delete": _op_delete,
    "insert": _op_insert,
    "tie": _op_tie,
}


def reset_bar(root: ET.Element, original: ET.Element, index: int) -> None:
    """Put a bar of all parts back to how it was before any correction."""
    from . import slurs  # which builds on this module

    for part, old_part in zip(root.findall("part"), original.findall("part")):
        measures, old = part.findall("measure"), old_part.findall("measure")
        if index >= len(measures) or index >= len(old):
            continue
        factor = Fraction(divisions_at(part, index), divisions_at(old_part, index))
        copy = _copy_with_comments(old[index])
        for tag in ("divisions", "duration", "offset"):
            for element in copy.iter(tag):
                if element.text and element.text.strip().lstrip("-").isdigit():
                    element.text = str(int(int(element.text) * factor))
        ends = slurs.outside(part, index)
        measures[index][:] = list(copy)
        slurs.mend(part, ends)


def set_meter(root: ET.Element, index: int, beats: int, beat_type: int) -> None:
    """Give every part the time signature beats/beat_type from bar `index` (0-based) until the next bar that has its own."""
    from . import guesses  # which builds on this module

    if not 1 <= beats <= 32 or beat_type not in (1, 2, 4, 8, 16, 32):
        raise EditError("A time signature has 1 to 32 beats of a whole, half, quarter, eighth, 16th or 32nd note.")
    parts = root.findall("part")
    if not any(index < len(part.findall("measure")) for part in parts):
        raise EditError("This bar isn't in the score any more.")
    for part in parts:
        measures = part.findall("measure")
        if index >= len(measures):
            continue
        measure = measures[index]
        times = [t for attributes in measure.findall("attributes") for t in attributes.findall("time")]
        if not times:
            attributes = measure.find("attributes")
            if attributes is None:
                attributes = ET.Element("attributes")
                at = sum(1 for child in measure if child.tag == "print")
                measure.insert(at, attributes)
            time = ET.Element("time")
            at = 0
            for position, child in enumerate(attributes):
                if child.tag in ("footnote", "level", "divisions", "key"):
                    at = position + 1
            attributes.insert(at, time)
            times = [time]
        for time in times:
            guesses.clear(time)
            for child in [c for c in time if c.tag in ("beats", "beat-type", "interchangeable")]:
                time.remove(child)
            time.attrib.pop("symbol", None)
            first, second = ET.Element("beats"), ET.Element("beat-type")
            first.text, second.text = str(beats), str(beat_type)
            time.insert(0, first)
            time.insert(1, second)


def _copy_with_comments(element: ET.Element) -> ET.Element:
    return ET.fromstring(ET.tostring(element), parse())  # noqa: S314 - our own element


def parse() -> ET.XMLParser:
    """Keeps comments: homr's note positions are in them."""
    return ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))  # noqa: S314
