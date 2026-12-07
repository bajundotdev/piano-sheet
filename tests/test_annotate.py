"""Tests for open-source sheet music annotation OCR, OpenCV hairpin detection, Ollama VLM fusion, and OMR wiring."""

from __future__ import annotations

import io
import json
import subprocess
import types
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import cv2
import numpy as np
import pytest
from music21 import converter
from PIL import Image, ImageDraw, ImageFont

from app import analysis, annotate, config, engrave, omr


def _draw_staff(draw: ImageDraw.ImageDraw, x1: int, x2: int, top_y: int, spacing: int = 12) -> None:
    for i in range(5):
        y = top_y + i * spacing
        draw.line([(x1, y), (x2, y)], fill=(25, 25, 25), width=2)


def _draw_note(draw: ImageDraw.ImageDraw, x: int, y: int, stem_up: bool = True) -> None:
    draw.ellipse([(x - 8, y - 6), (x + 8, y + 6)], fill=(15, 15, 15))
    if stem_up:
        draw.line([(x + 7, y), (x + 7, y - 42)], fill=(15, 15, 15), width=2)
    else:
        draw.line([(x - 7, y), (x - 7, y + 42)], fill=(15, 15, 15), width=2)


def _draw_hairpin(
    img_bgr: np.ndarray,
    x1: int,
    x2: int,
    y_center: int,
    opening: int = 28,
    kind: str = "crescendo",
) -> None:
    half = opening // 2
    if kind == "crescendo":
        cv2.line(img_bgr, (x1, y_center), (x2, y_center - half), (15, 15, 15), 2, cv2.LINE_AA)
        cv2.line(img_bgr, (x1, y_center), (x2, y_center + half), (15, 15, 15), 2, cv2.LINE_AA)
    else:
        cv2.line(img_bgr, (x1, y_center - half), (x2, y_center), (15, 15, 15), 2, cv2.LINE_AA)
        cv2.line(img_bgr, (x1, y_center + half), (x2, y_center), (15, 15, 15), 2, cv2.LINE_AA)


def _build_two_system_score_xml() -> str:
    """Build a 4-measure grand-staff homr-style MusicXML with <!-- imgpos: x, y --> comments."""
    # System 1: Measure 1 (x=220..760), Measure 2 (x=920..1520), treble y~230, bass y~390
    # System 2: Measure 3 (x=220..760), Measure 4 (x=920..1520), treble y~720, bass y~880
    return """<?xml version="1.0" encoding="utf-8"?>
<score-partwise version="4.0">
  <work><work-title>Synthetic Piano Study</work-title></work>
  <part-list>
    <score-part id="P1">
      <part-name>Piano</part-name>
      <score-instrument id="P1-I1"><instrument-name>Piano</instrument-name></score-instrument>
      <midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>1</midi-program></midi-instrument>
    </score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>4</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <staves>2</staves>
        <clef number="1"><sign>G</sign><line>2</line></clef>
        <clef number="2"><sign>F</sign><line>4</line></clef>
      </attributes>
      <direction placement="below">
        <direction-type><dynamics><mf/></dynamics></direction-type>
        <staff>1</staff>
      </direction>
      <note>
        <pitch><step>C</step><octave>5</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 250, 230 -->
      </note>
      <note>
        <pitch><step>E</step><octave>5</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 560, 224 -->
      </note>
      <backup><duration>16</duration></backup>
      <note>
        <pitch><step>C</step><octave>3</octave></pitch>
        <duration>16</duration><voice>5</voice><type>whole</type><staff>2</staff>
        <!-- imgpos: 250, 390 -->
      </note>
    </measure>
    <measure number="2">
      <note>
        <pitch><step>G</step><octave>4</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 960, 236 -->
      </note>
      <note>
        <pitch><step>B</step><octave>4</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 1320, 228 -->
      </note>
      <backup><duration>16</duration></backup>
      <note>
        <pitch><step>G</step><octave>2</octave></pitch>
        <duration>16</duration><voice>5</voice><type>whole</type><staff>2</staff>
        <!-- imgpos: 960, 396 -->
      </note>
    </measure>
    <measure number="3">
      <note>
        <pitch><step>A</step><octave>4</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 250, 720 -->
      </note>
      <note>
        <pitch><step>C</step><octave>5</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 560, 714 -->
      </note>
      <backup><duration>16</duration></backup>
      <note>
        <pitch><step>F</step><octave>2</octave></pitch>
        <duration>16</duration><voice>5</voice><type>whole</type><staff>2</staff>
        <!-- imgpos: 250, 880 -->
      </note>
    </measure>
    <measure number="4">
      <note>
        <pitch><step>D</step><octave>5</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 960, 718 -->
      </note>
      <note>
        <pitch><step>C</step><octave>5</octave></pitch>
        <duration>8</duration><voice>1</voice><type>half</type><staff>1</staff>
        <!-- imgpos: 1320, 724 -->
      </note>
      <backup><duration>16</duration></backup>
      <note>
        <pitch><step>C</step><octave>3</octave></pitch>
        <duration>16</duration><voice>5</voice><type>whole</type><staff>2</staff>
        <!-- imgpos: 960, 882 -->
      </note>
      <barline location="right"><bar-style>light-heavy</bar-style></barline>
    </measure>
  </part>
</score-partwise>
"""


