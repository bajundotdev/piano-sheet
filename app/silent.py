"""
Parts that aren't printed on a line. A reading gives them the meter and key the line starts with, so a change inside of
the line passes them by and their rests are too long or too short for the bar. They follow the parts that are printed.
"""

import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable
from fractions import Fraction
from pathlib import Path

from . import edit, place

Meter = tuple[int, int]


def _is_silent(measure: ET.Element) -> bool:
    notes = measure.findall("note")
    rests = [n.find("rest") for n in notes]
    return bool(notes) and all(r is not None and r.get("measure") == "yes" for r in rests)


def _most[T](values: Iterable[T]) -> T | None:
    """What more than half of them say."""
    count = Counter(values)
    if not count:
        return None
    value, times = count.most_common(1)[0]
    return value if 2 * times > count.total() else None


def _state(part: ET.Element, bars: int) -> tuple[list[Meter], list[int]]:
    meters, keys = [], []
    meter, key = (4, 4), 0
    for measure in part.findall("measure")[:bars]:
        for attributes in measure.findall("attributes"):
            beats, beat_type = attributes.findtext("time/beats", ""), attributes.findtext("time/beat-type", "")
            if beats.isdigit() and beat_type.isdigit() and int(beats) and int(beat_type):
                meter = int(beats), int(beat_type)
            fifths = attributes.findtext("key/fifths", "")
            if fifths.lstrip("-").isdigit():
                key = int(fifths)
        meters.append(meter)
        keys.append(key)
    return meters, keys


def follow(root: ET.Element) -> int:
    """Give the silent bars of every part the meter and key of the others. Returns how many had another."""
    parts = root.findall("part")
    if len(parts) < 2:
        return 0
    bars = min(len(p.findall("measure")) for p in parts)
    silent = [[_is_silent(m) for m in p.findall("measure")[:bars]] for p in parts]
    states = [_state(p, bars) for p in parts]
    meter = [_most(states[k][0][i] for k in range(len(parts)) if not silent[k][i]) for i in range(bars)]
    key = [_most(states[k][1][i] for k in range(len(parts)) if not silent[k][i]) for i in range(bars)]
    signs = {}  # how a meter is printed
    for part in parts:
        for time in part.iter("time"):
            value = _time_value(time)
            if value not in signs or (time.get("symbol") and not signs[value].get("symbol")):
                signs[value] = time
    changed = 0
    for k, part in enumerate(parts):
        meters, keys = states[k]
        new_meters = [meter[i] or meters[i] if silent[k][i] else meters[i] for i in range(bars)]
        new_keys = [_key_of(i, keys, key, silent[k]) for i in range(bars)]
        different = [i for i in range(bars) if new_meters[i] != meters[i] or new_keys[i] != keys[i]]
        if not different:
            continue
        changed += len(different)
        measures = part.findall("measure")
        if new_meters != meters:
            _write(measures[:bars], "time", new_meters, lambda m: edit._copy(signs[m]), _time_value)
        if new_keys != keys:
            _write(measures[:bars], "key", new_keys, _key_element, lambda e: edit._int(e, "fifths"))
        for i in different:
            _fill(part, i, new_meters[i])
    return changed


def _key_of(i: int, keys: list[int], others: list[int | None], silent: list[bool]) -> int:
    """The others' key in a silent bar, if this part comes to it at the end of the silence or within it."""
    wanted = others[i]
    if not silent[i] or wanted is None or wanted == keys[i]:
        return keys[i]
    for j in range(i + 1, len(keys)):
        if keys[j] != keys[i]:
            return wanted if keys[j] == wanted else keys[i]
        if not silent[j]:
            break
    return keys[i]


def _time_value(time: ET.Element) -> Meter:
    return edit._int(time, "beats"), edit._int(time, "beat-type")


def _key_element(fifths: int) -> ET.Element:
    key = ET.Element("key")
    ET.SubElement(key, "fifths").text = str(fifths)
    return key


def _write(measures, tag, wanted, make, value_of) -> None:
    """Put a sign where its value changes, and leave one that is there and right."""
    before = None
    for measure, value in zip(measures, wanted):
        owners = [(a, e) for a in measure.findall("attributes") for e in a.findall(tag)]
        right = len(owners) > 0 and value_of(owners[-1][1]) == value
        if not right:
            for attributes, element in owners:
                attributes.remove(element)
                place._drop_if_empty(measure, attributes)
            if value != before:
                place._add_attribute(place._attributes_of(measure), make(value))
        before = value


def _fill(part: ET.Element, index: int, meter: Meter) -> None:
    """A rest for the whole bar."""
    quarters = Fraction(4 * meter[0], meter[1])
    divisions = edit.divisions_at(part, index)
    if (quarters * divisions).denominator != 1:
        factor = (quarters * divisions).denominator
        edit._scale(part, factor)
        divisions *= factor
    for item in part.findall("measure")[index]:
        duration = item.find("duration")
        if item.tag in ("note", "backup", "forward") and duration is not None:
            duration.text = str(int(quarters * divisions))


def mend(path: Path) -> int:
    """Put it right in a file. Returns how many bars were changed."""
    root = ET.fromstring(path.read_bytes(), edit.parse())  # noqa: S314 - the app's own reading of a scan
    changed = follow(root)
    if changed:
        tmp = path.with_name(f".{path.name}.part")
        tmp.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
        tmp.replace(path)
    return changed
