"""Multi-voice ABC support.

Verovio's ABC importer is single-voice only (it ignores V: fields), and music21 only splits voices
correctly when each voice is one contiguous block. So multi-voice ABC is regrouped per voice here,
converted to MusicXML with music21, and that MusicXML is what Verovio engraves.

music21 also drops several things this module puts back from the ABC source: voice names
(name=/sname=), C clefs (clef=alto/tenor/...), %%score brackets and braces, and w: lyrics.
"""

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

VOICE_FIELD = re.compile(r"^V:\s*(\S+)\s*(.*)$")
INLINE_VOICE = re.compile(r"^\[V:\s*([^\]\s]+)\s*([^\]]*)\]\s*(.*)$")


@dataclass
class _Split:
    header: list[str] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    attrs: dict[str, str] = field(default_factory=dict)
    body: dict[str, list[str]] = field(default_factory=dict)
    score: str | None = None  # %%score / %%staves directive


def _split(text: str) -> _Split:
    s = _Split()
    current: str | None = None
    in_body = False

    def use(vid: str, extra: str) -> None:
        nonlocal current
        if vid not in s.body:
            s.body[vid] = []
            s.order.append(vid)
        if extra.strip() and not s.attrs.get(vid):
            s.attrs[vid] = extra.strip()
        current = vid

    for line in text.replace("\r\n", "\n").split("\n"):
        t = line.strip()
        if t.startswith("%%score") or t.startswith("%%staves"):
            s.score = t.split(None, 1)[1] if " " in t else ""
            continue
        m = VOICE_FIELD.match(t)
        if m:
            use(m.group(1), m.group(2))
            continue
        m = INLINE_VOICE.match(t)
        if m:
            use(m.group(1), m.group(2))
            if m.group(3):
                s.body[m.group(1)].append(m.group(3))
            in_body = True
            continue
        if not in_body and current is None:
            s.header.append(line)
            if t.startswith("K:"):
                in_body = True
            continue
        if not t and current is None:
            continue
        if current is None:
            use("1", "")
        s.body[current].append(line)
    return s


def normalize(text: str) -> tuple[str, list[str]]:
    """Return (abc text with each voice as one contiguous block, voice ids in order)."""
    s = _split(text)
    if len(s.order) <= 1:
        return text, s.order
    out = list(s.header)
    for n, vid in enumerate(s.order, 1):
        out.append(f"V:{n} {s.attrs.get(vid, '')}".rstrip())
        out.extend(line for line in s.body[vid] if line.strip())
    return "\n".join(out) + "\n", s.order


def voice_count(path: Path) -> int:
    return len(normalize(path.read_text(encoding="utf-8", errors="replace"))[1])


# ---------- what music21 drops ----------


def _attr(attrs: str, key: str) -> str | None:
    m = re.search(rf'(?:^|\s){re.escape(key)}=("([^"]*)"|\S+)', attrs)
    if not m:
        return None
    return m.group(2) if m.group(2) is not None else m.group(1)


def _clef_for(name: str | None):
    from music21 import clef

    table = {
        "treble": clef.TrebleClef, "treble-8": clef.Treble8vbClef, "treble8": clef.Treble8vbClef,
        "bass": clef.BassClef, "alto": clef.AltoClef, "tenor": clef.TenorClef,
        "soprano": clef.SopranoClef, "mezzosoprano": clef.MezzoSopranoClef,
        "mezzo-soprano": clef.MezzoSopranoClef, "baritone": clef.CBaritoneClef,
        "bass3": clef.FBaritoneClef, "alto1": clef.SopranoClef, "alto2": clef.MezzoSopranoClef,
        "alto4": clef.TenorClef, "alto5": clef.CBaritoneClef,
    }
    cls = table.get((name or "").lower())
    return cls() if cls else None


def _set_clef(part, name: str | None) -> None:
    from music21 import clef as m21clef

    if _clef_for(name) is None:
        return
    for old in list(part.recurse().getElementsByClass(m21clef.Clef)):
        old.activeSite.replace(old, _clef_for(name))
    first = part.getElementsByClass("Measure").first()
    if first is not None and first.clef is None:
        first.clef = _clef_for(name)


LYRIC_TOKEN = re.compile(r"[^\s\-_*|]+-?|-|_|\*|\|")