def _render_two_system_score_png(path: Path) -> Path:
    """Render synthetic grand-staff score image with clear text annotations + < and > hairpins."""
    w, h = 1800, 1120
    im = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    font_hdr = ImageFont.load_default(size=36)
    font_mark = ImageFont.load_default(size=34)

    # System 1 staves (treble top=206..254, bass top=366..414) + barlines + notes
    _draw_staff(draw, 160, 1620, 206)
    _draw_staff(draw, 160, 1620, 366)
    for bx in (160, 850, 1620):
        draw.line([(bx, 206), (bx, 414)], fill=(25, 25, 25), width=3)
    for nx, ny in [(250, 230), (560, 224), (250, 390), (960, 236), (1320, 228), (960, 396)]:
        _draw_note(draw, nx, ny)

    # System 2 staves (treble top=696..744, bass top=856..904) + barlines + notes
    _draw_staff(draw, 160, 1620, 696)
    _draw_staff(draw, 160, 1620, 856)
    for bx in (160, 850, 1620):
        draw.line([(bx, 696), (bx, 904)], fill=(25, 25, 25), width=3)
    for nx, ny in [(250, 720), (560, 714), (250, 880), (960, 718), (1320, 724), (960, 882)]:
        _draw_note(draw, nx, ny)

    # Measure 1 annotations: Allegro + q = 108 above staff, mf (already in XML!) + dolce between staves
    draw.text((195, 128), "Allegro", fill=(10, 10, 10), font=font_hdr)
    draw.text((415, 128), "q = 108", fill=(10, 10, 10), font=font_hdr)
    draw.text((235, 294), "mf", fill=(10, 10, 10), font=font_mark)
    draw.text((480, 294), "dolce", fill=(10, 10, 10), font=font_mark)

    # Measure 2 annotations: cresc. between staves
    draw.text((955, 294), "cresc.", fill=(10, 10, 10), font=font_mark)

    # Measure 3 annotations: rit. above staff, Ped. below bass staff
    draw.text((235, 628), "rit.", fill=(10, 10, 10), font=font_mark)
    draw.text((235, 938), "Ped.", fill=(10, 10, 10), font=font_mark)

    # Measure 4 annotations: a tempo above staff, * pedal release below bass staff
    draw.text((955, 628), "a tempo", fill=(10, 10, 10), font=font_mark)
    draw.text((1340, 938), "*", fill=(10, 10, 10), font=font_hdr)

    bgr = cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
    # Drawn hairpins between staves: '<' crescendo in Measure 3, '>' diminuendo in Measure 4
    _draw_hairpin(bgr, 260, 660, 800, opening=30, kind="crescendo")
    _draw_hairpin(bgr, 980, 1400, 800, opening=30, kind="diminuendo")

    cv2.imwrite(str(path), bgr)
    return path


