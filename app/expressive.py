"""Open-source expressive piano performance & canonical warped-timemap engine.

Combines symbolic score parsing (`CPJKU/partitura` + MusicXML `<direction>`/`<notations>` +
Verovio MEI + ABC markings, plus optional ROG GPU neural phrasing via `rog_client`) with a
tick-exact piecewise beat-to-millisecond map so engraved `timemap` highlights and rendered
Salamander Grand Piano MIDI/WAV stay sub-millisecond synchronized (`< 0.1 ms`).
"""

from __future__ import annotations

import bisect
import hashlib
import json
import io
import math
import os
import re
import threading
import warnings
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import mido

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", category=DeprecationWarning, module=r"lark.*")
    import partitura
    import partitura.score as pt_score
    from partitura.utils import to_quarter_tempo

from .config import NOTATION_EXT

MEI_NS = "http://www.music-encoding.org/ns/mei"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"

TICKS_PER_BEAT = 960
REVERB_SEND = 40
TAIL_BEATS = 2.5
ARPEGGIO_STEP_MS = 18.0
FERMATA_HOLD = 1.65
FERMATA_BREATH_MS = 90.0
# How long a breath mark and a caesura are silent, and the most of the note before they take
PAUSES = {"breath": (200.0, 0.35), "caesura": (400.0, 0.6)}
PEDAL_DEPTH = 100
REPEDAL_GAP_MS = 30.0

DYNAMIC_VELOCITIES: dict[str, int] = {
    "ppppp": 18,
    "pppp": 22,
    "ppp": 30,
    "pp": 40,
    "p": 52,
    "mp": 64,
    "mf": 76,
    "f": 90,
    "ff": 104,
    "fff": 116,
    "ffff": 122,
}

ACCENT_DELTAS: dict[str, int] = {
    "sfz": 22,
    "fz": 22,
    "rfz": 22,
    "rf": 20,
    "sf": 20,
    "sffz": 26,
}

FP_LEVELS: dict[str, tuple[int, int]] = {
    "fp": (90, 52),
    "sfp": (94, 52),
    "sfzp": (96, 52),
    "sfpp": (92, 40),
}

# Ordered longest-first so "allegro moderato" matches before "allegro" and "moderato".
TEMPO_WORDS_BPM: list[tuple[str, float, str]] = [
    ("allegro moderato", 118.0, "Allegro moderato"),
    ("andante cantabile", 74.0, "Andante cantabile"),
    ("prestissimo", 196.0, "Prestissimo"),
    ("allegretto", 112.0, "Allegretto"),
    ("larghetto", 58.0, "Larghetto"),
    ("andantino", 84.0, "Andantino"),
    ("moderato", 100.0, "Moderato"),
    ("maestoso", 88.0, "Maestoso"),
    ("animato", 120.0, "Animato"),
    ("allegro", 132.0, "Allegro"),
    ("andante", 76.0, "Andante"),
    ("vivace", 152.0, "Vivace"),
    ("presto", 176.0, "Presto"),
    ("adagio", 60.0, "Adagio"),
    ("largo", 50.0, "Largo"),
    ("lento", 54.0, "Lento"),
    ("grave", 44.0, "Grave"),
    ("vivo", 156.0, "Vivo"),
]

RIT_RE = re.compile(
    r"\b(ritardando|ritard\.?|ritenuto|riten\.?|rit\.?|rallentando|rallent\.?|rall\.?|"
    r"allargando|allarg\.?|slentando|calando|smorzando|smorz\.?|morendo|perdendosi)\b",
    re.IGNORECASE,
)
ACCEL_RE = re.compile(
    r"\b(accelerando|acceler\.?|accel\.?|stringendo|string\.?|stretto)\b",
    re.IGNORECASE,
)
ATEMPO_RE = re.compile(r"\b(a\s*tempo|in\s*tempo|atempo)\b", re.IGNORECASE)
TEMPO_I_RE = re.compile(r"\btempo\s*(i|1|primo)\b", re.IGNORECASE)
MENO_MOSSO_RE = re.compile(r"\bmeno\s+mosso\b", re.IGNORECASE)
PIU_MOSSO_RE = re.compile(r"\bpi[uù]\s+mosso\b", re.IGNORECASE)

CRESC_RE = re.compile(r"\b(crescendo|cresc\.?)\b", re.IGNORECASE)
DIM_RE = re.compile(r"\b(diminuendo|decrescendo|decresc\.?|dimin\.?|dim\.?)\b", re.IGNORECASE)
SUBITO_RE = re.compile(r"\b(subito|sub\.?)\b", re.IGNORECASE)

DOLCE_RE = re.compile(
    r"\b(dolcissimo|dolciss\.?|dolce|sotto\s+voce|una\s+corda|delicato)\b",
    re.IGNORECASE,
)
TRE_CORDE_RE = re.compile(r"\b(tre\s+corde|tutte\s+le\s+corde)\b", re.IGNORECASE)
LEGGIERO_RE = re.compile(r"\b(leggierissimo|leggiermente|leggiero|legg\.?)\b", re.IGNORECASE)
PESANTE_RE = re.compile(r"\b(pesante|marcato|marcatissimo|martellato)\b", re.IGNORECASE)
CANTABILE_RE = re.compile(r"\b(cantabile|espressivo|espress\.?)\b", re.IGNORECASE)
SENZA_PED_RE = re.compile(r"\b(senza\s+pedale|senza\s+ped\.?)\b", re.IGNORECASE)
CON_PED_RE = re.compile(r"\b(con\s+pedale|con\s+ped\.?|ped\.|ped\b)", re.IGNORECASE)
METRONOME_TEXT_RE = re.compile(r"(?:[♩♪𝅗𝅥𝅘𝅥qhe]\.?|\d+/\d+)\s*=\s*(\d{2,3}(?:\.\d+)?)", re.IGNORECASE)
CHORD_SYMBOL_RE = re.compile(r"^[A-G][#b♯♭]?(?:m|maj|min|dim|aug|sus|add|\d|/|$)")


@dataclass(slots=True)
class DynamicMark:
    qstamp: float
    kind: str  # "level", "accent", "fp"
    level: str
    velocity: int
    after_velocity: int | None = None
    subito: bool = False
    staff: int | None = None


@dataclass(slots=True)
class HairpinSpan:
    q_start: float
    q_end: float | None
    direction: str  # "cresc" | "dim"
    staff: int | None = None


@dataclass(slots=True)
class CharacterMark:
    qstamp: float
    character: str  # "normal", "dolce", "leggiero", "pesante"
    staff: int | None = None


@dataclass(slots=True)
class TempoMark:
    qstamp: float
    kind: str  # "bpm", "word_bpm", "rit", "accel", "atempo", "tempo_i", "meno_mosso", "piu_mosso"
    bpm: float | None = None
    q_end: float | None = None
    label: str = ""


@dataclass(slots=True)
class PedalMark:
    qstamp: float
    action: str  # "down" | "up" | "change" | "senza" | "con"


@dataclass(slots=True)
class FermataMark:
    q_start: float
    q_end: float | None = None
    note_id: str | None = None


@dataclass(slots=True)
class MeasureSpan:
    measure_id: str | None
    q_start: float
    q_end: float
    beats: int = 4
    beat_type: int = 4


@dataclass(slots=True)
class NoteMeta:
    chord_id: str | None = None
    articulations: set[str] = field(default_factory=set)  # staccato, staccatissimo, tenuto, accent, marcato
    slur_continue: bool = False  # inside a slur and not the final release note of that slur
    slur_end: bool = False
    arpeggiate: bool = False
    fermata: bool = False
    ornament: str | None = None  # mordent, inverted-mordent, trill, turn
    grace: bool = False


@dataclass(slots=True)
class ScoreAnnotations:
    dynamics: list[DynamicMark] = field(default_factory=list)
    hairpins: list[HairpinSpan] = field(default_factory=list)
    characters: list[CharacterMark] = field(default_factory=list)
    tempos: list[TempoMark] = field(default_factory=list)
    pedals: list[PedalMark] = field(default_factory=list)
    fermatas: list[FermataMark] = field(default_factory=list)
    measures: list[MeasureSpan] = field(default_factory=list)
    note_meta_by_id: dict[str, NoteMeta] = field(default_factory=dict)
    slur_spans: list[tuple[int | None, float, float]] = field(default_factory=list)
    arpeg_qstamps: list[tuple[int | None, float]] = field(default_factory=list)
    note_artics_by_pos: list[tuple[int | None, float, set[str]]] = field(default_factory=list)
    ties: dict[str, str] = field(default_factory=dict)  # note id -> id of the note it is held into
    labels_chronological: list[tuple[float, int, str]] = field(default_factory=list)
    label_seq: int = 0

    def add_label(self, qstamp: float, label: str) -> None:
        clean = label.strip()
        if clean:
            self.labels_chronological.append((qstamp, self.label_seq, clean))
            self.label_seq += 1


@dataclass(slots=True)
class NoteEvent:
    note_id: str
    staff: int
    pitch: int
    q_on: float
    q_off: float
    q_base: float  # true score beat onset (un-arpeggiated chord beat)
    chord_id: str | None
    on_tick: int = 0
    off_tick: int = 0
    on_ms: float = 0.0
    off_ms: float = 0.0
    velocity: int = 76
    ornament: str | None = None


@dataclass(slots=True)
class TempoSegment:
    q_start: float
    q_end: float
    tick_start: int
    tick_end: int
    ms_start: float
    ms_end: float
    us_per_beat: int

    @property
    def bpm(self) -> float:
        return 60_000_000.0 / self.us_per_beat


class TempoMap:
    """Piecewise-constant MIDI `set_tempo` curve providing exact tick <-> ms bijection."""

    def __init__(self, segments: list[TempoSegment], tail_us_per_beat: int) -> None:
        self.segments = segments
        self.tail_us_per_beat = tail_us_per_beat
        self._q_starts = [s.q_start for s in segments]
        self._tick_starts = [s.tick_start for s in segments]
        self._ms_starts = [s.ms_start for s in segments]

    def q_to_tick(self, q: float) -> int:
        return max(0, int(round(q * TICKS_PER_BEAT)))

    def tick_to_ms(self, tick: int) -> float:
        if tick <= 0 or not self.segments:
            return 0.0
        last = self.segments[-1]
        if tick >= last.tick_end:
            extra_ticks = tick - last.tick_end
            return last.ms_end + (extra_ticks * self.tail_us_per_beat) / (1000.0 * TICKS_PER_BEAT)
        idx = bisect.bisect_right(self._tick_starts, tick) - 1
        seg = self.segments[max(0, idx)]
        return seg.ms_start + ((tick - seg.tick_start) * seg.us_per_beat) / (1000.0 * TICKS_PER_BEAT)

    def ms_to_tick(self, ms: float) -> int:
        if ms <= 0.0 or not self.segments:
            return 0
        last = self.segments[-1]
        if ms >= last.ms_end:
            extra_ms = ms - last.ms_end
            return last.tick_end + int(round((extra_ms * 1000.0 * TICKS_PER_BEAT) / self.tail_us_per_beat))
        idx = bisect.bisect_right(self._ms_starts, ms) - 1
        seg = self.segments[max(0, idx)]
        dt_ms = max(0.0, ms - seg.ms_start)
        return seg.tick_start + int(round((dt_ms * 1000.0 * TICKS_PER_BEAT) / seg.us_per_beat))

    def q_to_ms(self, q: float) -> float:
        return self.tick_to_ms(self.q_to_tick(q))

    def bpm_at_q(self, q: float) -> float:
        if not self.segments:
            return 120.0
        idx = bisect.bisect_right(self._q_starts, q + 1e-6) - 1
        seg = self.segments[max(0, min(idx, len(self.segments) - 1))]
        return seg.bpm


@dataclass(slots=True)
class PerformancePlan:
    tempo_map: TempoMap
    notes: list[NoteEvent]
    pedals_by_staff: dict[int, list[tuple[int, int]]]  # staff_n -> [(tick, cc64_val)]
    timemap: list[dict[str, Any]]
    duration_ms: float


# ---------- Small caches for fast repeated render / midi_bytes calls ----------

_ANNOT_CACHE: dict[tuple[str, str], ScoreAnnotations] = {}
_ROG_CACHE: dict[tuple[str, str, int, int], dict[str, Any] | None] = {}
_CACHE_LOCK = threading.Lock()
_MAX_CACHE = 64


def _file_digest(path: Path) -> tuple[bytes, str]:
    raw = path.read_bytes()
    return raw, hashlib.blake2b(raw, digest_size=16).hexdigest()


