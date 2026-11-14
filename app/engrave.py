"""Verovio engraving: SVG pages, MIDI and a note timemap from one toolkit load, so ids always match."""

import base64
from importlib.resources import files
from pathlib import Path

import verovio

from .config import NOTATION_EXT


class EngraveError(RuntimeError):
    pass


RESOURCES = str(files("verovio") / "data")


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
        raise EngraveError(f"Verovio could not read {path.name}. Check that it is valid {fmt.upper()}.")


def _transpose_opt(semitones: int) -> dict:
    return {"transpose": str(semitones)} if semitones else {}


def engrave(path: Path, *, transpose: int = 0, page_width: int = 2100, scale: int = 40) -> dict:
    """Render every page to SVG plus the timemap and a note-id -> MIDI pitch map."""
    tk = _toolkit(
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
            **_transpose_opt(transpose),
        }
    )
    _load(tk, path)
    pages = [tk.renderToSVG(p) for p in range(1, tk.getPageCount() + 1)]
    tk.renderToMIDI()  # must run before timemap / MIDI lookups
    timemap = tk.renderToTimemap({"includeMeasures": True})
    pitches: dict[str, int] = {}
    for entry in timemap:
        for note_id in entry.get("on", []):
            if note_id not in pitches:
                values = tk.getMIDIValuesForElement(note_id)
                if isinstance(values, dict) and "pitch" in values:
                    pitches[note_id] = int(values["pitch"])
    duration_ms = timemap[-1]["tstamp"] if timemap else 0
    return {"pages": pages, "timemap": timemap, "pitches": pitches, "durationMs": duration_ms}


def midi_bytes(path: Path, *, transpose: int = 0) -> bytes:
    tk = _toolkit(_transpose_opt(transpose))
    _load(tk, path)
    return base64.b64decode(tk.renderToMIDI())


def mei_text(path: Path, *, transpose: int = 0) -> str:
    tk = _toolkit(_transpose_opt(transpose))
    _load(tk, path)
    return tk.getMEI()