def test_tier1_rapidocr_and_opencv_enrich_musicxml_valid_in_music21_and_verovio(tmp_path: Path):
    scan_png = _render_two_system_score_png(tmp_path / "study.png")
    xml_path = tmp_path / "study.musicxml"
    xml_path.write_text(_build_two_system_score_xml(), encoding="utf-8")

    summary = annotate.enrich_scan_musicxml(scan_png, xml_path, ollama_model="")
    assert summary["pages"] == 1
    assert summary["anchors"] == 12
    assert summary["added"] >= 8

    tree = ET.parse(xml_path)
    root = tree.getroot()
    measures = {m.get("number"): m for m in root.findall("./part/measure")}

    # Measure 1: Allegro + q = 108 harmonized at 108 BPM, dolce added, existing mf NOT duplicated
    m1_words = [w.text for w in measures["1"].findall(".//words") if w.text]
    assert "Allegro" in m1_words
    assert any("108" in w for w in m1_words)
    assert "dolce" in m1_words
    m1_tempos = [s.get("tempo") for s in measures["1"].findall(".//sound[@tempo]")]
    assert "108" in m1_tempos
    assert len(measures["1"].findall(".//dynamics/mf")) == 1, "existing homr <mf/> must not be duplicated"

    # Measure 2: cresc. text swell
    m2_words = [w.text for w in measures["2"].findall(".//words") if w.text]
    assert "cresc." in m2_words

    # Measure 3: rit. above, OpenCV '<' crescendo wedge, Ped. start below
    m3_words = [w.text for w in measures["3"].findall(".//words") if w.text]
    assert "rit." in m3_words
    m3_wedges = [w.get("type") for w in measures["3"].findall(".//wedge")]
    assert "crescendo" in m3_wedges
    assert "stop" in m3_wedges
    m3_pedals = [p.get("type") for p in measures["3"].findall(".//pedal")]
    assert "start" in m3_pedals

    # Measure 4: a tempo above, OpenCV '>' diminuendo wedge, '*' pedal stop below
    m4_words = [w.text for w in measures["4"].findall(".//words") if w.text]
    assert "a tempo" in m4_words
    m4_wedges = [w.get("type") for w in measures["4"].findall(".//wedge")]
    assert "diminuendo" in m4_wedges
    assert "stop" in m4_wedges
    m4_pedals = [p.get("type") for p in measures["4"].findall(".//pedal")]
    assert "stop" in m4_pedals

    # Verify music21 + analysis.describe() parse cleanly and report BPM = 108
    parsed = converter.parseFile(xml_path, forceSource=True)
    assert len(list(parsed.recurse().notes)) == 12
    info = analysis.describe(xml_path)
    assert info["bpm"] == 108
    assert info["measures"] == 4

    # Verify Verovio engraves SVG pages, timemap, and MIDI without error
    rendered = engrave.engrave(xml_path)
    assert len(rendered["pages"]) >= 1
    assert rendered["durationMs"] > 0
    midi_data = engrave.midi_bytes(xml_path)
    assert midi_data.startswith(b"MThd")


def test_multipage_pdf_and_imgpos_page_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify 2-page PDF rendering + negative-y imgpos page resets snap Page 2 marks to Measures 3-4."""
    monkeypatch.setattr(annotate, "PDF_MARKINGS", True)
    w, h = 1600, 1000
    font = ImageFont.load_default(size=36)

    # Page 1 image: System 1 at y=250 (m1), System 2 at y=700 (m2)
    im1 = Image.new("RGB", (w, h), (255, 255, 255))
    d1 = ImageDraw.Draw(im1)
    _draw_staff(d1, 150, 1450, 226)
    _draw_staff(d1, 150, 1450, 676)
    d1.text((180, 145), "Andante", fill=(10, 10, 10), font=font)
    d1.text((220, 760), "cantabile", fill=(10, 10, 10), font=font)

    # Page 2 image: imgpos resets back to y=250 (m3) and y=700 (m4) at the SAME pixel coords as Page 1!
    im2 = Image.new("RGB", (w, h), (255, 255, 255))
    d2 = ImageDraw.Draw(im2)
    _draw_staff(d2, 150, 1450, 226)
    _draw_staff(d2, 150, 1450, 676)
    d2.text((180, 145), "Presto", fill=(10, 10, 10), font=font)
    d2.text((220, 760), "una corda", fill=(10, 10, 10), font=font)
    bgr2 = cv2.cvtColor(np.array(im2), cv2.COLOR_RGB2BGR)
    _draw_hairpin(bgr2, 620, 1100, 780, opening=28, kind="diminuendo")
    im2 = Image.fromarray(cv2.cvtColor(bgr2, cv2.COLOR_BGR2RGB))

    pdf_path = tmp_path / "twopage.pdf"
    im1.save(pdf_path, "PDF", resolution=300.0, save_all=True, append_images=[im2])

    xml_text = """<?xml version="1.0" encoding="utf-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>4</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type><!-- imgpos: 240, 250 --></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type><!-- imgpos: 240, 700 --></note>
    </measure>
    <measure number="3">
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type><!-- imgpos: 240, 250 --></note>
    </measure>
    <measure number="4">
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 240, 700 --></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 950, 700 --></note>
    </measure>
  </part>