# ---------- Text & token interpretation helpers ----------


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _interpret_text(
    text: str,
    qstamp: float,
    staff: int | None,
    ann: ScoreAnnotations,
    *,
    q_end: float | None = None,
    explicit_bpm: float | None = None,
) -> None:
    raw = " ".join(text.split()).strip()
    if not raw:
        return
    low = raw.lower()
    subito = bool(SUBITO_RE.search(low))

    # 1. Explicit metronome equation in text (e.g. "Allegro (♩ = 132)" or "q = 96")
    m_bpm = METRONOME_TEXT_RE.search(raw)
    parsed_bpm = explicit_bpm
    if parsed_bpm is None and m_bpm:
        try:
            val = float(m_bpm.group(1))
            if 20.0 <= val <= 320.0:
                parsed_bpm = val
        except ValueError:
            pass

    # 2. Tempo words
    matched_tempo_word = False
    for phrase, default_bpm, display in TEMPO_WORDS_BPM:
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            matched_tempo_word = True
            ann.tempos.append(
                TempoMark(
                    qstamp=qstamp,
                    kind="bpm" if parsed_bpm is not None else "word_bpm",
                    bpm=parsed_bpm if parsed_bpm is not None else default_bpm,
                    label=display,
                )
            )
            ann.add_label(qstamp, display)
            break

    if parsed_bpm is not None and not matched_tempo_word:
        ann.tempos.append(TempoMark(qstamp=qstamp, kind="bpm", bpm=parsed_bpm))

    # 3. Agogic / rubato text
    if TEMPO_I_RE.search(low):
        ann.tempos.append(TempoMark(qstamp=qstamp, kind="tempo_i", label="Tempo I"))
        ann.add_label(qstamp, "Tempo I")
    elif ATEMPO_RE.search(low):
        ann.tempos.append(TempoMark(qstamp=qstamp, kind="atempo", label="a tempo"))
        ann.add_label(qstamp, "a tempo")
    elif RIT_RE.search(low):
        tok = RIT_RE.search(low).group(1).lower()  # type: ignore[union-attr]
        label = "rall." if tok.startswith("rall") else ("allargando" if tok.startswith("allarg") else "rit.")
        ann.tempos.append(TempoMark(qstamp=qstamp, kind="rit", q_end=q_end, label=label))
        ann.add_label(qstamp, label)
    elif ACCEL_RE.search(low):
        tok = ACCEL_RE.search(low).group(1).lower()  # type: ignore[union-attr]
        label = "stringendo" if tok.startswith("string") else "accel."
        ann.tempos.append(TempoMark(qstamp=qstamp, kind="accel", q_end=q_end, label=label))
        ann.add_label(qstamp, label)
    elif MENO_MOSSO_RE.search(low):
        ann.tempos.append(TempoMark(qstamp=qstamp, kind="meno_mosso", label="meno mosso"))
        ann.add_label(qstamp, "meno mosso")
    elif PIU_MOSSO_RE.search(low):
        ann.tempos.append(TempoMark(qstamp=qstamp, kind="piu_mosso", label="più mosso"))
        ann.add_label(qstamp, "più mosso")
    elif re.search(r"\brubato\b", low):
        ann.add_label(qstamp, "rubato")

    # 4. Dynamic levels & accents inside text/dynam
    cleaned_tokens = [t.strip(".,;:!()[]\"'*") for t in low.split()]
    for tok in cleaned_tokens:
        if tok in FP_LEVELS:
            peak, after = FP_LEVELS[tok]
            ann.dynamics.append(
                DynamicMark(qstamp=qstamp, kind="fp", level=tok, velocity=peak, after_velocity=after, staff=staff)
            )
            ann.add_label(qstamp, tok)
        elif tok in ACCENT_DELTAS:
            ann.dynamics.append(
                DynamicMark(qstamp=qstamp, kind="accent", level=tok, velocity=ACCENT_DELTAS[tok], staff=staff)
            )
            ann.add_label(qstamp, tok)
        elif tok in DYNAMIC_VELOCITIES:
            ann.dynamics.append(
                DynamicMark(
                    qstamp=qstamp,
                    kind="level",
                    level=tok,
                    velocity=DYNAMIC_VELOCITIES[tok],
                    subito=subito,
                    staff=staff,
                )
            )
            ann.add_label(qstamp, f"subito {tok}" if subito else tok)

    # 5. Cresc. / dim. text swells
    if CRESC_RE.search(low):
        ann.hairpins.append(HairpinSpan(q_start=qstamp, q_end=q_end, direction="cresc", staff=staff))
        ann.add_label(qstamp, "cresc.")
    elif DIM_RE.search(low):
        ann.hairpins.append(HairpinSpan(q_start=qstamp, q_end=q_end, direction="dim", staff=staff))
        ann.add_label(qstamp, "dim.")

    # 6. Expression character
    if DOLCE_RE.search(low):
        m_char = DOLCE_RE.search(low).group(1).lower()  # type: ignore[union-attr]
        label = "una corda" if "corda" in m_char else ("sotto voce" if "sotto" in m_char else "dolce")
        ann.characters.append(CharacterMark(qstamp=qstamp, character="dolce", staff=staff))
        ann.add_label(qstamp, label)
    elif TRE_CORDE_RE.search(low):
        ann.characters.append(CharacterMark(qstamp=qstamp, character="normal", staff=staff))
        ann.add_label(qstamp, "tre corde")
    elif LEGGIERO_RE.search(low):
        ann.characters.append(CharacterMark(qstamp=qstamp, character="leggiero", staff=staff))
        ann.add_label(qstamp, "leggiero")
    elif PESANTE_RE.search(low):
        m_char = PESANTE_RE.search(low).group(1).lower()  # type: ignore[union-attr]
        label = "marcato" if m_char.startswith("marc") else "pesante"
        ann.characters.append(CharacterMark(qstamp=qstamp, character="pesante", staff=staff))
        ann.add_label(qstamp, label)
    elif CANTABILE_RE.search(low):
        m_char = CANTABILE_RE.search(low).group(1).lower()  # type: ignore[union-attr]
        label = "cantabile" if m_char.startswith("cant") else "espressivo"
        ann.characters.append(CharacterMark(qstamp=qstamp, character="normal", staff=staff))
        ann.add_label(qstamp, label)

    # 7. Pedal words
    if SENZA_PED_RE.search(low):
        ann.pedals.append(PedalMark(qstamp=qstamp, action="senza"))
        ann.add_label(qstamp, "senza pedale")
    elif raw in ("*", "✶", " ped*") or low == "ped*":
        ann.pedals.append(PedalMark(qstamp=qstamp, action="up"))
    elif CON_PED_RE.search(low):
        ann.pedals.append(PedalMark(qstamp=qstamp, action="down"))
        ann.add_label(qstamp, "Ped.")


# ---------- Partitura extraction ----------


def _part_t_to_quarters_fn(part: pt_score.Part):
    q_times = list(getattr(part, "_quarter_times", [0]))
    q_durs = list(getattr(part, "_quarter_durations", [1]))
    if not q_times or not q_durs:
        return lambda t: float(t)
    q_knots = [float(q_times[0]) / float(q_durs[0] or 1)]
    for i in range(1, len(q_times)):
        dt = q_times[i] - q_times[i - 1]
        dur = float(q_durs[i - 1] or 1)
        q_knots.append(q_knots[-1] + dt / dur)

    def to_q(t: float | int) -> float:
        idx = bisect.bisect_right(q_times, t) - 1
        if idx < 0:
            return float(t) / float(q_durs[0] or 1)
        dur = float(q_durs[idx] or 1)
        return q_knots[idx] + (float(t) - float(q_times[idx])) / dur

    return to_q


def _extract_from_partitura(path: Path, ann: ScoreAnnotations) -> None:
    ext = path.suffix.lower()
    if ext not in (".musicxml", ".xml", ".mxl", ".krn", ".kern"):
        return
    try:
        scr = partitura.load_score(str(path), quiet=True)
    except Exception:
        return

    staff_offset = 0
    for part in scr.parts:
        n_staves = max(1, int(getattr(part, "number_of_staves", 1) or 1))
        to_q = _part_t_to_quarters_fn(part)

        def global_staff(local_s: int | None) -> int | None:
            if local_s is None:
                return (staff_offset + 1) if n_staves == 1 else None
            return staff_offset + max(1, int(local_s))

        # Explicit Tempo objects
        for tempo_el in part.iter_all(pt_score.Tempo):
            if tempo_el.start is None or not tempo_el.bpm:
                continue
            q = to_q(tempo_el.start.t)
            try:
                q_bpm = float(to_quarter_tempo(tempo_el.unit or "q", float(tempo_el.bpm)))
            except Exception:
                q_bpm = float(tempo_el.bpm)
            if 15.0 <= q_bpm <= 360.0:
                ann.tempos.append(TempoMark(qstamp=q, kind="bpm", bpm=q_bpm))

        # Directions (loudness, tempo, articulation, pedal)
        for d in part.iter_all(pt_score.Direction, include_subclasses=True):
            if d.start is None:
                continue
            q = to_q(d.start.t)
            q_end = to_q(d.end.t) if d.end is not None and d.end.t > d.start.t else None
            st = global_staff(getattr(d, "staff", None))

            if isinstance(d, pt_score.SustainPedalDirection):
                ann.pedals.append(PedalMark(qstamp=q, action="down"))
                ann.add_label(q, "Ped.")
                if q_end is not None:
                    ann.pedals.append(PedalMark(qstamp=q_end, action="up"))
                continue

            if isinstance(d, pt_score.IncreasingLoudnessDirection):
                ann.hairpins.append(HairpinSpan(q_start=q, q_end=q_end, direction="cresc", staff=st))
                ann.add_label(q, "cresc.")
                continue

            if isinstance(d, pt_score.DecreasingLoudnessDirection):
                ann.hairpins.append(HairpinSpan(q_start=q, q_end=q_end, direction="dim", staff=st))
                ann.add_label(q, "dim.")
                continue

            if isinstance(d, pt_score.ResetTempoDirection):
                raw_txt = getattr(d, "raw_text", None) or d.text or "a tempo"
                _interpret_text(raw_txt, q, st, ann, q_end=q_end)
                continue

            if isinstance(d, pt_score.DecreasingTempoDirection):
                raw_txt = getattr(d, "raw_text", None) or d.text or "rit."
                _interpret_text(raw_txt, q, st, ann, q_end=q_end)
                continue

            if isinstance(d, pt_score.IncreasingTempoDirection):
                raw_txt = getattr(d, "raw_text", None) or d.text or "accel."
                _interpret_text(raw_txt, q, st, ann, q_end=q_end)
                continue

            raw_txt = getattr(d, "raw_text", None) or d.text
            if raw_txt:
                _interpret_text(raw_txt, q, st, ann)

        # Unclassified Words
        for w in part.iter_all(pt_score.Words):
            if w.start is not None and w.text:
                _interpret_text(w.text, to_q(w.start.t), global_staff(getattr(w, "staff", None)), ann)

        # Fermatas
        for f in part.iter_all(pt_score.Fermata):
            if f.start is None:
                continue
            q_s = to_q(f.start.t)
            ref = getattr(f, "ref", None)
            q_e = to_q(ref.end.t) if ref is not None and getattr(ref, "end", None) is not None else None
            ann.fermatas.append(FermataMark(q_start=q_s, q_end=q_e))
            ann.add_label(q_s, "fermata")

        # Slurs
        for sl in part.iter_all(pt_score.Slur):
            s_note = getattr(sl, "start_note", None)
            e_note = getattr(sl, "end_note", None)
            if s_note is not None and s_note.start is not None and e_note is not None and e_note.start is not None:
                q_s = to_q(s_note.start.t)
                q_e = to_q(e_note.start.t)
                if q_e > q_s - 1e-4:
                    ann.slur_spans.append((global_staff(getattr(s_note, "staff", None)), q_s, q_e))
                    ann.add_label(q_s, "legato")

        # Note-level articulations from Partitura
        for n in part.iter_all(pt_score.Note):
            if n.start is None:
                continue
            arts = set(getattr(n, "articulations", None) or ())
            if arts:
                q_n = to_q(n.start.t)
                mapped: set[str] = set()
                for a in arts:
                    al = str(a).lower()
                    if "staccatissimo" in al or "spiccato" in al:
                        mapped.add("staccatissimo")
                        ann.add_label(q_n, "staccatissimo")
                    elif "staccato" in al:
                        mapped.add("staccato")
                        ann.add_label(q_n, "staccato")
                    elif "tenuto" in al:
                        mapped.add("tenuto")
                        ann.add_label(q_n, "tenuto")
                    elif "strong-accent" in al or "marcato" in al:
                        mapped.add("marcato")
                        ann.add_label(q_n, "marcato")
                    elif "accent" in al:
                        mapped.add("accent")
                        ann.add_label(q_n, "accent")
                if mapped:
                    ann.note_artics_by_pos.append((global_staff(getattr(n, "staff", None)), q_n, mapped))

        staff_offset += n_staves


# ---------- Direct MusicXML pass (captures <other-dynamics>, <pedal type="change">, <arpeggiate>, ornaments) ----------

_MXML_UNIT_QUARTERS = {
    "Maxima": 32.0,
    "long": 16.0,
    "breve": 8.0,
    "whole": 4.0,
    "half": 2.0,
    "quarter": 1.0,
    "eighth": 0.5,
    "16th": 0.25,
    "32nd": 0.125,
    "64th": 0.0625,
}


def _read_musicxml_root(path: Path) -> ET.Element | None:
    ext = path.suffix.lower()
    if ext not in (".musicxml", ".xml", ".mxl"):
        return None
    try:
        if ext == ".mxl" or zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                names = [n for n in zf.namelist() if not n.startswith("META-INF") and n.lower().endswith((".xml", ".musicxml"))]
                if not names:
                    return None
                return ET.fromstring(zf.read(names[0]))
        return ET.parse(path).getroot()
    except Exception:
        return None


