"""Verovio engraving: SVG pages, MIDI and a note timemap from one toolkit load, so ids always match."""

import base64
import io
import xml.etree.ElementTree as ET
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path

import mido
import verovio

from . import expressive as expressive_mod
from . import gracetime, holds, staffnames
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


def _set_names(mei: str, names: dict[int, str]) -> str:
    """Put names of one's own before the staves: in full on the first line, short on the others."""
    root = ET.fromstring(mei)
    for n, sd in _first_staff_defs(root).items():
        if n not in names:
            continue
        for tag in ("label", "labelAbbr"):
            for old in sd.findall(_q(tag)):
                sd.remove(old)
            sd.attrib.pop("label" if tag == "label" else "label.abbr", None)
        for at, (tag, text) in enumerate((("label", names[n]), ("labelAbbr", staffnames.short(names[n])))):
            element = ET.Element(_q(tag))
            element.text = text
            sd.insert(at, element)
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
        text = ("".join(lab.itertext()).strip() if lab is not None else "") or (grp.get("label") or "")
        if text:
            for sd in grp.findall(_q("staffDef")):
                group_labels[int(sd.get("n", "0"))] = text
    for n, sd in sorted(_first_staff_defs(root).items()):
        staves.append({"n": n, "label": _label(sd) or group_labels.get(n), "clef": _clef_name(sd)})
    note_staff: dict[str, int] = {}
    for staff in root.iter(_q("staff")):
        n = int(staff.get("n", "0"))
        for note in staff.iter(_q("note")):
            if note_id := note.get(XML_ID):
                note_staff[note_id] = n
    return staves, note_staff


def _held_on(mei: str) -> list[str]:
    """The notes that a tie holds on, which aren't struck again."""
    root = ET.fromstring(mei)
    held = {(tie.get("endid") or "").lstrip("#") for tie in root.iter(_q("tie"))}
    held |= {note.get(XML_ID) or "" for note in root.iter(_q("note")) if (note.get("tie") or "i")[0] in "mt"}
    return sorted(held - {""})


def _grace_notes(mei: str) -> list[str]:
    """The grace notes, which look like others in the drawing but for their size."""
    root = ET.fromstring(mei)
    found = {note.get(XML_ID) for note in root.iter(_q("note")) if note.get("grace")}
    for owner in (*root.iter(_q("graceGrp")), *(c for c in root.iter(_q("chord")) if c.get("grace"))):
        found |= {note.get(XML_ID) for note in owner.iter(_q("note"))}
    return sorted(i for i in found if i)


def _prepared(
    path: Path, options: dict, transpose: int, clefs: dict[int, str] | None, names: dict[int, str] | None = None
) -> verovio.toolkit:
    """A toolkit with the score loaded, clefs swapped and staves named (via MEI) and transposition applied."""
    if not clefs and not names:
        tk = _toolkit({**options, **_transpose_opt(transpose)})
        _load(tk, path)
        return tk
    base = _toolkit({})
    _load(base, path)
    mei = base.getMEI()
    if clefs:
        mei = _set_clefs(mei, clefs)
    if names:
        mei = _set_names(mei, names)
    tk = _toolkit({**options, **_transpose_opt(transpose), "inputFrom": "mei"})
    if not tk.loadData(mei):
        raise EngraveError("Verovio could not apply the clef change.")
    return tk


def _extract_pitches(tk: verovio.toolkit, timemap: list[dict]) -> dict[str, int]:
    pitches: dict[str, int] = {}
    for entry in timemap:
        for note_id in entry.get("on", []):
            if note_id not in pitches:
                values = tk.getMIDIValuesForElement(note_id)
                if isinstance(values, dict) and "pitch" in values:
                    pitches[note_id] = int(values["pitch"])
    return pitches


# How the music is broken into lines and pages
LAYOUTS: dict[str, dict] = {
    # One page, as high as it needs to be
    "tall": {"pageHeight": 60000, "adjustPageHeight": True, "breaks": "auto", "header": "auto"},
    # A4 in tenths of a millimetre, with staves 5.6 mm high
    "page": {"pageWidth": 2100, "pageHeight": 2970, "unit": 7, "breaks": "auto", "header": "auto"},
    # One line without end; a heading would be in the middle of it
    "wide": {"pageWidth": 60000, "pageHeight": 60000, "adjustPageWidth": True, "adjustPageHeight": True, "breaks": "none", "header": "none"},
}


