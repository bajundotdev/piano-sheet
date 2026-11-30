"""
When grace notes sound. Verovio gives those without a stroke the full length of their value, from the beat on, so two
small sixteenths take half of a quarter away. They are played quickly just before the beat, and their note is on it.
"""

import bisect
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mido

MEI = "{http://www.music-encoding.org/ns/mei}"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
EACH_MS = 85.0
MANY_MS = 70.0  # three and more
SHORTEST_MS = 25.0
# They take no more than this of the time since the last note
SHARE = 0.45
SMALL = {"8", "16", "32", "64", "128"}


@dataclass
class Move:
    id: str
    on: float
    off: float
    new_on: float
    new_off: float


@dataclass
class _Item:
    ids: list[str]
    grace: str  # "", "acc" or "unacc"
    value: str


def _layers(root: ET.Element) -> dict[tuple[str, str], list[_Item]]:
    """What every layer has, through all bars."""
    layers: dict[tuple[str, str], list[_Item]] = {}

    def walk(element: ET.Element, into: list[_Item], grace: str) -> None:
        for child in element:
            tag = child.tag.removeprefix(MEI) if isinstance(child.tag, str) else ""
            own = child.get("grace") or grace
            if tag == "note":
                into.append(_Item([child.get(XML_ID) or ""], own, child.get("dur") or ""))
            elif tag == "chord":
                notes = [n.get(XML_ID) or "" for n in child.iter(f"{MEI}note")]
                of_note = next((n.get("grace") for n in child.iter(f"{MEI}note") if n.get("grace")), None)
                into.append(_Item(notes, own or of_note or "", child.get("dur") or ""))
            elif tag in ("rest", "mRest", "space", "mSpace", "multiRest"):
                into.append(_Item([], "", ""))
            else:
                walk(child, into, (own or "acc") if tag == "graceGrp" else grace)

    for staff in root.iter(f"{MEI}staff"):
        for layer in staff.findall(f"{MEI}layer"):
            walk(layer, layers.setdefault((staff.get("n") or "1", layer.get("n") or "1"), []), "")
    return layers


def _of_source(path: Path | None) -> tuple[bool, set[str]]:
    """Whether a file is homr's reading, which has no strokes, and which grace notes are meant to be long."""
    if path is None or path.suffix.lower() not in (".musicxml", ".xml") or not path.is_file():
        return False, set()
    try:
        root = ET.parse(path).getroot()  # noqa: S314 - the user's own score
    except (ET.ParseError, OSError):
        return False, set()
    read = any((s.text or "").strip().lower().startswith("homr") for s in root.iter("software"))
    long = {n.get("id") or "" for n in root.iter("note") for g in n.findall("grace") if g.get("steal-time-following")}
    return read, long - {""}


def _is_quick(group: list[_Item], read: bool, long: set[str]) -> bool:
    if any(i in long for item in group for i in item.ids):
        return False
    if len(group) > 1 or group[0].grace == "unacc":
        return True
    return read and group[0].value in SMALL


def settle(
    mei: str, timemap: list[dict[str, Any]], path: Path | None = None
) -> tuple[list[dict[str, Any]], list[Move]]:
    """The timemap with the quick grace notes before their beat, and what was moved."""
    if 'grace="' not in mei and "graceGrp" not in mei:
        return timemap, []
    read, long = _of_source(path)
    on = {i: float(e["qstamp"]) for e in reversed(timemap) for i in e.get("on", [])}
    off = {i: float(e["qstamp"]) for e in timemap for i in e.get("off", [])}
    versions: dict[str, list[str]] = {}  # a repeated bar is played under ids of its own
    for i in on:
        versions.setdefault(i.split("-rend")[0], []).append(i)
    clock = _Clock(timemap)
    root = ET.fromstring(mei)  # noqa: S314 - Verovio's own
    held = _held(root)
    moves: dict[str, Move] = {}
    for items in _layers(root).values():
        for group, main, before in _groups(items):
            if not _is_quick(group, read, long) or not main.ids:
                continue
            for version in versions.get(main.ids[0], []):
                suffix = version[len(main.ids[0]) :]
                _place(group, main, before, suffix, on, off, held, clock, moves)
    if not moves:
        return timemap, []
    return _rebuilt(timemap, list(moves.values()), clock), list(moves.values())


def _held(root: ET.Element) -> set[str]:
    """The notes that are tied into the next one."""
    ties = {(t.get("startid") or "").lstrip("#") for t in root.iter(f"{MEI}tie")}
    return ties | {n.get(XML_ID) or "" for n in root.iter(f"{MEI}note") if n.get("tie", "") in ("i", "m")}


def _groups(items: list[_Item]) -> Iterator[tuple[list[_Item], _Item, _Item | None]]:
    """The grace notes before a note, the note, and what came before them."""
    group: list[_Item] = []
    before: _Item | None = None
    for item in items:
        if item.grace:
            group.append(item)
            continue
        if group:
            yield group, item, before
            group = []
        if item.ids:
            before = item