def _extract_from_musicxml(path: Path, ann: ScoreAnnotations) -> None:
    root = _read_musicxml_root(path)
    if root is None or _local_tag(root.tag) != "score-partwise":
        return

    staff_offset = 0
    for part_el in [c for c in root if _local_tag(c.tag) == "part"]:
        divisions = 1.0
        max_staves = 1
        for st_el in part_el.iter():
            if _local_tag(st_el.tag) == "staves" and (st_el.text or "").strip().isdigit():
                max_staves = max(max_staves, int(st_el.text.strip()))  # type: ignore[union-attr]

        def g_staff(local_s: int | None) -> int | None:
            if local_s is None:
                return (staff_offset + 1) if max_staves == 1 else None
            return staff_offset + max(1, local_s)

        open_wedges: dict[str, tuple[float, str, int | None]] = {}
        wedge_events: list[tuple[float, bool, str, str, int | None]] = []
        open_slurs: dict[tuple[int | None, str], float] = {}
        q_cursor = 0.0
        beats, beat_type = 4, 4

        for meas_el in [c for c in part_el if _local_tag(c.tag) == "measure"]:
            meas_start_q = q_cursor
            pos_divs = 0.0
            max_pos_divs = 0.0
            last_onset_divs = 0.0

            for child in meas_el:
                ctag = _local_tag(child.tag)
                if ctag == "attributes":
                    for sub in child:
                        stag = _local_tag(sub.tag)
                        if stag == "divisions" and (sub.text or "").strip():
                            try:
                                divisions = max(1e-6, float(sub.text.strip()))  # type: ignore[union-attr]
                            except ValueError:
                                pass
                        elif stag == "time":
                            b_txt = next((x.text for x in sub if _local_tag(x.tag) == "beats" and x.text), None)
                            bt_txt = next((x.text for x in sub if _local_tag(x.tag) == "beat-type" and x.text), None)
                            if b_txt and bt_txt and b_txt.strip().isdigit() and bt_txt.strip().isdigit():
                                beats, beat_type = int(b_txt.strip()), int(bt_txt.strip())

                elif ctag == "backup":
                    dur_txt = next((x.text for x in child if _local_tag(x.tag) == "duration" and x.text), "0")
                    try:
                        pos_divs = max(0.0, pos_divs - float(dur_txt))
                    except ValueError:
                        pass

                elif ctag == "forward":
                    dur_txt = next((x.text for x in child if _local_tag(x.tag) == "duration" and x.text), "0")
                    try:
                        pos_divs += float(dur_txt)
                        max_pos_divs = max(max_pos_divs, pos_divs)
                    except ValueError:
                        pass

                elif ctag == "direction":
                    offset_divs = 0.0
                    local_staff: int | None = None
                    sound_bpm: float | None = None
                    for sub in child:
                        stag = _local_tag(sub.tag)
                        if stag == "offset" and (sub.text or "").strip():
                            try:
                                offset_divs = float(sub.text.strip())  # type: ignore[union-attr]
                            except ValueError:
                                pass
                        elif stag == "staff" and (sub.text or "").strip().isdigit():
                            local_staff = int(sub.text.strip())  # type: ignore[union-attr]
                        elif stag == "sound" and sub.get("tempo"):
                            try:
                                sound_bpm = float(sub.get("tempo", ""))
                            except ValueError:
                                pass

                    q_dir = meas_start_q + (pos_divs + offset_divs) / divisions
                    st = g_staff(local_staff)
                    if sound_bpm is not None and 15.0 <= sound_bpm <= 360.0:
                        ann.tempos.append(TempoMark(qstamp=q_dir, kind="bpm", bpm=sound_bpm))

                    words_chunks: list[str] = []
                    for dt in [x for x in child if _local_tag(x.tag) == "direction-type"]:
                        for item in dt:
                            itag = _local_tag(item.tag)
                            if itag in ("words", "rehearsal"):
                                if (item.text or "").strip():
                                    words_chunks.append(item.text.strip())  # type: ignore[union-attr]
                            elif itag == "metronome":
                                bu = next((x.text.strip() for x in item if _local_tag(x.tag) == "beat-unit" and x.text), "quarter")
                                dots = sum(1 for x in item if _local_tag(x.tag) == "beat-unit-dot")
                                pm = next((x.text.strip() for x in item if _local_tag(x.tag) == "per-minute" and x.text), None)
                                if pm:
                                    try:
                                        pm_val = float(re.findall(r"\d+(?:\.\d+)?", pm)[0])
                                        unit_q = _MXML_UNIT_QUARTERS.get(bu, 1.0) * (1.5 if dots == 1 else (1.75 if dots >= 2 else 1.0))
                                        q_bpm = pm_val * unit_q
                                        if 15.0 <= q_bpm <= 360.0:
                                            ann.tempos.append(TempoMark(qstamp=q_dir, kind="bpm", bpm=q_bpm))
                                    except (IndexError, ValueError):
                                        pass
                            elif itag == "dynamics":
                                dyn_tokens: list[str] = []
                                for dyn_ch in item:
                                    dname = _local_tag(dyn_ch.tag).lower()
                                    if dname == "other-dynamics":
                                        if (dyn_ch.text or "").strip():
                                            dyn_tokens.append(dyn_ch.text.strip())  # type: ignore[union-attr]
                                    else:
                                        dyn_tokens.append(dname)
                                if dyn_tokens:
                                    _interpret_text(" ".join(dyn_tokens), q_dir, st, ann)
                            elif itag == "wedge":
                                wtype = (item.get("type") or "").lower()
                                num = item.get("number") or "1"
                                # Paired by time below: with an <offset>, a stop can be written before its start
                                if wtype in ("crescendo", "diminuendo", "stop"):
                                    wedge_events.append((q_dir, wtype != "stop", num, wtype, st))
                            elif itag == "pedal":
                                ptype = (item.get("type") or "").lower()
                                if ptype in ("start", "sostenuto"):
                                    ann.pedals.append(PedalMark(qstamp=q_dir, action="down"))
                                    ann.add_label(q_dir, "Ped.")
                                elif ptype in ("change", "continue"):
                                    ann.pedals.append(PedalMark(qstamp=q_dir, action="change"))
                                    ann.add_label(q_dir, "Ped.")
                                elif ptype == "stop":
                                    ann.pedals.append(PedalMark(qstamp=q_dir, action="up"))

                    if words_chunks:
                        _interpret_text(" ".join(words_chunks), q_dir, st, ann, explicit_bpm=sound_bpm)

                elif ctag == "note":
                    is_chord = any(_local_tag(x.tag) == "chord" for x in child)
                    is_grace = any(_local_tag(x.tag) == "grace" for x in child)
                    is_rest = any(_local_tag(x.tag) == "rest" for x in child)
                    local_staff_n: int | None = None
                    dur_divs = 0.0
                    for sub in child:
                        stag = _local_tag(sub.tag)
                        if stag == "duration" and (sub.text or "").strip():
                            try:
                                dur_divs = float(sub.text.strip())  # type: ignore[union-attr]
                            except ValueError:
                                pass
                        elif stag == "staff" and (sub.text or "").strip().isdigit():
                            local_staff_n = int(sub.text.strip())  # type: ignore[union-attr]

                    onset_divs = last_onset_divs if is_chord else pos_divs
                    if not is_chord and not is_grace:
                        last_onset_divs = pos_divs
                        pos_divs += dur_divs
                        max_pos_divs = max(max_pos_divs, pos_divs)

                    q_on = meas_start_q + onset_divs / divisions
                    q_off = q_on + dur_divs / divisions
                    st = g_staff(local_staff_n)

                    for not_el in [x for x in child if _local_tag(x.tag) == "notations"]:
                        for item in not_el:
                            itag = _local_tag(item.tag)
                            if itag == "fermata":
                                ann.fermatas.append(FermataMark(q_start=q_on, q_end=q_off if q_off > q_on else None))
                                ann.add_label(q_on, "fermata")
                            elif itag == "arpeggiate":
                                ann.arpeg_qstamps.append((st, q_on))
                                ann.add_label(q_on, "arpeggio")
                            elif itag == "slur":
                                stype = (item.get("type") or "").lower()
                                snum = item.get("number") or "1"
                                if stype == "start":
                                    open_slurs[(st, snum)] = q_on
                                    ann.add_label(q_on, "legato")
                                elif stype == "stop":
                                    qs = open_slurs.pop((st, snum), None)
                                    if qs is None:
                                        # Fallback if slur crossed staves inside same grand-staff part
                                        for k in list(open_slurs):
                                            if k[1] == snum:
                                                qs = open_slurs.pop(k)
                                                break
                                    if qs is not None and q_on >= qs:
                                        ann.slur_spans.append((st, qs, q_on))
                            elif itag == "articulations" and not is_rest:
                                arts: set[str] = set()
                                for art in item:
                                    aname = _local_tag(art.tag).lower()
                                    if aname in ("staccatissimo", "spiccato"):
                                        arts.add("staccatissimo")
                                        ann.add_label(q_on, "staccatissimo")
                                    elif aname == "staccato":
                                        arts.add("staccato")
                                        ann.add_label(q_on, "staccato")
                                    elif aname == "tenuto":
                                        arts.add("tenuto")
                                        ann.add_label(q_on, "tenuto")
                                    elif aname == "strong-accent":
                                        arts.add("marcato")
                                        ann.add_label(q_on, "marcato")
                                    elif aname == "accent":
                                        arts.add("accent")
                                        ann.add_label(q_on, "accent")
                                    elif aname == "breath-mark":
                                        arts.add("breath")
                                        ann.add_label(q_on, "breath")
                                    elif aname == "caesura":
                                        arts.add("caesura")
                                        ann.add_label(q_on, "caesura")
                                if arts:
                                    ann.note_artics_by_pos.append((st, q_on, arts))
                            elif itag == "ornaments" and not is_rest:
                                for orn in item:
                                    oname = _local_tag(orn.tag).lower()
                                    if oname in ("trill-mark", "mordent", "inverted-mordent", "turn", "inverted-turn"):
                                        label = "trill" if "trill" in oname else ("turn" if "turn" in oname else "mordent")
                                        ann.add_label(q_on, label)

            meas_len_q = (max_pos_divs / divisions) if max_pos_divs > 0 else (4.0 * beats / max(1, beat_type))
            if staff_offset == 0:
                ann.measures.append(
                    MeasureSpan(
                        measure_id=None,
                        q_start=meas_start_q,
                        q_end=meas_start_q + meas_len_q,
                        beats=beats,
                        beat_type=beat_type,
                    )
                )
            q_cursor += meas_len_q

        spans: list[tuple[float, float, str, int | None]] = []
        for q_dir, _, num, wtype, st in sorted(wedge_events, key=lambda e: e[:2]):
            if wtype != "stop":
                direction = "cresc" if wtype == "crescendo" else "dim"
                open_wedges[num] = (q_dir, direction, st)
                ann.add_label(q_dir, "cresc." if direction == "cresc" else "dim.")
            elif num in open_wedges:
                qs, direction, wst = open_wedges.pop(num)
                spans.append((qs, max(qs + 0.25, q_dir), direction, wst))
        spans += [(qs, min(q_cursor, qs + 4.0), direction, wst) for qs, direction, wst in open_wedges.values()]
        for qs, qe, direction, wst in spans:
            # A hairpin between the staves of a piano is for both hands
            both = [staff_offset + 1, staff_offset + 2] if max_staves == 2 and wst is not None else [wst]
            for staff in both:
                ann.hairpins.append(HairpinSpan(q_start=qs, q_end=qe, direction=direction, staff=staff))

        staff_offset += max_staves


# ---------- Verovio MEI pass (handles ABC, MEI, Humdrum, MusicXML & exact note XML IDs) ----------


def _parse_mei_tstamp(val: str | None, meas_q: float, beat_quarters: float) -> float | None:
    if not val:
        return None
    try:
        b = float(val.strip())
        return meas_q + max(0.0, b - 1.0) * beat_quarters
    except ValueError:
        return None


def _parse_mei_tstamp2(
    val: str | None,
    meas_idx: int,
    measure_occurrences: list[tuple[str, float, float, int, int]],
) -> float | None:
    if not val:
        return None
    m = re.match(r"^\s*(\d+)m\+\s*([0-9.]+)\s*$", val)
    if not m:
        return None
    m_off = int(m.group(1))
    beat = float(m.group(2))
    target_idx = min(len(measure_occurrences) - 1, meas_idx + m_off)
    _, target_q, _, _, target_unit = measure_occurrences[target_idx]
    beat_q = 4.0 / max(1, target_unit)
    return target_q + max(0.0, beat - 1.0) * beat_q


