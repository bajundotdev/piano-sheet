"""music21 helpers: score facts for the header and MusicXML export of ABC/MEI sources."""

from pathlib import Path

from music21 import converter, pitch


def _parse(path: Path):
    return converter.parse(str(path))


def describe(path: Path) -> dict:
    score = _parse(path)
    md = score.metadata
    # music21 fills blank metadata with placeholders ("Music21", "Music21 Fragment").
    clean = lambda v: None if not v or str(v).startswith("Music21") else str(v)  # noqa: E731
    info: dict = {
        # bestTitle: MusicXML often carries only a movement-title, which music21 doesn't put in .title.
        "title": clean(md.bestTitle if md else None),
        "composer": clean(md.composer if md else None),
        "parts": len(score.parts) if hasattr(score, "parts") else 1,
    }
    try:
        k = score.analyze("key")
        info["key"] = f"{k.tonic.name.replace('-', '♭').replace('#', '♯')} {k.mode}"
    except Exception:
        info["key"] = None
    ts = score.recurse().getElementsByClass("TimeSignature").first()
    info["time"] = ts.ratioString if ts else None
    measures = score.parts[0].getElementsByClass("Measure") if hasattr(score, "parts") and score.parts else []
    info["measures"] = len(measures)
    pitches = [p for p in score.pitches if isinstance(p, pitch.Pitch)]
    if pitches:
        lo, hi = min(pitches, key=lambda p: p.ps), max(pitches, key=lambda p: p.ps)
        info["range"] = {"low": lo.nameWithOctave, "high": hi.nameWithOctave, "lowMidi": int(lo.ps), "highMidi": int(hi.ps)}
    mm = score.recurse().getElementsByClass("MetronomeMark").first()
    info["bpm"] = round(mm.number) if mm is not None and mm.number else None
    return info


def to_musicxml(path: Path, out: Path, transpose: int = 0) -> Path:
    score = _parse(path)
    if transpose:
        score = score.transpose(transpose)
    score.write("musicxml", fp=str(out))
    return out
