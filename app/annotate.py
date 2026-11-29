"""Open-source sheet music annotation reader & MusicXML enricher.

Tier 1 (always-on CPU, 0 MB extra weights):
  - Full-page RapidOCR (bundled via homr) classifying tempo headers, metronome marks,
    agogic/rubato markings, expression text, dynamic swells, discrete dynamics, and pedals.
  - OpenCV morphological line-pair detector for < (crescendo) and > (diminuendo) hairpins
    plus pedal release (*) glyph fallback.
Tier 2 (opt-in local open-weight VLM via Ollama, e.g. qwen2.5vl:3b / qwen3-vl:4b):
  - Grounded [x1, y1, x2, y2] JSON annotation fusion over stdlib urllib.request.

All detected markings snap to exact measures and beat offsets via homr's
<!-- imgpos: x, y --> note coordinate comments.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config, hairpins, lyrics
from .config import OLLAMA_MODEL, OLLAMA_URL

log = logging.getLogger(__name__)

OLLAMA_TIMEOUT_S = float(os.environ.get("OLLAMA_TIMEOUT_S", "25.0"))
PDF_RENDER_DPI = 300  # Matches homr.pdf_utils.render_pdf_to_image(dpi=300)

_IMGPOS_RE = re.compile(r"imgpos:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)")

# Ordered longest-first so compound tempo markings match before single words.
TEMPO_HEADERS: tuple[tuple[str, str, int], ...] = (
    ("allegro vivace", "Allegro vivace", 144),
    ("molto allegro", "Molto allegro", 148),
    ("allegro molto", "Allegro molto", 148),
    ("allegro moderato", "Allegro moderato", 118),
    ("andante cantabile", "Andante cantabile", 76),
    ("adagio sostenuto", "Adagio sostenuto", 56),
    ("prestissimo", "Prestissimo", 192),
    ("vivacissimo", "Vivacissimo", 164),
    ("allegretto", "Allegretto", 112),
    ("andantino", "Andantino", 84),
    ("larghetto", "Larghetto", 63),
    ("moderato", "Moderato", 100),
    ("maestoso", "Maestoso", 84),
    ("con moto", "Con moto", 108),
    ("allegro", "Allegro", 132),
    ("andante", "Andante", 76),
    ("vivace", "Vivace", 152),
    ("presto", "Presto", 176),
    ("adagio", "Adagio", 60),
    ("lento", "Lento", 52),
    ("largo", "Largo", 46),
    ("grave", "Grave", 42),
)

AGOGIC_TERMS: tuple[tuple[str, str], ...] = (
    ("poco a poco ritardando", "poco a poco rit."),
    ("poco a poco rit", "poco a poco rit."),
    ("poco ritardando", "poco rit."),
    ("poco rit", "poco rit."),
    ("molto ritardando", "molto rit."),
    ("molto rit", "molto rit."),
    ("ritardando", "ritardando"),
    ("ritard", "ritard."),
    ("ritenuto", "ritenuto"),
    ("riten", "riten."),
    ("rallentando", "rallentando"),
    ("rall", "rall."),
    ("accelerando", "accelerando"),
    ("accel", "accel."),
    ("stringendo", "stringendo"),
    ("allargando", "allargando"),
    ("smorzando", "smorzando"),
    ("smorz", "smorz."),
    ("calando", "calando"),
    ("morendo", "morendo"),
    ("meno mosso", "meno mosso"),
    ("più mosso", "più mosso"),
    ("piu mosso", "più mosso"),
    ("tempo primo", "Tempo I"),
    ("tempo i", "Tempo I"),
    ("tempo 1", "Tempo I"),
    ("a tempo", "a tempo"),
    ("atempo", "a tempo"),
    ("tempo rubato", "rubato"),
    ("con rubato", "rubato"),
    ("rubato", "rubato"),
    ("rit", "rit."),
)

SWELL_TERMS: tuple[tuple[str, str, str], ...] = (
    ("poco a poco cresc", "poco a poco cresc.", "crescendo"),
    ("poco a poco dim", "poco a poco dim.", "diminuendo"),
    ("decrescendo", "decrescendo", "diminuendo"),
    ("decresc", "decresc.", "diminuendo"),
    ("diminuendo", "diminuendo", "diminuendo"),
    ("crescendo", "crescendo", "crescendo"),
    ("cresc", "cresc.", "crescendo"),
    ("dim", "dim.", "diminuendo"),
)

EXPRESSION_TERMS: tuple[tuple[str, str], ...] = (
    ("con espressione", "con espressione"),
    ("poco a poco", "poco a poco"),
    ("sotto voce", "sotto voce"),
    ("espressivo", "espressivo"),
    ("espress", "espress."),
    ("cantabile", "cantabile"),
    ("tranquillo", "tranquillo"),
    ("sostenuto", "sostenuto"),
    ("leggiero", "leggiero"),
    ("leggero", "leggiero"),
    ("grazioso", "grazioso"),
    ("pesante", "pesante"),
    ("marcato", "marcato"),
    ("agitato", "agitato"),
    ("con brio", "con brio"),
    ("con fuoco", "con fuoco"),
    ("subito", "subito"),
    ("sempre", "sempre"),
    ("molto", "molto"),
    ("dolce", "dolce"),
    ("legato", "legato"),
)

PEDAL_WORD_TERMS: tuple[tuple[str, str], ...] = (
    ("tutte le corde", "tre corde"),
    ("senza pedale", "senza pedale"),
    ("senza ped", "senza pedale"),
    ("con pedale", "con pedale"),
    ("con ped", "con pedale"),
    ("una corda", "una corda"),
    ("tre corde", "tre corde"),
)

DISCRETE_DYNAMICS: frozenset[str] = frozenset(
    {"pppp", "ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "ffff", "sfz", "sffz", "fz", "fp", "rfz", "sfp"}
)

# Explicit metronome equations: "♩ = 108", "q = 96", "d = 72", "J = 108", "M.M. 120", "120 bpm"
_METRONOME_EQ_RE = re.compile(
    r"(?:(?P<unit>[♩♪♫qdJjhHeE])|\bM\.?\s*M\.?)\s*=?\s*(?:ca?\.?\s*)?(?P<bpm>\d{2,3})\b"
    r"|(?<![\d.])=\s*(?:ca?\.?\s*)?(?P<eq_bpm>\d{2,3})\b"
    r"|\b(?P<num_bpm>\d{2,3})\s*(?:bpm|BPM)\b"
)

_MERGEABLE_PREFIXES: frozenset[str] = frozenset(
    {
        "q",
        "d",
        "h",
        "e",
        "j",
        "♩",
        "♪",
        "=",
        "q=",
        "m.m",
        "m.m.",
        "mm",
        "a",
        "tempo",
        "meno",
        "più",
        "piu",
        "sotto",
        "poco",
        "poco a",
        "molto",
        "una",
        "tre",
        "con",
        "senza",
        "allegro",
        "andante",
        "adagio",
    }
)

# Dynamics and tempo words on scores of several pages, not checked enough yet. The heading, the opening tempo, the
# lyrics and the hairpins are always read.
PDF_MARKINGS = os.environ.get("PDF_MARKINGS", "0") == "1"

_ocr_engine: Any = None
_ocr_lock = threading.Lock()


@dataclass(frozen=True)
class NoteAnchor:
    page_idx: int
    system_idx: int
    x: float
    y: float
    part_idx: int
    part_el: ET.Element
    measure_idx: int
    measure_el: ET.Element
    measure_no: str
    beat_divisions_offset: int
    divisions: int
    staff: int
    staff_y_hint: float


@dataclass
class DetectedAnnotation:
    page_idx: int
    bbox: tuple[float, float, float, float]  # (x1, y1, x2, y2)
    category: str  # tempo | metronome | agogic | swell | expression | dynamics | pedal_start | pedal_stop | pedal_words | hairpin
    label: str
    bpm: int | None = None
    wedge: str | None = None  # crescendo | diminuendo
    confidence: float = 1.0
    source: str = "tier1"
    printed_bpm: int | None = None  # the number as printed; bpm is always quarter notes a minute
    beat_unit: str | None = None  # MusicXML beat unit seen on the page
    dotted: bool = False


@dataclass
class _RawOcrBox:
    text: str
    x1: float
    y1: float
    x2: float
    y2: float
    score: float

    @property
    def width(self) -> float:
        return max(1.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(1.0, self.y2 - self.y1)

    @property
    def cx(self) -> float:
        return 0.5 * (self.x1 + self.x2)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y1 + self.y2)


# ---------- XML Comment-Preserving Parse & Anchor Extraction ----------


def parse_musicxml_with_comments(xml_path: Path) -> ET.ElementTree:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    return ET.parse(xml_path, parser=parser)


def _extract_imgpos_from_comment(el: ET.Element) -> tuple[float, float] | None:
    if el.tag is not ET.Comment or not el.text:
        return None
    m = _IMGPOS_RE.search(el.text)
    if not m:
        return None
    return float(m.group(1)), float(m.group(2))


def extract_anchors(root: ET.Element, num_pages: int | None = None) -> list[NoteAnchor]:
    """Parse <!-- imgpos: x, y --> comments and group anchors into (page_idx, system_idx, ...)."""
    parts = root.findall("part")
    if not parts:
        return []

    # Raw collection: (part_idx, part_el, m_idx, measure_el, measure_no, offset, divisions, staff, x, y, new_page_flag)
    raw: list[tuple[int, ET.Element, int, ET.Element, str, int, int, int, float, float]] = []
    explicit_new_page_measures: set[int] = set()
    max_m_idx = -1

    for part_idx, part_el in enumerate(parts):
        divisions = 1
        for m_idx, measure_el in enumerate(part_el.findall("measure")):
            max_m_idx = max(max_m_idx, m_idx)
            measure_no = measure_el.get("number", str(m_idx + 1))
            cursor = 0
            last_chord_start = 0
            pending_pos: tuple[float, float] | None = None

            for child in measure_el:
                if child.tag is ET.Comment:
                    pos = _extract_imgpos_from_comment(child)
                    if pos is not None:
                        pending_pos = pos
                    continue
                if child.tag == "print" and child.get("new-page") == "yes":
                    explicit_new_page_measures.add(m_idx)
                    continue
                if child.tag == "attributes":
                    div_txt = child.findtext("divisions")
                    if div_txt and div_txt.strip().lstrip("-").isdigit():
                        divisions = max(1, int(div_txt.strip()))
                    continue
                if child.tag == "backup":
                    dur_txt = child.findtext("duration", "0")
                    if dur_txt and dur_txt.strip().isdigit():
                        cursor = max(0, cursor - int(dur_txt.strip()))
                    continue
                if child.tag == "forward":
                    dur_txt = child.findtext("duration", "0")
                    if dur_txt and dur_txt.strip().isdigit():
                        cursor += int(dur_txt.strip())
                    continue
                if child.tag != "note":
                    continue

                is_grace = child.find("grace") is not None
                is_chord = child.find("chord") is not None
                dur_txt = child.findtext("duration", "0")
                dur = 0 if is_grace else (int(dur_txt.strip()) if dur_txt and dur_txt.strip().isdigit() else 0)
                onset = last_chord_start if is_chord else cursor
                if not is_chord and not is_grace:
                    last_chord_start = cursor
                    cursor += dur

                staff_txt = child.findtext("staff", "1")
                staff = int(staff_txt.strip()) if staff_txt and staff_txt.strip().isdigit() else 1

                note_pos: tuple[float, float] | None = None
                for sub in child:
                    pos = _extract_imgpos_from_comment(sub)
                    if pos is not None:
                        note_pos = pos
                        break
                if note_pos is None and pending_pos is not None:
                    note_pos = pending_pos
                pending_pos = None

                if note_pos is not None:
                    raw.append(
                        (
                            part_idx,
                            part_el,
                            m_idx,
                            measure_el,
                            measure_no,
                            onset,
                            divisions,
                            staff,
                            note_pos[0],
                            note_pos[1],
                        )
                    )

    if not raw:
        return []

    # Compute representative (top-staff median x, top-staff median y) per measure index across the score
    # so grand-staff treble/bass jumps inside a measure never look like system or page breaks.
    by_measure: dict[int, list[tuple[int, int, float, float]]] = {}
    for part_idx, _p, m_idx, _m, _mno, _off, _div, staff, x, y in raw:
        by_measure.setdefault(m_idx, []).append((part_idx, staff, x, y))

    measure_rep: dict[int, tuple[float, float]] = {}
    for m_idx, pts in by_measure.items():
        min_part = min(p for p, _s, _x, _y in pts)
        top_part_pts = [(s, x, y) for p, s, x, y in pts if p == min_part]
        min_staff = min(s for s, _x, _y in top_part_pts)
        top_pts = [(x, y) for s, x, y in top_part_pts if s == min_staff]
        xs = sorted(x for x, _y in top_pts)
        ys = sorted(y for _x, y in top_pts)
        measure_rep[m_idx] = (xs[len(xs) // 2], ys[len(ys) // 2])

    # Assign (page_idx, system_idx) across sequential measures.
    measure_page_sys: dict[int, tuple[int, int]] = {}
    cur_page = 0
    cur_sys = 0
    prev_x: float | None = None
    prev_y: float | None = None

    for m_idx in range(max_m_idx + 1):
        rep = measure_rep.get(m_idx)
        if m_idx in explicit_new_page_measures and m_idx > 0:
            cur_page += 1
            cur_sys = 0
        elif rep is not None and prev_x is not None and prev_y is not None:
            mx, my = rep
            dx = mx - prev_x
            dy = my - prev_y
            can_advance_page = num_pages is None or (cur_page + 1 < num_pages)
            # Large upward jump in system y means a new page started at the top.
            if dy < -140.0 and can_advance_page:
                cur_page += 1
                cur_sys = 0
            # Carriage-return left without moving down also indicates a single-system page turn.
            elif dx < -180.0 and dy < 75.0 and can_advance_page and (num_pages is not None and num_pages > 1):
                cur_page += 1
                cur_sys = 0
            # Moving down to the next system on the same page.
            elif dy > 110.0 or (dx < -140.0 and dy > 65.0):
                cur_sys += 1
        if rep is not None:
            prev_x, prev_y = rep
        measure_page_sys[m_idx] = (cur_page, cur_sys)

    # Compute staff_y_hint per (page_idx, system_idx, part_idx, staff)
    staff_ys: dict[tuple[int, int, int, int], list[float]] = {}
    for part_idx, _p, m_idx, _m, _mno, _off, _div, staff, _x, y in raw:
        pg, sy = measure_page_sys[m_idx]
        staff_ys.setdefault((pg, sy, part_idx, staff), []).append(y)

    staff_y_median: dict[tuple[int, int, int, int], float] = {
        k: sorted(vals)[len(vals) // 2] for k, vals in staff_ys.items()
    }

    anchors: list[NoteAnchor] = []
    for part_idx, part_el, m_idx, measure_el, measure_no, onset, divisions, staff, x, y in raw:
        pg, sy = measure_page_sys[m_idx]
        y_hint = staff_y_median[(pg, sy, part_idx, staff)]
        anchors.append(
            NoteAnchor(
                page_idx=pg,
                system_idx=sy,
                x=x,
                y=y,
                part_idx=part_idx,
                part_el=part_el,
                measure_idx=m_idx,
                measure_el=measure_el,
                measure_no=measure_no,
                beat_divisions_offset=onset,
                divisions=divisions,
                staff=staff,
                staff_y_hint=y_hint,
            )
        )
    return anchors


# ---------- Image / PDF Loading Matching homr Coordinates ----------


def _load_scan_pages(scan_path: Path) -> list[Any]:
    """Load BGR numpy image(s) for PNG/JPG/PDF aligned 1:1 with homr's imgpos coordinates."""
    import cv2
    import numpy as np

    suffix = scan_path.suffix.lower()
    if suffix == ".pdf":
        import pypdfium2 as pdfium

        try:
            from homr.autocrop import autocrop as homr_autocrop
        except ImportError:
            homr_autocrop = None

        scale = PDF_RENDER_DPI / 72.0
        pdf = pdfium.PdfDocument(str(scan_path))
        pages: list[Any] = []
        try:
            for page in pdf:
                bitmap = page.render(scale=scale)
                rgb = np.array(bitmap.to_pil().convert("RGB"))
                bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                if homr_autocrop is not None:
                    bgr = homr_autocrop(bgr)
                pages.append(bgr)
        finally:
            pdf.close()
        return pages

    bgr = cv2.imread(str(scan_path), cv2.IMREAD_COLOR)
    if bgr is None:
        from PIL import Image

        with Image.open(scan_path) as im:
            rgb = np.array(im.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    return [bgr]


# ---------- Tier 1A: RapidOCR Musical Text Reader & Classifier ----------


def _get_ocr_engine() -> Any:
    global _ocr_engine
    if _ocr_engine is None:
        with _ocr_lock:
            if _ocr_engine is None:
                from rapidocr import RapidOCR

                _ocr_engine = RapidOCR()
    return _ocr_engine


def _should_merge_boxes(left: _RawOcrBox, right: _RawOcrBox) -> bool:
    y_overlap = min(left.y2, right.y2) - max(left.y1, right.y1)
    min_h = min(left.height, right.height)
    max_h = max(left.height, right.height)
    if y_overlap < 0.5 * min_h:
        return False
    gap = right.x1 - left.x2
    if gap < -0.25 * min_h or gap > 0.85 * max_h:
        return False
    l_clean = left.text.strip().lower().rstrip(".")
    r_clean = right.text.strip().lower()
    # Merge metronome fragments ("q" + "= 108", "q =" + "108", "M.M." + "120") and multi-word phrases,
    # while keeping distinct markings (e.g. "Allegro" and "q = 108", or "Ped." and "*") separate.
    if r_clean.startswith("=") or l_clean.endswith("="):
        return True
    if r_clean.isdigit() and any(tok in l_clean for tok in ("=", "m.m", "mm", "tempo")):
        return True
    if l_clean in _MERGEABLE_PREFIXES and not _METRONOME_EQ_RE.search(r_clean):
        return True
    return False


def _merge_adjacent_ocr_boxes(boxes: list[_RawOcrBox]) -> list[_RawOcrBox]:
    merged: list[_RawOcrBox] = []
    for cur in sorted(boxes, key=lambda b: (round(b.y1 / 12.0), b.x1)):
        for prev in reversed(merged):
            if _should_merge_boxes(prev, cur):
                sep = "" if (prev.text.endswith("=") or cur.text.startswith("=")) else " "
                prev.text = f"{prev.text}{sep}{cur.text}".strip()
                prev.x1 = min(prev.x1, cur.x1)
                prev.y1 = min(prev.y1, cur.y1)
                prev.x2 = max(prev.x2, cur.x2)
                prev.y2 = max(prev.y2, cur.y2)
                prev.score = min(prev.score, cur.score)
                break
        else:
            merged.append(cur)
    return merged


def _run_rapidocr_boxes(page_bgr: Any) -> list[_RawOcrBox]:
    engine = _get_ocr_engine()
    out = engine(page_bgr)
    raw_boxes: list[_RawOcrBox] = []

    boxes = getattr(out, "boxes", None)
    txts = getattr(out, "txts", None)
    scores = getattr(out, "scores", None)

    if boxes is not None and txts is not None:
        score_iter = scores if scores is not None else [1.0] * len(txts)
        for box, txt, sc in zip(boxes, txts, score_iter):
            if not txt or not str(txt).strip():
                continue
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            raw_boxes.append(
                _RawOcrBox(
                    text=str(txt).strip(),
                    x1=min(xs),
                    y1=min(ys),
                    x2=max(xs),
                    y2=max(ys),
                    score=float(sc) if sc is not None else 1.0,
                )
            )
    elif isinstance(out, tuple) and out and isinstance(out[0], list):
        for item in out[0]:
            if not item or len(item) < 2:
                continue
            box, txt = item[0], item[1]
            sc = float(item[2]) if len(item) > 2 and item[2] is not None else 1.0
            if isinstance(txt, tuple):
                txt, sc = txt[0], float(txt[1])
            if not txt or not str(txt).strip():
                continue
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            raw_boxes.append(_RawOcrBox(str(txt).strip(), min(xs), min(ys), max(xs), max(ys), sc))

    return _merge_adjacent_ocr_boxes(raw_boxes)


def _normalize_phrase(text: str) -> str:
    cleaned = text.strip()
    cleaned = cleaned.replace("’", "'").replace("—", "-").replace("–", "-")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def classify_annotation_text(
    raw_text: str,
    *,
    page_idx: int = 0,
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
    confidence: float = 1.0,
    kind_hint: str = "",
    source: str = "tier1",
) -> list[DetectedAnnotation]:
    """Classify OCR/VLM text into structured musical annotations (0, 1, or 2 if combined header)."""
    text = _normalize_phrase(raw_text)
    if not text:
        return []

    results: list[DetectedAnnotation] = []
    hint = kind_hint.strip().lower()

    # Handle explicit VLM hairpin symbols if returned via Tier 2
    if text in {"<", "crescendo hairpin"} or hint in {"hairpin_cresc", "wedge_crescendo", "crescendo_wedge"}:
        return [
            DetectedAnnotation(
                page_idx=page_idx,
                bbox=bbox,
                category="hairpin",
                label="cresc.",
                wedge="crescendo",
                confidence=confidence,
                source=source,
            )
        ]
    if text in {">", "diminuendo hairpin", "decrescendo hairpin"} or hint in {
        "hairpin_dim",
        "wedge_diminuendo",
        "diminuendo_wedge",
    }:
        return [
            DetectedAnnotation(
                page_idx=page_idx,
                bbox=bbox,
                category="hairpin",
                label="dim.",
                wedge="diminuendo",
                confidence=confidence,
                source=source,
            )
        ]

    # Pedal release asterisk
    stripped_star = text.strip()
    if stripped_star in {"*", "＊", "✳", "✱", "✻"} or (hint == "pedal_stop" and "*" in stripped_star):
        return [
            DetectedAnnotation(
                page_idx=page_idx,
                bbox=bbox,
                category="pedal_stop",
                label="*",
                confidence=confidence,
                source=source,
            )
        ]

    # Explicit metronome equation (may coexist with a tempo word like "Allegro q = 108")
    explicit_bpm: int | None = None
    m_eq = _METRONOME_EQ_RE.search(text)
    remainder = text
    if m_eq:
        bpm_str = m_eq.group("bpm") or m_eq.group("eq_bpm") or m_eq.group("num_bpm")
        if bpm_str:
            val = int(bpm_str)
            unit = m_eq.group("unit") or ""
            if 20 <= val <= 300:
                # Convert half-note / eighth-note beat units to quarter-note BPM for <sound tempo>
                q_bpm = val * 2 if unit in {"h", "H"} else (max(20, val // 2) if unit in {"e", "E", "♪"} else val)
                explicit_bpm = q_bpm
                matched_str = m_eq.group(0).strip()
                if unit in {"J", "j"}:
                    # RapidOCR often reads quarter-note glyph '♩' as 'J'
                    matched_str = f"♩ = {val}"
                elif "=" in matched_str:
                    lhs, _, rhs = matched_str.partition("=")
                    matched_str = f"{lhs.strip()} = {rhs.strip()}".strip()
                remainder = (text[: m_eq.start()] + " " + text[m_eq.end() :]).strip(" ()[],;-")
                results.append(
                    DetectedAnnotation(
                        page_idx=page_idx,
                        bbox=bbox,
                        category="metronome",
                        label=matched_str,
                        bpm=q_bpm,
                        printed_bpm=val,
                        confidence=confidence,
                        source=source,
                    )
                )

    probe = remainder if results else text
    if not probe:
        return results

    # Strip surrounding punctuation while keeping internal letters/spaces
    alpha_norm = re.sub(r"^[^A-Za-zÀ-ÿ*]+|[^A-Za-zÀ-ÿ.*]+$", "", probe)
    lower_no_dot = alpha_norm.lower().rstrip(".").strip()
    lower_clean = re.sub(r"[.,;:!?()\[\]]+", "", lower_no_dot).strip()
    lower_clean = re.sub(r"\s+", " ", lower_clean)
    if not lower_clean:
        return results

    # Pedal start ("Ped.", "Ped", ornate cursive "Led.")
    if lower_clean in {"ped", "led"} and (alpha_norm[0].isupper() or hint.startswith("pedal")):
        results.append(
            DetectedAnnotation(
                page_idx=page_idx,
                bbox=bbox,
                category="pedal_start",
                label="Ped.",
                confidence=confidence,
                source=source,
            )
        )
        return results

    # Multi-word pedal phrases ("una corda", "tre corde", "con pedale", "senza pedale")
    for pat, canonical in PEDAL_WORD_TERMS:
        if lower_clean == pat or re.search(rf"\b{re.escape(pat)}\b", lower_clean):
            results.append(
                DetectedAnnotation(
                    page_idx=page_idx,
                    bbox=bbox,
                    category="pedal_words",
                    label=canonical,
                    confidence=confidence,
                    source=source,
                )
            )
            return results

    # Tempo headers ("Allegro", "Andante", "Adagio", ...)
    for pat, canonical, default_bpm in TEMPO_HEADERS:
        if lower_clean == pat or lower_clean.startswith(pat + " "):
            results.insert(
                0,
                DetectedAnnotation(
                    page_idx=page_idx,
                    bbox=bbox,
                    category="tempo",
                    label=canonical,
                    bpm=explicit_bpm or default_bpm,
                    confidence=confidence,
                    source=source,
                ),
            )
            return results

    # Agogic / rubato markings ("rit.", "rall.", "accel.", "a tempo", "rubato", ...)
    for pat, canonical in AGOGIC_TERMS:
        if lower_clean == pat:
            results.append(
                DetectedAnnotation(
                    page_idx=page_idx,
                    bbox=bbox,
                    category="agogic",
                    label=canonical,
                    confidence=confidence,
                    source=source,
                )
            )
            return results

    # Dynamic swells ("cresc.", "decresc.", "dim.")
    for pat, canonical, wedge_dir in SWELL_TERMS:
        if lower_clean == pat:
            results.append(
                DetectedAnnotation(
                    page_idx=page_idx,
                    bbox=bbox,
                    category="swell",
                    label=canonical,
                    wedge=wedge_dir,
                    confidence=confidence,
                    source=source,
                )
            )
            return results

    # Expression text ("dolce", "espress.", "cantabile", "leggiero", "sotto voce", ...)
    for pat, canonical in EXPRESSION_TERMS:
        if lower_clean == pat:
            results.append(
                DetectedAnnotation(
                    page_idx=page_idx,
                    bbox=bbox,
                    category="expression",
                    label=canonical,
                    confidence=confidence,
                    source=source,
                )
            )
            return results

    # Discrete dynamics ("ppp".."fff", "mp", "mf", "sfz", "fp", "rfz")
    if lower_clean in DISCRETE_DYNAMICS and alpha_norm.islower():
        if len(lower_clean) > 1 or confidence >= 0.78 or source == "tier2":
            results.append(
                DetectedAnnotation(
                    page_idx=page_idx,
                    bbox=bbox,
                    category="dynamics",
                    label=lower_clean,
                    confidence=confidence,
                    source=source,
                )
            )
            return results

    return results


# ---------- Tier 1B: OpenCV Morphological Hairpin Wedge & Pedal-Star Detector ----------


def _suppress_staff_and_stems(
    page_bgr: Any,
    ocr_boxes: list[_RawOcrBox],
) -> Any:
    """Return binary ink mask with horizontal staff lines, vertical barlines/stems, solid blobs, and OCR text removed."""
    import cv2
    import numpy as np

    gray = cv2.cvtColor(page_bgr, cv2.COLOR_BGR2GRAY) if page_bgr.ndim == 3 else page_bgr
    h, w = gray.shape[:2]

    # Binary ink mask (dark strokes = 255)
    _, ink = cv2.threshold(gray, 205, 255, cv2.THRESH_BINARY_INV)

    # 1. Remove long 0-degree horizontal staff lines spanning a system (keep shallow hairpin arms intact)
    horiz_w = max(240, int(w * 0.28))
    horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (horiz_w, 1))
    staff_lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, horiz_kernel)
    staff_lines = cv2.dilate(staff_lines, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 3)))

    # 2. Remove vertical barlines and note stems
    vert_h = max(18, h // 42)
    vert_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, vert_h))
    vert_lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, vert_kernel)
    vert_lines = cv2.dilate(vert_lines, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 1)))

    # 3. Remove solid noteheads / thick beams while preserving thin hairpin strokes
    blob_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    blobs = cv2.morphologyEx(ink, cv2.MORPH_OPEN, blob_kernel)
    blobs = cv2.dilate(blobs, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))

    clean = cv2.subtract(ink, staff_lines)
    clean = cv2.subtract(clean, vert_lines)
    clean = cv2.subtract(clean, blobs)

    # 4. Mask out OCR text boxes so italic letters ('v', 'k', 'x', 'A') never trigger line pairs
    for b in ocr_boxes:
        pad = 4
        x1 = max(0, int(math.floor(b.x1)) - pad)
        y1 = max(0, int(math.floor(b.y1)) - pad)
        x2 = min(w, int(math.ceil(b.x2)) + pad)
        y2 = min(h, int(math.ceil(b.y2)) + pad)
        clean[y1:y2, x1:x2] = 0

    return np.ascontiguousarray(clean)