def engrave(
    path: Path,
    *,
    transpose: int = 0,
    page_width: int = 2100,
    scale: int = 40,
    clefs: dict[int, str] | None = None,
    expressive: bool = True,
    layout: str = "tall",
    names: dict[int, str] | None = None,
) -> dict:
    """Render every page to SVG plus the timemap, note pitches, and which staff each note sits on."""
    tk = _prepared(
        path,
        {
            "pageWidth": max(600, min(page_width, 60000)),
            "scale": max(15, min(scale, 120)),
            "svgViewBox": True,
            "svgHtml5": True,
            "footer": "none",
            **LAYOUTS[layout],
        },
        transpose,
        clefs,
        names,
    )
    pages = [tk.renderToSVG(p) for p in range(1, tk.getPageCount() + 1)]
    tk.renderToMIDI()  # must run before timemap / MIDI lookups
    timemap = tk.renderToTimemap({"includeMeasures": True})
    if not any(entry.get("on") for entry in timemap):
        # Verovio "loads" text that isn't music at all as one empty page; say so instead of drawing it.
        fmt = FORMAT_NAMES.get(NOTATION_EXT.get(path.suffix.lower(), ""), "notation")
        raise EngraveError(f"No notes found. Check that the file is valid {fmt}.")
    pitches = _extract_pitches(tk, timemap)
    mei = tk.getMEI()
    timemap, _ = gracetime.settle(mei, timemap, path)
    staves, note_staff = _staff_info(mei)
    if names:
        original = {s["n"]: s["label"] for s in _staff_info(_own_mei(path))[0]}
        for staff in staves:
            if staff["n"] in names:
                staff.update(label=original.get(staff["n"]), name=names[staff["n"]])
    if expressive:
        plan = expressive_mod.build_performance_plan(
            path, mei, timemap, pitches, note_staff, staves, transpose=transpose
        )
        timemap = plan.timemap
        duration_ms = plan.duration_ms
    else:
        duration_ms = timemap[-1]["tstamp"] if timemap else 0
    return {
        "pages": pages,
        "timemap": timemap,
        "pitches": pitches,
        "staves": staves,
        "noteStaff": note_staff,
        "held": _held_on(mei),
        "joins": holds.joins(mei, pitches),
        "graces": _grace_notes(mei),
        "durationMs": duration_ms,
    }


def _own_mei(path: Path) -> str:
    tk = _toolkit({})
    _load(tk, path)
    return tk.getMEI()


def first_page(path: Path, names: dict[int, str] | None = None) -> str:
    """The first page as a picture: an A4 sheet with the music as small as it is printed."""
    tk = _prepared(
        path,
        {"pageWidth": 2100, "pageHeight": 2970, "scale": 30, "breaks": "auto", "svgViewBox": True, "footer": "none", "header": "auto"},
        0,
        None,
        names,
    )
    if not tk.getPageCount():
        raise EngraveError("There is nothing to draw.")
    return tk.renderToSVG(1)


REVERB_SEND = 40  # CC91 send into FluidSynth's recital-hall reverb
TAIL_BEATS = 2.5  # keep MIDI running past final note-off so acoustic piano decay isn't clipped


def midi_bytes(
    path: Path,
    *,
    transpose: int = 0,
    mute: frozenset[int] = frozenset(),
    levels: dict[int, int] | None = None,
    expressive: bool = True,
    names: dict[int, str] | None = None,
) -> bytes:
    """Render score MIDI. Track 0 holds the tempo curve and track n holds staff n; muted staves get
    their note-ons at velocity 0 so every timing and controller event stays in place. `levels` maps a
    staff to its volume in percent; staves it leaves out play at 100."""
    _, make = midi_maker(path, transpose=transpose, expressive=expressive, names=names)
    return make(mute, levels)


def stem_midis(
    path: Path, *, transpose: int = 0, expressive: bool = True, names: dict[int, str] | None = None
) -> list[tuple[int, bytes]]:
    """One MIDI file per staff, in staff order: that staff alone, every other muted. They share one performance, so
    they keep the same timing and, played together, are the whole score."""
    staves, make = midi_maker(path, transpose=transpose, expressive=expressive, names=names)
    return [(n, make(frozenset(staves) - {n}, None)) for n in staves]


