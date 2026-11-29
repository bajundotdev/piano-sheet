"""Where the bars of a scan stand on its pages."""

import json
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import edit, main, printed
from app.lyrics import find_staves

W, H, UNIT = 1600, 2000, 16


def page(systems, right=1500):
    """systems: (top of the first staff, number of staves, barlines)"""
    ink = np.full((H, W), 255, np.uint8)
    for top, count, bars in systems:
        for k in range(count):
            y = top + k * 160
            for line in range(5):
                ink[y + line * UNIT : y + line * UNIT + 2, 100:right] = 0
            for x in bars:
                ink[y : y + 4 * UNIT + 2, x : x + 3] = 0
        ink[top : top + (count - 1) * 160 + 4 * UNIT + 2, 100:103] = 0
    return ink


def note(x, y, staff=1):
    return f"<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type><staff>{staff}</staff><!-- imgpos: {x}, {y} --></note>"


def reading(parts):
    """parts: for each, the (x, y) of the note of every bar"""
    body = ""
    for p, bars in enumerate(parts):
        body += f'<part id="P{p}">'
        for i, (x, y) in enumerate(bars):
            body += f'<measure number="{i + 1}">{"<!-- page: 0 -->" if i == 0 else ""}{note(x, y)}</measure>'
        body += "</part>"
    xml = '<score-partwise version="4.0"><part-list>'
    xml += "".join(f'<score-part id="P{p}"><part-name>V</part-name></score-part>' for p in range(len(parts)))
    return ET.fromstring(f"{xml}</part-list>{body}</score-partwise>", edit.parse())


TWO = [(300, 2, [600, 1000, 1498]), (1000, 2, [800, 1498])]
NOTES = [
    [(300, 330), (700, 330), (1200, 330), (300, 1030), (1000, 1030)],
    [(300, 490), (700, 490), (1200, 490), (300, 1190), (1000, 1190)],
]


def scan(tmp_path, ink):
    path = tmp_path / "source.png"
    Image.fromarray(ink).save(path)
    return path


def edges(found):
    return [(round(b["x1"] * W), round(b["x2"] * W)) for b in found["bars"]]


def test_staves_joined_at_the_left_are_a_system():
    ink = page(TWO)
    assert [len(s) for s in printed.group_systems(ink, find_staves(ink))] == [2, 2]


def test_every_bar_is_between_its_barlines(tmp_path):
    found = printed.locate(reading(NOTES), scan(tmp_path, page(TWO)))
    assert [b["system"] for b in found["bars"]] == [0, 0, 0, 1, 1]
    assert all(b["exact"] for b in found["bars"])
    for (a, b), (x1, x2) in zip(edges(found), [(100, 601), (601, 1001), (1001, 1499), (100, 801), (801, 1499)]):
        assert abs(a - x1) <= 4 and abs(b - x2) <= 4
    assert found["systems"][0]["rows"] == [0, 1]


def test_the_next_key_at_the_end_of_a_line_is_not_a_bar(tmp_path):
    found = printed.locate(reading(NOTES), scan(tmp_path, page([(300, 2, [600, 1000, 1410]), TWO[1]])))
    assert all(b["exact"] for b in found["bars"])
    assert abs(edges(found)[2][1] - 1411) <= 4


def test_where_a_barline_is_missing_the_notes_tell(tmp_path):
    found = printed.locate(reading(NOTES), scan(tmp_path, page([(300, 2, [600, 1498]), TWO[1]])))
    assert [b["exact"] for b in found["bars"]] == [False, False, False, True, True]
    (a1, b1), (a2, b2), (a3, b3) = edges(found)[:3]
    assert abs(b1 - 601) <= 4 and a2 == b1, "the barline which is there is used"
    assert 700 < b2 < 1200 and a3 == b2


def test_a_part_left_out_of_a_system_has_no_staff_there(tmp_path):
    root = reading([NOTES[0], NOTES[1]])
    for measure in root.findall("part")[0].findall("measure")[:3]:
        measure.remove(measure.find("note"))
    found = printed.locate(root, scan(tmp_path, page([(300, 1, [600, 1000, 1498]), TWO[1]])))
    assert found["systems"][0]["rows"] == [None, 0]
    assert found["systems"][1]["rows"] == [0, 1]


def test_an_old_reading_says_why_there_is_nothing(tmp_path):
    root = ET.fromstring("<score-partwise><part-list/><part id='P1'><measure/></part></score-partwise>")
    with pytest.raises(printed.NoPrint, match="Scan it again"):
        printed.locate(root, scan(tmp_path, page(TWO)))


def test_it_is_kept_and_an_old_file_is_not_trusted(tmp_path):
    path, cache = scan(tmp_path, page(TWO)), tmp_path / "print.json"
    first = printed.load(cache, reading(NOTES), path)
    path.unlink()
    assert printed.load(cache, reading(NOTES), path) == first
    cache.write_text(json.dumps({"version": -1}))
    with pytest.raises(FileNotFoundError):
        printed.load(cache, reading(NOTES), path)


@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "SCORES_DIR", tmp_path)
    d = tmp_path / ("a" * 32)
    d.mkdir()
    scan(d, page(TWO))
    (d / "source.musicxml").write_bytes(ET.tostring(reading(NOTES)))
    meta = {"id": d.name, "name": "S", "format": "musicxml", "origin": "omr", "source": "source.musicxml", "scan": "source.png"}
    (d / "meta.json").write_text(json.dumps(meta))
    return d


def test_endpoints(stored):
    with TestClient(main.app) as client:
        base = f"/api/scores/{stored.name}/print"
        assert len(client.get(base).json()["bars"]) == 5
        picture = client.get(f"{base}/0.jpg")
        assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg"
        assert client.get(f"{base}/1.jpg").status_code == 404
        assert client.get(f"{base}/-1.jpg").status_code == 422
        (stored / "print.json").unlink()
        (stored / "print_0.jpg").unlink()
        (stored / "source.png").write_bytes(b"not a picture")
        assert client.get(base).status_code == 422
        assert client.get(f"{base}/0.jpg").status_code == 422
        assert not (stored / "print_0.jpg").exists()


def test_a_score_without_a_scan_has_no_print(stored):
    meta = json.loads((stored / "meta.json").read_text())
    del meta["scan"]
    (stored / "meta.json").write_text(json.dumps(meta))
    with TestClient(main.app) as client:
        assert client.get(f"/api/scores/{stored.name}/print").status_code == 404
        assert client.get(f"/api/scores/{stored.name}/print/0.jpg").status_code == 404


def test_corrections_do_not_move_the_print(stored):
    """What was read stays the base, also when the notes of the first system were all taken out."""
    (stored / "edits").mkdir()
    (stored / "edits" / "original.musicxml").write_bytes((stored / "source.musicxml").read_bytes())
    root = reading(NOTES)
    for part in root.findall("part"):
        for measure in part.findall("measure")[:3]:
            measure.remove(measure.find("note"))
    (stored / "source.musicxml").write_bytes(ET.tostring(root))
    with TestClient(main.app) as client:
        found = client.get(f"/api/scores/{stored.name}/print").json()
    assert [b["system"] for b in found["bars"]] == [0, 0, 0, 1, 1]
