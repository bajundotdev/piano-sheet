"""Verovio engraving: SVG pages, MIDI and a note timemap from one toolkit load, so ids always match."""

import base64
import io
import xml.etree.ElementTree as ET
from importlib.resources import files
from pathlib import Path

import mido
import verovio

from .config import NOTATION_EXT


class EngraveError(RuntimeError):
    pass


RESOURCES = str(files("verovio") / "data")
FORMAT_NAMES = {"abc": "ABC", "musicxml": "MusicXML", "mxl": "MusicXML", "mei": "MEI", "humdrum": "Humdrum"}
MEI_NS = "http://www.music-encoding.org/ns/mei"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
ET.register_namespace("", MEI_NS)

# Clef choices offered per staff: name -> MEI clef attributes.
CLEFS: dict[str, dict[str, str]] = {
    "treble": {"shape": "G", "line": "2"},
    "treble8vb": {"shape": "G", "line": "2", "dis": "8", "dis.place": "below"},
    "soprano": {"shape": "C", "line": "1"},
    "mezzo": {"shape": "C", "line": "2"},
    "alto": {"shape": "C", "line": "3"},
    "tenor": {"shape": "C", "line": "4"},
    "baritone": {"shape": "C", "line": "5"},
    "bass": {"shape": "F", "line": "4"},
}


def _toolkit(options: dict) -> verovio.toolkit:
    # One toolkit per call: toolkits are not thread-safe and are cheap to create.
    # verovio's *default* resource path is thread-local (set only on the importing thread), so
    # FastAPI's worker threads must point each toolkit at the bundled fonts explicitly.
    tk = verovio.toolkit(False)
    tk.setResourcePath(RESOURCES)
    tk.setOptions(options)
    return tk


def _load(tk: verovio.toolkit, path: Path) -> None:
    fmt = NOTATION_EXT.get(path.suffix.lower())
    if fmt is None:
        raise EngraveError(f"Unsupported notation file: {path.name}")
    if fmt == "mxl":
        ok = tk.loadZipDataBase64(base64.b64encode(path.read_bytes()).decode("ascii"))
    else:
        tk.setOptions({"inputFrom": fmt})
        ok = tk.loadData(path.read_text(encoding="utf-8", errors="replace"))
    if not ok or tk.getPageCount() == 0:
        raise EngraveError(f"Verovio could not read this file. Check that it is valid {FORMAT_NAMES[fmt]}.")


def _transpose_opt(semitones: int) -> dict:
    return {"transpose": str(semitones)} if semitones else {}


def _q(tag: str) -> str:
    return f"{{{MEI_NS}}}{tag}"


def _first_staff_defs(root: ET.Element) -> dict[int, ET.Element]:
    """The opening staffDef of each staff number (later ones are mid-score changes)."""
    defs: dict[int, ET.Element] = {}
    for sd in root.iter(_q("staffDef")):
        n = int(sd.get("n", "0"))
        if n and n not in defs:
            defs[n] = sd
    return defs


def _set_clefs(mei: str, clefs: dict[int, str]) -> str:
    """Replace the opening clef of the given staves. Note ids are untouched, pitches stay the same."""
    root = ET.fromstring(mei)
    for n, sd in _first_staff_defs(root).items():
        name = clefs.get(n)
        if name not in CLEFS:
            continue
        for attr in [a for a in sd.attrib if a.startswith("clef.")]:
            del sd.attrib[attr]
        for old in sd.findall(_q("clef")):
            sd.remove(old)
        # MEI order: label/labelAbbr come before clef.
        pos = sum(1 for child in sd if child.tag in (_q("label"), _q("labelAbbr")))
        sd.insert(pos, ET.Element(_q("clef"), CLEFS[name]))
    return ET.tostring(root, encoding="unicode")


def _clef_name(sd: ET.Element) -> str | None:
    c = sd.find(_q("clef"))
    attrs = (
        {k: c.get(k) for k in ("shape", "line", "dis", "dis.place")}
        if c is not None
        else {k: sd.get(f"clef.{k}") for k in ("shape", "line", "dis", "dis.place")}
    )
    for name, spec in CLEFS.items():
        if all(attrs.get(k) == v for k, v in spec.items()) and (attrs.get("dis") is None) == ("dis" not in spec):
            return name
    return None


def _label(sd: ET.Element) -> str | None:
    # A label can sit on the staffDef or on an enclosing staffGrp (piano: one label for two staves).
    for el in (sd,):
        lab = el.find(_q("label"))
        if lab is not None and "".join(lab.itertext()).strip():
            return "".join(lab.itertext()).strip()
        if el.get("label"):
            return el.get("label")
    return None