def _extract_from_mei(
    mei_xml: str,
    timemap: list[dict[str, Any]] | None,
    ann: ScoreAnnotations,
) -> None:
    try:
        root = ET.fromstring(mei_xml)
    except Exception:
        return

    # Initial meter from scoreDef / staffDef
    cur_beats, cur_unit = 4, 4
    for sd in root.iter(f"{{{MEI_NS}}}scoreDef"):
        mc = sd.get("meter.count")
        mu = sd.get("meter.unit")
        if mc and mu and mc.isdigit() and mu.isdigit():
            cur_beats, cur_unit = int(mc), int(mu)
            break
    for ms in root.iter(f"{{{MEI_NS}}}meterSig"):
        mc = ms.get("count")
        mu = ms.get("unit")
        if mc and mu and mc.isdigit() and mu.isdigit():
            cur_beats, cur_unit = int(mc), int(mu)
            break

    # Collect <measure> elements in document order
    measure_els = list(root.iter(f"{{{MEI_NS}}}measure"))
    if not measure_els:
        return

    # Map measure_id -> list of (q_start, q_end) from Verovio's unfolded timemap if available
    tm_measures: list[tuple[str, float]] = []
    max_tm_q = 0.0
    if timemap:
        for entry in timemap:
            q = float(entry.get("qstamp", 0.0))
            max_tm_q = max(max_tm_q, q)
            mid = entry.get("measureOn")
            if mid:
                tm_measures.append((mid, q))

    meas_by_id: dict[str, ET.Element] = {}
    for mel in measure_els:
        if mid := mel.get(XML_ID):
            meas_by_id[mid] = mel

    # Build ordered measure occurrences: [(measure_id, q_start, q_end, beats, unit)]
    occurrences: list[tuple[str, float, float, int, int]] = []
    if tm_measures:
        b_run, u_run = cur_beats, cur_unit
        for i, (mid, q_s) in enumerate(tm_measures):
            mel = meas_by_id.get(mid)
            if mel is not None:
                # Check for meter changes preceding or inside measure
                for ms in mel.iter(f"{{{MEI_NS}}}meterSig"):
                    mc, mu = ms.get("count"), ms.get("unit")
                    if mc and mu and mc.isdigit() and mu.isdigit():
                        b_run, u_run = int(mc), int(mu)
            q_e = tm_measures[i + 1][1] if i + 1 < len(tm_measures) else max(max_tm_q, q_s + 4.0 * b_run / max(1, u_run))
            occurrences.append((mid, q_s, q_e, b_run, u_run))
    else:
        q_run = 0.0
        b_run, u_run = cur_beats, cur_unit
        for mel in measure_els:
            mid = mel.get(XML_ID) or ""
            for ms in mel.iter(f"{{{MEI_NS}}}meterSig"):
                mc, mu = ms.get("count"), ms.get("unit")
                if mc and mu and mc.isdigit() and mu.isdigit():
                    b_run, u_run = int(mc), int(mu)
            m_len = 4.0 * b_run / max(1, u_run)
            occurrences.append((mid, q_run, q_run + m_len, b_run, u_run))
            q_run += m_len

    # Replace measures list with authoritative Verovio measure spans
    ann.measures = [
        MeasureSpan(measure_id=mid or None, q_start=qs, q_end=qe, beats=b, beat_type=u)
        for mid, qs, qe, b, u in occurrences
    ]

    # Collect per-note structure (staff, layer order, chord parent, articulations) across MEI
    staff_layer_notes: dict[tuple[int, str], list[str]] = {}
    chord_notes: dict[str, list[str]] = {}
    note_staff_map: dict[str, int] = {}

    def ensure_meta(nid: str) -> NoteMeta:
        meta = ann.note_meta_by_id.get(nid)
        if meta is None:
            meta = NoteMeta()
            ann.note_meta_by_id[nid] = meta
        return meta

    def add_mei_artic(meta: NoteMeta, val: str, q_hint: float) -> None:
        for tok in val.split():
            tl = tok.lower()
            if tl in ("stacciss", "spicc"):
                meta.articulations.add("staccatissimo")
                ann.add_label(q_hint, "staccatissimo")
            elif tl == "stacc":
                meta.articulations.add("staccato")
                ann.add_label(q_hint, "staccato")
            elif tl == "ten":
                meta.articulations.add("tenuto")
                ann.add_label(q_hint, "tenuto")
            elif tl == "marc":
                meta.articulations.add("marcato")
                ann.add_label(q_hint, "marcato")
            elif tl == "acc":
                meta.articulations.add("accent")
                ann.add_label(q_hint, "accent")

    # Map note_id -> first qstamp from timemap if available
    note_q_on: dict[str, float] = {}
    note_q_off: dict[str, float] = {}
    if timemap:
        for entry in timemap:
            q = float(entry.get("qstamp", 0.0))
            for nid in entry.get("on", []):
                note_q_on.setdefault(nid, q)
            for nid in entry.get("off", []):
                note_q_off.setdefault(nid, q)

    for mel in measure_els:
        mid = mel.get(XML_ID) or ""
        q_meas_first = next((qs for m_id, qs, _, _, _ in occurrences if m_id == mid), 0.0)
        for staff_el in mel.findall(f"{{{MEI_NS}}}staff"):
            s_num = int(staff_el.get("n", "1") or "1")
            for layer_el in staff_el.findall(f"{{{MEI_NS}}}layer"):
                l_id = layer_el.get("n", "1")
                seq_list = staff_layer_notes.setdefault((s_num, l_id), [])

                for el in layer_el.iter():
                    etag = _local_tag(el.tag)
                    if etag == "chord":
                        cid = el.get(XML_ID)
                        c_artics: list[str] = []
                        if el.get("artic"):
                            c_artics.append(el.get("artic", ""))
                        for ac in el.findall(f"{{{MEI_NS}}}artic"):
                            if ac.get("artic"):
                                c_artics.append(ac.get("artic", ""))
                        is_grace = bool(el.get("grace"))
                        members: list[str] = []
                        for n_el in el.findall(f"{{{MEI_NS}}}note"):
                            nid = n_el.get(XML_ID)
                            if not nid:
                                continue
                            members.append(nid)
                            note_staff_map[nid] = s_num
                            meta = ensure_meta(nid)
                            meta.chord_id = cid
                            meta.grace = meta.grace or is_grace or bool(n_el.get("grace"))
                            qn = note_q_on.get(nid, q_meas_first)
                            for ca in c_artics:
                                add_mei_artic(meta, ca, qn)
                            if n_el.get("artic"):
                                add_mei_artic(meta, n_el.get("artic", ""), qn)
                            for ac in n_el.findall(f"{{{MEI_NS}}}artic"):
                                if ac.get("artic"):
                                    add_mei_artic(meta, ac.get("artic", ""), qn)
                        if cid and members:
                            chord_notes[cid] = members
                        if members:
                            seq_list.append(members[0])

                    elif etag == "note":
                        nid = el.get(XML_ID)
                        if not nid or nid in note_staff_map:
                            continue
                        note_staff_map[nid] = s_num
                        seq_list.append(nid)
                        meta = ensure_meta(nid)
                        meta.grace = bool(el.get("grace"))
                        qn = note_q_on.get(nid, q_meas_first)
                        if el.get("artic"):
                            add_mei_artic(meta, el.get("artic", ""), qn)
                        for ac in el.findall(f"{{{MEI_NS}}}artic"):
                            if ac.get("artic"):
                                add_mei_artic(meta, ac.get("artic", ""), qn)

    def resolve_ids(ref_str: str | None) -> list[str]:
        if not ref_str:
            return []
        out: list[str] = []
        for token in ref_str.split():
            tid = token.lstrip("#")
            if tid in chord_notes:
                out.extend(chord_notes[tid])
            elif tid:
                out.append(tid)
        return out

    # Process measure-level control elements across every unfolded occurrence of each measure
    for occ_idx, (mid, q_s, q_e, b_cnt, b_unit) in enumerate(occurrences):
        mel = meas_by_id.get(mid) if mid else (measure_els[occ_idx] if occ_idx < len(measure_els) else None)
        if mel is None:
            continue
        beat_q = 4.0 / max(1, b_unit)

        for ctrl in mel:
            ctag = _local_tag(ctrl.tag)
            if ctag == "staff":
                continue
            staff_attr = ctrl.get("staff")
            st = int(staff_attr.split()[0]) if staff_attr and staff_attr.split()[0].isdigit() else None
            q_ctrl = _parse_mei_tstamp(ctrl.get("tstamp"), q_s, beat_q)
            if q_ctrl is None:
                sids = resolve_ids(ctrl.get("startid") or ctrl.get("plist"))
                if sids and sids[0] in note_q_on:
                    q_ctrl = note_q_on[sids[0]] - (note_q_on.get(sids[0], q_s) - q_s if False else 0.0)
                else:
                    q_ctrl = q_s
            q_ctrl_end = _parse_mei_tstamp2(ctrl.get("tstamp2"), occ_idx, occurrences)

            if ctag == "tempo":
                txt = "".join(ctrl.itertext()).strip()
                midi_bpm: float | None = None
                if ctrl.get("midi.bpm"):
                    try:
                        midi_bpm = float(ctrl.get("midi.bpm", ""))
                    except ValueError:
                        pass
                elif ctrl.get("mm"):
                    try:
                        mm_val = float(ctrl.get("mm", ""))
                        mm_unit = ctrl.get("mm.unit", "4")
                        mm_dots = int(ctrl.get("mm.dots", "0") or "0")
                        unit_factor = (4.0 / float(mm_unit)) if mm_unit.isdigit() else 1.0
                        if mm_dots == 1:
                            unit_factor *= 1.5
                        midi_bpm = mm_val * unit_factor
                    except ValueError:
                        pass
                if txt:
                    _interpret_text(txt, q_ctrl, st, ann, q_end=q_ctrl_end, explicit_bpm=midi_bpm)
                elif midi_bpm is not None and 15.0 <= midi_bpm <= 360.0:
                    ann.tempos.append(TempoMark(qstamp=q_ctrl, kind="bpm", bpm=midi_bpm))

            elif ctag in ("dynam", "dir"):
                txt = "".join(ctrl.itertext()).strip()
                if txt:
                    _interpret_text(txt, q_ctrl, st, ann, q_end=q_ctrl_end)

            elif ctag == "hairpin":
                form = (ctrl.get("form") or "").lower()
                if form in ("cres", "dim"):
                    direction = "cresc" if form == "cres" else "dim"
                    end_q = q_ctrl_end if q_ctrl_end is not None and q_ctrl_end > q_ctrl else q_e
                    ann.hairpins.append(HairpinSpan(q_start=q_ctrl, q_end=end_q, direction=direction, staff=st))
                    ann.add_label(q_ctrl, "cresc." if direction == "cresc" else "dim.")

            elif ctag == "pedal":
                pdir = (ctrl.get("dir") or "").lower()
                if pdir == "down":
                    ann.pedals.append(PedalMark(qstamp=q_ctrl, action="down"))
                    ann.add_label(q_ctrl, "Ped.")
                elif pdir == "bounce":
                    ann.pedals.append(PedalMark(qstamp=q_ctrl, action="change"))
                    ann.add_label(q_ctrl, "Ped.")
                elif pdir == "up":
                    ann.pedals.append(PedalMark(qstamp=q_ctrl, action="up"))

            elif ctag == "fermata":
                targets = resolve_ids(ctrl.get("startid") or ctrl.get("plist"))
                if targets:
                    for tid in targets:
                        ensure_meta(tid).fermata = True
                    f_start = min((note_q_on.get(t, q_ctrl) for t in targets), default=q_ctrl)
                    f_end = max((note_q_off.get(t, f_start + beat_q) for t in targets), default=f_start + beat_q)
                    ann.fermatas.append(FermataMark(q_start=f_start, q_end=f_end, note_id=targets[0]))
                else:
                    ann.fermatas.append(FermataMark(q_start=q_ctrl, q_end=q_ctrl + beat_q))
                ann.add_label(q_ctrl, "fermata")

            elif ctag == "arpeg":
                targets = resolve_ids(ctrl.get("plist") or ctrl.get("startid"))
                for tid in targets:
                    ensure_meta(tid).arpeggiate = True
                ann.add_label(q_ctrl, "arpeggio")

            elif ctag == "tie":
                s_ids = resolve_ids(ctrl.get("startid"))
                e_ids = resolve_ids(ctrl.get("endid"))
                if len(s_ids) == 1 and len(e_ids) == 1:
                    ann.ties[s_ids[0]] = e_ids[0]

            elif ctag == "slur":
                s_ids = resolve_ids(ctrl.get("startid"))
                e_ids = resolve_ids(ctrl.get("endid"))
                if s_ids and e_ids:
                    sid, eid = s_ids[0], e_ids[0]
                    # Mark all notes in same staff/layer from sid up to (excluding) eid as slur_continue
                    matched_seq = False
                    for (_, _), seq in staff_layer_notes.items():
                        if sid in seq and eid in seq:
                            i0, i1 = seq.index(sid), seq.index(eid)
                            if i0 < i1:
                                matched_seq = True
                                for k in range(i0, i1):
                                    rep = seq[k]
                                    ensure_meta(rep).slur_continue = True
                                    # Also propagate to chord siblings if chord
                                    c_id = ensure_meta(rep).chord_id
                                    if c_id and c_id in chord_notes:
                                        for sib in chord_notes[c_id]:
                                            ensure_meta(sib).slur_continue = True
                                ensure_meta(seq[i1]).slur_end = True
                                break
                    if not matched_seq and sid in note_q_on and eid in note_q_on:
                        ann.slur_spans.append((note_staff_map.get(sid, st), note_q_on[sid], note_q_on[eid]))
                    ann.add_label(note_q_on.get(sid, q_ctrl), "legato")
                elif q_ctrl_end is not None and q_ctrl_end > q_ctrl:
                    ann.slur_spans.append((st, q_ctrl, q_ctrl_end))
                    ann.add_label(q_ctrl, "legato")

            elif ctag in ("mordent", "trill", "turn"):
                targets = resolve_ids(ctrl.get("startid") or ctrl.get("plist"))
                orn_kind = ctag
                if ctag == "mordent" and (ctrl.get("form") or "").lower() == "upper":
                    orn_kind = "inverted-mordent"
                for tid in targets:
                    ensure_meta(tid).ornament = orn_kind
                ann.add_label(q_ctrl, "trill" if ctag == "trill" else ctag)


# ---------- ABC inline annotations pass (for direct .abc files & analysis.describe) ----------

_ABC_DECORATION_MAP: dict[str, str] = {
    "pppp": "pppp",
    "ppp": "ppp",
    "pp": "pp",
    "p": "p",
    "mp": "mp",
    "mf": "mf",
    "f": "f",
    "ff": "ff",
    "fff": "fff",
    "ffff": "ffff",
    "sfz": "sfz",
    "fp": "fp",
    "crescendo(": "cresc.",
    "<(": "cresc.",
    "diminuendo(": "dim.",
    ">(": "dim.",
    "fermata": "fermata",
    "h": "fermata",
    "tenuto": "tenuto",
    "emphasis": "accent",
    "accent": "accent",
    "marcato": "marcato",
    "arpeggio": "arpeggio",
    "trill": "trill",
    "mordent": "mordent",
    "lowermordent": "mordent",
    "uppermordent": "mordent",
    "ped": "Ped.",
    "ped-up": "*",
    "dolce": "dolce",
}


def _extract_from_abc_text(path: Path, ann: ScoreAnnotations) -> None:
    if path.suffix.lower() != ".abc":
        return
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return

    q_approx = 0.0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("%"):
            continue
        if re.match(r"^Q\s*:", stripped):
            q_body = stripped.split(":", 1)[1].strip()
            for quoted in re.findall(r'"([^"]+)"', q_body):
                _interpret_text(quoted, 0.0, None, ann)
            m_num = re.search(r"(\d+)\s*/\s*(\d+)\s*=\s*(\d+(?:\.\d+)?)", q_body)
            if m_num:
                num, den, val = int(m_num.group(1)), int(m_num.group(2)), float(m_num.group(3))
                q_bpm = val * (4.0 * num / max(1, den))
                if 15.0 <= q_bpm <= 360.0:
                    ann.tempos.append(TempoMark(qstamp=0.0, kind="bpm", bpm=q_bpm))
            continue
        if re.match(r"^[A-Za-z]\s*:", stripped) and not stripped.startswith("[V:"):
            continue

        # Scan !decorations! and "^quoted directions"
        for dec in re.findall(r"!([^!\s]+)!", stripped):
            dl = dec.lower()
            mapped = _ABC_DECORATION_MAP.get(dl)
            if mapped == "fermata":
                ann.fermatas.append(FermataMark(q_start=q_approx))
                ann.add_label(q_approx, "fermata")
            elif mapped in ("tenuto", "accent", "marcato", "arpeggio", "trill", "mordent"):
                ann.add_label(q_approx, mapped)
            elif mapped:
                _interpret_text(mapped, q_approx, None, ann)
            else:
                _interpret_text(dec, q_approx, None, ann)

        for quoted in re.findall(r'"([^"]+)"', stripped):
            q_clean = quoted.lstrip("^_<>@").strip()
            if not q_clean:
                continue
            if quoted[:1] not in "^_<>@" and CHORD_SYMBOL_RE.match(q_clean):
                continue
            _interpret_text(q_clean, q_approx, None, ann)

        q_approx += max(0.5, stripped.count("|") * 2.0)


