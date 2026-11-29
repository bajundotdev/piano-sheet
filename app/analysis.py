"""music21 helpers: score facts for the header and MusicXML export of ABC/MEI sources."""

import uuid
from pathlib import Path
from typing import Any

from music21 import converter, pitch

from . import expressive


def _parse(path: Path):
    # forceSource=True skips music21's /tmp pickle cache so edited files are never stale.
    parsed = converter.parseFile(path, forceSource=True)
    return parsed.scores[0] if hasattr(parsed, "scores") and parsed.scores else parsed


def _clean_meta(value: object) -> str | None:
    # music21 fills blank metadata with placeholders ("Music21", "Music21 Fragment").
    return None if not value or str(value).startswith("Music21") else str(value)


def describe(path: Path) -> dict[str, Any]:
    score = _parse(path)
    md = score.metadata
    parts = list(score.parts) if hasattr(score, "parts") else []
    info: dict[str, Any] = {
        # bestTitle: MusicXML often carries only a movement-title, which music21 doesn't put in .title.
        "title": _clean_meta(md.bestTitle if md else None),
        "composer": _clean_meta(md.composer if md else None),
        "parts": len(parts) or 1,
    }
    try:
        k = score.analyze("key")
        info["key"] = f"{k.tonic.name.replace('-', '♭').replace('#', '♯')} {k.mode}"
    except Exception:
        info["key"] = None
    ts = score.recurse().getElementsByClass("TimeSignature").first()
    info["time"] = ts.ratioString if ts else None
    top = parts[0] if parts else score
    measures = top.getElementsByClass("Measure")
    if not measures and list(top.recurse().notesAndRests):
        measures = top.makeMeasures(inPlace=False).getElementsByClass("Measure")
    info["measures"] = len(measures)
    pitches = [p for p in score.pitches if isinstance(p, pitch.Pitch)]
    if pitches:
        lo, hi = min(pitches, key=lambda p: p.ps), max(pitches, key=lambda p: p.ps)
        info["range"] = {"low": lo.nameWithOctave, "high": hi.nameWithOctave, "lowMidi": int(lo.ps), "highMidi": int(hi.ps)}
    mm = score.recurse().getElementsByClass("MetronomeMark").first()
    quarters = mm.getQuarterBPM() if mm is not None else None  # an eighth = 140 is 70 quarter notes a minute
    info["bpm"] = round(quarters) if quarters else None
    info["annotations"] = expressive.extract_annotation_labels(path)
    return info


def to_musicxml(path: Path, out: Path, transpose: int = 0) -> Path:
    score = _parse(path)
    if transpose:
        score = score.transpose(transpose)
    tmp = out.with_name(f".{out.stem}.{uuid.uuid4().hex}.musicxml")
    try:
        score.write("musicxml", fp=tmp)
        tmp.replace(out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return out