def _lyric_tokens(lines: list[str]) -> list[str]:
    """ABC w: syllables in order. '_' holds the previous syllable, '*' skips a note."""
    tokens: list[str] = []
    for line in lines:
        for tok in LYRIC_TOKEN.findall(line.replace("~", "\u00a0").replace("\\-", "\u2010")):
            if tok == "|":
                continue
            if tok == "-":  # "word - word": a dangling hyphen marks the previous syllable as continuing
                if tokens and not tokens[-1].endswith("-") and tokens[-1] not in ("_", "*"):
                    tokens[-1] += "-"
                continue
            tokens.append(tok)
    return tokens


def _add_lyrics(part, lines: list[str]) -> None:
    tokens = _lyric_tokens(lines)
    if not tokens:
        return
    notes = [
        n for n in part.recurse().notes
        if not n.duration.isGrace and not (n.tie is not None and n.tie.type in ("stop", "continue"))
    ]
    continuing = False
    for n, tok in zip(notes, tokens):
        if tok in ("_", "*"):
            continue
        hyphen = tok.endswith("-")
        text = tok.rstrip("-")
        if not text:
            continue
        n.addLyric(text)
        n.lyrics[-1].syllabic = ("middle" if continuing else "begin") if hyphen else ("end" if continuing else "single")
        continuing = hyphen


def _staff_groups(score, parts, directive: str, order: list[str]) -> None:
    from music21 import layout

    index = {vid: i for i, vid in enumerate(order)}
    for opener, closer, symbol in (("[", "]", "bracket"), ("{", "}", "brace")):
        for body in re.findall(re.escape(opener) + r"([^" + re.escape(closer) + r"]*)" + re.escape(closer), directive):
            ids = [t for t in re.split(r"[\s|()]+", body) if t]
            members = [parts[index[v]] for v in ids if v in index]
            if len(members) >= 2:
                score.insert(0, layout.StaffGroup(members, symbol=symbol, barTogether=(symbol == "brace")))


def to_musicxml(src: Path, out: Path, transpose: int = 0) -> Path:
    from music21 import clef, converter, layout, tempo

    raw = src.read_text(encoding="utf-8", errors="replace")
    split = _split(raw)
    text, _ = normalize(raw)
    parsed = converter.parseData(text, format="abc")
    score = parsed.scores[0] if hasattr(parsed, "scores") and parsed.scores else parsed
    parts = list(score.parts)

    if len(parts) == len(split.order) and len(parts) > 1:
        for part, vid in zip(parts, split.order):
            attrs = split.attrs.get(vid, "")
            if name := _attr(attrs, "name") or _attr(attrs, "nm"):
                part.partName = name
            if short := _attr(attrs, "sname") or _attr(attrs, "snm"):
                part.partAbbreviation = short
            _set_clef(part, _attr(attrs, "clef"))
            _add_lyrics(part, [line.strip()[2:] for line in split.body[vid] if line.strip().startswith("w:")])
    elif len(parts) <= 1:
        voice = split.order[0] if split.order else None
        lyric_lines = [line.strip()[2:] for line in (split.body.get(voice, []) if voice else raw.splitlines()) if line.strip().startswith("w:")]
        if parts and lyric_lines and not any(n.lyrics for n in parts[0].recurse().notes):
            _add_lyrics(parts[0], lyric_lines)

    # music21 copies Q: onto every voice; keep the tempo mark on the top staff only.
    for part in parts[1:]:
        for mark in list(part.recurse().getElementsByClass(tempo.MetronomeMark)):
            mark.activeSite.remove(mark)

    if split.score and len(parts) > 1:
        _staff_groups(score, parts, split.score, split.order)
    elif len(parts) == 2:
        # Two voices in treble + bass reads as piano: brace them into a grand staff.
        c0 = parts[0].recurse().getElementsByClass(clef.Clef).first()
        c1 = parts[1].recurse().getElementsByClass(clef.Clef).first()
        if isinstance(c1, clef.BassClef) and not isinstance(c0, clef.BassClef):
            score.insert(0, layout.StaffGroup(parts, symbol="brace", barTogether=True))
            parts[0].partName = parts[0].partName or "Piano"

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