# ---------- Deduplication & annotation label summary ----------


def _dedup_annotations(ann: ScoreAnnotations) -> None:
    # Deduplicate dynamics at near-identical (qstamp, staff, kind, level)
    ann.dynamics.sort(key=lambda d: (d.qstamp, d.staff or 0))
    dedup_dyn: list[DynamicMark] = []
    for d in ann.dynamics:
        if dedup_dyn and abs(dedup_dyn[-1].qstamp - d.qstamp) < 0.08 and dedup_dyn[-1].level == d.level and dedup_dyn[-1].staff == d.staff:
            dedup_dyn[-1].subito = dedup_dyn[-1].subito or d.subito
            continue
        dedup_dyn.append(d)
    ann.dynamics = dedup_dyn

    # Deduplicate hairpins
    ann.hairpins.sort(key=lambda h: (h.q_start, -(h.q_end or -1.0)))
    dedup_hp: list[HairpinSpan] = []
    for h in ann.hairpins:
        # The same one found twice, not those of other voices which start together
        same = next(
            (
                k
                for k in reversed(dedup_hp)
                if h.q_start - k.q_start < 0.12
                and k.direction == h.direction
                and (k.staff == h.staff or k.staff is None or h.staff is None)
            ),
            None,
        )
        if same is not None:
            if same.q_end is None and h.q_end is not None:
                same.q_end = h.q_end
            if same.staff is None and h.staff is not None:  # partitura doesn't always say whose it is
                same.staff, same.q_end = h.staff, h.q_end or same.q_end
            continue
        dedup_hp.append(h)
    ann.hairpins = dedup_hp

    # Deduplicate characters
    ann.characters.sort(key=lambda c: c.qstamp)
    dedup_ch: list[CharacterMark] = []
    for c in ann.characters:
        if dedup_ch and abs(dedup_ch[-1].qstamp - c.qstamp) < 0.12 and dedup_ch[-1].character == c.character:
            continue
        dedup_ch.append(c)
    ann.characters = dedup_ch

    # Deduplicate tempos: explicit numeric "bpm" overrides "word_bpm" at same beat
    ann.tempos.sort(key=lambda t: (t.qstamp, 0 if t.kind == "bpm" else 1))
    dedup_tm: list[TempoMark] = []
    for t in ann.tempos:
        if dedup_tm and abs(dedup_tm[-1].qstamp - t.qstamp) < 0.12:
            prev = dedup_tm[-1]
            if prev.kind == "bpm" and t.kind == "word_bpm":
                if t.label and not prev.label:
                    prev.label = t.label
                continue
            if prev.kind == t.kind and (prev.bpm == t.bpm or t.kind not in ("bpm", "word_bpm")):
                if prev.q_end is None and t.q_end is not None:
                    prev.q_end = t.q_end
                continue
        dedup_tm.append(t)
    ann.tempos = dedup_tm

    # Deduplicate pedals
    ann.pedals.sort(key=lambda p: (p.qstamp, 0 if p.action == "up" else 1))
    dedup_ped: list[PedalMark] = []
    for p in ann.pedals:
        if dedup_ped and abs(dedup_ped[-1].qstamp - p.qstamp) < 0.06 and dedup_ped[-1].action == p.action:
            continue
        dedup_ped.append(p)
    ann.pedals = dedup_ped

    # Deduplicate fermatas
    ann.fermatas.sort(key=lambda f: f.q_start)
    dedup_ferm: list[FermataMark] = []
    for f in ann.fermatas:
        if dedup_ferm and abs(dedup_ferm[-1].q_start - f.q_start) < 0.12:
            if f.q_end is not None and (dedup_ferm[-1].q_end is None or f.q_end > dedup_ferm[-1].q_end):
                dedup_ferm[-1].q_end = f.q_end
            continue
        dedup_ferm.append(f)
    ann.fermatas = dedup_ferm


def extract_score_annotations(
    path: Path | None,
    mei_xml: str | None = None,
    timemap: list[dict[str, Any]] | None = None,
) -> ScoreAnnotations:
    ann = ScoreAnnotations()
    if path is not None and path.is_file():
        _extract_from_partitura(path, ann)
        _extract_from_musicxml(path, ann)
        _extract_from_abc_text(path, ann)
    if mei_xml:
        _extract_from_mei(mei_xml, timemap, ann)
    _dedup_annotations(ann)
    return ann


def extract_annotation_labels(path: Path, limit: int = 12) -> list[str]:
    """Return up to `limit` deduplicated human-readable markings detected in `path`."""
    if not path.is_file():
        return []
    _, digest = _file_digest(path)
    cache_key = (digest, path.suffix.lower())
    with _CACHE_LOCK:
        cached = _ANNOT_CACHE.get(cache_key)
    if cached is None:
        mei_xml: str | None = None
        ext = path.suffix.lower()
        if ext in (".mei", ".abc", ".krn"):
            try:
                from . import engrave

                tk = engrave._toolkit({})
                engrave._load(tk, path)
                mei_xml = tk.getMEI()
            except Exception:
                mei_xml = None
        cached = extract_score_annotations(path, mei_xml=mei_xml, timemap=None)
        with _CACHE_LOCK:
            if len(_ANNOT_CACHE) >= _MAX_CACHE:
                _ANNOT_CACHE.pop(next(iter(_ANNOT_CACHE)))
            _ANNOT_CACHE[cache_key] = cached

    seen: set[str] = set()
    result: list[str] = []
    for _, _, label in sorted(cached.labels_chronological, key=lambda item: (round(item[0], 2), item[1])):
        key = label.lower()
        if key not in seen:
            seen.add(key)
            result.append(label)
            if len(result) >= limit:
                break
    return result


# ---------- Optional ROG Laptop GPU neural phrasing hook ----------


def _fetch_rog_expressive_plan(path: Path | None, transpose: int) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        from . import rog_client  # type: ignore[attr-defined]
    except ImportError:
        return None
    try:
        if not rog_client.configured():
            return None
        raw, digest = _file_digest(path)
        fmt = NOTATION_EXT.get(path.suffix.lower(), path.suffix.lstrip(".").lower())
        fn_id = id(getattr(rog_client, "expressive_plan", None))
        cache_key = (digest, fmt, transpose, fn_id)
        with _CACHE_LOCK:
            if cache_key in _ROG_CACHE:
                return _ROG_CACHE[cache_key]
        plan = rog_client.expressive_plan(raw, fmt, transpose=transpose)
        if not isinstance(plan, dict):
            plan = None
        with _CACHE_LOCK:
            if len(_ROG_CACHE) >= _MAX_CACHE:
                _ROG_CACHE.pop(next(iter(_ROG_CACHE)))
            _ROG_CACHE[cache_key] = plan
        return plan
    except Exception:
        return None


def phrasing_id(path: Path, transpose: int) -> str:
    """Changes when the ROG phrases this score differently, or stops or starts being there to phrase it."""
    plan = _fetch_rog_expressive_plan(path, transpose=transpose)
    if plan is None:
        return "local"
    return hashlib.blake2b(json.dumps(plan, sort_keys=True).encode(), digest_size=8).hexdigest()


# ---------- Subsystem 4: Agogic Beat-Tempo Curve B(q) & Canonical TempoMap ----------


def _measure_quarters_at(q: float, measures: list[MeasureSpan]) -> float:
    for m in measures:
        if m.q_start - 1e-4 <= q < m.q_end + 1e-4:
            return max(1.0, m.q_end - m.q_start)
    return 4.0


def build_tempo_map(
    ann: ScoreAnnotations,
    total_q: float,
    default_bpm: float = 120.0,
    rog_plan: dict[str, Any] | None = None,
) -> TempoMap:
    total_q = max(0.25, float(total_q))

    # Determine initial reference BPM
    initial_bpm = float(default_bpm) if default_bpm and default_bpm > 0 else 120.0
    for tm in ann.tempos:
        if tm.qstamp <= 0.15 and tm.kind in ("bpm", "word_bpm") and tm.bpm:
            initial_bpm = float(tm.bpm)
            break

    # Pre-resolve spans for rit. / accel.
    tempo_events = sorted(ann.tempos, key=lambda t: t.qstamp)
    resolved_ramps: list[tuple[float, float, float]] = []  # (q0, q1, factor_end)
    for i, tm in enumerate(tempo_events):
        if tm.kind not in ("rit", "accel"):
            continue
        q0 = max(0.0, tm.qstamp)
        next_ev_q = next((t2.qstamp for t2 in tempo_events[i + 1 :] if t2.qstamp > q0 + 0.12), None)
        if tm.q_end is not None and tm.q_end > q0 + 0.12:
            q1 = min(total_q, tm.q_end)
        elif next_ev_q is not None and next_ev_q - q0 <= 12.0:
            q1 = min(total_q, next_ev_q)
        else:
            two_bars = 2.0 * _measure_quarters_at(q0, ann.measures)
            q1 = min(total_q, q0 + two_bars)
        if q1 > q0 + 0.05:
            factor = 0.72 if tm.kind == "rit" else 1.22  # -28% for rit./rall., +22% for accel.
            resolved_ramps.append((q0, q1, factor))

    # Final-measure subtle cadence rit. (-12%) if score has >= 2 measures and no explicit ramp on last bar
    final_bar_rit: tuple[float, float] | None = None
    if len(ann.measures) >= 2 and total_q > 2.0:
        last_m = ann.measures[-1]
        q_last0 = max(0.0, last_m.q_start)
        q_last1 = max(q_last0 + 0.5, total_q)
        has_explicit = any(r0 < q_last1 and r1 > q_last0 for r0, r1, _ in resolved_ramps)
        if not has_explicit and q_last1 > q_last0 + 0.25:
            final_bar_rit = (q_last0, q_last1)

    # Resolve fermata spans: [(q_f0, q_breath, q_f1, is_final)]
    fermata_spans: list[tuple[float, float, float, bool]] = []
    for fm in ann.fermatas:
        q_f0 = max(0.0, min(fm.q_start, total_q - 0.125))
        raw_end = fm.q_end if fm.q_end is not None and fm.q_end > q_f0 + 0.05 else min(total_q, q_f0 + 1.0)
        q_f1 = min(total_q, max(q_f0 + 0.125, raw_end))
        is_final = q_f1 >= total_q - 1e-3
        q_breath = q_f1 if is_final else (q_f0 + 0.88 * (q_f1 - q_f0))
        fermata_spans.append((q_f0, q_breath, q_f1, is_final))

    # Optional neural tempo curve points [(q, bpm)]
    neural_tempos: list[tuple[float, float]] = []
    if rog_plan:
        raw_tc = rog_plan.get("tempo_curve") or rog_plan.get("beat_tempos")
        if isinstance(raw_tc, list):
            for item in raw_tc:
                if isinstance(item, dict) and "qstamp" in item and "bpm" in item:
                    try:
                        neural_tempos.append((float(item["qstamp"]), float(item["bpm"])))
                    except (TypeError, ValueError):
                        pass
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    try:
                        neural_tempos.append((float(item[0]), float(item[1])))
                    except (TypeError, ValueError):
                        pass
            neural_tempos.sort(key=lambda x: x[0])

    # Build beat grid knots
    knots: set[float] = {0.0, round(total_q, 6)}
    step = 0.125
    k_q = 0.0
    while k_q < total_q:
        knots.add(round(k_q, 6))
        k_q += step
    for m in ann.measures:
        if 0.0 <= m.q_start <= total_q:
            knots.add(round(m.q_start, 6))
        if 0.0 <= m.q_end <= total_q:
            knots.add(round(m.q_end, 6))
    for tm in tempo_events:
        if 0.0 <= tm.qstamp <= total_q:
            knots.add(round(tm.qstamp, 6))
    for r0, r1, _ in resolved_ramps:
        knots.add(round(r0, 6))
        knots.add(round(r1, 6))
    for q_f0, q_br, q_f1, _ in fermata_spans:
        knots.add(round(q_f0, 6))
        knots.add(round(q_br, 6))
        knots.add(round(q_f1, 6))

    sorted_q = sorted(knots)

    def base_bpm_at(q_mid: float) -> float:
        ref_bpm = initial_bpm
        cur_scale = 1.0
        active_ramp: tuple[float, float, float, float] | None = None  # (q0, q1, start_scale, end_scale)

        for tm in tempo_events:
            if tm.qstamp > q_mid + 1e-6:
                break
            if tm.kind in ("bpm", "word_bpm") and tm.bpm:
                ref_bpm = float(tm.bpm)
                cur_scale = 1.0
                active_ramp = None
            elif tm.kind == "tempo_i":
                ref_bpm = initial_bpm
                cur_scale = 1.0
                active_ramp = None
            elif tm.kind == "atempo":
                cur_scale = 1.0
                active_ramp = None
            elif tm.kind == "meno_mosso":
                ref_bpm = max(24.0, ref_bpm * 0.82)
                cur_scale = 1.0
                active_ramp = None
            elif tm.kind == "piu_mosso":
                ref_bpm = min(260.0, ref_bpm * 1.18)
                cur_scale = 1.0
                active_ramp = None
            elif tm.kind in ("rit", "accel"):
                match = next((r for r in resolved_ramps if abs(r[0] - tm.qstamp) < 1e-4), None)
                if match is not None:
                    r0, r1, factor = match
                    end_scale = cur_scale * factor
                    if q_mid <= r1:
                        active_ramp = (r0, r1, cur_scale, end_scale)
                    else:
                        cur_scale = end_scale
                        active_ramp = None

        if active_ramp is not None:
            r0, r1, s0, s1 = active_ramp
            alpha = max(0.0, min(1.0, (q_mid - r0) / max(1e-6, r1 - r0)))
            scale = s0 + (s1 - s0) * alpha
        else:
            scale = cur_scale

        bpm = ref_bpm * scale

        if final_bar_rit is not None and final_bar_rit[0] <= q_mid <= final_bar_rit[1]:
            f0, f1 = final_bar_rit
            alpha = max(0.0, min(1.0, (q_mid - f0) / max(1e-6, f1 - f0)))
            bpm *= 1.0 - 0.12 * alpha

        if neural_tempos:
            idx = bisect.bisect_right([p[0] for p in neural_tempos], q_mid) - 1
            n_bpm = neural_tempos[max(0, idx)][1]
            if 20.0 <= n_bpm <= 300.0:
                bpm = 0.65 * bpm + 0.35 * n_bpm

        return max(18.0, min(320.0, bpm))

    segments: list[TempoSegment] = []
    cur_ms = 0.0
    for i in range(len(sorted_q) - 1):
        q0, q1 = sorted_q[i], sorted_q[i + 1]
        t0, t1 = int(round(q0 * TICKS_PER_BEAT)), int(round(q1 * TICKS_PER_BEAT))
        if t1 <= t0:
            continue
        q_mid = 0.5 * (q0 + q1)
        bpm = base_bpm_at(q_mid)
        us_per_beat = int(round(60_000_000.0 / bpm))

        # Apply <fermata> stretch (1.65x hold + 90 ms breath)
        for q_f0, q_br, q_f1, is_final in fermata_spans:
            if q_f0 - 1e-5 <= q_mid <= q_f1 + 1e-5:
                span_q = max(1e-4, q_f1 - q_f0)
                base_span_ms = span_q * (60_000.0 / bpm)
                if is_final:
                    target_span_ms = FERMATA_HOLD * base_span_ms + FERMATA_BREATH_MS
                    us_per_beat = int(round((target_span_ms * 1000.0) / span_q))
                elif q_mid <= q_br:
                    hold_q = max(1e-4, q_br - q_f0)
                    target_hold_ms = FERMATA_HOLD * base_span_ms
                    us_per_beat = int(round((target_hold_ms * 1000.0) / hold_q))
                else:
                    breath_q = max(1e-4, q_f1 - q_br)
                    us_per_beat = int(round((FERMATA_BREATH_MS * 1000.0) / breath_q))
                break

        us_per_beat = max(50_000, min(8_000_000, us_per_beat))
        seg_ms = ((t1 - t0) * us_per_beat) / (1000.0 * TICKS_PER_BEAT)

        # Coalesce adjacent segments with identical tempo to keep Track 0 compact
        if segments and segments[-1].us_per_beat == us_per_beat and segments[-1].tick_end == t0:
            prev = segments[-1]
            prev.q_end = q1
            prev.tick_end = t1
            prev.ms_end = cur_ms + seg_ms
        else:
            segments.append(
                TempoSegment(
                    q_start=q0,
                    q_end=q1,
                    tick_start=t0,
                    tick_end=t1,
                    ms_start=cur_ms,
                    ms_end=cur_ms + seg_ms,
                    us_per_beat=us_per_beat,
                )
            )
        cur_ms += seg_ms

    tail_bpm = base_bpm_at(max(0.0, total_q - 0.05))
    tail_us = max(50_000, min(8_000_000, int(round(60_000_000.0 / tail_bpm))))
    return TempoMap(segments, tail_us_per_beat=tail_us)