</score-partwise>
"""
    xml_path = tmp_path / "twopage.musicxml"
    xml_path.write_text(xml_text, encoding="utf-8")

    # Verify anchor page grouping from negative y jump (700 -> 250) even without <print new-page="yes"/>
    parsed_tree = annotate.parse_musicxml_with_comments(xml_path)
    anchors = annotate.extract_anchors(parsed_tree.getroot(), num_pages=2)
    page_by_measure = {a.measure_no: a.page_idx for a in anchors}
    assert page_by_measure == {"1": 0, "2": 0, "3": 1, "4": 1}

    summary = annotate.enrich_scan_musicxml(pdf_path, xml_path, ollama_model="")
    assert summary["pages"] == 2

    root = ET.parse(xml_path).getroot()
    measures = {m.get("number"): m for m in root.findall("./part/measure")}

    assert [w.text for w in measures["1"].findall(".//words")] == ["Andante"]
    assert measures["1"].find(".//sound").get("tempo") == "76"
    assert [w.text for w in measures["2"].findall(".//words")] == ["cantabile"]
    assert [w.text for w in measures["3"].findall(".//words")] == ["Presto"]
    assert measures["3"].find(".//sound").get("tempo") == "176"
    assert "una corda" in [w.text for w in measures["4"].findall(".//words")]
    assert "diminuendo" in [w.get("type") for w in measures["4"].findall(".//wedge")]

    # Both music21 and Verovio parse the enriched 2-page score cleanly
    assert analysis.describe(xml_path)["bpm"] == 76
    assert len(engrave.engrave(xml_path)["pages"]) >= 1


def test_tier2_ollama_vlm_fusion_and_error_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Verify Ollama VLM JSON grounding merges new markings, deduplicates Tier 1 hits, and survives errors."""
    im = Image.new("RGB", (1200, 500), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    _draw_staff(draw, 100, 1100, 210)
    draw.text((140, 130), "Moderato", fill=(10, 10, 10), font=ImageFont.load_default(size=36))
    scan_png = tmp_path / "vlm.png"
    im.save(scan_png)

    xml_base = """<?xml version="1.0" encoding="utf-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>4</divisions><key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type><!-- imgpos: 180, 230 --></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 680, 230 --></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 960, 230 --></note>
    </measure>
  </part>
</score-partwise>
"""
    xml_path = tmp_path / "vlm.musicxml"
    xml_path.write_text(xml_base, encoding="utf-8")

    captured_req: dict[str, object] = {}

    class _FakeHttpResponse:
        def __init__(self, body: str) -> None:
            self._buf = io.BytesIO(body.encode("utf-8"))

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self) -> _FakeHttpResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> _FakeHttpResponse:
        captured_req["url"] = req.full_url
        captured_req["timeout"] = timeout
        captured_req["payload"] = json.loads(req.data.decode("utf-8"))
        # Return duplicate "Moderato" (already found by RapidOCR) + VLM-only markings in Measure 2
        vlm_inner = {
            "annotations": [
                {"bbox": [140, 130, 310, 170], "kind": "tempo", "text": "Moderato"},
                {"bbox": [665, 290, 820, 325], "kind": "expression", "text": "espressivo"},
                {"bbox": [670, 150, 810, 185], "kind": "agogic", "text": "rubato"},
                {"bbox": [680, 340, 1020, 368], "kind": "hairpin_cresc", "text": "<"},
            ]
        }
        return _FakeHttpResponse(json.dumps({"response": json.dumps(vlm_inner)}))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    summary = annotate.enrich_scan_musicxml(
        scan_png,
        xml_path,
        ollama_url="http://127.0.0.1:11434/",
        ollama_model="qwen2.5vl:3b",
    )

    assert captured_req["url"] == "http://127.0.0.1:11434/api/generate"
    sent = captured_req["payload"]
    assert isinstance(sent, dict)
    assert sent["model"] == "qwen2.5vl:3b"
    assert sent["stream"] is False
    assert sent["format"] == "json"
    assert len(sent["images"]) == 1 and len(sent["images"][0]) > 100

    root = ET.parse(xml_path).getroot()
    m1 = root.find("./part/measure[@number='1']")
    m2 = root.find("./part/measure[@number='2']")
    assert m1 is not None and m2 is not None
    # Moderato was deduplicated (only 1 instance in Measure 1)
    assert [w.text for w in m1.findall(".//words")] == ["Moderato"]
    m2_words = [w.text for w in m2.findall(".//words")]
    assert "espressivo" in m2_words
    assert "rubato" in m2_words
    assert "crescendo" in [w.get("type") for w in m2.findall(".//wedge")]
    assert "espressivo" in summary["annotations"]

    # Now verify clean fallback when Ollama raises URLError / TimeoutError
    xml_fallback = tmp_path / "vlm_offline.musicxml"
    xml_fallback.write_text(xml_base, encoding="utf-8")

    def offline_urlopen(_req: urllib.request.Request, timeout: float = 0):
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", offline_urlopen)
    offline_summary = annotate.enrich_scan_musicxml(
        scan_png,
        xml_fallback,
        ollama_url="http://127.0.0.1:11434",
        ollama_model="qwen2.5vl:3b",
    )
    assert "Moderato" in offline_summary["annotations"], "Tier 1 must still succeed when Ollama is offline"


