"""Grace notes on the sheet."""

import itertools
import random
import xml.etree.ElementTree as ET
from fractions import Fraction as F

import pytest
from fastapi.testclient import TestClient
from test_edit import n, score
from test_place import get, name

from app import barcheck, edit, engrave, main, place, slurs

FOUR = n("a", "C5") + n("b", "D5") + n("c", "E5") + n("d", "F5")


def g(nid, pitch="D5", kind="eighth", voice=1, slash=False, chord=False, extra=""):
    return (
        f'<note id="{nid}"><grace{" slash=" + chr(34) + "yes" + chr(34) if slash else ""}/>{"<chord/>" if chord else ""}'
        f"<pitch><step>{pitch[0]}</step><octave>{pitch[1]}</octave></pitch><voice>{voice}</voice><type>{kind}</type><staff>1</staff>{extra}</note>"
    )


def graces(root, nid):
    """The grace notes before a note: name, value, and whether it is struck through."""
    place_ = edit.find(root, nid, edit.read_bar_safely)
    return [(name(x), x.findtext("type"), x.find("grace").get("slash") == "yes") for x in place_.event.graces]


def grace_beams(root, nid):
    return [[b.text for b in x.findall("beam")] for x in edit.find(root, nid, edit.read_bar_safely).event.graces]


def drawn(root, tmp_path):
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    assert not barcheck.wrong_bars(path)
    return engrave.engrave(path, expressive=False)


# ---------- putting them ----------


def test_a_grace_note_before_a_note(tmp_path):
    root = score(FOUR)
    new = place.apply(root, "b", "grace")
    assert graces(root, "b") == [("E5", "eighth", True)] and get(root, new).find("duration") is None
    assert [x.get("id") for x in root.iter("note")] == ["a", new, "b", "c", "d"]
    r = drawn(root, tmp_path)
    assert new in r["pitches"] and f'data-id="{new}"' in r["pages"][0]


def test_a_long_one_isnt_struck_through():
    root = score(FOUR)
    place.apply(root, "b", "grace", "long")
    assert graces(root, "b") == [("E5", "eighth", False)]


def test_two_are_sixteenths_with_a_beam(tmp_path):
    root = score(FOUR)
    first = place.apply(root, "b", "grace")
    second = place.apply(root, first, "grace")
    assert graces(root, "b") == [("E5", "16th", False), ("F5", "16th", False)]
    assert grace_beams(root, "b") == [["begin", "begin"], ["end", "end"]]
    third = place.apply(root, first, "insert")
    assert [x.get("id") for x in edit.find(root, "b", edit.read_bar_safely).event.graces] == [first, third, second]
    drawn(root, tmp_path)


def test_in_the_key():
    root = score(FOUR, fifths=-3)
    place.apply(root, "b", "grace")
    assert graces(root, "b")[0][0] == "Eb5"


def test_on_the_sheet_by_place(tmp_path):
    root = score(FOUR)
    new = place.put(root, 0, 1, F(2), 3, "quarter", grace=True)
    assert graces(root, "c") == [("A4", "eighth", True)]
    place.put(root, 0, 1, F(2), 5, "quarter", grace=True)
    assert [x[0] for x in graces(root, "c")] == ["A4", "C5"]
    assert get(root, new).findtext("type") == "16th"
    with pytest.raises(edit.EditError, match="leads to a note"):
        place.put(root, 0, 1, F(1, 2), 3, "quarter", grace=True)
    drawn(root, tmp_path)


def test_not_before_a_rest():
    root = score(n("a") + n("r", None) + n("c") + n("d"))
    with pytest.raises(edit.EditError, match="not to a rest"):
        place.apply(root, "r", "grace")


# ---------- changing them ----------


@pytest.fixture
def two():
    return score(n("a") + g("x", "E5", "16th") + g("y", "F5", "16th") + n("b", "G5") + n("c") + n("d"))


def test_pitch(two):
    place.apply(two, "x", "step", -1)
    place.apply(two, "y", "alter", 1)
    assert [x[0] for x in graces(two, "b")] == ["D5", "F#5"]
    assert get(two, "y").findtext("accidental") == "sharp"
    place.apply(two, "x", "midi", 73)
    assert name(get(two, "x")) == "C#5"