def _line_ink_support(mask_dilated: Any, x1: float, y1: float, x2: float, y2: float, samples: int = 20) -> float:
    h, w = mask_dilated.shape[:2]
    hits = 0
    for i in range(samples):
        t = i / max(1, samples - 1)
        px = int(round(x1 + t * (x2 - x1)))
        py = int(round(y1 + t * (y2 - y1)))
        if 0 <= px < w and 0 <= py < h and mask_dilated[py, px] > 0:
            hits += 1
    return hits / samples


def detect_hairpins_cv(
    page_bgr: Any,
    page_idx: int,
    ocr_boxes: list[_RawOcrBox],
    page_anchors: list[NoteAnchor],
) -> list[DetectedAnnotation]:
    """Detect < (crescendo) and > (diminuendo) hairpin wedges on inter-staff / below-staff strips."""
    import cv2
    import numpy as np

    h, w = page_bgr.shape[:2]
    if h < 40 or w < 80:
        return []

    clean_ink = _suppress_staff_and_stems(page_bgr, ocr_boxes)
    support_mask = cv2.dilate(clean_ink, np.ones((3, 3), dtype=np.uint8))

    # Restrict vertical search to valid musical system regions when anchors exist
    valid_y_bands: list[tuple[float, float]] = []
    if page_anchors:
        by_sys: dict[int, list[float]] = {}
        for a in page_anchors:
            by_sys.setdefault(a.system_idx, []).append(a.y)
        for ys in by_sys.values():
            valid_y_bands.append((min(ys) - 70.0, max(ys) + 150.0))

    min_len = max(28, w // 48)
    candidates: list[tuple[float, DetectedAnnotation]] = []

    # Pass A: Connected-component column-envelope wedge detector (handles arbitrarily wide, shallow hairpins
    # whose 1-2 deg arms would otherwise stair-step in discrete Hough theta bins).
    grouped = cv2.morphologyEx(clean_ink, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    num_cc, _cc_labels, cc_stats, _ = cv2.connectedComponentsWithStats(grouped)
    for lbl in range(1, num_cc):
        bx = int(cc_stats[lbl, cv2.CC_STAT_LEFT])
        by = int(cc_stats[lbl, cv2.CC_STAT_TOP])
        bw = int(cc_stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(cc_stats[lbl, cv2.CC_STAT_HEIGHT])
        if bw < min_len or not (10 <= bh <= 105) or bw < 1.4 * bh:
            continue
        ymid_cc = by + 0.5 * bh
        if valid_y_bands and not any(lo <= ymid_cc <= hi for lo, hi in valid_y_bands):
            continue
        roi = clean_ink[by : by + bh, bx : bx + bw]
        xs_sample = np.linspace(2, bw - 3, num=min(24, max(10, bw // 16)), dtype=int)
        valid_cols: list[tuple[float, float, float, int]] = []  # (x_rel, y_top, y_bot, n_runs)
        for cx in xs_sample:
            col = roi[:, cx] > 0
            ys_on = np.flatnonzero(col)
            if ys_on.size == 0:
                continue
            # Count vertical ink runs in this column
            transitions = int(np.count_nonzero(np.diff(col.astype(np.int8)) == 1)) + (1 if col[0] else 0)
            valid_cols.append((float(cx), float(ys_on[0]), float(ys_on[-1]), transitions))
        if len(valid_cols) < 8:
            continue
        xs_arr = np.array([c[0] for c in valid_cols])
        ytop_arr = np.array([c[1] for c in valid_cols])
        ybot_arr = np.array([c[2] for c in valid_cols])
        runs_arr = np.array([c[3] for c in valid_cols])

        # Fit straight lines to upper and lower envelopes
        s_top, b_top = np.polyfit(xs_arr, ytop_arr, 1)
        s_bot, b_bot = np.polyfit(xs_arr, ybot_arr, 1)
        if s_top * s_bot >= 0 or not (0.008 <= abs(s_top) <= 0.45 and 0.008 <= abs(s_bot) <= 0.45):
            continue
        if abs(abs(s_top) - abs(s_bot)) > 0.14:
            continue
        res_top = float(np.percentile(np.abs(ytop_arr - (s_top * xs_arr + b_top)), 85))
        res_bot = float(np.percentile(np.abs(ybot_arr - (s_bot * xs_arr + b_bot)), 85))
        if res_top > 3.2 or res_bot > 3.2:
            continue

        gap_l = (s_bot * 0.0 + b_bot) - (s_top * 0.0 + b_top)
        gap_r = (s_bot * float(bw) + b_bot) - (s_top * float(bw) + b_top)
        # Verify open half has 2 distinct ink runs (upper & lower arm separated by white paper)
        open_half_runs = runs_arr[len(runs_arr) // 2 :] if gap_r > gap_l else runs_arr[: len(runs_arr) // 2]
        if open_half_runs.size == 0 or float(np.mean(open_half_runs == 2)) < 0.6:
            continue

        env_wedge: str | None = None
        if s_top < 0 and s_bot > 0 and -6.0 <= gap_l <= 14.0 and gap_r >= 10.0 and (gap_r - gap_l) >= 8.0:
            env_wedge = "crescendo"
        elif s_top > 0 and s_bot < 0 and -6.0 <= gap_r <= 14.0 and gap_l >= 10.0 and (gap_l - gap_r) >= 8.0:
            env_wedge = "diminuendo"

        if env_wedge is not None:
            candidates.append(
                (
                    float(bw),
                    DetectedAnnotation(
                        page_idx=page_idx,
                        bbox=(float(bx), float(by), float(bx + bw), float(by + bh)),
                        category="hairpin",
                        label="cresc." if env_wedge == "crescendo" else "dim.",
                        wedge=env_wedge,
                        confidence=0.92,
                        source="tier1_cv",
                    ),
                )
            )

    # Pass B: Probabilistic Hough line-pair detector (handles hairpins whose apex has a wider gap > 7px)
    lines = cv2.HoughLinesP(
        clean_ink,
        rho=1.0,
        theta=np.pi / 720.0,
        threshold=max(16, min_len // 2),
        minLineLength=min_len,
        maxLineGap=14,
    )
    segs: list[tuple[float, float, float, float, float]] = []  # (x1, y1, x2, y2, slope)
    if lines is not None:
        for raw_seg in np.asarray(lines).reshape(-1, 4):
            x1, y1, x2, y2 = map(float, raw_seg)
            if x2 < x1:
                x1, y1, x2, y2 = x2, y2, x1, y1
            dx = x2 - x1
            if dx < min_len:
                continue
            slope = (y2 - y1) / dx
            if not (0.014 <= abs(slope) <= 0.45):
                continue
            ymid = 0.5 * (y1 + y2)
            if valid_y_bands and not any(lo <= ymid <= hi for lo, hi in valid_y_bands):
                continue
            segs.append((x1, y1, x2, y2, slope))

    # Merge collinear fragments belonging to the same arm
    merged_segs: list[tuple[float, float, float, float, float]] = []
    for x1, y1, x2, y2, s in sorted(segs, key=lambda item: item[0]):
        joined = False
        for idx, (mx1, my1, mx2, my2, ms) in enumerate(merged_segs):
            if s * ms <= 0 or abs(s - ms) > 0.06:
                continue
            if x1 <= mx2 + 16 and x2 >= mx1 - 16:
                proj_y1 = my1 + ms * (x1 - mx1)
                if abs(proj_y1 - y1) <= 4.5:
                    nx1 = min(mx1, x1)
                    nx2 = max(mx2, x2)
                    ny1 = y1 if x1 < mx1 else my1
                    ny2 = y2 if x2 > mx2 else my2
                    ns = (ny2 - ny1) / max(1.0, nx2 - nx1)
                    merged_segs[idx] = (nx1, ny1, nx2, ny2, ns)
                    joined = True
                    break
        if not joined:
            merged_segs.append((x1, y1, x2, y2, s))

    n = len(merged_segs)
    for i in range(n):
        ax1, ay1, ax2, ay2, sa = merged_segs[i]
        for j in range(i + 1, n):
            bx1, by1, bx2, by2, sb = merged_segs[j]
            # Hairpin arms must have opposite slopes of comparable magnitude
            if sa * sb >= 0:
                continue
            if abs(abs(sa) - abs(sb)) > 0.14:
                continue

            ox1 = max(ax1, bx1)
            ox2 = min(ax2, bx2)
            overlap = ox2 - ox1
            min_w = min(ax2 - ax1, bx2 - bx1)
            max_w = max(ax2 - ax1, bx2 - bx1)
            if overlap < 0.65 * min_w:
                continue
            if abs(ax1 - bx1) > 0.35 * max_w or abs(ax2 - bx2) > 0.35 * max_w:
                continue

            ux1, sx2 = min(ax1, bx1), max(ax2, bx2)
            x_mid = 0.5 * (ox1 + ox2)
            ya_mid = ay1 + sa * (x_mid - ax1)
            yb_mid = by1 + sb * (x_mid - bx1)

            # Identify upper arm (smaller y) vs lower arm (larger y)
            if ya_mid <= yb_mid:
                up = (ax1, ay1, ax2, ay2, sa)
                lo = (bx1, by1, bx2, by2, sb)
            else:
                up = (bx1, by1, bx2, by2, sb)
                lo = (ax1, ay1, ax2, ay2, sa)

            up_left = up[1] + up[4] * (ux1 - up[0])
            lo_left = lo[1] + lo[4] * (ux1 - lo[0])
            up_right = up[1] + up[4] * (sx2 - up[0])
            lo_right = lo[1] + lo[4] * (sx2 - lo[0])

            gap_left = lo_left - up_left
            gap_right = lo_right - up_right

            wedge_dir: str | None = None
            # Crescendo '<': upper slopes up-right (up[4] < 0), lower slopes down-right (lo[4] > 0)
            if up[4] < 0 and lo[4] > 0:
                if -6.0 <= gap_left <= 12.0 and 10.0 <= gap_right <= 95.0 and (gap_right - gap_left) >= 8.0:
                    wedge_dir = "crescendo"
            # Diminuendo '>': upper slopes down-right (up[4] > 0), lower slopes up-right (lo[4] < 0)
            elif up[4] > 0 and lo[4] < 0:
                if -6.0 <= gap_right <= 12.0 and 10.0 <= gap_left <= 95.0 and (gap_left - gap_right) >= 8.0:
                    wedge_dir = "diminuendo"

            if wedge_dir is None:
                continue

            opening = max(gap_left, gap_right)
            span_w = sx2 - ux1
            if span_w < 1.4 * opening:
                continue

            sup_u = _line_ink_support(support_mask, up[0], up[1], up[2], up[3])
            sup_l = _line_ink_support(support_mask, lo[0], lo[1], lo[2], lo[3])
            if min(sup_u, sup_l) < 0.65:
                continue

            # Interior midpoint between the arms should be mostly white background, not a solid shape
            ymid_center = int(round(0.5 * (ya_mid + yb_mid)))
            xmid_center = int(round(x_mid))
            if 0 <= ymid_center < h and 0 <= xmid_center < w and clean_ink[ymid_center, xmid_center] > 0:
                continue

            top_y = min(up_left, up_right)
            bot_y = max(lo_left, lo_right)
            score = span_w * 0.5 * (sup_u + sup_l)
            candidates.append(
                (
                    score,
                    DetectedAnnotation(
                        page_idx=page_idx,
                        bbox=(ux1, top_y, sx2, bot_y),
                        category="hairpin",
                        label="cresc." if wedge_dir == "crescendo" else "dim.",
                        wedge=wedge_dir,
                        confidence=round(0.5 * (sup_u + sup_l), 3),
                        source="tier1_cv",
                    ),
                )
            )

    # Non-maximum suppression across overlapping wedge candidates
    kept: list[DetectedAnnotation] = []
    for _score, cand in sorted(candidates, key=lambda item: item[0], reverse=True):
        cx1, cy1, cx2, cy2 = cand.bbox
        duplicate = False
        for prev in kept:
            px1, py1, px2, py2 = prev.bbox
            ix = max(0.0, min(cx2, px2) - max(cx1, px1))
            iy = max(0.0, min(cy2, py2) - max(cy1, py1))
            if ix > 0.4 * min(cx2 - cx1, px2 - px1) and iy > 0.3 * min(cy2 - cy1, py2 - py1):
                duplicate = True
                break
        if not duplicate:
            kept.append(cand)

    kept.sort(key=lambda d: (d.bbox[1], d.bbox[0]))
    return kept


def _detect_pedal_release_stars_cv(
    page_bgr: Any,
    page_idx: int,
    ocr_boxes: list[_RawOcrBox],
    existing: list[DetectedAnnotation],
) -> list[DetectedAnnotation]:
    """Fallback OpenCV detector for isolated '*' pedal-release glyphs along a detected 'Ped.' baseline."""
    import cv2

    ped_starts = sorted(
        [d for d in existing if d.page_idx == page_idx and d.category == "pedal_start"],
        key=lambda d: d.bbox[0],
    )
    if not ped_starts:
        return []

    ped_stops = [d for d in existing if d.page_idx == page_idx and d.category == "pedal_stop"]
    clean_ink = _suppress_staff_and_stems(page_bgr, ocr_boxes)
    h, w = clean_ink.shape[:2]
    found: list[DetectedAnnotation] = []

    for idx, ped in enumerate(ped_starts):
        px1, py1, px2, py2 = ped.bbox
        ped_h = max(12.0, py2 - py1)
        ped_cy = 0.5 * (py1 + py2)
        search_x1 = int(min(w, math.ceil(px2 + 16)))
        # Search rightwards along the same baseline up to the next Ped. on this line
        next_x = w
        for nxt in ped_starts[idx + 1 :]:
            ny_cy = 0.5 * (nxt.bbox[1] + nxt.bbox[3])
            if abs(ny_cy - ped_cy) <= 1.5 * ped_h:
                next_x = int(math.floor(nxt.bbox[0] - 8))
                break
        if any(
            search_x1 <= 0.5 * (st.bbox[0] + st.bbox[2]) <= next_x
            and abs(0.5 * (st.bbox[1] + st.bbox[3]) - ped_cy) <= 1.5 * ped_h
            for st in ped_stops
        ):
            continue

        sy1 = max(0, int(round(ped_cy - 0.9 * ped_h)))
        sy2 = min(h, int(round(ped_cy + 0.9 * ped_h)))
        if search_x1 >= next_x or sy1 >= sy2:
            continue

        roi = clean_ink[sy1:sy2, search_x1:next_x]
        closed = cv2.dilate(roi, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
        num_labels, _labels, stats, centroids = cv2.connectedComponentsWithStats(closed)
        best_star: tuple[float, float, float, float] | None = None
        for lbl in range(1, num_labels):
            bx = int(stats[lbl, cv2.CC_STAT_LEFT])
            by = int(stats[lbl, cv2.CC_STAT_TOP])
            bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
            bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
            area = int(stats[lbl, cv2.CC_STAT_AREA])
            if not (5 <= bw <= int(1.6 * ped_h) and 5 <= bh <= int(1.6 * ped_h)):
                continue
            aspect = bw / max(1.0, float(bh))
            if not (0.55 <= aspect <= 1.8):
                continue
            fill_ratio = area / float(bw * bh)
            if not (0.22 <= fill_ratio <= 0.92):
                continue
            cy_abs = sy1 + float(centroids[lbl][1])
            if abs(cy_abs - ped_cy) > 0.65 * ped_h:
                continue
            best_star = (
                float(search_x1 + bx),
                float(sy1 + by),
                float(search_x1 + bx + bw),
                float(sy1 + by + bh),
            )
            break

        if best_star is not None:
            found.append(
                DetectedAnnotation(
                    page_idx=page_idx,
                    bbox=best_star,
                    category="pedal_stop",
                    label="*",
                    confidence=0.85,
                    source="tier1_cv",
                )
            )
    return found


# ---------- Tier 2: Optional Local Open-Weight VLM Sidecar (Ollama) ----------


_OLLAMA_PROMPT = (
    "Read all musical performance annotations on this sheet music page "
    "(tempo words like Allegro/Andante/Adagio, metronome marks like q = 108, "
    "rit./rall./accel./a tempo/rubato, dynamics & expression like dolce/cresc./dim./mp/ff, "
    "hairpins < or >, and pedal marks Ped. or *). "
    'Return ONLY JSON: {"annotations": [{"bbox": [x1, y1, x2, y2], "kind": "tempo|agogic|expression|dynamics|pedal|hairpin", "text": "..."}]} '
    "using pixel coordinates [x1, y1, x2, y2] of this image."
)


def _encode_png_base64(page_bgr: Any) -> str:
    import cv2

    ok, buf = cv2.imencode(".png", page_bgr)
    if not ok:
        raise ValueError("Failed to encode page image to PNG")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _parse_ollama_json_payload(raw_body: str) -> list[dict[str, Any]]:
    outer = json.loads(raw_body)
    if isinstance(outer, dict) and "annotations" in outer and isinstance(outer["annotations"], list):
        return outer["annotations"]
    resp = outer.get("response", "") if isinstance(outer, dict) else ""
    if isinstance(resp, dict) and isinstance(resp.get("annotations"), list):
        return resp["annotations"]
    if not isinstance(resp, str) or not resp.strip():
        return []
    cleaned = resp.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    inner = json.loads(cleaned)
    if isinstance(inner, dict) and isinstance(inner.get("annotations"), list):
        return inner["annotations"]
    if isinstance(inner, list):
        return inner
    return []


def query_ollama_vlm(
    page_bgr: Any,
    page_idx: int,
    *,
    ollama_url: str,
    ollama_model: str,
    timeout_s: float = OLLAMA_TIMEOUT_S,
) -> list[DetectedAnnotation]:
    """Query local Ollama VLM (/api/generate) for grounded sheet annotations; returns [] on any error."""
    if not ollama_model.strip():
        return []
    base = ollama_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        log.warning("Ignoring invalid OLLAMA_URL scheme: %r", ollama_url)
        return []

    h, w = page_bgr.shape[:2]
    try:
        b64_img = _encode_png_base64(page_bgr)
        payload = {
            "model": ollama_model.strip(),
            "prompt": f"Image size: {w}x{h} pixels. {_OLLAMA_PROMPT}",
            "images": [b64_img],
            "format": "json",
            "stream": False,
            "options": {"temperature": 0.0},
        }
        req = urllib.request.Request(
            f"{base}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
        items = _parse_ollama_json_payload(raw_body)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        log.warning("Ollama Tier-2 VLM annotation lookup skipped (%s): %s", ollama_model, exc)
        return []

    detections: list[DetectedAnnotation] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        bbox_raw = item.get("bbox")
        text = str(item.get("text", "")).strip()
        kind = str(item.get("kind", "")).strip()
        if not isinstance(bbox_raw, (list, tuple)) or len(bbox_raw) != 4:
            continue
        try:
            x1, y1, x2, y2 = map(float, bbox_raw)
        except (TypeError, ValueError):
            continue
        # Support 0..1 normalized coordinates if a VLM returns fractional coords
        if 0.0 <= max(x1, y1, x2, y2) <= 1.0 and max(x1, y1, x2, y2) > 0.0:
            x1, x2 = x1 * w, x2 * w
            y1, y2 = y1 * h, y2 * h
        bx = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        detections.extend(
            classify_annotation_text(
                text,
                page_idx=page_idx,
                bbox=bx,
                confidence=0.9,
                kind_hint=kind,
                source="tier2",
            )
        )
    return detections


def merge_tier_detections(
    tier1: list[DetectedAnnotation],
    tier2: list[DetectedAnnotation],
) -> list[DetectedAnnotation]:
    """Fuse Tier 1 (RapidOCR + OpenCV) and Tier 2 (Ollama VLM) detections without duplicating marks."""
    if not tier2:
        return list(tier1)
    merged = list(tier1)
    for cand in tier2:
        cx = 0.5 * (cand.bbox[0] + cand.bbox[2])
        cy = 0.5 * (cand.bbox[1] + cand.bbox[3])
        is_dup = False
        for prev in merged:
            if prev.page_idx != cand.page_idx:
                continue
            same_meaning = (
                prev.label.lower() == cand.label.lower()
                or (prev.category == cand.category and prev.wedge and prev.wedge == cand.wedge)
                or (prev.category == "metronome" and cand.category == "metronome" and prev.bpm == cand.bpm)
            )
            if not same_meaning:
                continue
            px = 0.5 * (prev.bbox[0] + prev.bbox[2])
            py = 0.5 * (prev.bbox[1] + prev.bbox[3])
            if math.hypot(cx - px, cy - py) <= 95.0:
                is_dup = True
                break
        if not is_dup:
            merged.append(cand)
    return merged


# ---------- Snapping (page_idx, x, y) -> Measure & Beat Offset + XML Injection ----------


@dataclass(frozen=True)
class SnappedTarget:
    part_idx: int
    part_el: ET.Element
    measure_idx: int
    measure_el: ET.Element
    measure_no: str
    beat_divisions_offset: int
    divisions: int
    staff: int
    staff_y_hint: float
    end_of_measure: bool = False


def snap_point_to_anchor(
    page_anchors: list[NoteAnchor],
    x: float,
    y: float,
    *,
    category: str = "expression",
    prefer_end: bool = False,
) -> SnappedTarget | None:
    """Snap pixel (x, y) on a page to (part_el, measure_el, measure_no, beat_divisions_offset, staff)."""
    if not page_anchors:
        return None

    # 1. Group anchors on this page by system_idx and choose the system vertically owning y.
    by_sys: dict[int, list[NoteAnchor]] = {}
    for a in page_anchors:
        by_sys.setdefault(a.system_idx, []).append(a)

    def _sys_dist(sys_anchors: list[NoteAnchor]) -> float:
        min_y = min(a.y for a in sys_anchors)
        max_y = max(a.y for a in sys_anchors)
        if min_y <= y <= max_y:
            return 0.0
        if y < min_y:
            # Above-staff markings (tempo, metronome, agogic) naturally sit above min_y
            weight = 0.75 if category in {"tempo", "metronome", "agogic"} else 1.15
            return (min_y - y) * weight
        # Below-staff markings (pedal, dynamics, hairpins) naturally sit below max_y
        weight = 0.75 if category in {"pedal_start", "pedal_stop", "pedal_words", "hairpin", "swell"} else 1.15
        return (y - max_y) * weight

    best_sys_idx = min(by_sys, key=lambda s_idx: _sys_dist(by_sys[s_idx]))
    sys_anchors = by_sys[best_sys_idx]

    # 2. Choose part_idx within the system
    part_ids = sorted({a.part_idx for a in sys_anchors})
    if category in {"tempo", "metronome", "agogic"}:
        target_part_idx = part_ids[0]
    elif category in {"pedal_start", "pedal_stop", "pedal_words"}:
        target_part_idx = part_ids[-1]
    else:
        target_part_idx = min(
            part_ids,
            key=lambda pid: min(abs(y - a.staff_y_hint) for a in sys_anchors if a.part_idx == pid),
        )

    part_sys_anchors = [a for a in sys_anchors if a.part_idx == target_part_idx]

    # 3. Choose measure_idx within the system using Voronoi midpoints between adjacent measures' x ranges
    by_m: dict[int, list[NoteAnchor]] = {}
    for a in sys_anchors:
        by_m.setdefault(a.measure_idx, []).append(a)
    ordered_m = sorted(by_m, key=lambda m: min(a.x for a in by_m[m]))
    m_spans = [(m, min(a.x for a in by_m[m]), max(a.x for a in by_m[m])) for m in ordered_m]

    chosen_m = m_spans[0][0]
    for i, (m_idx, _xmin, xmax) in enumerate(m_spans):
        if i + 1 < len(m_spans):
            next_xmin = m_spans[i + 1][1]
            boundary = 0.5 * (xmax + next_xmin)
            if x <= boundary:
                chosen_m = m_idx
                break
        else:
            chosen_m = m_idx

    # Candidates in chosen_m for target_part_idx (fallback to any anchor in chosen_m if that part had a measure rest)
    m_part_anchors = [a for a in part_sys_anchors if a.measure_idx == chosen_m]
    if not m_part_anchors:
        # Resolve measure_el on target_part_idx directly if needed
        part_el = part_sys_anchors[0].part_el
        measures = part_el.findall("measure")
        if chosen_m < len(measures):
            ref = by_m[chosen_m][0]
            return SnappedTarget(
                part_idx=target_part_idx,
                part_el=part_el,
                measure_idx=chosen_m,
                measure_el=measures[chosen_m],
                measure_no=measures[chosen_m].get("number", ref.measure_no),
                beat_divisions_offset=0,
                divisions=ref.divisions,
                staff=1,
                staff_y_hint=part_sys_anchors[0].staff_y_hint,
                end_of_measure=prefer_end,
            )
        m_part_anchors = by_m[chosen_m]

    # 4. Choose staff within the part
    staves_in_part = sorted({a.staff for a in part_sys_anchors})
    if len(staves_in_part) == 1:
        chosen_staff = staves_in_part[0]
    elif category in {"tempo", "metronome", "agogic"}:
        chosen_staff = staves_in_part[0]
    elif category in {"pedal_start", "pedal_stop", "pedal_words"}:
        chosen_staff = staves_in_part[-1]
    else:
        # Inter-staff piano dynamics/hairpins attach cleanly to staff 1 (below) unless clearly below staff 2
        staff_hints = {
            st: sorted(a.staff_y_hint for a in part_sys_anchors if a.staff == st)[0] for st in staves_in_part
        }
        bottom_st = staves_in_part[-1]
        if y > staff_hints[bottom_st] + 18.0:
            chosen_staff = bottom_st
        else:
            chosen_staff = staves_in_part[0]

    staff_y_hint = min(
        (a.staff_y_hint for a in part_sys_anchors if a.staff == chosen_staff),
        default=m_part_anchors[0].staff_y_hint,
    )

    # 5. Snap horizontal x to beat_divisions_offset inside chosen_m
    min_note_x = min(a.x for a in m_part_anchors)
    max_note_x = max(a.x for a in m_part_anchors)
    nearest = min(m_part_anchors, key=lambda a: abs(a.x - x))

    if category in {"tempo", "metronome"} and chosen_m == 0 and x <= min_note_x + 120.0:
        offset = 0
        end_flag = False
    elif prefer_end and x >= max_note_x - 12.0:
        offset = max(a.beat_divisions_offset for a in m_part_anchors)
        end_flag = True
    elif x <= min_note_x - 10.0:
        offset = 0
        end_flag = False
    else:
        offset = nearest.beat_divisions_offset
        end_flag = False

    return SnappedTarget(
        part_idx=nearest.part_idx,
        part_el=nearest.part_el,
        measure_idx=chosen_m,
        measure_el=nearest.measure_el,
        measure_no=nearest.measure_no,
        beat_divisions_offset=offset,
        divisions=nearest.divisions,
        staff=chosen_staff,
        staff_y_hint=staff_y_hint,
        end_of_measure=end_flag,
    )


def _part_uses_staff_elements(part_el: ET.Element) -> bool:
    if part_el.find(".//staves") is not None:
        return True
    return part_el.find(".//note/staff") is not None


def _measure_existing_tokens(measure_el: ET.Element) -> tuple[set[str], set[str], bool, bool]:
    """Return (dynamics_tags, normalized_words, has_sound_tempo, has_pedal_start) already in measure."""
    dyn_tags: set[str] = set()
    words_set: set[str] = set()
    has_tempo = measure_el.find(".//sound[@tempo]") is not None
    has_pedal_start = any(p.get("type") == "start" for p in measure_el.findall(".//pedal"))

    for dyn in measure_el.findall(".//dynamics"):
        for child in dyn:
            if isinstance(child.tag, str):
                if child.tag == "other-dynamics" and child.text:
                    words_set.add(child.text.strip().lower().rstrip("."))
                else:
                    dyn_tags.add(child.tag.lower())

    for w in measure_el.findall(".//words"):
        if w.text:
            words_set.add(w.text.strip().lower().rstrip("."))

    return dyn_tags, words_set, has_tempo, has_pedal_start


def _insert_direction_at_offset(
    measure_el: ET.Element,
    direction_el: ET.Element,
    target_offset: int,
    *,
    staff: int,
    emit_staff: bool,
    end_of_measure: bool = False,
    sound_tempo: int | None = None,
) -> None:
    """Insert <direction> into <measure> at exact beat_divisions_offset in MusicXML 4.0 XSD child order."""
    children = list(measure_el)
    cursor = 0
    last_chord_start = 0
    max_cursor = 0
    max_cursor_after_idx = -1
    note_match_idx: int | None = None
    fallback_note_match_idx: int | None = None
    after_header_idx = 0

    for idx, child in enumerate(children):
        if child.tag in {"print", "attributes"} and cursor == 0:
            after_header_idx = idx + 1
            continue
        if child.tag == "backup":
            dur_txt = child.findtext("duration", "0")
            if dur_txt and dur_txt.strip().isdigit():
                cursor = max(0, cursor - int(dur_txt.strip()))
            continue
        if child.tag == "forward":
            dur_txt = child.findtext("duration", "0")
            if dur_txt and dur_txt.strip().isdigit():
                cursor += int(dur_txt.strip())
                if cursor >= max_cursor:
                    max_cursor = cursor
                    max_cursor_after_idx = idx + 1
            continue
        if child.tag == "note":
            is_grace = child.find("grace") is not None
            is_chord = child.find("chord") is not None
            dur_txt = child.findtext("duration", "0")
            dur = 0 if is_grace else (int(dur_txt.strip()) if dur_txt and dur_txt.strip().isdigit() else 0)
            onset = last_chord_start if is_chord else cursor
            note_staff_txt = child.findtext("staff", "1")
            note_staff = int(note_staff_txt.strip()) if note_staff_txt and note_staff_txt.strip().isdigit() else 1

            if not end_of_measure and onset == target_offset and not is_chord:
                if note_staff == staff and note_match_idx is None:
                    note_match_idx = idx
                elif fallback_note_match_idx is None:
                    fallback_note_match_idx = idx

            if not is_chord and not is_grace:
                last_chord_start = cursor
                cursor += dur
                if cursor >= max_cursor:
                    max_cursor = cursor
                    max_cursor_after_idx = idx + 1

    use_xml_offset = 0
    if end_of_measure and max_cursor_after_idx >= 0:
        insert_idx = max_cursor_after_idx
    elif target_offset <= 0:
        insert_idx = after_header_idx
    elif note_match_idx is not None:
        insert_idx = note_match_idx
    elif fallback_note_match_idx is not None:
        insert_idx = fallback_note_match_idx
    else:
        insert_idx = after_header_idx
        use_xml_offset = target_offset

    # MusicXML 4.0 XSD order inside <direction>: direction-type+, offset?, voice?, staff?, sound?
    if use_xml_offset > 0:
        ET.SubElement(direction_el, "offset").text = str(use_xml_offset)
    if emit_staff:
        ET.SubElement(direction_el, "staff").text = str(staff)
    if sound_tempo is not None:
        ET.SubElement(direction_el, "sound", tempo=str(sound_tempo))

    measure_el.insert(insert_idx, direction_el)


def _build_direction_element(placement: str | None) -> ET.Element:
    return ET.Element("direction", {"placement": placement} if placement else {})


def inject_annotations_into_musicxml(
    root: ET.Element,
    anchors: list[NoteAnchor],
    detections: list[DetectedAnnotation],
) -> list[dict[str, Any]]:
    """Snap and inject detected annotations into MusicXML root, deduplicating against existing homr marks."""
    parts = root.findall("part")
    if not parts or not detections:
        return []

    anchors_by_page: dict[int, list[NoteAnchor]] = {}
    for a in anchors:
        anchors_by_page.setdefault(a.page_idx, []).append(a)

    part_has_staff = {idx: _part_uses_staff_elements(p) for idx, p in enumerate(parts)}

    # Pre-snap non-hairpin detections so we can harmonize co-occurring tempo word + explicit metronome BPMs
    snapped_items: list[tuple[DetectedAnnotation, SnappedTarget]] = []
    hairpin_items: list[tuple[DetectedAnnotation, SnappedTarget, SnappedTarget]] = []

    for det in detections:
        pg_anchors = anchors_by_page.get(det.page_idx)
        if not pg_anchors:
            # Fallback if MusicXML had no imgpos comments on page 0: attach opening header to measure 1
            if det.page_idx == 0 and det.category in {"tempo", "metronome"}:
                first_measures = parts[0].findall("measure")
                if first_measures:
                    snapped_items.append(
                        (
                            det,
                            SnappedTarget(
                                part_idx=0,
                                part_el=parts[0],
                                measure_idx=0,
                                measure_el=first_measures[0],
                                measure_no=first_measures[0].get("number", "1"),
                                beat_divisions_offset=0,
                                divisions=1,
                                staff=1,
                                staff_y_hint=0.0,
                            ),
                        )
                    )
            continue

        if det.category == "hairpin" and det.wedge in {"crescendo", "diminuendo"}:
            ymid = 0.5 * (det.bbox[1] + det.bbox[3])
            start_t = snap_point_to_anchor(pg_anchors, det.bbox[0], ymid, category="hairpin", prefer_end=False)
            stop_t = snap_point_to_anchor(pg_anchors, det.bbox[2], ymid, category="hairpin", prefer_end=True)
            if start_t is None or stop_t is None:
                continue
            # Keep stop on the exact same part and staff, strictly after start
            if stop_t.part_idx != start_t.part_idx or (
                stop_t.measure_idx,
                10**9 if stop_t.end_of_measure else stop_t.beat_divisions_offset,
            ) <= (start_t.measure_idx, start_t.beat_divisions_offset):
                stop_t = SnappedTarget(
                    part_idx=start_t.part_idx,
                    part_el=start_t.part_el,
                    measure_idx=start_t.measure_idx,
                    measure_el=start_t.measure_el,
                    measure_no=start_t.measure_no,
                    beat_divisions_offset=start_t.beat_divisions_offset,
                    divisions=start_t.divisions,
                    staff=start_t.staff,
                    staff_y_hint=start_t.staff_y_hint,
                    end_of_measure=True,
                )
            elif stop_t.staff != start_t.staff:
                part_measures = start_t.part_el.findall("measure")
                stop_m_el = part_measures[stop_t.measure_idx] if stop_t.measure_idx < len(part_measures) else start_t.measure_el
                stop_t = SnappedTarget(
                    part_idx=start_t.part_idx,
                    part_el=start_t.part_el,
                    measure_idx=stop_t.measure_idx,
                    measure_el=stop_m_el,
                    measure_no=stop_m_el.get("number", stop_t.measure_no),
                    beat_divisions_offset=stop_t.beat_divisions_offset,
                    divisions=stop_t.divisions,
                    staff=start_t.staff,
                    staff_y_hint=start_t.staff_y_hint,
                    end_of_measure=stop_t.end_of_measure,
                )
            hairpin_items.append((det, start_t, stop_t))
            continue

        # Point-like or text markings: snap left-edge for spans/pedals/headers, center for compact marks
        x_ref = (
            det.bbox[0] + 0.15 * (det.bbox[2] - det.bbox[0])
            if det.category in {"tempo", "metronome", "agogic", "swell", "pedal_start", "pedal_words"}
            else 0.5 * (det.bbox[0] + det.bbox[2])
        )
        y_ref = 0.5 * (det.bbox[1] + det.bbox[3])
        prefer_end = det.category == "pedal_stop"
        snap = snap_point_to_anchor(pg_anchors, x_ref, y_ref, category=det.category, prefer_end=prefer_end)
        if snap is not None:
            snapped_items.append((det, snap))

    # Harmonize explicit metronome BPM onto any co-occurring tempo word in the same measure
    explicit_measure_bpm: dict[tuple[int, int], int] = {}
    for det, snap in snapped_items:
        if det.category == "metronome" and det.bpm is not None:
            explicit_measure_bpm[(snap.part_idx, snap.measure_idx)] = det.bpm

    # Track pedal starts per (part_idx, measure_idx) so same-beat '*' moves cleanly to end-of-measure
    pedal_start_offsets: dict[tuple[int, int], int] = {}
    for det, snap in snapped_items:
        if det.category == "pedal_start":
            pedal_start_offsets[(snap.part_idx, snap.measure_idx)] = snap.beat_divisions_offset

    # Track measure ranges already covered by CV hairpins so 'cresc.'/'dim.' doesn't open an overlapping wedge
    cv_wedge_measures: set[tuple[int, int, str]] = set()
    for det, s_t, e_t in hairpin_items:
        if det.wedge:
            for m_i in range(s_t.measure_idx, e_t.measure_idx + 1):
                cv_wedge_measures.add((s_t.part_idx, m_i, det.wedge))

    injected: list[dict[str, Any]] = []

    for det, snap in snapped_items:
        dyn_tags, words_set, _has_tempo, has_pedal_start = _measure_existing_tokens(snap.measure_el)
        emit_staff = part_has_staff.get(snap.part_idx, False)
        norm_label = det.label.strip().lower().rstrip(".")

        if det.category in {"tempo", "metronome"}:
            if norm_label in words_set:
                continue
            bpm = explicit_measure_bpm.get((snap.part_idx, snap.measure_idx), det.bpm)
            d_el = _build_direction_element("above")
            if det.category == "metronome" and det.beat_unit and det.printed_bpm:
                # Engrave the mark as printed, e.g. an eighth note = 140; the sound is in quarter notes
                dt_mark = ET.SubElement(d_el, "direction-type")
                mark = ET.SubElement(dt_mark, "metronome")
                ET.SubElement(mark, "beat-unit").text = det.beat_unit
                if det.dotted:
                    ET.SubElement(mark, "beat-unit-dot")
                ET.SubElement(mark, "per-minute").text = str(det.printed_bpm)
            else:
                dt = ET.SubElement(d_el, "direction-type")
                ET.SubElement(dt, "words").text = det.label
            if bpm is not None and not (det.category == "metronome" and det.beat_unit and det.printed_bpm):
                dt_metro = ET.SubElement(d_el, "direction-type")
                metro_el = ET.SubElement(dt_metro, "metronome", {"print-object": "no"})
                ET.SubElement(metro_el, "beat-unit").text = "quarter"
                ET.SubElement(metro_el, "per-minute").text = str(bpm)
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
                sound_tempo=bpm,
            )
            injected.append(
                {
                    "category": det.category,
                    "label": det.label,
                    "measure": snap.measure_no,
                    "bpm": bpm,
                    "source": det.source,
                }
            )

        elif det.category == "agogic":
            # Note: homr sometimes traps "atempo" inside <other-dynamics>; we still emit real <words>a tempo</words>
            existing_dir_words = {
                w.text.strip().lower().rstrip(".")
                for w in snap.measure_el.findall(".//words")
                if w.text
            }
            if norm_label in existing_dir_words:
                continue
            d_el = _build_direction_element("above")
            dt = ET.SubElement(d_el, "direction-type")
            ET.SubElement(dt, "words").text = det.label
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
            )
            injected.append(
                {"category": det.category, "label": det.label, "measure": snap.measure_no, "source": det.source}
            )

        elif det.category == "swell":
            if norm_label in words_set:
                continue
            d_el = _build_direction_element("below")
            dt_w = ET.SubElement(d_el, "direction-type")
            ET.SubElement(dt_w, "words").text = det.label
            add_wedge = det.wedge in {"crescendo", "diminuendo"} and (
                snap.part_idx,
                snap.measure_idx,
                det.wedge or "",
            ) not in cv_wedge_measures
            if add_wedge and det.wedge is not None:
                dt_wedge = ET.SubElement(d_el, "direction-type")
                ET.SubElement(dt_wedge, "wedge", type=det.wedge)
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
            )
            if add_wedge and det.wedge is not None:
                stop_el = _build_direction_element("below")
                dt_stop = ET.SubElement(stop_el, "direction-type")
                ET.SubElement(dt_stop, "wedge", type="stop")
                _insert_direction_at_offset(
                    snap.measure_el,
                    stop_el,
                    snap.beat_divisions_offset,
                    staff=snap.staff,
                    emit_staff=emit_staff,
                    end_of_measure=True,
                )
            injected.append(
                {"category": det.category, "label": det.label, "measure": snap.measure_no, "source": det.source}
            )

        elif det.category == "expression":
            if norm_label in words_set:
                continue
            d_el = _build_direction_element("below")
            dt = ET.SubElement(d_el, "direction-type")
            ET.SubElement(dt, "words").text = det.label
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
            )
            injected.append(
                {"category": det.category, "label": det.label, "measure": snap.measure_no, "source": det.source}
            )

        elif det.category == "dynamics":
            if det.label.lower() in dyn_tags:
                continue
            d_el = _build_direction_element("below")
            dt = ET.SubElement(d_el, "direction-type")
            dyn_el = ET.SubElement(dt, "dynamics")
            ET.SubElement(dyn_el, det.label.lower())
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
            )
            injected.append(
                {"category": det.category, "label": det.label, "measure": snap.measure_no, "source": det.source}
            )

        elif det.category == "pedal_start":
            if has_pedal_start:
                continue
            d_el = _build_direction_element("below")
            dt = ET.SubElement(d_el, "direction-type")
            ET.SubElement(dt, "pedal", type="start")
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
            )
            injected.append(
                {"category": det.category, "label": "Ped.", "measure": snap.measure_no, "source": det.source}
            )

        elif det.category == "pedal_stop":
            if any(p.get("type") == "stop" for p in snap.measure_el.findall(".//pedal")):
                continue
            end_flag = snap.end_of_measure
            start_off = pedal_start_offsets.get((snap.part_idx, snap.measure_idx))
            if start_off is not None and snap.beat_divisions_offset <= start_off:
                end_flag = True
            d_el = _build_direction_element("below")
            dt = ET.SubElement(d_el, "direction-type")
            ET.SubElement(dt, "pedal", type="stop")
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
                end_of_measure=end_flag,
            )
            injected.append(
                {"category": det.category, "label": "*", "measure": snap.measure_no, "source": det.source}
            )

        elif det.category == "pedal_words":
            if norm_label in words_set:
                continue
            d_el = _build_direction_element("below")
            dt = ET.SubElement(d_el, "direction-type")
            ET.SubElement(dt, "words").text = det.label
            _insert_direction_at_offset(
                snap.measure_el,
                d_el,
                snap.beat_divisions_offset,
                staff=snap.staff,
                emit_staff=emit_staff,
            )
            injected.append(
                {"category": det.category, "label": det.label, "measure": snap.measure_no, "source": det.source}
            )

    # Inject hairpin wedges (<direction><direction-type><wedge type="crescendo|diminuendo"/></direction-type></direction> + stop)
    for det, start_t, stop_t in hairpin_items:
        assert det.wedge in {"crescendo", "diminuendo"}
        if any(w.get("type") == det.wedge for w in start_t.measure_el.findall(".//wedge")):
            continue
        emit_staff = part_has_staff.get(start_t.part_idx, False)

        start_el = _build_direction_element("below")
        dt_start = ET.SubElement(start_el, "direction-type")
        ET.SubElement(dt_start, "wedge", type=det.wedge)
        _insert_direction_at_offset(
            start_t.measure_el,
            start_el,
            start_t.beat_divisions_offset,
            staff=start_t.staff,
            emit_staff=emit_staff,
            end_of_measure=False,
        )

        stop_el = _build_direction_element("below")
        dt_stop = ET.SubElement(stop_el, "direction-type")
        ET.SubElement(dt_stop, "wedge", type="stop")
        _insert_direction_at_offset(
            stop_t.measure_el,
            stop_el,
            stop_t.beat_divisions_offset,
            staff=stop_t.staff,
            emit_staff=emit_staff,
            end_of_measure=stop_t.end_of_measure,
        )
        injected.append(
            {
                "category": "hairpin",
                "label": det.label,
                "wedge": det.wedge,
                "measure": start_t.measure_no,
                "endMeasure": stop_t.measure_no,
                "source": det.source,
            }
        )

    return injected


# ---------- Top-Level Scan MusicXML Enrichment Pipeline ----------


_UNIT_QUARTERS = {"half": 2.0, "quarter": 1.0, "eighth": 0.5}


def classify_note_glyph(ink: Any, text_height: float) -> tuple[str, bool] | None:
    """The note value drawn in a crop (ink > 0) that ends before '=': ("eighth", dotted), or None if it's no note.

    OCR can't read the note of a metronome mark because it's a drawing. A note here is a tall shape with a wide
    head at the bottom and a stem rising from the head's right side. A hollow head is a half note; ink to the
    right of the stem is a flag.
    """
    import cv2
    import numpy as np

    count, labels, stats, _ = cv2.connectedComponentsWithStats((ink > 0).astype("uint8"), connectivity=8)
    for i in sorted(range(1, count), key=lambda c: -int(stats[c][0] + stats[c][2])):  # right to left
        x, y, w, h, _area = (int(v) for v in stats[i])
        if h < 1.1 * text_height or not 0.25 * h <= w <= 1.1 * h:
            continue
        mask = (labels[y : y + h, x : x + w] == i).astype("uint8")
        head_h = max(3, int(round(0.32 * h)))
        head = mask[h - head_h :]
        head_cols = np.flatnonzero(head.any(axis=0))
        head_w = int(head_cols[-1] - head_cols[0] + 1)
        runs = [_longest_run(mask[:, c]) for c in range(w)]
        stem = int(np.argmax(runs))
        if runs[stem] < 0.6 * h or head_w < 0.22 * h:
            continue
        # The stem is at the head's right: most of the head lies to its left
        if stem - int(head_cols[0]) < 0.45 * head_w:
            continue
        above = mask[: h - head_h]
        stem_w = max(1, int((np.array(runs) >= 0.55 * h).sum()))
        if int(above[:, : max(0, stem - stem_w)].sum()) > 0.06 * above.size:
            continue  # ink left of the stem above the head: a letter such as q or b
        flag = int(above[:, stem + stem_w :].sum())
        contours, _ = cv2.findContours(head, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        filled = np.zeros_like(head)
        cv2.drawContours(filled, contours, -1, 1, cv2.FILLED)
        hollow = int(head.sum()) < 0.82 * int(filled.sum())
        dotted = False
        for j in range(1, count):
            dx, dy, dw, dh, _ = (int(v) for v in stats[j])
            small = max(2.0, 0.05 * h) <= min(dw, dh) and max(dw, dh) <= min(0.28 * h, 1.7 * min(dw, dh))
            beside = x + int(head_cols[-1]) < dx <= x + w + 0.45 * h
            level = y + h - 1.4 * head_h <= dy + dh / 2 <= y + h
            if j != i and small and beside and level:
                dotted = True
        if hollow:
            return "half", dotted
        return ("eighth" if flag > 0.02 * h * h else "quarter"), dotted
    return None


def _longest_run(column: Any) -> int:
    best = run = 0
    for v in column:
        run = run + 1 if v else 0
        best = max(best, run)
    return best


def _apply_beat_unit(page_bgr: Any, det: DetectedAnnotation, text: str) -> None:
    """Read the drawn note before '=' and put the tempo in quarter notes."""
    import cv2

    if det.printed_bpm is None or "=" not in text:
        return
    x1, y1, x2, y2 = det.bbox
    th = y2 - y1
    # Where '=' is: at the start of "= 140", or after a letter OCR made of the note
    eq_x = x1 + (x2 - x1) * text.index("=") / max(1, len(text))
    page_h, page_w = page_bgr.shape[:2]
    # OCR's box starts early, under the flag of an eighth note, so look past the '=' as well
    left, right = max(0, int(eq_x - 2.6 * th)), min(page_w, int(eq_x + 0.7 * th))
    top, bottom = max(0, int(y1 - 1.8 * th)), min(page_h, int(y2 + 0.5 * th))
    if right - left < 5 or bottom - top < 5:
        return
    crop = page_bgr[top:bottom, left:right]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    found = classify_note_glyph(ink, 0.75 * th)
    if found is None:
        return
    unit, dotted = found
    bpm = det.printed_bpm * _UNIT_QUARTERS[unit] * (1.5 if dotted else 1.0)
    if not 15 <= bpm <= 360:
        return
    det.beat_unit, det.dotted, det.bpm = unit, dotted, round(bpm)
    sign = {"half": "half note", "quarter": "♩", "eighth": "♪"}[unit] + ("." if dotted else "")
    det.label = f"{sign} = {det.printed_bpm}"


def _share_metronome_bpm(found: list[DetectedAnnotation]) -> None:
    """A tempo word in the same text ("Allegro ♩ = 120") takes the metronome's tempo."""
    bpm = next((d.bpm for d in found if d.category == "metronome" and d.bpm), None)
    for d in found:
        if bpm and d.category == "tempo":
            d.bpm = bpm


# ---------- heading: title and composer ----------

_HEADING_PROMPT = (
    "This is the heading of a page of sheet music. Return JSON with the printed main title of the piece (the largest "
    'heading, without any subtitle) and the composer: {"title": "...", "composer": "..."}. Copy the printed words '
    "exactly. Use an empty string for anything that is not printed."
)
_HEADING_SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "composer": {"type": "string"}},
    "required": ["title", "composer"],
}


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def _is_printed(text: str, evidence: str) -> bool:
    """Whether most words of a model's answer really were read on the page by OCR."""
    words = [w for w in (_letters(t) for t in text.split()) if len(w) >= 3] or [_letters(text)]
    seen = _letters(evidence)
    return bool(words[0]) and sum(w in seen for w in words) >= 0.5 * len(words)


def read_heading(page_bgr: Any, evidence: str, *, ollama_url: str, ollama_model: str) -> dict[str, str]:
    """Title and composer from the top of page 1, read by the vision model and kept only if OCR saw the words."""
    import cv2

    base = ollama_url.strip().rstrip("/")
    if not ollama_model.strip() or urllib.parse.urlparse(base).scheme not in {"http", "https"}:
        return {}
    h, w = page_bgr.shape[:2]
    crop = page_bgr[: int(0.2 * h)]
    if w > 1200:
        crop = cv2.resize(crop, None, fx=1200 / w, fy=1200 / w, interpolation=cv2.INTER_AREA)
    try:
        payload = {
            "model": ollama_model.strip(),
            "prompt": _HEADING_PROMPT,
            "images": [_encode_png_base64(crop)],
            "format": _HEADING_SCHEMA,
            "stream": False,
            "options": {"temperature": 0.0},
        }
        req = urllib.request.Request(
            f"{base}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT_S) as resp:
            answer = json.loads(json.loads(resp.read().decode("utf-8")).get("response", "{}"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, AttributeError) as exc:
        log.warning("Heading not read by %s: %s", ollama_model, exc)
        return {}
    found: dict[str, str] = {}
    for key in ("title", "composer"):
        value = answer.get(key) if isinstance(answer, dict) else None
        value = " ".join(value.split()) if isinstance(value, str) else ""
        if 0 < len(value) <= 120 and _is_printed(value, evidence):
            found[key] = value.title() if key == "composer" and value.isupper() else value
    return found


def _set_heading(root: ET.Element, heading: dict[str, str]) -> bool:
    if title := heading.get("title"):
        work = root.find("work")
        if work is None:
            work = ET.Element("work")
            root.insert(0, work)
        el = work.find("work-title")
        if el is None:
            el = ET.SubElement(work, "work-title")
        el.text = title
        movement = root.find("movement-title")
        if movement is not None:
            movement.text = title
    if composer := heading.get("composer"):
        ident = root.find("identification")
        if ident is None:
            ident = ET.Element("identification")
            index = next((i for i, c in enumerate(root) if c.tag in {"defaults", "credit", "part-list"}), len(root))
            root.insert(index, ident)
        if not any(c.get("type") == "composer" for c in ident.findall("creator")):
            creator = ET.Element("creator", {"type": "composer"})
            creator.text = composer
            ident.insert(0, creator)
    return bool(heading)


def _opening_tempo(page_bgr: Any, boxes: list[_RawOcrBox]) -> list[DetectedAnnotation]:
    """The tempo printed at the head of page 1, for scores without note positions to place anything else."""
    found: list[DetectedAnnotation] = []
    for box in boxes:
        if box.y2 > 0.3 * page_bgr.shape[0]:
            continue
        marks = classify_annotation_text(box.text, bbox=(box.x1, box.y1, box.x2, box.y2), confidence=box.score)
        for det in marks:
            if det.category == "metronome":
                _apply_beat_unit(page_bgr, det, box.text)
        _share_metronome_bpm(marks)
        found.extend(d for d in marks if d.category in {"tempo", "metronome"})
    first: dict[str, DetectedAnnotation] = {}
    for det in sorted(found, key=lambda d: d.bbox[1]):
        first.setdefault(det.category, det)
    return list(first.values())


def detect_page_annotations(
    page_bgr: Any,
    page_idx: int,
    page_anchors: list[NoteAnchor],
    *,
    ollama_url: str | None = None,
    ollama_model: str | None = None,
) -> list[DetectedAnnotation]:
    """Run Tier 1 (RapidOCR + OpenCV hairpins/pedal-stars) and optional Tier 2 (Ollama VLM) on one page."""
    ocr_boxes = _run_rapidocr_boxes(page_bgr)
    tier1_text: list[DetectedAnnotation] = []
    text_mask_boxes: list[_RawOcrBox] = []
    for box in ocr_boxes:
        classified = classify_annotation_text(
            box.text,
            page_idx=page_idx,
            bbox=(box.x1, box.y1, box.x2, box.y2),
            confidence=box.score,
            source="tier1",
        )
        non_graphic = [c for c in classified if c.category not in {"hairpin", "pedal_stop"}]
        alpha_count = sum(ch.isalpha() for ch in box.text)
        # Mask confirmed text boxes (never graphic wedges '<'/'>' or isolated '*' stars)
        if non_graphic or (alpha_count >= 2 and box.score >= 0.75 and box.width < 6.5 * box.height):
            text_mask_boxes.append(box)
        for det in classified:
            if det.category == "metronome":
                _apply_beat_unit(page_bgr, det, box.text)
        _share_metronome_bpm(classified)
        tier1_text.extend(classified)

    cv_hairpins = detect_hairpins_cv(page_bgr, page_idx, text_mask_boxes, page_anchors)
    # Prefer precise OpenCV geometric hairpin bounds over any OCR '<'/'>' glyph box overlapping it
    tier1: list[DetectedAnnotation] = []
    for det in tier1_text:
        if det.category == "hairpin" and any(
            max(0.0, min(det.bbox[2], hp.bbox[2]) - max(det.bbox[0], hp.bbox[0])) > 0.0
            and abs(0.5 * (det.bbox[1] + det.bbox[3]) - 0.5 * (hp.bbox[1] + hp.bbox[3])) <= 50.0
            for hp in cv_hairpins
        ):
            continue
        tier1.append(det)
    tier1.extend(cv_hairpins)
    tier1.extend(_detect_pedal_release_stars_cv(page_bgr, page_idx, text_mask_boxes, tier1))

    resolved_model = ollama_model if ollama_model is not None else (OLLAMA_MODEL or config.OLLAMA_MODEL)
    resolved_url = ollama_url if ollama_url is not None else (OLLAMA_URL or config.OLLAMA_URL)
    if resolved_model and resolved_model.strip():
        tier2 = query_ollama_vlm(
            page_bgr,
            page_idx,
            ollama_url=resolved_url,
            ollama_model=resolved_model,
        )
        return merge_tier_detections(tier1, tier2)
    return tier1


def _write_xml_atomic(tree: ET.ElementTree, xml_path: Path) -> None:
    tmp = xml_path.with_name(f".{xml_path.name}.{uuid.uuid4().hex}.part")
    try:
        tree.write(tmp, encoding="utf-8", xml_declaration=True)
        tmp.replace(xml_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _add_lyrics(scan_path: Path, root: ET.Element, pages: list[Any]) -> dict[str, int]:
    """The lyrics are extra: whatever goes wrong with them, the notes are kept."""
    try:
        texts = lyrics.texts_of(scan_path, PDF_RENDER_DPI, _crop_offsets(scan_path))
        ocr = None if texts and all(texts) else _get_ocr_engine()
        sung = lyrics.add_lyrics(root, pages, texts, ocr)
    except Exception:
        log.exception("The lyrics of %s couldn't be read", scan_path.name)
        return {"placed": 0, "missed": 0}
    if sung["placed"] or sung["missed"]:
        log.info("Lyrics of %s: %d syllables placed, %d not", scan_path.name, sung["placed"], sung["missed"])
    return sung


def _add_hairpins(scan_path: Path, root: ET.Element, pages: list[Any]) -> int:
    """Crescendo and decrescendo signs: extra like the lyrics."""
    try:
        placed = hairpins.add_hairpins(root, pages)
    except Exception:
        log.exception("The hairpins of %s couldn't be read", scan_path.name)
        return 0
    if placed:
        log.info("Hairpins of %s: %d placed", scan_path.name, placed)
    return placed


def _crop_offsets(scan_path: Path) -> list[tuple[float, float]]:
    """Where homr's crop of each PDF page starts."""
    if scan_path.suffix.lower() != ".pdf":
        return []
    import cv2
    import numpy as np
    import pypdfium2 as pdfium

    try:
        from homr.autocrop import autocrop_with_offset
    except ImportError:
        return []
    pdf = pdfium.PdfDocument(str(scan_path))
    try:
        offsets = []
        for page in pdf:
            bgr = cv2.cvtColor(np.array(page.render(scale=PDF_RENDER_DPI / 72.0).to_pil().convert("RGB")), cv2.COLOR_RGB2BGR)
            _, (x, y) = autocrop_with_offset(bgr)
            offsets.append((float(x), float(y)))
        return offsets
    finally:
        pdf.close()


def enrich_scan_musicxml(
    scan_path: Path,
    xml_path: Path,
    *,
    ollama_url: str | None = None,
    ollama_model: str | None = None,
) -> dict[str, Any]:
    """Read annotations from scan_path (PNG/JPG/PDF) and atomically enrich homr's MusicXML at xml_path."""
    tree = parse_musicxml_with_comments(xml_path)
    root = tree.getroot()
    parts = root.findall("part")
    if not parts or not any(p.findall("measure") for p in parts):
        return {"path": str(xml_path), "pages": 0, "anchors": 0, "added": 0, "annotations": [], "items": []}

    pages = _load_scan_pages(scan_path)
    anchors = extract_anchors(root, num_pages=len(pages))
    resolved_model = ollama_model if ollama_model is not None else (OLLAMA_MODEL or config.OLLAMA_MODEL)
    resolved_url = ollama_url if ollama_url is not None else (OLLAMA_URL or config.OLLAMA_URL)
    heading: dict[str, str] = {}
    boxes: list[_RawOcrBox] = []
    if pages:
        # The top of the page on its own: small headings get lost when OCR scales a whole page down
        top = pages[0][: int(0.3 * pages[0].shape[0])]
        boxes = _run_rapidocr_boxes(top)
        evidence = " ".join([root.findtext("work/work-title") or "", *(b.text for b in boxes)])
        heading = read_heading(pages[0], evidence, ollama_url=resolved_url or "", ollama_model=resolved_model or "")
        _set_heading(root, heading)
    sung = _add_lyrics(scan_path, root, pages)
    pins = _add_hairpins(scan_path, root, pages)
    if not anchors or (len(pages) > 1 and not PDF_MARKINGS):
        opening = _opening_tempo(pages[0], boxes) if pages else []
        injected = inject_annotations_into_musicxml(root, [], opening)
        if injected or heading or sung["placed"] or pins:
            _write_xml_atomic(tree, xml_path)
        labels = list(dict.fromkeys(i["label"] for i in injected))
        return {
            "path": str(xml_path),
            "pages": len(pages),
            "anchors": len(anchors),
            "added": len(injected),
            "annotations": labels,
            "items": injected,
            "heading": heading,
            "lyrics": sung,
            "hairpins": pins,
        }
    anchors_by_page: dict[int, list[NoteAnchor]] = {}
    for a in anchors:
        anchors_by_page.setdefault(a.page_idx, []).append(a)

    all_detections: list[DetectedAnnotation] = []
    for page_idx, page_bgr in enumerate(pages):
        all_detections.extend(
            detect_page_annotations(
                page_bgr,
                page_idx,
                anchors_by_page.get(page_idx, []),
                ollama_url=ollama_url,
                # The vision model takes about a quarter of a minute a page and adds little to what OCR finds
                ollama_model=ollama_model if len(pages) == 1 else "",
            )
        )

    if pins:  # found with the staves known: the older detector takes ties and beams for more of them
        all_detections = [d for d in all_detections if d.category != "hairpin"]
    injected = inject_annotations_into_musicxml(root, anchors, all_detections)
    if injected or heading or sung["placed"] or pins:
        _write_xml_atomic(tree, xml_path)

    dedup_labels: list[str] = []
    seen_labels: set[str] = set()
    for item in injected:
        lbl = item["label"]
        if lbl not in seen_labels:
            seen_labels.add(lbl)
            dedup_labels.append(lbl)

    return {
        "path": str(xml_path),
        "pages": len(pages),
        "anchors": len(anchors),
        "added": len(injected),
        "annotations": dedup_labels,
        "items": injected,
        "heading": heading,
        "lyrics": sung,
        "hairpins": pins,
    }
