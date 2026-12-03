"""Which notes are held into the next one, so that Play along can ask for one long sound.

A tie holds a note into the next one of the same pitch. Under a slur only notes of the same pitch side by side are
joined the same way; different pitches under a slur stay notes of their own, played legato.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

MEI = "{http://www.music-encoding.org/ns/mei}"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"

_STEPS = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
_ACCIDS = {"s": 1, "f": -1, "ss": 2, "x": 2, "ff": -2, "n": 0, "ns": 1, "nf": -1}


def _spelt(note: ET.Element) -> int | None:
    """The pitch as it is written, for notes Verovio gave no MIDI pitch."""
    pname, octave = note.get("pname"), note.get("oct")
    if not pname or pname not in _STEPS or not (octave or "").lstrip("-").isdigit():
        return None
    accid = note.get("accid") or note.get("accid.ges")
    child = note.find(f"{MEI}accid")
    if accid is None and child is not None:
        accid = child.get("accid") or child.get("accid.ges")
    return 12 * (int(octave) + 1) + _STEPS[pname] + _ACCIDS.get(accid or "n", 0)


def _events(root: ET.Element) -> dict[tuple[str, str], list[list[ET.Element]]]:
    """What every layer strikes, in order through all bars: a note or the notes of a chord, an empty list for a rest."""
    layers: dict[tuple[str, str], list[list[ET.Element]]] = {}

    def walk(element: ET.Element, into: list[list[ET.Element]]) -> None:
        for child in element:
            tag = child.tag.removeprefix(MEI) if isinstance(child.tag, str) else ""
            if tag == "note":
                if not child.get("grace"):
                    into.append([child])
            elif tag == "chord":
                if not child.get("grace"):
                    into.append([n for n in child.iter(f"{MEI}note") if not n.get("grace")])
            elif tag in ("rest", "mRest", "space", "mSpace", "multiRest"):
                into.append([])
            elif tag != "graceGrp":
                walk(child, into)

    for staff in root.iter(f"{MEI}staff"):
        for layer in staff.findall(f"{MEI}layer"):
            walk(layer, layers.setdefault((staff.get("n") or "1", layer.get("n") or "1"), []))
    return layers


def joins(mei: str, pitches: dict[str, int] | None = None) -> dict[str, str]:
    """Each note that is held into another one, by a tie or by a slur over the same pitch, to that note."""
    root = ET.fromstring(mei)  # noqa: S314 - Verovio's own
    pitches = pitches or {}
    events = _events(root)
    pitch_of: dict[str, int | None] = {}
    place: dict[str, tuple[tuple[str, str], int]] = {}
    for key, seq in events.items():
        for i, event in enumerate(seq):
            for note in event:
                nid = note.get(XML_ID) or ""
                pitch_of[nid] = pitches.get(nid, _spelt(note))
                place[nid] = (key, i)
    # A slur may name a chord instead of one of its notes
    for chord in root.iter(f"{MEI}chord"):
        first = next((n.get(XML_ID) for n in chord.iter(f"{MEI}note") if n.get(XML_ID) in place), None)
        if (cid := chord.get(XML_ID)) and first:
            place[cid] = place[first]

    out: dict[str, str] = {}
    for tie in root.iter(f"{MEI}tie"):
        start, end = (tie.get("startid") or "").lstrip("#"), (tie.get("endid") or "").lstrip("#")
        if start and end and start != end:
            out[start] = end

    def same_pitch_after(nid: str) -> str | None:
        key, i = place.get(nid, (None, -1))
        if key is None or i + 1 >= len(events[key]) or pitch_of.get(nid) is None:
            return None
        return next((n.get(XML_ID) for n in events[key][i + 1] if pitch_of.get(n.get(XML_ID) or "") == pitch_of[nid]), None)

    # Ties written on the notes themselves
    for note in root.iter(f"{MEI}note"):
        nid = note.get(XML_ID) or ""
        if nid and nid not in out and (note.get("tie") or "")[:1] in ("i", "m") and (after := same_pitch_after(nid)):
            out[nid] = after

    for slur in root.iter(f"{MEI}slur"):
        start, end = (slur.get("startid") or "").lstrip("#"), (slur.get("endid") or "").lstrip("#")
        if start not in place or end not in place or place[start][0] != place[end][0]:
            continue
        key, first = place[start]
        last = place[end][1]
        seq = events[key]
        for i in range(first, last):
            for note in seq[i]:
                nid = note.get(XML_ID) or ""
                if nid in out or pitch_of.get(nid) is None:
                    continue
                after = next((n.get(XML_ID) for n in seq[i + 1] if pitch_of.get(n.get(XML_ID) or "") == pitch_of[nid]), None)
                if after:
                    out[nid] = after
    return out