def _place(
    group: list[_Item],
    main: _Item,
    before: _Item | None,
    suffix: str,
    on: dict[str, float],
    off: dict[str, float],
    held: set[str],
    clock: "_Clock",
    moves: dict[str, Move],
) -> None:
    def ids(item: _Item) -> list[str]:
        return [i + suffix for i in item.ids if i + suffix in on]

    graces = [ids(g) for g in group]
    notes = ids(main)
    if not notes or any(not g for g in graces):
        return
    first = min(on[i] for g in graces for i in g)
    own = min(on[i] for i in notes)
    beat = first if group[0].grace == "acc" else own
    start = [on[i] for i in (ids(before) if before else []) if on[i] < beat]
    each = EACH_MS if len(group) <= 2 else MANY_MS
    if start:
        each = min(each, SHARE * (clock.ms(beat) - clock.ms(max(start))) / len(group))
    elif beat > 0:
        each = min(each, SHARE * clock.ms(beat) / len(group))
    each = max(SHORTEST_MS, each)
    # Before the first note of all there is no time: then they come on the beat, and their note just after
    lead = 0.0 if beat <= 0 else each * len(group)
    zero = clock.ms(beat) - lead
    for k, notes_ in enumerate(graces):
        for i in notes_:
            moves[i] = Move(i, on[i], off.get(i, on[i]), clock.q(zero + k * each), clock.q(zero + (k + 1) * each))
    for i in ids(before) if before and lead else []:  # released for them, as a hand would
        start_q, end_q = moves[i].new_on if i in moves else on[i], moves[i].new_off if i in moves else off.get(i, on[i])
        if i.split("-rend")[0] not in held and start_q < clock.q(zero) < end_q <= beat + 1e-3:
            moves[i] = Move(i, on[i], off.get(i, on[i]), start_q, clock.q(zero))
    new = beat if lead else clock.q(zero + len(group) * each)
    for i in notes:
        if abs(on[i] - new) > 1e-6:
            moves[i] = Move(i, on[i], off.get(i, on[i]), new, max(off.get(i, on[i]), new + 0.05))


class _Clock:
    """Between quarters and milliseconds, by the timemap."""

    def __init__(self, timemap: list[dict[str, Any]]) -> None:
        pairs = sorted({(float(e["qstamp"]), float(e["tstamp"])) for e in timemap if "qstamp" in e})
        self.qs = [q for q, _ in pairs] or [0.0]
        self.ts = [t for _, t in pairs] or [0.0]

    def _between(self, xs: list[float], ys: list[float], x: float) -> float:
        if len(xs) < 2:
            return ys[0] + (x - xs[0]) * (500 if xs is self.qs else 1 / 500)
        i = min(max(bisect.bisect_right(xs, x), 1), len(xs) - 1)
        x0, x1, y0, y1 = xs[i - 1], xs[i], ys[i - 1], ys[i]
        return y0 if x1 == x0 else y0 + (x - x0) * (y1 - y0) / (x1 - x0)

    def ms(self, q: float) -> float:
        return self._between(self.qs, self.ts, q)

    def q(self, ms: float) -> float:
        return self._between(self.ts, self.qs, ms)


def _rebuilt(timemap: list[dict[str, Any]], moves: list[Move], clock: _Clock) -> list[dict[str, Any]]:
    moved = {m.id for m in moves}
    entries: dict[float, dict[str, Any]] = {}
    for e in timemap:
        kept = dict(e)
        for what in ("on", "off"):
            if what in kept:
                kept[what] = [i for i in kept[what] if i not in moved]
                if not kept[what]:
                    del kept[what]
        entries[round(float(e["qstamp"]), 6)] = kept
    for m in moves:
        for what, q in (("on", m.new_on), ("off", m.new_off)):
            key = round(q, 6)
            entry = entries.setdefault(key, {"qstamp": key, "tstamp": round(clock.ms(q))})
            entry.setdefault(what, []).append(m.id)
    last = max(float(e["qstamp"]) for e in timemap)
    bare = {"qstamp", "tstamp"}
    return [entries[q] for q in sorted(entries) if set(entries[q]) - bare or q == round(last, 6)]


def _is_start(msg: mido.Message, pitch: int | None) -> bool:
    return msg.type == "note_on" and msg.velocity > 0 and msg.note == pitch


def _is_end(msg: mido.Message, pitch: int | None) -> bool:
    return msg.type in ("note_off", "note_on") and msg.note == pitch and (msg.type == "note_off" or msg.velocity == 0)


def shift_midi(mid: mido.MidiFile, moves: list[Move], pitches: dict[str, int], note_staff: dict[str, int]) -> None:
    """Do the same to Verovio's MIDI, whose track n is staff n."""
    per = mid.ticks_per_beat
    for n, track in enumerate(mid.tracks):
        mine = [m for m in moves if note_staff.get(m.id.split("-rend")[0], note_staff.get(m.id)) == n]
        if not mine:
            continue
        at, events = 0, []
        for msg in track:
            at += msg.time
            events.append([at, msg])
        used: set[int] = set()
        for m in mine:
            pitch = pitches.get(m.id, pitches.get(m.id.split("-rend")[0]))
            start = next(
                (
                    k
                    for k in sorted(range(len(events)), key=lambda k: abs(events[k][0] - m.on * per))
                    if k not in used and _is_start(events[k][1], pitch)
                ),
                None,
            )
            if start is None or abs(events[start][0] - m.on * per) > 0.15 * per:
                if m.new_off < m.off:  # the end of a tied note
                    ends = [e for e in events if _is_end(e[1], pitch) and abs(e[0] - m.off * per) < 0.1 * per]
                    for event in ends[:1]:
                        event[0] = round(m.new_off * per)
                continue
            end = next(
                (
                    k
                    for k in range(start + 1, len(events))
                    if k not in used and _is_end(events[k][1], pitch)
                ),
                None,
            )
            events[start][0] = round(m.new_on * per)
            used.add(start)
            if end is not None:
                # one that only starts elsewhere keeps its end
                new_end = min(events[end][0], round(m.new_off * per)) if m.new_off < m.off else events[end][0]
                events[end][0] = max(events[start][0] + 1, new_end)
                used.add(end)
        rank = {"note_off": 0, "note_on": 2, "end_of_track": 9}
        events.sort(key=lambda e: (e[0], rank.get(e[1].type, 1)))
        at = 0
        for k, (tick, msg) in enumerate(events):
            events[k][1] = msg.copy(time=tick - at)
            at = tick
        track[:] = [msg for _, msg in events]