def test_an_accidental_of_a_grace_note_counts_for_the_bar():
    root = score(n("a") + g("x", "F5") + n("b", "F5", alter=1) + n("c") + n("d"))
    place.apply(root, "x", "alter", 1)
    assert get(root, "x").findtext("accidental") == "sharp" and get(root, "b").find("accidental") is None


def test_value_and_stroke(two):
    place.apply(two, "x", "type", "32nd")
    assert [x[1] for x in graces(two, "b")] == ["32nd", "32nd"] and grace_beams(two, "b")[0] == ["begin"] * 3
    place.apply(two, "x", "slash")
    assert all(x[2] for x in graces(two, "b"))
    place.apply(two, "y", "type", "quarter")
    assert grace_beams(two, "b") == [[], []] and not any(x[2] for x in graces(two, "b"))
    with pytest.raises(edit.EditError, match="flag or a beam"):
        place.apply(two, "x", "slash")
    with pytest.raises(edit.EditError, match="grace note is"):
        place.apply(two, "x", "type", "whole")


def test_taking_out(two):
    assert place.apply(two, "x", "delete") == "y"
    assert graces(two, "b") == [("F5", "16th", False)] and grace_beams(two, "b") == [[]]
    assert place.apply(two, "y", "delete") == "b"
    assert graces(two, "b") == []


def test_a_chord(two, tmp_path):
    new = place.apply(two, "x", "chord", 2)
    assert name(get(two, new)) == "G5" and get(two, new).find("chord") is not None
    with pytest.raises(edit.EditError, match="already"):
        place.apply(two, "x", "chord", 2)
    place.apply(two, "x", "delete")
    assert get(two, new).find("chord") is None and [x[0] for x in graces(two, "b")] == ["G5", "F5"]
    drawn(two, tmp_path)


def test_a_tie_into_its_note(tmp_path):
    root = score(n("a") + g("x", "G5") + n("b", "G5") + n("c") + n("d"))
    place.apply(root, "x", "tie")
    assert edit._tie_types(get(root, "x")) == {"start"} and edit._tie_types(get(root, "b")) == {"stop"}
    place.apply(root, "x", "step", 1)
    assert not edit._tie_types(get(root, "x")) and not edit._tie_types(get(root, "b"))
    with pytest.raises(edit.EditError, match="another pitch"):
        place.apply(root, "x", "tie")


@pytest.mark.parametrize(("op", "value"), [("dot", None), ("rest", None), ("voice", 2), ("tuplet", 3), ("beam", None), ("stem", "up"), ("nonsense", 1)])
def test_what_isnt_done_with_grace_notes(two, op, value):
    before = ET.tostring(two)
    with pytest.raises(edit.EditError, match="grace note"):
        place.apply(two, "x", op, value)
    assert ET.tostring(two) == before


# ---------- with slurs, voices and other bars ----------


def spans(root):
    return [(a.note.get("id"), b.note.get("id")) for a, b in slurs.pairs(root.find("part"))]


def test_a_slur_from_a_grace_note_to_its_note(two, tmp_path):
    place.apply(two, "x", "slur", "b")
    place.apply(two, "b", "slur", "d")
    assert sorted(spans(two)) == [("b", "d"), ("x", "b")]
    assert place.layout(two, 0)["slurs"] == {"x": "b", "b": "d"}
    assert drawn(two, tmp_path)["pages"][0].count(' class="slur') == 2
    place.apply(two, "x", "delete")
    assert sorted(spans(two)) == [("b", "d"), ("y", "b")], "it starts on the next grace note"
    place.apply(two, "y", "delete")
    assert spans(two) == [("b", "d")]


def test_a_slur_is_taken_off_on_its_grace_note(two):
    place.apply(two, "y", "slur", "b")
    place.apply(two, "y", "slur", None)
    assert spans(two) == [] and two.find(".//slur") is None


def test_grace_notes_go_with_their_note_to_another_voice():
    root = score(n("a") + g("x") + n("b", "G4") + n("c") + n("d"))
    place.apply(root, "b", "voice", 2)
    assert get(root, "x").findtext("voice") == get(root, "b").findtext("voice") == "2"
    assert [p[0] for p in graces(root, "b")] == ["D5"]


