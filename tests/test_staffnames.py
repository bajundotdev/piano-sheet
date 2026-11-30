"""Names of one's own for the staves."""

import io
import re
import xml.etree.ElementTree as ET

import mido
import pytest
from fastapi.testclient import TestClient

from app import engrave, main, staffnames

N = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>{}</staff></note>"


def score():
    """Two voices and a piano of two staves."""
    names = [("P1", "Voice"), ("P2", "Voice"), ("P3", "Piano")]
    xml = '<score-partwise version="4.0"><part-list>' + "".join(f'<score-part id="{i}"><part-name>{n}</part-name></score-part>' for i, n in names) + "</part-list>"
    for i, _ in names:
        piano = i == "P3"
        head = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
        head += ('<staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef>' if piano else "<clef><sign>G</sign><line>2</line></clef>") + "</attributes>"
        bar = N.format(1) + ("<backup><duration>4</duration></backup>" + N.format(2).replace("<voice>1", "<voice>5") if piano else "")
        new_line = '<print new-system="yes"/>'
        xml += f'<part id="{i}"><measure number="1">{head}{bar}</measure><measure number="2">{new_line}{bar}</measure></part>'
    return xml + "</score-partwise>"


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def sid(client):
    return client.post("/api/scores/upload", files={"file": ("s.musicxml", score().encode(), "text/xml")}).json()["id"]


def rename(client, sid, **names):
    return client.patch(f"/api/scores/{sid}/staves", json={"names": {k[1:]: v for k, v in names.items()}})


def drawn(client, sid):
    r = client.get(f"/api/scores/{sid}/render", params={"expressive": False}).json()
    return r, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", "".join(r["pages"])))


@pytest.mark.parametrize(("name", "short"), [("Tenor 1", "T1"), ("Soprano", "S"), ("Right hand", "RH"), ("Žofie", "Ž"), ("2nd violin", "2NV"), ("–", "")])
def test_short_names(name, short):
    assert staffnames.short(name) == short


def test_a_name_is_on_the_sheet_and_kept(client, sid):
    assert rename(client, sid, n1="  Soprano  1 ", n4="Left hand").json() == {"names": {"1": "Soprano 1", "4": "Left hand"}}
    r, text = drawn(client, sid)
    assert "Soprano 1" in text and "Left hand" in text and "Piano" in text
    assert [(s["n"], s["label"], s.get("name")) for s in r["staves"]] == [(1, "Voice", "Soprano 1"), (2, "Voice", None), (3, "Piano", None), (4, "Piano", "Left hand")]
    assert rename(client, sid, n2="Alto").json()["names"] == {"1": "Soprano 1", "2": "Alto", "4": "Left hand"}


def test_the_music_stays_the_same(client, sid):
    before, _ = drawn(client, sid)
    rename(client, sid, n1="Soprano")
    after, _ = drawn(client, sid)
    assert [(e["tstamp"], len(e.get("on", []))) for e in after["timemap"]] == [(e["tstamp"], len(e.get("on", []))) for e in before["timemap"]]
    assert sorted(after["pitches"].values()) == sorted(before["pitches"].values()) and sorted(after["noteStaff"].values()) == sorted(before["noteStaff"].values())


def test_an_empty_name_gives_the_old_one_back(client, sid):
    rename(client, sid, n1="Soprano")
    assert rename(client, sid, n1="  ").json() == {"names": {}}
    r, text = drawn(client, sid)
    assert "Soprano" not in text and r["staves"][0] == {"n": 1, "label": "Voice", "clef": "treble"}


@pytest.mark.parametrize("expressive", [True, False])
def test_exports_have_it(client, sid, expressive):
    client.get(f"/api/scores/{sid}/score.mid")
    rename(client, sid, n2="Alto", n3="Keys", n4="Keys")
    midi = mido.MidiFile(file=io.BytesIO(client.get(f"/api/scores/{sid}/score.mid", params={"expressive": expressive}).content))
    names = [next((m.name for m in t if m.type == "track_name"), None) for t in midi.tracks]
    assert names[2:] == ["Alto", "Keys", "Keys"]
    root = ET.fromstring(client.get(f"/api/scores/{sid}/score.musicxml").content)
    assert [(s.findtext("part-name"), s.findtext("part-abbreviation")) for s in root.iter("score-part")] == [("Voice", None), ("Alto", "A"), ("Keys", "K")]
    rename(client, sid, n3="Right", n4="Left")
    root = ET.fromstring(client.get(f"/api/scores/{sid}/score.musicxml").content)
    assert [s.findtext("part-name") for s in root.iter("score-part")] == ["Voice", "Alto", "Piano"], "one part has one name"
    assert client.get(f"/api/scores/{sid}/score.musicxml", params={"transpose": 2}).status_code == 200


def test_the_reading_itself_isnt_changed(client, sid):
    before = main._source(main.SCORES_DIR / sid).read_bytes()
    rename(client, sid, n1="Soprano")
    client.get(f"/api/scores/{sid}/score.musicxml")
    assert main._source(main.SCORES_DIR / sid).read_bytes() == before


def test_the_picture_of_the_first_page_follows(client, sid):
    client.get(f"/api/scores/{sid}/thumb.svg")
    rename(client, sid, n1="Soprano")
    assert "Soprano" in client.get(f"/api/scores/{sid}/thumb.svg").text


def test_names_are_text(client, sid):
    rename(client, sid, n1='<script>alert("x")</script> & Co')
    r, _ = drawn(client, sid)
    assert "<script" not in "".join(r["pages"]) and r["staves"][0]["name"].startswith("<script>")


def test_names_of_other_formats(client):
    abc = "X:1\nT:t\nM:4/4\nL:1/4\n%%score 1 2\nV:1 name=\"Soprano\"\nV:2 name=\"Alto\"\nK:C\n[V:1] C D E F|\n[V:2] C D E F|\n"
    sid = client.post("/api/scores/text", json={"text": abc, "format": "abc", "name": "t"}).json()["id"]
    rename(client, sid, n2="Mezzo")
    r, text = drawn(client, sid)
    assert "Mezzo" in text and r["staves"][1]["name"] == "Mezzo" and r["staves"][1]["label"] == "Alto"
    root = ET.fromstring(client.get(f"/api/scores/{sid}/score.musicxml").content)
    assert [s.findtext("part-name") for s in root.iter("score-part")] == ["Soprano", "Mezzo"]


@pytest.mark.parametrize("body", [{"names": {"0": "x"}}, {"names": {"201": "x"}}, {"names": {"a": "x"}}, {"names": {"1": "x" * 201}}, {}])
def test_what_isnt_a_name(client, sid, body):
    assert client.patch(f"/api/scores/{sid}/staves", json=body).status_code == 422


def test_an_unknown_score(client):
    assert rename(client, "0" * 32, n1="x").status_code == 404


def test_together_with_clefs(tmp_path):
    path = tmp_path / "s.musicxml"
    path.write_text(score())
    r = engrave.engrave(path, clefs={2: "bass"}, names={1: "Soprano"}, expressive=False)
    assert r["staves"][1]["clef"] == "bass" and r["staves"][0]["name"] == "Soprano"
