"""Names of one's own for the staves of a score: kept beside it, so the reading stays as it was."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import edit, place

LONGEST = 60


def clean(names: dict[int, str]) -> dict[int, str]:
    """Without the empty ones, which mean the name that was there."""
    tidy = {n: " ".join(name.split())[:LONGEST] for n, name in names.items()}
    return {n: name for n, name in sorted(tidy.items()) if name}


def short(name: str) -> str:
    """For the lines after the first: Tenor 1 is T1, Right hand is RH."""
    words = re.findall(r"\d+|[^\W\d_]+", name)
    return "".join(w if w.isdigit() else w[0].upper() for w in words)[:4]


def into_musicxml(root: ET.Element, names: dict[int, str]) -> bool:
    """Name the parts. A part has one name, so a piano keeps its own unless both staves are called the same."""
    changed = False
    listed = {s.get("id"): s for s in root.findall("part-list/score-part")}
    first = 1
    for part in root.findall("part"):
        count = place.staves_of(part)
        own = {names.get(n) for n in range(first, first + count)}
        first += count
        entry = listed.get(part.get("id"))
        name = own.pop() if len(own) == 1 else None
        if entry is None or not name:
            continue
        for tag, text in (("part-name", name), ("part-abbreviation", short(name))):
            element = entry.find(tag)
            if element is None:
                element = ET.Element(tag)
                before = entry.find("part-name")
                entry.insert(0 if tag == "part-name" or before is None else list(entry).index(before) + 1, element)
            element.text = text
            element.attrib.pop("print-object", None)
        for tag in ("part-name-display", "part-abbreviation-display"):
            for element in entry.findall(tag):
                entry.remove(element)
        changed = True
    return changed


def named_copy(source: Path, out: Path, names: dict[int, str]) -> Path:
    """A MusicXML file with the names in it, or the file itself if they change nothing."""
    root = ET.fromstring(source.read_bytes(), edit.parse())  # noqa: S314 - the user's own score
    if root.tag != "score-partwise" or not into_musicxml(root, names):
        return source
    out.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    return out