def test_grace_notes_at_the_end_of_a_voice_stay_there():
    low = "<backup><duration>16</duration></backup>" + n("w", "C4", 16, "whole", voice=2)
    root = score(FOUR + g("x", "G5") + low)
    place.apply(root, "a", "step", 1)
    order = [x.get("id") for x in root.iter("note")]
    assert order == ["a", "b", "c", "d", "x", "w"] and get(root, "x").findtext("voice") == "1"
    with pytest.raises(edit.EditError, match="last note"):
        place.apply(root, "x", "step", 1)
    place.apply(root, "d", "delete")
    assert [x.get("id") for x in root.iter("note")] == ["a", "b", "c", "x", "w"]


def test_they_sound(tmp_path):
    root = score(FOUR)
    path = tmp_path / "s.musicxml"

    def struck():
        path.write_bytes(ET.tostring(root))
        import io

        import mido

        midi = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(path)))
        return [m.note for t in midi.tracks for m in t if m.type == "note_on" and m.velocity]

    before = struck()
    place.apply(root, "b", "grace")
    assert sorted(struck()) == sorted([*before, 76])


OPS = [("grace", None), ("grace", "long"), ("slash", None), ("type", "eighth"), ("type", "16th"), ("type", "quarter"), ("delete", None), ("insert", None)]
OPS += [("chord", 2), ("step", 1), ("alter", 1), ("tie", None), ("slur", "?"), ("slur", None), ("voice", 2), ("rest", None), ("tuplet", 3), ("dot", None), ("midi", 64)]


@pytest.mark.parametrize("seed", range(25))
def test_any_corrections_leave_a_score_that_holds_together(seed, tmp_path):
    rng = random.Random(seed)  # noqa: S311
    count = itertools.count()
    root = score(*("".join(n(f"n{next(count)}", f"{rng.choice('CDEFGAB')}4") for _ in range(4)) for _ in range(3)))
    done = 0
    for _ in range(45):
        ids = [x.get("id") for x in root.iter("note")]
        op, value = rng.choice(OPS)
        before = ET.tostring(root)
        try:
            if rng.random() < 0.12:
                place.put(root, rng.randrange(3), 1, F(rng.randrange(8), 2), rng.randrange(8), "eighth", 0, rng.choice([1, 2]), grace=rng.random() < 0.7)
            else:
                place.apply(root, rng.choice(ids), op, rng.choice(ids) if value == "?" else value)
            done += 1
        except edit.EditError:
            root = ET.fromstring(before, edit.parse())
        all_ids = [x.get("id") for x in root.iter("note")]
        assert len(all_ids) == len(set(all_ids))
        part = root.find("part")
        for x in root.iter("note"):
            assert (x.find("grace") is None) == (x.find("duration") is not None)
        for measure in part.findall("measure"):
            for e in edit.read_bar_safely(measure).events:
                for x in [*e.graces, *e.tail]:
                    assert (x.findtext("staff"), x.findtext("voice")) == e.key
                assert not e.graces or e.graces[0].find("chord") is None
        assert len(list(root.iter("slur"))) == 2 * len(slurs.pairs(part)), "no half slurs"
    assert done > 10
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    engrave.engrave(path)
    engrave.midi_bytes(path)


def test_over_the_api():
    with TestClient(main.app) as client:
        sid = client.post("/api/scores/upload", files={"file": ("s.musicxml", ET.tostring(score(FOUR)), "text/xml")}).json()["id"]
        base = f"/api/scores/{sid}/edit"
        client.post(base)
        new = client.post(f"{base}/note", json={"note": "b", "op": "grace"}).json()["selected"]
        assert client.post(f"{base}/note", json={"note": new, "op": "step", "value": 2}).status_code == 200
        assert client.post(f"{base}/note", json={"note": new, "op": "dot"}).status_code == 422
        body = {"bar": 0, "staff": 1, "onset": 2, "position": 2, "type": "quarter", "grace": True}
        assert client.post(f"{base}/place", json=body).json()["checkBars"] == []