# ---------- Subsystem 1 & 2: 16-Layer Velocity, Voicing, Phrasing & Gates ----------


def _resolve_hairpins(ann: ScoreAnnotations, total_q: float) -> list[tuple[float, float, float, float, int | None]]:
    """Return resolved hairpins: [(q_start, q_end, v_start, v_end, staff)]."""
    resolved: list[tuple[float, float, float, float, int | None]] = []
    level_marks = [d for d in ann.dynamics if d.kind in ("level", "fp")]

    def base_vel_before(q: float, staff: int | None) -> float:
        v = float(DYNAMIC_VELOCITIES["mf"])
        for d in level_marks:
            if d.qstamp > q + 0.05:
                break
            if d.staff is not None and staff is not None and d.staff != staff:
                continue
            if d.kind == "fp" and q > d.qstamp + 0.08 and d.after_velocity is not None:
                v = float(d.after_velocity)
            else:
                v = float(d.velocity)
        return v

    def swell(v0: float, direction: str) -> float:
        """Without a printed target. A decrescendo stays audible, unless the music already is softer."""
        return min(112.0, v0 + 18.0) if direction == "cresc" else max(min(42.0, v0), v0 - 18.0)

    for hp in ann.hairpins:
        q0 = max(0.0, hp.q_start)
        next_dyn = next(
            (
                d
                for d in level_marks
                if d.qstamp > q0 + 0.12 and (hp.staff is None or d.staff is None or d.staff == hp.staff)
            ),
            None,
        )
        if hp.q_end is not None and hp.q_end > q0 + 0.12:
            q1 = min(total_q, hp.q_end)
            # If a subito dynamic happens strictly inside the span, truncate before it
            if next_dyn is not None and next_dyn.subito and next_dyn.qstamp < q1:
                q1 = next_dyn.qstamp
        elif next_dyn is not None and next_dyn.qstamp - q0 <= 12.0:
            q1 = min(total_q, next_dyn.qstamp)
        else:
            q1 = min(total_q, q0 + 2.0 * _measure_quarters_at(q0, ann.measures))

        if q1 <= q0 + 0.05:
            continue

        v0 = base_vel_before(q0, hp.staff)
        # Hairpins which follow each other without a dynamic in between go on from where the last one ended
        last = next((r for r in reversed(resolved) if r[4] == hp.staff and r[1] <= q0 + 0.3), None)
        if last is not None and not any(
            last[0] + 0.12 < d.qstamp <= q0 + 0.05 and (d.staff is None or hp.staff is None or d.staff == hp.staff)
            for d in level_marks
        ):
            v0 = max(40.0, min(104.0, last[3]))
        # Check if an explicit dynamic lands near q1
        end_dyn = next(
            (
                d
                for d in level_marks
                if abs(d.qstamp - q1) <= 0.55 and (hp.staff is None or d.staff is None or d.staff == hp.staff)
            ),
            None,
        )
        if end_dyn is not None:
            target = float(end_dyn.velocity)
            if hp.direction == "cresc" and target > v0:
                v1 = target
            elif hp.direction == "dim" and target < v0:
                v1 = target
            else:
                v1 = swell(v0, hp.direction)
        else:
            v1 = swell(v0, hp.direction)
        resolved.append((q0, q1, v0, v1, hp.staff))
    return resolved


def _metric_and_phrase_offset(q: float, measures: list[MeasureSpan]) -> float:
    meas = None
    for m in measures:
        if m.q_start - 1e-3 <= q < m.q_end - 1e-4:
            meas = m
            break
    if meas is None and measures:
        meas = measures[-1]

    beats = meas.beats if meas else 4
    beat_type = meas.beat_type if meas else 4
    m_start = meas.q_start if meas else (math.floor(q / 4.0) * 4.0)
    m_len = max(1.0, (meas.q_end - meas.q_start) if meas else 4.0)

    # Metric-beat hierarchy: +4 downbeat, +1 secondary strong beat, -3 weak subdivision
    if beat_type == 8 and beats in (6, 9, 12):
        beat_unit_q = 1.5
        n_beats = beats // 3
    else:
        beat_unit_q = 4.0 / max(1, beat_type)
        n_beats = beats

    beat_pos = (q - m_start) / max(1e-6, beat_unit_q)
    nearest_beat = round(beat_pos)
    if abs(beat_pos) < 0.07:
        metric = 4.0
    elif abs(beat_pos - nearest_beat) > 0.09:
        metric = -3.0
    elif (n_beats == 4 and nearest_beat == 2) or (n_beats == 2 and nearest_beat == 1):
        metric = 1.0
    else:
        metric = 0.0

    # Gentle 4-bar phrase arch (±4 velocity contour)
    phrase_len_q = max(4.0, 4.0 * m_len)
    phase = (q % phrase_len_q) / phrase_len_q
    arch = -4.0 * math.cos(2.0 * math.pi * phase)
    return metric + arch


# ---------- Subsystem 3: Score-Driven & Harmonic Sustain Pedaling (CC64) ----------


def _is_vocal_label(label: str | None) -> bool:
    if not label:
        return False
    low = label.lower()
    return any(w in low for w in ("soprano", "alto", "tenor", "bass", "choir", "voice", "vocal")) and "piano" not in low


def _pedaled_staves(staves: list[dict[str, Any]], has_explicit_pedal: bool) -> set[int]:
    if not staves:
        return {1}
    all_nums = {int(s["n"]) for s in staves}
    if has_explicit_pedal or len(staves) <= 2:
        return all_nums
    piano_nums = {int(s["n"]) for s in staves if s.get("label") and "piano" in str(s["label"]).lower()}
    non_vocal = {int(s["n"]) for s in staves if not _is_vocal_label(s.get("label"))}
    return piano_nums or non_vocal or all_nums


def _build_pedal_events(
    notes: list[NoteEvent],
    ann: ScoreAnnotations,
    tempo_map: TempoMap,
    staves: list[dict[str, Any]],
    total_q: float,
    rog_plan: dict[str, Any] | None = None,
) -> dict[int, list[tuple[int, int]]]:
    explicit_marks = [p for p in ann.pedals if p.action in ("down", "up", "change")]
    target_staves = _pedaled_staves(staves, bool(explicit_marks))
    ped_notes = [n for n in notes if n.staff in target_staves]
    if not ped_notes:
        return {int(s["n"]): [] for s in staves}

    final_off_ms = max(n.off_ms for n in ped_notes)
    ms_events: list[tuple[float, int]] = []

    # Optional neural pedal events when score has no explicit pedal marks
    neural_pedals: list[tuple[float, int]] = []
    if not explicit_marks and rog_plan:
        raw_ped = rog_plan.get("pedals") or rog_plan.get("cc64")
        if isinstance(raw_ped, list):
            for item in raw_ped:
                if isinstance(item, dict) and "value" in item:
                    val = max(0, min(127, int(item["value"])))
                    if "time_ms" in item:
                        neural_pedals.append((float(item["time_ms"]), val))
                    elif "qstamp" in item:
                        neural_pedals.append((tempo_map.q_to_ms(float(item["qstamp"])), val))

    if explicit_marks:
        pedal_down = False
        for pm in explicit_marks:
            t_ms = tempo_map.q_to_ms(pm.qstamp)
            if pm.action == "down":
                if pedal_down:
                    ms_events.append((t_ms, 0))
                    ms_events.append((t_ms + REPEDAL_GAP_MS, PEDAL_DEPTH))
                else:
                    ms_events.append((t_ms + 15.0, PEDAL_DEPTH))
                    pedal_down = True
            elif pm.action == "change":
                ms_events.append((t_ms, 0))
                ms_events.append((t_ms + REPEDAL_GAP_MS, PEDAL_DEPTH))
                pedal_down = True
            elif pm.action == "up":
                if pedal_down:
                    ms_events.append((t_ms, 0))
                    pedal_down = False
        if pedal_down:
            ms_events.append((final_off_ms, 0))

    elif neural_pedals:
        ms_events.extend(sorted(neural_pedals, key=lambda x: x[0]))
        if ms_events and ms_events[-1][1] >= 64:
            ms_events.append((final_off_ms, 0))

    else:
        # Clean harmonic-change sustain pedaling for piano passages
        senza_spans: list[tuple[float, float]] = []
        active_senza: float | None = None
        for pm in ann.pedals:
            if pm.action == "senza" and active_senza is None:
                active_senza = pm.qstamp
            elif pm.action in ("con", "down") and active_senza is not None:
                senza_spans.append((active_senza, pm.qstamp))
                active_senza = None
        if active_senza is not None:
            senza_spans.append((active_senza, total_q + 4.0))

        def in_senza(q: float) -> bool:
            return any(s0 - 0.05 <= q < s1 for s0, s1 in senza_spans)

        # Group pedaled notes by base beat cluster
        clusters: list[tuple[float, list[NoteEvent]]] = []
        for n in sorted(ped_notes, key=lambda x: (x.q_base, x.pitch)):
            if clusters and abs(clusters[-1][0] - n.q_base) <= 0.08:
                clusters[-1][1].append(n)
            else:
                clusters.append((n.q_base, [n]))

        measure_starts = [m.q_start for m in ann.measures]

        def is_downbeat(q: float) -> bool:
            return any(abs(q - mq) <= 0.08 for mq in measure_starts)

        def is_staccato_or_leggiero(q: float, c_notes: list[NoteEvent]) -> bool:
            # Active leggiero character?
            char = "normal"
            for cm in ann.characters:
                if cm.qstamp <= q + 0.05:
                    char = cm.character
            if char == "leggiero":
                return True
            for n in c_notes:
                meta = ann.note_meta_by_id.get(n.note_id)
                if meta and ("staccato" in meta.articulations or "staccatissimo" in meta.articulations):
                    return True
            return False

        def is_dense_scalar_run(idx: int, q: float) -> bool:
            # >= 4 rapid stepwise upper-register notes inside 1 beat -> avoid blurring scalar run
            window_pitches: list[int] = []
            j = idx
            while j < len(clusters) and clusters[j][0] < q + 1.0 - 1e-3:
                top_p = max(x.pitch for x in clusters[j][1])
                window_pitches.append(top_p)
                j += 1
            if len(window_pitches) < 4:
                return False
            stepwise = sum(1 for a, b in zip(window_pitches, window_pitches[1:]) if 1 <= abs(b - a) <= 2)
            return stepwise >= 3

        pedal_down = False
        held_pcs: set[int] = set()
        held_bass_pc: int | None = None
        last_cluster_max_off_ms = 0.0

        for idx, (q_c, c_notes) in enumerate(clusters):
            t_beat_ms = tempo_map.q_to_ms(q_c)
            c_max_off_ms = max(x.off_ms for x in c_notes)

            # Lift on rests between clusters
            if pedal_down and t_beat_ms > last_cluster_max_off_ms + 35.0:
                ms_events.append((last_cluster_max_off_ms, 0))
                pedal_down = False
                held_pcs.clear()
                held_bass_pc = None

            last_cluster_max_off_ms = max(last_cluster_max_off_ms, c_max_off_ms)

            # Skip pedaling on senza pedale, staccato/leggiero, or dense scalar runs
            if in_senza(q_c) or is_staccato_or_leggiero(q_c, c_notes) or is_dense_scalar_run(idx, q_c):
                if pedal_down:
                    ms_events.append((t_beat_ms, 0))
                    pedal_down = False
                    held_pcs.clear()
                    held_bass_pc = None
                continue

            new_pcs = {x.pitch % 12 for x in c_notes}
            lowest = min(x.pitch for x in c_notes)
            bass_pc = (lowest % 12) if (lowest <= 62 or len(c_notes) >= 2) else held_bass_pc

            # Detect harmonic / bass root change or semitone clash against pedaled strings
            semitone_clash = any(((pc - 1) % 12 in held_pcs) or ((pc + 1) % 12 in held_pcs) for pc in (new_pcs - held_pcs))
            bass_changed = bass_pc is not None and held_bass_pc is not None and bass_pc != held_bass_pc
            downbeat_new = is_downbeat(q_c) and (not pedal_down or new_pcs != held_pcs)
            chord_shift = len(c_notes) >= 2 and not new_pcs.issubset(held_pcs) and len(held_pcs) >= 2

            next_q = clusters[idx + 1][0] if idx + 1 < len(clusters) else total_q
            span_ms = max(c_max_off_ms - t_beat_ms, tempo_map.q_to_ms(next_q) - t_beat_ms)

            if not pedal_down:
                if span_ms >= 160.0:
                    ms_events.append((t_beat_ms + 22.0, PEDAL_DEPTH))
                    pedal_down = True
                    held_pcs = set(new_pcs)
                    held_bass_pc = bass_pc
            elif bass_changed or semitone_clash or chord_shift or downbeat_new:
                # Re-pedal ~30 ms after chord/bass root attack for clean legato resonance
                if span_ms >= 140.0:
                    ms_events.append((t_beat_ms, 0))
                    ms_events.append((t_beat_ms + REPEDAL_GAP_MS, PEDAL_DEPTH))
                    held_pcs = set(new_pcs)
                    held_bass_pc = bass_pc
                else:
                    ms_events.append((t_beat_ms, 0))
                    pedal_down = False
                    held_pcs.clear()
                    held_bass_pc = None
            else:
                held_pcs |= new_pcs
                if held_bass_pc is None:
                    held_bass_pc = bass_pc

        if pedal_down:
            ms_events.append((final_off_ms, 0))

    # Convert millisecond pedal events to sorted, deduplicated MIDI ticks
    tick_events: list[tuple[int, int]] = []
    last_val: int | None = None
    for t_ms, val in sorted(ms_events, key=lambda x: (x[0], x[1])):
        tk_pos = tempo_map.ms_to_tick(max(0.0, t_ms))
        if tick_events and tick_events[-1][0] == tk_pos:
            tick_events[-1] = (tk_pos, val)
            last_val = val
        elif val != last_val:
            tick_events.append((tk_pos, val))
            last_val = val

    return {
        int(s["n"]): (list(tick_events) if int(s["n"]) in target_staves else [])
        for s in staves
    }