@pytest.mark.parametrize(
    ("raw_text", "expected_cat", "expected_label", "expected_bpm"),
    [
        ("♩ = 108", "metronome", "♩ = 108", 108),
        ("q = 96", "metronome", "q = 96", 96),
        ("M.M. 120", "metronome", "M.M. 120", 120),
        ("Grave", "tempo", "Grave", 42),
        ("Largo", "tempo", "Largo", 46),
        ("Lento", "tempo", "Lento", 52),
        ("Adagio", "tempo", "Adagio", 60),
        ("Andante", "tempo", "Andante", 76),
        ("Andantino", "tempo", "Andantino", 84),
        ("Moderato", "tempo", "Moderato", 100),
        ("Allegretto", "tempo", "Allegretto", 112),
        ("Allegro", "tempo", "Allegro", 132),
        ("Vivace", "tempo", "Vivace", 152),
        ("Presto", "tempo", "Presto", 176),
        ("ritardando", "agogic", "ritardando", None),
        ("rall.", "agogic", "rall.", None),
        ("accel.", "agogic", "accel.", None),
        ("stringendo", "agogic", "stringendo", None),
        ("Tempo I", "agogic", "Tempo I", None),
        ("meno mosso", "agogic", "meno mosso", None),
        ("piu mosso", "agogic", "più mosso", None),
        ("allargando", "agogic", "allargando", None),
        ("smorz.", "agogic", "smorz.", None),
        ("decresc.", "swell", "decresc.", None),
        ("dim.", "swell", "dim.", None),
        ("espress.", "expression", "espress.", None),
        ("leggiero", "expression", "leggiero", None),
        ("sotto voce", "expression", "sotto voce", None),
        ("pesante", "expression", "pesante", None),
        ("marcato", "expression", "marcato", None),
        ("poco a poco", "expression", "poco a poco", None),
        ("sfz", "dynamics", "sfz", None),
        ("fff", "dynamics", "fff", None),
        ("Ped.", "pedal_start", "Ped.", None),
        ("*", "pedal_stop", "*", None),
        ("con pedale", "pedal_words", "con pedale", None),
        ("senza pedale", "pedal_words", "senza pedale", None),
        ("tre corde", "pedal_words", "tre corde", None),
    ],
)
def test_classify_musical_vocabulary(
    raw_text: str,
    expected_cat: str,
    expected_label: str,
    expected_bpm: int | None,
):
    items = annotate.classify_annotation_text(raw_text, confidence=0.95)
    assert len(items) == 1
    assert items[0].category == expected_cat
    assert items[0].label == expected_label
    assert items[0].bpm == expected_bpm


