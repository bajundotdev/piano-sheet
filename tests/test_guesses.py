"""The guesses in a handwritten reading: unsure notes, stemless notes, time signatures that can't be right."""

import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app import edit, guesses, main

from test_api import _await_scan, _fake_read, _scan_upload


def note(nid, kind="quarter", dur=4, *marks):
    comments = "".join(f"<!-- {m} -->" for m in marks)
    return (
        f'<note id="{nid}"><pitch><step>C</step><octave>5</octave></pitch><duration>{dur}</duration><voice>1</voice>'
        f"<type>{kind}</type><staff>1</staff><!-- imgpos: 1, 2 -->{comments}</note>"
    )


def score(*bars, beats="4", beat_type="4", time_mark=""):
    xml = (
        '<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>V</part-name></score-part></part-list>'
        '<part id="P1">'
    )
    for i, bar in enumerate(bars, 1):
        head = (
            "<attributes><divisions>4</divisions><key><fifths>0</fifths></key>"
            f"<time><beats>{beats}</beats><beat-type>{beat_type}</beat-type>{time_mark}</time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
            if i == 1
            else ""
        )
        xml += f'<measure number="{i}">{head}{bar}</measure>'
    return ET.fromstring(xml + "</part></score-partwise>", edit.parse())


STEMLESS = "stem: none"


def halves():
    return "".join(note(n, "half", 8, STEMLESS) for n in "abcd")


def test_stemless_notes_get_the_value_that_fills_the_bar():
    found = guesses.find(score(halves()))
    assert [g["reason"] for g in found] == ["stem"] * 4
    assert [g["id"] for g in found] == list("abcd")
    assert all(g["suggest"] == {"type": "quarter", "dots": 0} for g in found)
    assert all((g["bar"], g["index"], g["part"]) == (1, 0, 1) for g in found)


def test_no_value_fits_suggests_a_quarter_and_says_so():
    bar = "".join(note(n, "half", 8, STEMLESS) for n in "abc")
    (first, *_) = guesses.find(score(bar))
    assert first["suggest"] == {"type": "quarter", "dots": 0, "fits": False}


def test_unsure_note_is_a_guess_and_a_sure_one_is_not():
    bar = note("a", "quarter", 4, "confidence: 0.41") + note("b", "quarter", 4, "confidence: 0.9") + note("c") + note("d")
    found = guesses.find(score(bar))
    assert [(g["id"], g["reason"], g["suggest"]) for g in found] == [("a", "unsure", None)]


def test_implausible_meter_is_a_guess():
    four = "".join(note(n) for n in "abcd")
    sure = guesses.find(score(four, time_mark="<!-- confidence: 0.9 -->"))
    assert sure == []
    odd = guesses.find(score(four, beats="17", beat_type="8", time_mark="<!-- confidence: 0.9 -->"))
    assert [(g["reason"], g["id"], g["suggest"], g["bar"]) for g in odd] == [("meter", None, None, 1)]
    unsure = guesses.find(score(four, time_mark="<!-- confidence: 0.41 -->"))
    assert [g["reason"] for g in unsure] == ["meter"]
    assert [g["reason"] for g in guesses.find(score(four, beat_type="3", time_mark="<!-- confidence: 0.9 -->"))] == ["meter"]


def test_meter_guesses_come_first():
    bar = note("a", "quarter", 4, "confidence: 0.2")
    stem = "".join(note(n, "half", 8, STEMLESS) for n in "bcde")
    found = guesses.find(score(stem, bar, time_mark="<!-- confidence: 0.3 -->"))
    assert [g["reason"] for g in found] == ["meter", "stem", "stem", "stem", "stem", "unsure"]
    assert found[-1]["bar"] == 2


def test_correcting_a_note_clears_its_guess():
    root = score(halves())
    edit.apply(root, "a", "type", "quarter")
    assert "a" not in [g["id"] for g in guesses.find(root)]
    assert {"b", "c", "d"} <= {g["id"] for g in guesses.find(root)}


def test_reset_bar_restores_the_guess():
    root = score(halves())
    original = ET.fromstring(ET.tostring(root), edit.parse())
    edit.apply(root, "a", "type", "quarter")
    edit.reset_bar(root, original, 0)
    assert "a" in [g["id"] for g in guesses.find(root)]


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def test_printed_scores_have_no_guesses(client, monkeypatch):
    monkeypatch.setattr(main.omr, "scan_to_musicxml", _fake_read)
    printed = _await_scan(client, _scan_upload(client).json()["id"])["score"]["id"]
    assert "guesses" not in client.get(f"/api/scores/{printed}/info").json()
    hw = client.post("/api/scans", files={"file": ("p.png", b"png", "image/png")}, data={"kind": "handwritten"}).json()
    hw_id = _await_scan(client, hw["id"])["score"]["id"]
    assert client.get(f"/api/scores/{hw_id}/info").json()["guesses"] == []
    guest = TestClient(main.app, base_url="http://testserver:8080")
    assert "guesses" not in guest.get(f"/api/scores/{hw_id}/info").json(), "guesses are for the admin"


def test_inserting_after_an_unsure_note_keeps_it_unsure():
    bar = note("a", "quarter", 4, "confidence: 0.41") + note("b") + note("c")
    root = score(bar)
    edit.apply(root, "a", "insert")
    assert [(g["id"], g["reason"]) for g in guesses.find(root)] == [("a", "unsure")]


def test_correcting_a_chord_clears_every_note_of_it():
    chord = note("a", "half", 8, STEMLESS) + note("b", "half", 8, STEMLESS).replace("<pitch>", "<chord/><pitch>") + note("c", "half", 8, STEMLESS).replace("<pitch>", "<chord/><pitch>")
    root = score(chord + note("d", "half", 8))
    edit.apply(root, "a", "type", "quarter")
    assert guesses.find(root) == []


def test_a_stemless_and_unsure_note_is_listed_once_as_stem():
    bar = note("a", "half", 8, "confidence: 0.2", STEMLESS) + note("b", "half", 8)
    found = guesses.find(score(bar))
    assert [(g["id"], g["reason"]) for g in found] == [("a", "stem")]


def test_a_meter_the_reader_did_not_write_is_never_a_guess():
    four = "".join(note(n) for n in "abcd")
    root = score(four, time_mark="<!-- confidence: 0.9 -->")
    edit.set_meter(root, 0, 13, 8)
    assert [g for g in guesses.find(root) if g["reason"] == "meter"] == []
    printed = score(four, beats="13", beat_type="8")  # no confidence comment: printed, or set by the admin
    assert guesses.find(printed) == []


def test_a_stemless_grace_note_is_not_listed():
    grace = note("g", "eighth", 0, STEMLESS).replace("<pitch>", "<grace/><pitch>")
    found = guesses.find(score(grace + "".join(note(n) for n in "abcd")))
    assert [g["id"] for g in found] == []