# ---------- Master Performance Plan Builder ----------


def build_performance_plan(
    path: Path | None,
    mei_xml: str,
    base_timemap: list[dict[str, Any]],
    pitches: dict[str, int],
    note_staff: dict[str, int],
    staves: list[dict[str, Any]],
    transpose: int = 0,
) -> PerformancePlan:
    ann = extract_score_annotations(path, mei_xml=mei_xml, timemap=base_timemap)
    rog_plan = _fetch_rog_expressive_plan(path, transpose=transpose)

    # Extract raw note intervals from Verovio's timemap
    open_notes: dict[str, float] = {}
    raw_notes: list[NoteEvent] = []
    max_q = 0.0
    default_bpm = 120.0
    for entry in base_timemap:
        if "tempo" in entry and entry["tempo"]:
            default_bpm = float(entry["tempo"])
            break

    for entry in base_timemap:
        q = float(entry.get("qstamp", 0.0))
        max_q = max(max_q, q)
        for nid in entry.get("off", []):
            q_on = open_notes.pop(nid, None)
            if q_on is not None and nid in pitches:
                meta = ann.note_meta_by_id.get(nid)
                raw_notes.append(
                    NoteEvent(
                        note_id=nid,
                        staff=note_staff.get(nid, 1),
                        pitch=pitches[nid],
                        q_on=q_on,
                        q_off=max(q_on + 0.03125, q),
                        q_base=q_on,
                        chord_id=meta.chord_id if meta else None,
                        ornament=meta.ornament if meta else None,
                    )
                )
        for nid in entry.get("on", []):
            if nid in pitches:
                open_notes[nid] = q

    for nid, q_on in open_notes.items():
        meta = ann.note_meta_by_id.get(nid)
        raw_notes.append(
            NoteEvent(
                note_id=nid,
                staff=note_staff.get(nid, 1),
                pitch=pitches[nid],
                q_on=q_on,
                q_off=q_on + 0.5,
                q_base=q_on,
                chord_id=meta.chord_id if meta else None,
                ornament=meta.ornament if meta else None,
            )
        )
        max_q = max(max_q, q_on + 0.5)

    # Normalize chord q_base (removes Verovio's internal arpeggio qstamp offset so our 18ms roll is exact)
    by_chord: dict[str, list[NoteEvent]] = {}
    for n in raw_notes:
        if n.chord_id:
            by_chord.setdefault(n.chord_id, []).append(n)
    for members in by_chord.values():
        q_min = min(m.q_on for m in members)
        q_max_off = max(m.q_off for m in members)
        for m in members:
            m.q_base = q_min
            m.q_off = max(m.q_off, q_max_off)

    # Propagate MusicXML positional arpeggiate / slur / articulation flags onto matching notes
    for n in raw_notes:
        meta = ann.note_meta_by_id.setdefault(n.note_id, NoteMeta())
        if not meta.arpeggiate:
            for st_a, q_a in ann.arpeg_qstamps:
                if (st_a is None or st_a == n.staff) and abs(n.q_base - q_a) <= 0.12:
                    meta.arpeggiate = True
                    break
        if not meta.slur_continue and not meta.slur_end:
            for st_s, qs0, qs1 in ann.slur_spans:
                if st_s is None or st_s == n.staff:
                    if qs0 - 0.06 <= n.q_base < qs1 - 0.06:
                        meta.slur_continue = True
                        break
                    if abs(n.q_base - qs1) <= 0.06:
                        meta.slur_end = True
        for st_art, q_art, arts in ann.note_artics_by_pos:
            if (st_art is None or st_art == n.staff) and abs(n.q_base - q_art) <= 0.08:
                meta.articulations |= arts

    raw_notes.sort(key=lambda n: (n.q_base, n.staff, n.pitch, n.note_id))

    # Build canonical TempoMap
    tempo_map = build_tempo_map(ann, total_q=max_q, default_bpm=default_bpm, rog_plan=rog_plan)

    # Notes which another pitch follows directly on the same staff (slurred, they run into it). Looked up by where
    # each note ends, so a held voice on the staff doesn't hide the slur of a moving one.
    notes_by_staff: dict[int, list[NoteEvent]] = {}
    for n in raw_notes:
        notes_by_staff.setdefault(n.staff, []).append(n)

    next_diff_pitch_contiguous: set[str] = set()
    for st_notes in notes_by_staff.values():
        onsets = [n.q_base for n in st_notes]  # sorted, as raw_notes is
        for n in st_notes:
            lo, hi = bisect.bisect_left(onsets, n.q_off - 0.08), bisect.bisect_right(onsets, n.q_off + 0.08)
            following = {x.pitch for x in st_notes[lo:hi] if x.q_base > n.q_base}
            if following and n.pitch not in following:
                next_diff_pitch_contiguous.add(n.note_id)

    # Group simultaneous onset clusters across ALL staves for melody-top & bass voicing
    clusters: list[list[NoteEvent]] = []
    for n in raw_notes:
        if clusters and abs(clusters[-1][0].q_base - n.q_base) <= 0.08:
            clusters[-1].append(n)
        else:
            clusters.append([n])

    voicing_delta: dict[str, float] = {}
    for cl in clusters:
        if len(cl) >= 2:
            hi_p = max(x.pitch for x in cl)
            lo_p = min(x.pitch for x in cl)
            for x in cl:
                if x.pitch == hi_p:
                    voicing_delta[x.note_id] = 9.0  # Melody-top voicing (+9)
                elif x.pitch == lo_p and lo_p < hi_p:
                    voicing_delta[x.note_id] = 4.0  # Bass root foundation (+4)
                elif len(cl) >= 3:
                    voicing_delta[x.note_id] = -5.0  # Soft inner chord voices (-5)

    # Arpeggio roll offsets (+18 ms per note bottom-to-top)
    arpeg_offset_ms: dict[str, float] = {}
    for cl in clusters:
        arp_members = [x for x in cl if ann.note_meta_by_id.get(x.note_id, NoteMeta()).arpeggiate]
        if len(arp_members) >= 2:
            arp_sorted = sorted(arp_members, key=lambda x: (x.pitch, x.staff))
            for idx, x in enumerate(arp_sorted):
                arpeg_offset_ms[x.note_id] = ARPEGGIO_STEP_MS * idx

    # Resolved hairpins for smooth continuous velocity envelopes
    resolved_hairpins = _resolve_hairpins(ann, max_q)
    level_marks = [d for d in ann.dynamics if d.kind in ("level", "fp")]
    accent_marks = [d for d in ann.dynamics if d.kind == "accent"]

    # Optional ROG neural note predictions
    neural_notes = rog_plan.get("notes") if isinstance(rog_plan, dict) and isinstance(rog_plan.get("notes"), list) else None

    # Fermata end beats that precede further music (for 90 ms breath release)
    fermata_breath_ends = [
        (fm.q_end if fm.q_end is not None else fm.q_start + 1.0)
        for fm in ann.fermatas
        if (fm.q_end if fm.q_end is not None else fm.q_start + 1.0) < max_q - 1e-3
    ]

    for idx, n in enumerate(raw_notes):
        q = n.q_base
        meta = ann.note_meta_by_id.get(n.note_id, NoteMeta())

        # 1. Baseline dynamic + post-hairpin level
        vel = float(DYNAMIC_VELOCITIES["mf"])
        last_dyn_q = -1.0
        for d in level_marks:
            if d.qstamp > q + 0.06:
                break
            if d.staff is not None and d.staff != n.staff and len(staves) > 2:
                continue
            if d.kind == "fp":
                if abs(q - d.qstamp) <= 0.08:
                    vel = float(d.velocity)
                elif d.after_velocity is not None:
                    vel = float(d.after_velocity)
            else:
                vel = float(d.velocity)
            last_dyn_q = d.qstamp

        # Carry completed hairpin target if no newer dynamic mark appeared after it
        for h0, h1, v0, v1, h_st in resolved_hairpins:
            if h_st is not None and h_st != n.staff and len(staves) > 2:
                continue
            if h1 <= q + 1e-4 and h1 > last_dyn_q + 0.08:
                vel = v1
            elif h0 - 0.04 <= q <= h1 + 0.04:
                alpha = max(0.0, min(1.0, (q - h0) / max(1e-6, h1 - h0)))
                vel = v0 + (v1 - v0) * alpha

        # Onset accents: sfz / fz / rfz (+22)
        for ac in accent_marks:
            if abs(q - ac.qstamp) <= 0.10 and (ac.staff is None or ac.staff == n.staff or len(staves) <= 2):
                vel += float(ac.velocity)
                break

        # Active expression character
        char = "normal"
        for cm in ann.characters:
            if cm.qstamp <= q + 0.06 and (cm.staff is None or cm.staff == n.staff or len(staves) <= 2):
                char = cm.character

        if char == "dolce":
            vel *= 0.85  # -15% into Salamander's soft felt layers 1-4
        elif char == "leggiero":
            vel *= 0.92  # -8% light touch
        elif char == "pesante" or "marcato" in meta.articulations:
            vel *= 1.12  # +12% weight

        if "accent" in meta.articulations:
            vel += 10.0

        # Human pianist voicing + metric hierarchy + 4-bar phrase arch
        vel += voicing_delta.get(n.note_id, 0.0)
        vel += _metric_and_phrase_offset(q, ann.measures)

        # Articulation gate ratio
        legato = False
        if "staccatissimo" in meta.articulations:
            gate = 0.28
        elif "staccato" in meta.articulations:
            gate = 0.46
        elif meta.slur_continue and n.note_id in next_diff_pitch_contiguous:
            gate = 1.02
            legato = True
        elif "tenuto" in meta.articulations:
            gate = 1.00
        elif char == "leggiero":
            gate = 0.72
        elif char == "pesante" or "marcato" in meta.articulations:
            gate = 0.98
        elif meta.slur_end:
            gate = 0.88
        else:
            gate = 0.94

        # Blend optional ROG GPU neural phrasing (60% score rules / 40% neural)
        if neural_notes:
            nn_item = None
            if idx < len(neural_notes) and isinstance(neural_notes[idx], dict):
                cand = neural_notes[idx]
                if cand.get("pitch") in (None, n.pitch):
                    nn_item = cand
            if nn_item is None:
                for cand in neural_notes:
                    if isinstance(cand, dict) and cand.get("pitch") == n.pitch:
                        cq = cand.get("qstamp", cand.get("onset"))
                        if cq is not None and abs(float(cq) - q) <= 0.12:
                            nn_item = cand
                            break
            if nn_item is not None:
                if "velocity" in nn_item and nn_item["velocity"] is not None:
                    vel = 0.60 * vel + 0.40 * float(nn_item["velocity"])
                ng = nn_item.get("gate", nn_item.get("duration_ratio"))
                if ng is not None and not legato:  # a slur is printed, so nothing may detach its notes
                    gate = max(0.20, min(1.05, 0.60 * gate + 0.40 * float(ng)))

        n.velocity = max(12, min(124, int(round(vel))))

        # Compute exact onset and gated offset on canonical TempoMap
        base_on_ms = tempo_map.q_to_ms(n.q_base if meta.arpeggiate else n.q_on)
        base_off_ms = tempo_map.q_to_ms(n.q_off)
        roll_ms = arpeg_offset_ms.get(n.note_id, 0.0)
        target_on_ms = base_on_ms + min(roll_ms, max(0.0, 0.65 * (base_off_ms - base_on_ms)))

        # Leave 90 ms acoustic breath if note ends at a mid-score fermata boundary
        if any(abs(n.q_off - fb) <= 0.06 for fb in fermata_breath_ends):
            base_off_ms = max(target_on_ms + 60.0, base_off_ms - FERMATA_BREATH_MS)

        raw_dur_ms = max(40.0, base_off_ms - target_on_ms)
        min_gate_ms = 35.0 if gate <= 0.30 else (45.0 if gate <= 0.50 else 55.0)
        gated_dur_ms = max(min_gate_ms, raw_dur_ms * gate)
        target_off_ms = target_on_ms + gated_dur_ms

        # A breath mark or a caesura takes the end of its note away
        for mark, (pause_ms, share) in PAUSES.items():
            if mark in meta.articulations:
                pause = min(pause_ms, share * (base_off_ms - target_on_ms))
                target_off_ms = min(target_off_ms, max(target_on_ms + min_gate_ms, base_off_ms - pause))

        n.on_tick = tempo_map.ms_to_tick(target_on_ms)
        n.off_tick = max(n.on_tick + 2, tempo_map.ms_to_tick(target_off_ms))

    # A tied note is held into the next one: one key press, lasting to the end of the last note
    by_id = {n.note_id: n for n in raw_notes}
    held_into = {
        a: b
        for a, b in ann.ties.items()
        if a in by_id and b in by_id and by_id[a].pitch == by_id[b].pitch and abs(by_id[a].q_off - by_id[b].q_on) <= 0.08
    }
    continuations = set(held_into.values())
    for a, b in held_into.items():
        by_id[a].off_tick = max(by_id[a].on_tick + 1, by_id[b].on_tick)

    # Same-staff same-pitch re-articulation guard: never overlap identical pitch on same channel
    for st_notes in notes_by_staff.values():
        by_pitch: dict[int, list[NoteEvent]] = {}
        for n in st_notes:
            by_pitch.setdefault(n.pitch, []).append(n)
        for p_list in by_pitch.values():
            p_list.sort(key=lambda x: (x.on_tick, x.off_tick))
            for i in range(len(p_list) - 1):
                cur_n, nxt_n = p_list[i], p_list[i + 1]
                if nxt_n.on_tick <= cur_n.on_tick:
                    nxt_n.on_tick = cur_n.on_tick + 2
                    nxt_n.off_tick = max(nxt_n.on_tick + 2, nxt_n.off_tick)
                if cur_n.off_tick >= nxt_n.on_tick and held_into.get(cur_n.note_id) != nxt_n.note_id:
                    cur_n.off_tick = max(cur_n.on_tick + 1, nxt_n.on_tick - 1)

    for n in raw_notes:
        n.on_ms = round(tempo_map.tick_to_ms(n.on_tick), 2)
        n.off_ms = round(tempo_map.tick_to_ms(n.off_tick), 2)

    pedals_by_staff = _build_pedal_events(raw_notes, ann, tempo_map, staves, max_q, rog_plan=rog_plan)
    # The sheet highlights every printed note in turn; the piano plays a tied group as one
    warped_tm, duration_ms = _build_warped_timemap(base_timemap, raw_notes, tempo_map)
    for n in raw_notes:
        if n.note_id in held_into and n.note_id not in continuations:
            last = n.note_id
            while last in held_into:
                last = held_into[last]
            n.off_tick, n.off_ms, n.q_off = by_id[last].off_tick, by_id[last].off_ms, by_id[last].q_off

    return PerformancePlan(
        tempo_map=tempo_map,
        notes=[n for n in raw_notes if n.note_id not in continuations],
        pedals_by_staff=pedals_by_staff,
        timemap=warped_tm,
        duration_ms=duration_ms,
    )


