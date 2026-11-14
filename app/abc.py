"""Multi-voice ABC support.

Verovio's ABC importer is single-voice only (it ignores V: fields), and music21 only splits voices
correctly when each voice is one contiguous block. So multi-voice ABC is regrouped per voice here,
converted to MusicXML with music21, and that MusicXML is what Verovio engraves.
"""

import re
from pathlib import Path

VOICE_FIELD = re.compile(r"^V:\s*(\S+)\s*(.*)$")
INLINE_VOICE = re.compile(r"^\[V:\s*([^\]\s]+)\s*([^\]]*)\]\s*(.*)$")


def normalize(text: str) -> tuple[str, list[str]]:
    """Return (abc text with each voice as one contiguous block, voice ids in order)."""
    lines = text.replace("\r\n", "\n").split("\n")
    header: list[str] = []
    attrs: dict[str, str] = {}
    body: dict[str, list[str]] = {}
    order: list[str] = []
    current: str | None = None
    in_body = False

    def use(vid: str, extra: str) -> None:
        nonlocal current
        if vid not in body:
            body[vid] = []
            order.append(vid)
        if extra.strip() and not attrs.get(vid):
            attrs[vid] = extra.strip()
        current = vid

    for line in lines:
        s = line.strip()
        if s.startswith("%%score") or s.startswith("%%staves"):
            continue
        m = VOICE_FIELD.match(s)
        if m:
            use(m.group(1), m.group(2))
            continue
        m = INLINE_VOICE.match(s)
        if m:
            use(m.group(1), m.group(2))
            if m.group(3):
                body[m.group(1)].append(m.group(3))
            in_body = True
            continue
        if not in_body and current is None:
            header.append(line)
            if s.startswith("K:"):
                in_body = True
            continue
        if not s and current is None:
            continue
        if current is None:
            use("1", "")
        body[current].append(line)

    if len(order) <= 1:
        return text, order
    out = list(header)
    for n, vid in enumerate(order, 1):
        out.append(f"V:{n} {attrs.get(vid, '')}".rstrip())
        out.extend(l for l in body[vid] if l.strip())
    return "\n".join(out) + "\n", order


def voice_count(path: Path) -> int:
    return len(normalize(path.read_text(encoding="utf-8", errors="replace"))[1])


def to_musicxml(src: Path, out: Path, transpose: int = 0) -> Path:
    from music21 import clef, converter, layout, tempo

    text, voices = normalize(src.read_text(encoding="utf-8", errors="replace"))
    score = converter.parse(text, format="abc")
    parts = list(score.parts)
    # music21 copies Q: onto every voice; keep the tempo mark on the top staff only.
    for part in parts[1:]:
        for mark in list(part.recurse().getElementsByClass(tempo.MetronomeMark)):
            mark.activeSite.remove(mark)
    # Two voices in treble + bass reads as piano: brace them into a grand staff.
    if len(parts) == 2:
        c0 = parts[0].recurse().getElementsByClass(clef.Clef).first()
        c1 = parts[1].recurse().getElementsByClass(clef.Clef).first()
        if isinstance(c1, clef.BassClef) and not isinstance(c0, clef.BassClef):
            score.insert(0, layout.StaffGroup(parts, symbol="brace", barTogether=True))
            parts[0].partName = parts[0].partName or "Piano"
    if transpose:
        score = score.transpose(transpose)
    score.write("musicxml", fp=str(out))
    return out
