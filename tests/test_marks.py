"""Signs on notes, and how breaths are played."""

import io
import xml.etree.ElementTree as ET

import mido
import pytest
from test_edit import n, score
from test_place import get

from app import edit, engrave, marks, place

FOUR = n("a", "C5") + n("b", "D5") + n("c", "E5") + n("d", "F5")
DRAWN = {
    "fermata": "fermata", "breath-mark": "breath", "caesura": "caesura", "staccato": "artic", "staccatissimo": "artic",
    "tenuto": "artic", "accent": "artic", "strong-accent": "artic", "trill-mark": "trill", "mordent": "mordent",
    "inverted-mordent": "mordent", "turn": "turn", "arpeggiate": "arpeg",
}  # fmt: skip


def written(root, tmp_path):
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    return path


def test_every_sign_has_a_drawing():
    assert set(DRAWN) == set(marks.PARENT)


@pytest.mark.parametrize("name", list(marks.PARENT))
def test_a_sign_is_put_on_drawn_and_taken_off(name, tmp_path):
    root = score(FOUR)
    if name == "arpeggiate":
        place.apply(root, "b", "chord", 2)
    plain = ET.tostring(root)
    assert place.apply(root, "b", "mark", name) == "b"
    assert marks.of(get(root, "b")) == [name]
    assert place.layout(root, 0)["marks"]["b"] == [name]
    page = engrave.engrave(written(root, tmp_path), expressive=False)["pages"][0]
    assert f'data-class="{DRAWN[name]}"' in page
    place.apply(root, "b", "mark", name)
    assert ET.tostring(root) == plain


def test_signs_that_exclude_each_other_and_those_that_dont():
    root = score(FOUR)
    for name in ("staccato", "accent", "trill-mark", "staccatissimo", "turn", "tenuto"):
        place.apply(root, "b", "mark", name)
    assert set(marks.of(get(root, "b"))) == {"staccatissimo", "accent", "turn", "tenuto"}


def test_what_cant_be():
    root = score(FOUR)
    with pytest.raises(edit.EditError, match="chord"):
        place.apply(root, "b", "mark", "arpeggiate")
    with pytest.raises(edit.EditError, match="Unknown"):
        place.apply(root, "b", "mark", "pedal")
    grace = place.apply(root, "b", "grace")
    with pytest.raises(edit.EditError):
        place.apply(root, grace, "mark", "accent")
    place.apply(root, "c", "rest")
    with pytest.raises(edit.EditError, match="rest"):
        place.apply(root, "c", "mark", "staccato")
    place.apply(root, "c", "mark", "fermata")
    assert marks.of(get(root, "c")) == ["fermata"]


def test_a_chord_keeps_its_signs_when_its_first_note_goes():
    root = score(FOUR)
    top = place.apply(root, "b", "chord", 2)
    place.apply(root, top, "mark", "fermata")
    place.apply(root, "b", "mark", "accent")
    assert set(place.layout(root, 0)["marks"][top]) == {"fermata", "accent"}
    place.apply(root, "b", "delete")
    assert set(marks.of(get(root, top))) == {"fermata", "accent"}


def test_a_slur_and_a_sign_dont_disturb_each_other():
    root = score(FOUR)
    place.apply(root, "a", "slur", "c")
    place.apply(root, "a", "mark", "accent")
    place.apply(root, "a", "mark", "accent")
    assert place.layout(root, 0)["slurs"] == {"a": "c"}


def lengths(path):
    midi = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(path, expressive=True)))
    at, on, found = 0.0, {}, {}
    for msg in midi:
        at += msg.time
        if msg.type == "note_on" and msg.velocity:
            on[msg.note] = at
        elif msg.type in ("note_off", "note_on") and msg.note in on:
            found.setdefault(msg.note, at - on.pop(msg.note))
    return found


@pytest.mark.parametrize(("name", "least"), [("breath-mark", 0.1), ("caesura", 0.2)])
def test_a_breath_takes_the_end_of_its_note(name, least, tmp_path):
    before = lengths(written(score(FOUR, FOUR.replace('id="', 'id="z')), tmp_path))
    root = score(FOUR, FOUR.replace('id="', 'id="z'))
    place.apply(root, "b", "mark", name)
    after = lengths(written(root, tmp_path))
    assert before[74] - after[74] > least
    assert after[72] == pytest.approx(before[72], abs=0.01) and after[76] == pytest.approx(before[76], abs=0.01)


def test_a_breath_after_a_tied_note(tmp_path):
    tied = n("a", "C5") + n("b", "D5") + n("c", "D5") + n("d", "F5")
    root = score(tied, FOUR.replace('id="', 'id="z'))
    place.apply(root, "b", "tie")
    before = lengths(written(root, tmp_path))
    place.apply(root, "c", "mark", "breath-mark")
    after = lengths(written(root, tmp_path))
    assert 0.1 < before[74] - after[74] < 0.4
