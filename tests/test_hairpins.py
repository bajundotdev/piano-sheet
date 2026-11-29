"""Crescendo and decrescendo signs: found on the page, placed in the score, heard in playback."""

import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from app import annotate, engrave, expressive, hairpins, lyrics  # noqa: E402

U = 20


def _page(tops=(200,), height=900, width=1700):
    page = np.full((height, width), 255, np.uint8)
    for top in tops:
        for k in range(5):
            cv2.line(page, (100, top + k * U), (1600, top + k * U), 0, 2)
    return page


def _hairpin(page, x1, x2, y, opening=24, crescendo=True):
    closed, opened = (x1, x2) if crescendo else (x2, x1)
    for side in (-1, 1):
        cv2.line(page, (closed, y), (opened, y + side * opening // 2), 0, 2)


def _found(page):
    return [(h.kind, round(h.x1, -1), round(h.x2, -1)) for h in hairpins.find_hairpins(page, lyrics.find_staves(page))]


def test_both_kinds_below_and_above_the_staff():
    page = _page()
    _hairpin(page, 300, 800, 340)
    _hairpin(page, 900, 1400, 140, crescendo=False)
    assert _found(page) == [("diminuendo", 900, 1400), ("crescendo", 300, 800)]


@pytest.mark.parametrize(("length", "opening"), [(60, 14), (300, 20), (1300, 26)])
def test_short_and_long_ones(length, opening):
    page = _page()
    _hairpin(page, 200, 200 + length, 340, opening)
    assert len(_found(page)) == 1


def test_one_that_stays_open_and_one_crossing_a_barline():
    page = _page((200, 500))
    for side in (-1, 1):  # the sides start a little apart
        cv2.line(page, (300, 400 + side * 4), (900, 400 + side * 13), 0, 2)
    cv2.line(page, (600, 200), (600, 580), 0, 3)
    assert [k for k, _, _ in _found(page)] == ["crescendo"]


def test_what_is_no_hairpin():
    page = _page((200, 560))
    cv2.ellipse(page, (500, 320), (200, 24), 0, 0, 180, 0, 3)  # a tie
    cv2.ellipse(page, (500, 420), (200, 24), 0, 180, 360, 0, 3)  # its mirror: a lens
    cv2.line(page, (900, 330), (1300, 330), 0, 3)  # an extender line
    cv2.line(page, (900, 360), (1300, 360), 0, 3)  # and another
    cv2.line(page, (900, 480), (1300, 450), 0, 12)  # a beam
    cv2.line(page, (900, 500), (1300, 470), 0, 12)
    cv2.rectangle(page, (1400, 400), (1500, 450), 0, 2)  # the box of a rehearsal letter
    cv2.putText(page, "cresc. Glo - ri - a", (120, 420), cv2.FONT_HERSHEY_COMPLEX, 0.9, 0, 2)
    assert _found(page) == []


def test_a_page_without_staves():
    page = np.full((500, 500), 255, np.uint8)
    _hairpin(page, 100, 300, 250)
    assert _found(page) == []


def _note(x, y, duration, staff=1):
    return (
        f"<note><pitch><step>C</step><octave>5</octave></pitch><duration>{duration}</duration>"
        f"<staff>{staff}</staff><!-- imgpos: {x}, {y} --></note>"
    )


def _score(*parts, staves=1):
    attributes = f"<attributes><divisions>4</divisions><staves>{staves}</staves></attributes>"
    xml = "<score-partwise>" + "".join(
        f'<part id="P{n}">'
        + "".join(f'<measure number="{i}">{attributes if i == 1 else ""}{m}</measure>' for i, m in enumerate(bars, 1))
        + "</part>"
        for n, bars in enumerate(parts, 1)
    )
    return ET.fromstring(xml + "</score-partwise>", ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))


def _head(page, x, y):
    cv2.ellipse(page, (x, y), (13, 9), -20, 0, 360, 0, -1)
    cv2.line(page, (x + 12, y - 3), (x + 12, y - 60), 0, 3)


def _wedges(root, part=0):
    """(bar, quarter, type) of every wedge of a part."""
    out = []
    for i, measure in enumerate(root.findall("part")[part].findall("measure"), 1):
        position = 0
        for item in measure:
            if item.tag == "note":
                position += int(item.findtext("duration"))
            wedge = item.find(".//wedge") if item.tag == "direction" else None
            if wedge is not None:
                out.append((i, (position + int(item.findtext("offset") or 0)) / 4, wedge.get("type")))
    return sorted(out, key=lambda w: w[:2])


def _two_bars():
    page = _page()
    for x, y in ((300, 240), (600, 240), (1000, 240), (1300, 240)):
        _head(page, x, y)
    for x in (100, 800, 1600):
        cv2.line(page, (x, 200), (x, 280), 0, 3)
    root = _score([_note(300, 240, 8) + _note(600, 240, 8), _note(1000, 240, 8) + _note(1300, 240, 8)])
    return page, root


def test_it_starts_and_ends_at_its_notes():
    page, root = _two_bars()
    _hairpin(page, 300, 600, 340)
    assert hairpins.add_hairpins(root, [page]) == 1
    assert _wedges(root) == [(1, 0, "crescendo"), (1, 2, "stop")]


def test_it_goes_over_a_barline_and_ends_with_the_bar():
    page, root = _two_bars()
    _hairpin(page, 600, 1590, 340, crescendo=False)
    hairpins.add_hairpins(root, [page])
    assert _wedges(root) == [(1, 2, "diminuendo"), (2, 4, "stop")]


def test_from_a_barline_on_is_the_next_bar():
    page, root = _two_bars()
    _hairpin(page, 806, 1300, 340)
    hairpins.add_hairpins(root, [page])
    assert _wedges(root)[0] == (2, 0, "crescendo")


def test_inside_a_held_note():
    page = _page()
    _head(page, 200, 240)
    for x in (100, 1600):
        cv2.line(page, (x, 200), (x, 280), 0, 3)
    root = _score([_note(200, 240, 16)])
    _hairpin(page, 900, 1590, 340)
    hairpins.add_hairpins(root, [page])
    (bar, start, kind), (_, stop, _) = _wedges(root)
    assert (bar, kind, stop) == (1, "crescendo", 4) and 1.5 < start < 2.5


def test_the_nearer_staff_gets_it():
    page = _page((200, 500))
    for y in (240, 540):
        _head(page, 300, y)
        _head(page, 900, y)
    root = _score([_note(300, 240, 8) + _note(900, 240, 8)], [_note(300, 540, 8) + _note(900, 540, 8)])
    _hairpin(page, 300, 900, 310)
    _hairpin(page, 300, 900, 470, crescendo=False)
    hairpins.add_hairpins(root, [page])
    assert [w[2] for w in _wedges(root, 0)] == ["crescendo", "stop"]
    assert [w[2] for w in _wedges(root, 1)] == ["diminuendo", "stop"]
    assert root.findall("part")[1].find(".//direction").get("placement") == "above"


def test_a_failure_keeps_the_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(annotate.hairpins, "add_hairpins", lambda *_: 1 / 0)
    assert annotate._add_hairpins(tmp_path / "x.png", _score([_note(1, 1, 4)]), []) == 0


# ---------- playback ----------


def _d(kind: str, number: int = 1, offset: int | None = None, staff: int | None = None) -> str:
    return (
        f'<direction><direction-type><wedge type="{kind}" number="{number}"/></direction-type>'
        + (f"<offset>{offset}</offset>" if offset is not None else "")
        + (f"<staff>{staff}</staff>" if staff else "")
        + "</direction>"
    )


def _quarters(steps: str, staff: int | None = None, voice: int = 1) -> str:
    tag = f"<staff>{staff}</staff>" if staff else ""
    return "".join(
        f"<note><pitch><step>{s}</step><octave>5</octave></pitch><duration>4</duration><voice>{voice}</voice>"
        f"<type>quarter</type>{tag}</note>"
        for s in steps
    )


def _file(tmp_path: Path, *parts, staves: int = 1) -> Path:
    head = (
        f"<attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>{staves}</staves>"
        + "".join(f'<clef number="{n}"><sign>G</sign><line>2</line></clef>' for n in range(1, staves + 1))
        + "</attributes>"
    )
    names = "".join(f'<score-part id="P{n}"><part-name>V{n}</part-name></score-part>' for n in range(1, len(parts) + 1))
    xml = f'<?xml version="1.0"?><score-partwise version="4.0"><part-list>{names}</part-list>'
    for n, bars in enumerate(parts, 1):
        xml += f'<part id="P{n}">' + "".join(
            f'<measure number="{i}">{head if i == 1 else ""}{b}</measure>' for i, b in enumerate(bars, 1)
        )
        xml += "</part>"
    out = tmp_path / "s.musicxml"
    out.write_text(xml + "</score-partwise>")
    return out


def _spans(path: Path):
    ann = expressive.extract_score_annotations(path, mei_xml=None, timemap=None)
    return [(h.direction, h.q_start, h.q_end, h.staff) for h in ann.hairpins]


def test_a_stop_written_before_its_start(tmp_path):
    path = _file(tmp_path, [_d("stop", offset=12) + _d("crescendo") + _quarters("CDEF")])
    assert ("cresc", 0.0, 3.0, 1) in _spans(path)


def test_voices_keep_their_own_and_a_piano_plays_it_with_both_hands(tmp_path):
    bar = _d("crescendo") + _quarters("CDEF") + _d("stop")
    assert {s[3] for s in _spans(_file(tmp_path, [bar], [bar], [bar]))} == {1, 2, 3}
    piano = _d("diminuendo", staff=1) + _quarters("CDEF", 1) + _d("stop", staff=1)
    piano += "<backup><duration>16</duration></backup>" + _quarters("CDEF", 2, 5)
    assert {s[3] for s in _spans(_file(tmp_path, [piano], staves=2))} == {1, 2}


def _loudness(path: Path):
    import io

    import mido

    midi = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(path, expressive=True)))
    return [m.velocity for t in midi.tracks for m in t if m.type == "note_on" and m.velocity]


def test_it_gets_louder_then_softer_without_a_jump(tmp_path):
    plain = _loudness(_file(tmp_path, [_quarters("CDEF"), _quarters("FEDC")]))
    shaped = _loudness(
        _file(tmp_path, [_d("crescendo") + _quarters("CDEF") + _d("stop"), _d("diminuendo", 2) + _quarters("FEDC") + _d("stop", 2)])
    )
    gain = [b - a for a, b in zip(plain, shaped)]
    assert gain[0] < gain[1] < gain[2] < gain[3], gain
    assert gain[4] > gain[5] > gain[6] > gain[7], gain
    assert abs(gain[4] - gain[3]) <= 6, "the second starts where the first ended"


def test_it_is_engraved(tmp_path):
    svg = "".join(engrave.engrave(_file(tmp_path, [_d("crescendo") + _quarters("CDEF") + _d("stop")]))["pages"])
    assert 'class="hairpin' in svg