def midi_maker(
    path: Path, *, transpose: int = 0, expressive: bool = True, names: dict[int, str] | None = None
) -> tuple[list[int], Callable[[frozenset[int], dict[int, int] | None], bytes]]:
    """The staff numbers of a score, and a maker of its MIDI with some staves muted or quieter. The performance is
    planned once, however many mixes are made of it."""
    tk = _toolkit(_transpose_opt(transpose))
    _load(tk, path)
    b64 = tk.renderToMIDI()
    if not b64:
        raise EngraveError("Verovio could not render MIDI for this score.")
    if expressive:
        timemap = tk.renderToTimemap({"includeMeasures": True})
        if not any(entry.get("on") for entry in timemap):
            fmt = FORMAT_NAMES.get(NOTATION_EXT.get(path.suffix.lower(), ""), "notation")
            raise EngraveError(f"No notes found. Check that the file is valid {fmt}.")
        pitches = _extract_pitches(tk, timemap)
        mei = tk.getMEI()
        timemap, _ = gracetime.settle(mei, timemap, path)
        staves, note_staff = _staff_info(mei)
        plan = expressive_mod.build_performance_plan(
            path, mei, timemap, pitches, note_staff, staves, transpose=transpose
        )
        for staff in staves:
            staff["label"] = (names or {}).get(staff["n"], staff["label"])

        def expressive_midi(mute: frozenset[int], levels: dict[int, int] | None) -> bytes:
            return expressive_mod.render_expressive_midi(plan, staves, mute=mute, levels=levels)

        return [int(s["n"]) for s in staves], expressive_midi
    mid = mido.MidiFile(file=io.BytesIO(base64.b64decode(b64)))
    _settle_graces(tk, mid, path)
    base = io.BytesIO()
    mid.save(file=base)
    settled = base.getvalue()

    def straight_midi(mute: frozenset[int], levels: dict[int, int] | None) -> bytes:
        return _straight_midi(mido.MidiFile(file=io.BytesIO(settled)), mute, levels, names)

    return list(range(1, len(mid.tracks))), straight_midi


def _straight_midi(
    mid: mido.MidiFile, mute: frozenset[int], levels: dict[int, int] | None, names: dict[int, str] | None
) -> bytes:
    for n, track in enumerate(mid.tracks):
        if n and (mute or levels):
            # Verovio gives the staves of one part the same channel. A mixed staff needs its own: volume is set per
            # channel, and a muted note would cut short the same key held in the other hand.
            channel = expressive_mod.staff_channel(n - 1)
            track[:] = [m.copy(channel=channel) if hasattr(m, "channel") else m for m in track]
        has_reverb = any(m.type == "control_change" and m.control == 91 for m in track)
        channels: list[int] = []
        for i, msg in enumerate(track):
            # Normalize OMR/multi-part GM instruments (e.g. homr's Voice Oohs=54) to grand piano (0).
            if msg.type == "program_change" and msg.program != 0:
                track[i] = msg.copy(program=0)
            elif msg.type == "note_on":
                if msg.channel not in channels:
                    channels.append(msg.channel)
                if n in mute and msg.velocity:
                    track[i] = msg.copy(velocity=0)
        if not has_reverb and channels:
            for ch in reversed(channels):
                track.insert(0, mido.Message("control_change", channel=ch, control=91, value=REVERB_SEND, time=0))
        if names and n in names:
            track[:] = [m for m in track if m.type != "track_name"]
            track.insert(0, mido.MetaMessage("track_name", name=names[n], time=0))
        if n and levels and n in levels:
            expressive_mod.set_track_volume(track, expressive_mod.staff_channel(n - 1), levels[n])
    if mid.tracks:
        longest = max(mid.tracks, key=lambda t: sum(m.time for m in t))
        longest.append(mido.MetaMessage("marker", text="tail", time=int(mid.ticks_per_beat * TAIL_BEATS)))
    out = io.BytesIO()
    mid.save(file=out)
    return out.getvalue()


def _settle_graces(tk: verovio.toolkit, mid: mido.MidiFile, path: Path) -> None:
    mei = tk.getMEI()
    timemap = tk.renderToTimemap({"includeMeasures": True})
    _, moves = gracetime.settle(mei, timemap, path)
    if moves:
        gracetime.shift_midi(mid, moves, _extract_pitches(tk, timemap), _staff_info(mei)[1])


def single_note_midi(pitch: int, seconds: float = 1.6, velocity: int = 84) -> bytes:
    """One piano note, used to audition notes and keys with the same SoundFont as playback."""
    mid = mido.MidiFile(type=0, ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    ticks = int(seconds * 960)  # 120 bpm default tempo: 960 ticks per second
    track.append(mido.Message("program_change", program=0, time=0))
    track.append(mido.Message("control_change", control=91, value=REVERB_SEND, time=0))
    track.append(mido.Message("note_on", note=pitch, velocity=velocity, time=0))
    track.append(mido.Message("note_off", note=pitch, velocity=0, time=ticks))
    # Keep the file running so FluidSynth renders the release tail.
    track.append(mido.MetaMessage("marker", text="tail", time=1200))
    out = io.BytesIO()
    mid.save(file=out)
    return out.getvalue()