def _staff_info(mei: str) -> tuple[list[dict], dict[str, int]]:
    root = ET.fromstring(mei)
    staves = []
    group_labels: dict[int, str] = {}
    for grp in root.iter(_q("staffGrp")):
        lab = grp.find(_q("label"))
        text = "".join(lab.itertext()).strip() if lab is not None else grp.get("label")
        if text:
            for sd in grp.findall(_q("staffDef")):
                group_labels[int(sd.get("n", "0"))] = text
    for n, sd in sorted(_first_staff_defs(root).items()):
        staves.append({"n": n, "label": _label(sd) or group_labels.get(n), "clef": _clef_name(sd)})
    note_staff: dict[str, int] = {}
    for staff in root.iter(_q("staff")):
        n = int(staff.get("n", "0"))
        for note in staff.iter(_q("note")):
            if note.get(XML_ID):
                note_staff[note.get(XML_ID)] = n
    return staves, note_staff


def _prepared(path: Path, options: dict, transpose: int, clefs: dict[int, str] | None) -> verovio.toolkit:
    """A toolkit with the score loaded, clefs swapped (via MEI) and transposition applied."""
    if not clefs:
        tk = _toolkit({**options, **_transpose_opt(transpose)})
        _load(tk, path)
        return tk
    base = _toolkit({})
    _load(base, path)
    mei = _set_clefs(base.getMEI(), clefs)
    tk = _toolkit({**options, **_transpose_opt(transpose), "inputFrom": "mei"})
    if not tk.loadData(mei):
        raise EngraveError("Verovio could not apply the clef change.")
    return tk


def engrave(
    path: Path, *, transpose: int = 0, page_width: int = 2100, scale: int = 40, clefs: dict[int, str] | None = None
) -> dict:
    """Render every page to SVG plus the timemap, note pitches, and which staff each note sits on."""
    tk = _prepared(
        path,
        {
            "pageWidth": max(600, min(page_width, 60000)),
            "pageHeight": 60000,
            "adjustPageHeight": True,
            "breaks": "auto",
            "scale": max(15, min(scale, 120)),
            "svgViewBox": True,
            "svgHtml5": True,
            "footer": "none",
            "header": "auto",
        },
        transpose,
        clefs,
    )
    pages = [tk.renderToSVG(p) for p in range(1, tk.getPageCount() + 1)]
    tk.renderToMIDI()  # must run before timemap / MIDI lookups
    timemap = tk.renderToTimemap({"includeMeasures": True})
    if not any(entry.get("on") for entry in timemap):
        # Verovio "loads" text that isn't music at all as one empty page; say so instead of drawing it.
        fmt = FORMAT_NAMES.get(NOTATION_EXT.get(path.suffix.lower(), ""), "notation")
        raise EngraveError(f"No notes found. Check that the file is valid {fmt}.")
    pitches: dict[str, int] = {}
    for entry in timemap:
        for note_id in entry.get("on", []):
            if note_id not in pitches:
                values = tk.getMIDIValuesForElement(note_id)
                if isinstance(values, dict) and "pitch" in values:
                    pitches[note_id] = int(values["pitch"])
    staves, note_staff = _staff_info(tk.getMEI())
    duration_ms = timemap[-1]["tstamp"] if timemap else 0
    return {
        "pages": pages,
        "timemap": timemap,
        "pitches": pitches,
        "staves": staves,
        "noteStaff": note_staff,
        "durationMs": duration_ms,
    }


def midi_bytes(path: Path, *, transpose: int = 0, mute: frozenset[int] = frozenset()) -> bytes:
    """Verovio MIDI. Verovio writes track 0 for tempo and track n for staff n; muted staves get
    their note-ons at velocity 0 so every timing and controller event stays in place."""
    tk = _toolkit(_transpose_opt(transpose))
    _load(tk, path)
    data = base64.b64decode(tk.renderToMIDI())
    if not mute:
        return data
    mid = mido.MidiFile(file=io.BytesIO(data))
    for n, track in enumerate(mid.tracks):
        if n in mute:
            for i, msg in enumerate(track):
                if msg.type == "note_on" and msg.velocity:
                    track[i] = msg.copy(velocity=0)
    out = io.BytesIO()
    mid.save(file=out)
    return out.getvalue()


def single_note_midi(pitch: int, seconds: float = 1.6, velocity: int = 84) -> bytes:
    """One piano note, used to audition notes and keys with the same SoundFont as playback."""
    mid = mido.MidiFile(type=0, ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    ticks = int(seconds * 960)  # 120 bpm default tempo: 960 ticks per second
    track.append(mido.Message("program_change", program=0, time=0))
    track.append(mido.Message("note_on", note=pitch, velocity=velocity, time=0))
    track.append(mido.Message("note_off", note=pitch, velocity=0, time=ticks))
    # Keep the file running so FluidSynth renders the release tail.
    track.append(mido.MetaMessage("marker", text="tail", time=1200))
    out = io.BytesIO()
    mid.save(file=out)
    return out.getvalue()