# ---------- Canonical Warped Timemap & MIDI Serialization ----------


def _build_warped_timemap(
    base_timemap: list[dict[str, Any]],
    notes: list[NoteEvent],
    tempo_map: TempoMap,
) -> tuple[list[dict[str, Any]], float]:
    # Bucket events by integer tick so simultaneous measureOn / off / on merge cleanly
    buckets: dict[int, dict[str, Any]] = {}

    def bucket(tk_pos: int, q_hint: float | None = None) -> dict[str, Any]:
        b = buckets.get(tk_pos)
        if b is None:
            b = {
                "tstamp": round(tempo_map.tick_to_ms(tk_pos), 2),
                "qstamp": round(tk_pos / TICKS_PER_BEAT, 6) if q_hint is None else q_hint,
                "off": [],
                "on": [],
            }
            buckets[tk_pos] = b
        elif q_hint is not None and "qstamp_explicit" not in b:
            b["qstamp"] = q_hint
            b["qstamp_explicit"] = True
        return b

    last_tempo_rounded: float | None = None
    for entry in base_timemap:
        mid = entry.get("measureOn")
        if mid:
            q = float(entry.get("qstamp", 0.0))
            tk_pos = tempo_map.q_to_tick(q)
            b = bucket(tk_pos, q_hint=q)
            b["measureOn"] = mid
            bpm_now = round(tempo_map.bpm_at_q(q), 2)
            if last_tempo_rounded is None or abs(bpm_now - last_tempo_rounded) >= 0.5:
                b["tempo"] = bpm_now
                last_tempo_rounded = bpm_now

    for n in notes:
        b_on = bucket(n.on_tick, q_hint=n.q_on)
        b_on["on"].append(n.note_id)
        b_off = bucket(n.off_tick)
        b_off["off"].append(n.note_id)

    # Ensure opening entry carries tempo
    if buckets:
        first_tk = min(buckets)
        if "tempo" not in buckets[first_tk]:
            buckets[first_tk]["tempo"] = round(tempo_map.bpm_at_q(0.0), 2)

    # Sort strictly ascending by tstamp (merging if two ticks rounded to identical 0.01 ms)
    out: list[dict[str, Any]] = []
    for tk_pos in sorted(buckets):
        raw_b = buckets[tk_pos]
        entry_out: dict[str, Any] = {
            "tstamp": raw_b["tstamp"],
            "qstamp": raw_b["qstamp"],
        }
        if "measureOn" in raw_b:
            entry_out["measureOn"] = raw_b["measureOn"]
        if "tempo" in raw_b:
            entry_out["tempo"] = raw_b["tempo"]
        if raw_b["off"]:
            entry_out["off"] = raw_b["off"]
        if raw_b["on"]:
            entry_out["on"] = raw_b["on"]

        if out and out[-1]["tstamp"] == entry_out["tstamp"]:
            prev = out[-1]
            if "measureOn" in entry_out:
                prev["measureOn"] = entry_out["measureOn"]
            if "tempo" in entry_out:
                prev["tempo"] = entry_out["tempo"]
            if "off" in entry_out:
                prev.setdefault("off", []).extend(entry_out["off"])
            if "on" in entry_out:
                prev.setdefault("on", []).extend(entry_out["on"])
        else:
            out.append(entry_out)

    duration_ms = out[-1]["tstamp"] if out else 0.0
    return out, duration_ms


def staff_channel(staff_index_zero_based: int) -> int:
    # Skip MIDI channel 9 (GM percussion)
    ch = staff_index_zero_based % 15
    return ch if ch < 9 else ch + 1


VOLUME_CC = 7
VOLUME_FULL = 100  # the General MIDI default, i.e. how loud a staff is without a volume message


def set_track_volume(track: mido.MidiTrack, channel: int, percent: int) -> None:
    """Make one staff quieter: channel volume at the start of its track, so it keeps its dynamics and touch."""
    value = round(VOLUME_FULL * percent / 100)
    track.insert(0, mido.Message("control_change", channel=channel, control=VOLUME_CC, value=value, time=0))


def _ornament_subevents(n: NoteEvent, tempo_map: TempoMap) -> list[tuple[int, int, int, int]]:
    """Realize mordent / trill / turn as [(on_tick, off_tick, pitch, velocity)], keeping first onset at n.on_tick."""
    dur_ms = n.off_ms - n.on_ms
    if not n.ornament or dur_ms < 220.0 or (n.off_tick - n.on_tick) < 12:
        return [(n.on_tick, n.off_tick, n.pitch, n.velocity)]

    upper = min(108, n.pitch + 2)
    lower = max(21, n.pitch - 2)
    step_ms = 55.0

    if n.ornament in ("mordent", "inverted-mordent"):
        aux = upper if n.ornament == "inverted-mordent" else lower
        t1 = tempo_map.ms_to_tick(n.on_ms + step_ms)
        t2 = tempo_map.ms_to_tick(n.on_ms + 2.0 * step_ms)
        if n.on_tick + 2 < t1 < t2 - 1 < n.off_tick - 2:
            return [
                (n.on_tick, t1 - 1, n.pitch, n.velocity),
                (t1, t2 - 1, aux, max(12, n.velocity - 6)),
                (t2, n.off_tick, n.pitch, max(12, n.velocity - 2)),
            ]
    elif n.ornament == "turn":
        s = min(60.0, dur_ms * 0.18)
        t1 = tempo_map.ms_to_tick(n.on_ms + s)
        t2 = tempo_map.ms_to_tick(n.on_ms + 2.0 * s)
        t3 = tempo_map.ms_to_tick(n.on_ms + 3.0 * s)
        if n.on_tick + 1 < t1 < t2 < t3 < n.off_tick - 2:
            return [
                (n.on_tick, t1 - 1, n.pitch, n.velocity),
                (t1, t2 - 1, upper, max(12, n.velocity - 5)),
                (t2, t3 - 1, n.pitch, max(12, n.velocity - 4)),
                (t3, n.off_tick, lower, max(12, n.velocity - 6)),
            ]
    elif n.ornament == "trill":
        # Start on principal note at exact n.on_tick so timemap & MIDI onset stay identical
        n_flutters = min(6, int((dur_ms * 0.65) // 65.0))
        if n_flutters >= 2:
            events: list[tuple[int, int, int, int]] = []
            cur_tk = n.on_tick
            for k in range(n_flutters):
                nxt_tk = tempo_map.ms_to_tick(n.on_ms + (k + 1) * 62.0)
                if nxt_tk <= cur_tk + 1 or nxt_tk >= n.off_tick - 4:
                    break
                p = n.pitch if k % 2 == 0 else upper
                v = n.velocity if k == 0 else max(12, n.velocity - 5)
                events.append((cur_tk, nxt_tk - 1, p, v))
                cur_tk = nxt_tk
            events.append((cur_tk, n.off_tick, n.pitch, max(12, n.velocity - 3)))
            return events

    return [(n.on_tick, n.off_tick, n.pitch, n.velocity)]


def render_expressive_midi(
    plan: PerformancePlan,
    staves: list[dict[str, Any]],
    mute: frozenset[int] = frozenset(),
    levels: dict[int, int] | None = None,
) -> bytes:
    mid = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)

    # Track 0: tempo curve only (no note_ons, matching Verovio's track layout)
    tempo_track = mido.MidiTrack()
    mid.tracks.append(tempo_track)
    prev_tk = 0
    for seg in plan.tempo_map.segments:
        delta = max(0, seg.tick_start - prev_tk)
        tempo_track.append(mido.MetaMessage("set_tempo", tempo=seg.us_per_beat, time=delta))
        prev_tk = seg.tick_start
    if plan.tempo_map.segments:
        last_seg = plan.tempo_map.segments[-1]
        if last_seg.us_per_beat != plan.tempo_map.tail_us_per_beat:
            delta = max(0, last_seg.tick_end - prev_tk)
            tempo_track.append(mido.MetaMessage("set_tempo", tempo=plan.tempo_map.tail_us_per_beat, time=delta))

    # Group notes by staff
    by_staff: dict[int, list[NoteEvent]] = {}
    for n in plan.notes:
        by_staff.setdefault(n.staff, []).append(n)

    staff_list = staves if staves else [{"n": s, "label": None} for s in sorted(by_staff) or [1]]

    for idx, s_info in enumerate(staff_list):
        staff_n = int(s_info["n"])
        ch = staff_channel(idx)
        is_muted = staff_n in mute

        tr = mido.MidiTrack()
        mid.tracks.append(tr)
        if s_info.get("label"):
            tr.append(mido.MetaMessage("track_name", name=str(s_info["label"]), time=0))
        tr.append(mido.Message("program_change", channel=ch, program=0, time=0))
        tr.append(mido.Message("control_change", channel=ch, control=91, value=REVERB_SEND, time=0))

        # Absolute tick events: (tick, priority, mido.Message)
        # Priority order at same tick: note_off (0) -> pedal CC64 (1) -> note_on (2)
        abs_events: list[tuple[int, int, int, mido.Message]] = []
        seq_ord = 0

        for ped_tk, ped_val in plan.pedals_by_staff.get(staff_n, []):
            abs_events.append(
                (ped_tk, 1, seq_ord, mido.Message("control_change", channel=ch, control=64, value=ped_val, time=0))
            )
            seq_ord += 1

        for n in by_staff.get(staff_n, []):
            for on_tk, off_tk, pitch, vel in _ornament_subevents(n, plan.tempo_map):
                out_vel = 0 if is_muted else vel
                abs_events.append(
                    (on_tk, 2, seq_ord, mido.Message("note_on", channel=ch, note=pitch, velocity=out_vel, time=0))
                )
                seq_ord += 1
                abs_events.append(
                    (off_tk, 0, seq_ord, mido.Message("note_off", channel=ch, note=pitch, velocity=0, time=0))
                )
                seq_ord += 1

        abs_events.sort(key=lambda item: (item[0], item[1], item[2]))
        cur_tk = 0
        for ev_tk, _, _, msg in abs_events:
            msg.time = max(0, ev_tk - cur_tk)
            tr.append(msg)
            cur_tk = max(cur_tk, ev_tk)
        if levels and staff_n in levels:
            set_track_volume(tr, ch, levels[staff_n])

    if mid.tracks:
        longest = max(mid.tracks, key=lambda t: sum(m.time for m in t))
        longest.append(mido.MetaMessage("marker", text="tail", time=int(TICKS_PER_BEAT * TAIL_BEATS)))

    buf = io.BytesIO()
    mid.save(file=buf)
    return buf.getvalue()
