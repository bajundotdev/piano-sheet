"""When grace notes sound: quickly, just before the beat of their note."""

import io
import xml.etree.ElementTree as ET

import mido
import pytest
from test_edit import n, score
from test_graces import g

from app import engrave, place

BEAT = 0.5  # at 120


def sounds(root, tmp_path, expressive):
    """(start, pitch, length) of every note as it is played, and the starts on the sheet."""
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    midi = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(path, expressive=expressive)))
    at, on, found = 0.0, {}, []
    for msg in midi:
        at += msg.time
        if msg.type == "note_on" and msg.velocity:
            assert msg.note not in on, "a note starts while it still sounds"
            on[msg.note] = at
        elif msg.type in ("note_off", "note_on") and msg.note in on:
            start = on.pop(msg.note)
            found.append((start, msg.note, at - start))
    r = engrave.engrave(path, expressive=expressive)
    sheet = {i: e["tstamp"] / 1000 for e in r["timemap"] for i in e.get("on", [])}
    return sorted(found), sheet


both = pytest.mark.parametrize("expressive", [False, True])


@both
def test_two_small_sixteenths_come_before_the_beat(expressive, tmp_path):
    root = score(n("a") + g("x", "E5", "16th") + g("y", "F5", "16th") + n("b", "G5") + n("c") + n("d"))
    played, sheet = sounds(root, tmp_path, expressive)
    start = {p: (t, length) for t, p, length in reversed(played)}
    assert start[79][0] == pytest.approx(BEAT, abs=0.01) and start[79][1] > 0.44, "its note is on the beat, in full"
    assert 0.3 < start[76][0] < start[77][0] < BEAT and start[76][1] < 0.12
    assert start[72][1] <= start[76][0] + 0.01, "the note before gives way"
    for nid, pitch in (("x", 76), ("y", 77), ("b", 79)):
        assert sheet[nid] == pytest.approx(start[pitch][0], abs=0.01)


@both
def test_a_struck_one_is_heard(expressive, tmp_path):
    root = score(n("a") + g("x", "E5", slash=True) + n("b", "G5") + n("c") + n("d"))
    played, _ = sounds(root, tmp_path, expressive)
    grace = next(s for s in played if s[1] == 76)
    assert 0.06 < grace[2] < 0.12 and grace[0] + 0.06 < BEAT


@both
def test_before_the_first_note_they_come_on_the_beat(expressive, tmp_path):
    root = score(g("x", "E5", "16th") + g("y", "F5", "16th") + n("a", "C5") + n("b", "G5") + n("c") + n("d"))
    played, _ = sounds(root, tmp_path, expressive)
    assert [p for _, p, _ in played[:3]] == [76, 77, 72]
    assert played[0][0] == pytest.approx(0, abs=0.01) and 0.1 < played[2][0] < 0.25


@both
def test_a_single_one_without_a_stroke_is_long(expressive, tmp_path):
    root = score(n("a") + g("x", "A5") + n("b", "G5") + n("c") + n("d"))
    played, _ = sounds(root, tmp_path, expressive)
    start = {p: t for t, p, _ in reversed(played)}
    assert start[81] == pytest.approx(BEAT, abs=0.01) and start[79] == pytest.approx(1.5 * BEAT, abs=0.01)


def read(root):
    identification = ET.Element("identification")
    ET.SubElement(ET.SubElement(identification, "encoding"), "software").text = "homr 1.0"
    root.insert(0, identification)
    return root


@both
def test_a_scan_has_no_strokes_so_small_ones_are_quick(expressive, tmp_path):
    root = read(score(n("a") + g("x", "A5") + n("b", "G5") + n("c") + n("d")))
    played, _ = sounds(root, tmp_path, expressive)
    start = {p: t for t, p, _ in reversed(played)}
    assert start[79] == pytest.approx(BEAT, abs=0.01) and 0.35 < start[81] < BEAT


@both
def test_one_made_long_in_the_editor_stays_long(expressive, tmp_path):
    root = read(score(n("a") + n("b", "G5") + n("c") + n("d")))
    grace = place.apply(root, "b", "grace", "long")
    played, sheet = sounds(root, tmp_path, expressive)
    assert sheet[grace] == pytest.approx(BEAT, abs=0.01)
    place.apply(root, grace, "slash")
    _, sheet = sounds(root, tmp_path, expressive)
    assert sheet[grace] < BEAT - 0.05


@both
def test_the_same_pitch_before_them_is_struck_anew(expressive, tmp_path):
    root = score(n("a", "E5") + g("x", "E5", "16th") + g("y", "F5", "16th") + n("b", "E5") + n("c", "G5") + n("d"))
    played, _ = sounds(root, tmp_path, expressive)
    assert [p for _, p, _ in played[:4]] == [76, 76, 77, 76]


@both
def test_a_tie_into_the_note_before_them(expressive, tmp_path):
    root = score(n("a", "C5") + n("b", "C5") + g("x", "E5", "16th") + g("y", "F5", "16th") + n("c", "G5") + n("d"))
    place.apply(root, "a", "tie")
    played, _ = sounds(root, tmp_path, expressive)
    assert played[0][1] == 72 and played[0][2] < 2 * BEAT - 0.1


@both
def test_a_run_of_them_keeps_within_the_note_before(expressive, tmp_path):
    run = "".join(g(f"x{i}", p, "32nd") for i, p in enumerate(("C5", "D5", "E5", "F5", "G5", "A5")))
    root = score(n("a", "C4", 2, "eighth") + n("e", "D4", 2, "eighth") + run + n("b", "B5") + n("c") + n("d"))
    played, _ = sounds(root, tmp_path, expressive)
    start = {p: t for t, p, _ in reversed(played)}
    assert start[83] == pytest.approx(BEAT, abs=0.01)
    order = [start[p] for p in (72, 74, 76, 77, 79, 81)]
    assert order == sorted(order) and order[0] > 0.25


@both
def test_every_time_through_a_repeat(expressive, tmp_path):
    root = score(n("a") + g("x", "E5", "16th") + g("y", "F5", "16th") + n("b", "G5") + n("c") + n("d"))
    bar = root.find("part/measure")
    line = ET.SubElement(bar, "barline", location="right")
    ET.SubElement(line, "bar-style").text = "light-heavy"
    ET.SubElement(line, "repeat", direction="backward")
    played, _ = sounds(root, tmp_path, expressive)
    starts = [t for t, p, _ in played if p == 79]
    assert len(starts) == 2 and starts[0] == pytest.approx(BEAT, abs=0.01)
    early = [t for t, p, _ in played if p == 76]
    assert len(early) == 2 and all(0.1 < b - e < 0.25 for e, b in zip(early, starts, strict=True))
