"""Bars of a scanned score that don't add up: a wrong sum nearly always means a misread note, rest, dot or tuplet."""

import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any

LIMIT = 200


def _length(measure: ET.Element, divisions: int) -> Fraction:
    """How far the notes of a bar reach, in whole notes."""
    position = end = 0
    for item in measure:
        duration = item.findtext("duration")
        if duration is None or item.find("chord") is not None or item.find("grace") is not None:
            continue
        position += -int(duration) if item.tag == "backup" else int(duration)
        end = max(end, position)
    return Fraction(end, 4 * divisions)


def _ends_section(measure: ET.Element) -> bool:
    return any(b.find("repeat") is not None and b.get("location") == "right" for b in measure.findall("barline"))


def _text(length: Fraction, beat_type: int) -> str:
    beats = length * beat_type
    return f"{beats.numerator if beats.denominator == 1 else f'{float(beats):g}'}/{beat_type}"


def wrong_bars(path: Path) -> list[dict[str, Any]]:
    """
    The bars whose length is not their meter's, by their place in the score, with the parts concerned.
    A pickup may be short, and so may a bar at the end or before a repeat which makes up for it.
    """
    found: dict[int, dict[str, Any]] = {}
    meters: list[dict[int, tuple[tuple[int, int], Fraction, str]]] = []
    parts = ET.parse(path).getroot().findall("part")  # noqa: S314 - the app's own reading of a scan
    for part_no, part in enumerate(parts, start=1):
        divisions, time = 1, None
        pickup = Fraction(0)
        own: dict[int, tuple[tuple[int, int], Fraction, str]] = {}
        meters.append(own)
        measures = part.findall("measure")
        for index, measure in enumerate(measures):
            for attributes in measure.findall("attributes"):
                divisions = int(attributes.findtext("divisions") or divisions)
                beats, beat_type = attributes.findtext("time/beats", ""), attributes.findtext("time/beat-type", "")
                if beats.isdigit() and beat_type.isdigit() and int(beats) and int(beat_type):
                    time = (int(beats), int(beat_type))
            if time is None:
                continue
            want, got = Fraction(*time), _length(measure, divisions)
            own[index] = (time, got, measure.get("number") or str(index + 1))
            if got == want or got == 0:
                continue
            if index == 0 and got < want:
                pickup = got
                continue
            if pickup and got + pickup == want and (index == len(measures) - 1 or _ends_section(measure)):
                continue
            bar = found.setdefault(index, {"index": index, "bar": measure.get("number") or str(index + 1), "parts": []})
            bar["parts"].append({"part": part_no, "got": _text(got, time[1]), "want": f"{time[0]}/{time[1]}"})
    _disagreeing(meters, found)
    return [found[i] for i in sorted(found)][:LIMIT]


def _disagreeing(meters: list[dict[int, tuple[tuple[int, int], Fraction, str]]], found: dict[int, dict[str, Any]]) -> None:
    """Bars that add up to their own meter, but not to the one most parts have."""
    for index in {i for own in meters for i in own}:
        here = [(no, *own[index]) for no, own in enumerate(meters, start=1) if index in own]
        usual, times = Counter(time for _, time, _, _ in here).most_common(1)[0]
        if 2 * times <= len(here):
            continue
        for no, time, got, number in here:
            listed = any(p["part"] == no for p in found.get(index, {}).get("parts", []))
            if got in (0, Fraction(*usual)) or Fraction(*time) == Fraction(*usual) or listed:
                continue
            bar = found.setdefault(index, {"index": index, "bar": number, "parts": []})
            bar["parts"].append({"part": no, "got": _text(got, usual[1]), "want": f"{usual[0]}/{usual[1]}"})
            bar["parts"].sort(key=lambda p: p["part"])
