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
    info["beat"] = beat(mm, ts)
    info["annotations"] = expressive.extract_annotation_labels(path)
    return info


DEFAULT_QUARTERS = 120.0  # Verovio plays a score without a tempo mark at 120 quarter notes a minute
_UNITS = {4.0: "whole", 2.0: "half", 1.0: "quarter", 0.5: "eighth", 0.25: "16th", 0.125: "32nd"}


def beat(mm: Any, ts: Any) -> dict[str, Any]:
    """The tempo as the score writes it, a dotted quarter = 54 in 6/8 and so on, for the note sign by the speed. With
    no mark it is the tempo the score is played at, in the beat of its meter."""
    if mm is not None and mm.getQuarterBPM():
        ref = mm.referent
        unit = _UNITS.get(float(ref.quarterLength) / (1.5 if ref.dots == 1 else 1.75 if ref.dots == 2 else 1))
        if unit and ref.dots <= 2:
            number = mm.number or mm.getQuarterBPM() / float(ref.quarterLength)
            return {"unit": unit, "dots": int(ref.dots), "bpm": round(float(number)), "marked": True}
        return {"unit": "quarter", "dots": 0, "bpm": round(float(mm.getQuarterBPM())), "marked": True}
    # A compound meter (6/8, 9/8, 12/16) is felt in dotted beats; 2/2 in halves
    unit, dots, length = "quarter", 0, 1.0
    if ts is not None:
        num, den = ts.numerator, ts.denominator
        if den in (8, 16) and num % 3 == 0 and num > 3:
            unit, dots, length = ("quarter", 1, 1.5) if den == 8 else ("eighth", 1, 0.75)
        elif den == 2:
            unit, length = "half", 2.0
        elif den == 8:
            unit, length = "eighth", 0.5
    return {"unit": unit, "dots": dots, "bpm": round(DEFAULT_QUARTERS / length), "marked": False}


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