def test_omr_wiring_annotate_toggle_error_safety_and_rog_offload(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    scan_png = _render_two_system_score_png(tmp_path / "scan.png")

    def fake_homr_run(cmd, **kwargs):
        out = Path(kwargs["cwd"]) / "scan.musicxml"
        out.write_text(_build_two_system_score_xml(), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(omr, "_homr", lambda: "/usr/bin/homr")
    monkeypatch.setattr(omr, "_rog_client", lambda: None)
    monkeypatch.delenv("ROG_AI_URL", raising=False)
    monkeypatch.setattr(subprocess, "run", fake_homr_run)

    # 1. ANNOTATE_SCANS=True enriches output atomically
    monkeypatch.setattr(config, "ANNOTATE_SCANS", True)
    out_xml, _ = omr.scan_to_musicxml(scan_png)
    assert "Allegro" in out_xml.read_text(encoding="utf-8")

    # 2. ANNOTATE_SCANS=False leaves homr output untouched
    monkeypatch.setattr(config, "ANNOTATE_SCANS", False)
    out_plain, _ = omr.scan_to_musicxml(scan_png)
    assert "Allegro" not in out_plain.read_text(encoding="utf-8")

    # 3. Unexpected exception inside enrich_scan_musicxml never breaks scan import
    monkeypatch.setattr(config, "ANNOTATE_SCANS", True)

    def boom(*_args, **_kwargs):
        raise RuntimeError("unexpected OCR glitch")

    monkeypatch.setattr(omr, "enrich_scan_musicxml", boom)
    out_safe, _ = omr.scan_to_musicxml(scan_png)
    assert out_safe.is_file()

    # 4. When ROG GPU worker is configured, omr.available() is True and scan_to_musicxml offloads to ROG
    monkeypatch.setattr(omr, "_homr", lambda: None)
    fake_rog = types.SimpleNamespace(
        configured=lambda: True,
        omr_and_annotate=lambda p, progress=None, route="omr": (b"<score-partwise version='4.0'><part id='P1'/></score-partwise>", {"gpu": "RTX"}),
    )
    monkeypatch.setattr(omr, "_rog_client", lambda: fake_rog)
    assert omr.available() is True
    rog_out, _ = omr.scan_to_musicxml(scan_png)
    assert "score-partwise" in rog_out.read_text(encoding="utf-8")


def test_print_new_page_cross_measure_hairpin_and_mid_measure_beat_offset(tmp_path: Path):
    """Verify <print new-page='yes'/>, cross-measure hairpin spans, and mid-measure beat snapping."""
    w, h = 1500, 520
    im = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=34)
    _draw_staff(draw, 120, 1380, 210)
    for bx in (120, 750, 1380):
        draw.line([(bx, 210), (bx, 258)], fill=(25, 25, 25), width=2)
    for nx in (200, 500, 840, 1140):
        _draw_note(draw, nx, 234)

    # Mid-measure "subito" right over beat 3 of Measure 1 (x=500, offset=8)
    draw.text((480, 140), "subito", fill=(10, 10, 10), font=font)
    bgr = cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
    # Cross-measure '<' crescendo hairpin from beat 3 of Measure 1 (x=500) to beat 3 of Measure 2 (x=1220)
    _draw_hairpin(bgr, 500, 1220, 315, opening=30, kind="crescendo")
    scan_png = tmp_path / "cross.png"
    cv2.imwrite(str(scan_png), bgr)

    xml_text = """<?xml version="1.0" encoding="utf-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>4</divisions><key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 200, 234 --></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 500, 234 --></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 840, 234 --></note>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><!-- imgpos: 1140, 234 --></note>
    </measure>
    <measure number="3">
      <print new-page="yes"/>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type><!-- imgpos: 200, 280 --></note>
    </measure>
  </part>
</score-partwise>
"""
    xml_path = tmp_path / "cross.musicxml"
    xml_path.write_text(xml_text, encoding="utf-8")

    # Verify <print new-page="yes"/> advances page_idx even when y increased (234 -> 280)
    anchors = annotate.extract_anchors(annotate.parse_musicxml_with_comments(xml_path).getroot())
    assert {a.measure_no: a.page_idx for a in anchors} == {"1": 0, "2": 0, "3": 1}

    annotate.enrich_scan_musicxml(scan_png, xml_path, ollama_model="")
    root = ET.parse(xml_path).getroot()
    m1 = root.find("./part/measure[@number='1']")
    m2 = root.find("./part/measure[@number='2']")
    assert m1 is not None and m2 is not None

    # Verify "subito" and wedge start sit AFTER the first note (at beat 3, offset=8) in Measure 1
    m1_tags = [c.tag for c in m1]
    first_note_idx = m1_tags.index("note")
    second_note_idx = m1_tags.index("note", first_note_idx + 1)
    dir_indices = [i for i, c in enumerate(m1) if c.tag == "direction"]
    assert all(first_note_idx < di < second_note_idx for di in dir_indices)
    assert [w.get("type") for w in m1.findall(".//wedge")] == ["crescendo"]
    assert [w.get("type") for w in m2.findall(".//wedge")] == ["stop"]

    # Both music21 and Verovio parse the cross-measure wedge without error
    converter.parseFile(xml_path, forceSource=True)
    assert engrave.engrave(xml_path)["durationMs"] > 0


def test_enrich_skips_the_slow_work_when_there_is_nowhere_to_place_annotations(monkeypatch, tmp_path):
    xml = tmp_path / "merged.musicxml"
    xml.write_text(
        '<score-partwise><part id="P1"><measure number="1"><note><pitch><step>C</step><octave>4</octave></pitch>'
        "<duration>4</duration></note></measure></part></score-partwise>"
    )
    monkeypatch.setattr(annotate, "_load_scan_pages", lambda _p: [np.full((100, 80, 3), 255, np.uint8)] * 10)
    monkeypatch.setattr(annotate, "_run_rapidocr_boxes", lambda _t: [])
    monkeypatch.setattr(annotate, "detect_page_annotations", lambda *_a, **_k: pytest.fail("OCR ran for nothing"))
    out = annotate.enrich_scan_musicxml(tmp_path / "scan.pdf", xml)
    assert (out["pages"], out["anchors"], out["added"]) == (10, 0, 0)


# ---------- drawn metronome notes, headings ----------


def _note(unit: str, dotted: bool = False, scale: float = 1.0) -> np.ndarray:
    """Ink of a note as engraved in a metronome mark: head bottom left, stem on its right, flag to the right."""
    img = np.zeros((140, 160), np.uint8)
    cv2.ellipse(img, (60, 110), (16, 11), -20, 0, 360, 255, 5 if unit == "half" else -1)
    cv2.line(img, (75, 106), (75, 30), 255, 3)
    if unit == "eighth":
        cv2.fillPoly(img, [np.array([[75, 30], [80, 46], [97, 62], [95, 82], [88, 66], [75, 52]], np.int32)], 255)
    if dotted:
        cv2.circle(img, (100, 106), 5, 255, -1)
    return cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


@pytest.mark.parametrize("scale", [0.5, 1.0, 2.0])
@pytest.mark.parametrize("dotted", [False, True])
@pytest.mark.parametrize("unit", ["eighth", "quarter", "half"])
def test_note_glyphs_are_told_apart(unit, dotted, scale):
    ink = (_note(unit, dotted, scale) > 127).astype(np.uint8)
    assert annotate.classify_note_glyph(ink, 45 * scale) == (unit, dotted)


@pytest.mark.parametrize("letter", ["q", "b", "J", "T", "h", "x"])
def test_letters_are_not_notes(letter):
    img = np.zeros((140, 160), np.uint8)
    cv2.putText(img, letter, (40, 100), cv2.FONT_HERSHEY_SIMPLEX, 2.6, 255, 6)
    assert annotate.classify_note_glyph((img > 127).astype(np.uint8), 45) is None


def _page_with_tempo(unit: str, dotted: bool = False) -> tuple[np.ndarray, annotate._RawOcrBox]:
    page = np.full((1000, 800, 3), 255, np.uint8)
    glyph = _note(unit, dotted, 0.5)
    page[100 : 100 + glyph.shape[0], 200 : 200 + glyph.shape[1]][glyph > 127] = 0
    cv2.line(page, (262, 136), (274, 136), (0, 0, 0), 2)  # the "="
    cv2.line(page, (262, 142), (274, 142), (0, 0, 0), 2)
    # As on a real page, the box starts left of the "=", under the note's flag
    return page, annotate._RawOcrBox("= 140", 242.0, 126.0, 320.0, 152.0, 0.94)


@pytest.mark.parametrize(
    ("unit", "dotted", "quarters", "label"),
    [("eighth", False, 70, "♪ = 140"), ("quarter", False, 140, "♩ = 140"), ("quarter", True, 210, "♩. = 140")],
)
def test_tempo_uses_the_printed_note(unit, dotted, quarters, label):
    page, box = _page_with_tempo(unit, dotted)
    (det,) = annotate._opening_tempo(page, [box])
    assert (det.beat_unit, det.dotted, det.bpm, det.printed_bpm, det.label) == (unit, dotted, quarters, 140, label)


def test_circa_tempo_is_read():
    (det,) = annotate.classify_annotation_text("= ca. 72")
    assert (det.category, det.bpm) == ("metronome", 72)


MERGED = (
    '<score-partwise version="4.0"><work><work-title>Holy (For Choir) Night</work-title></work><identification/>'
    '<part-list><score-part id="P1"><part-name>V</part-name></score-part></part-list><part id="P1">'
    '<measure number="1"><attributes><divisions>2</divisions><time><beats>12</beats><beat-type>8</beat-type></time>'
    "<clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>4</octave></pitch>"
    "<duration>12</duration><type>whole</type><dot/></note></measure></part></score-partwise>"
)


def test_merged_pdf_gets_its_heading_and_printed_tempo(monkeypatch, tmp_path):
    xml = tmp_path / "merged.musicxml"
    xml.write_text(MERGED)
    page, box = _page_with_tempo("eighth")
    monkeypatch.setattr(annotate, "_load_scan_pages", lambda _p: [page] * 3)
    monkeypatch.setattr(annotate, "_run_rapidocr_boxes", lambda _t: [box, annotate._RawOcrBox("Music by Adolphe A dam", 0, 10, 90, 20, 1)])
    monkeypatch.setattr(annotate, "detect_page_annotations", lambda *_a, **_k: pytest.fail("OCR ran on every page"))
    monkeypatch.setattr(annotate, "read_heading", lambda *_a, **_k: {"title": "O Holy Night", "composer": "Adolphe Adam"})
    out = annotate.enrich_scan_musicxml(tmp_path / "scan.pdf", xml)
    assert out["annotations"] == ["♪ = 140"]
    root = ET.parse(xml).getroot()
    assert root.findtext("work/work-title") == "O Holy Night"
    assert root.findtext("identification/creator") == "Adolphe Adam"
    assert (root.findtext(".//metronome/beat-unit"), root.findtext(".//metronome/per-minute")) == ("eighth", "140")
    assert root.find(".//sound").get("tempo") == "70"
    info = analysis.describe(xml)
    assert (info["bpm"], info["title"], info["composer"]) == (70, "O Holy Night", "Adolphe Adam")
    # A 12/8 bar is 6 quarter notes: at 70 a minute it lasts about 5.1 s
    assert engrave.engrave(xml, expressive=False)["durationMs"] == pytest.approx(6 * 60000 / 70, rel=0.02)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"title": "O Holy Night", "composer": "ADOLPHE ADAM"}, {"title": "O Holy Night", "composer": "Adolphe Adam"}),
        ({"title": "Silent Night Moonlight Sonata", "composer": "Ludwig Beethoven"}, {}),
        ({"title": "", "composer": None}, {}),
        ("nonsense", {}),
    ],
)
def test_heading_is_kept_only_when_it_is_on_the_page(monkeypatch, answer, expected):
    body = json.dumps({"response": json.dumps(answer)}).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(body))
    page = np.full((500, 400, 3), 255, np.uint8)
    evidence = "Holy (For T-1) Night Music by Adolphe A dam"
    assert annotate.read_heading(page, evidence, ollama_url="http://o:11434", ollama_model="m") == expected


def test_heading_failure_keeps_the_scan(monkeypatch):
    def down(*_a, **_k):
        raise urllib.error.URLError("asleep")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    page = np.full((500, 400, 3), 255, np.uint8)
    assert annotate.read_heading(page, "x", ollama_url="http://o:11434", ollama_model="m") == {}

