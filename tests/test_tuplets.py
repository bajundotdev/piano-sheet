"""Triplets, duplets and slurs on the sheet."""

import io
import itertools
import random
import xml.etree.ElementTree as ET
from fractions import Fraction as F

import mido
import pytest
from fastapi.testclient import TestClient
from test_edit import n, score
from test_place import beams, events, get

from app import barcheck, edit, engrave, main, place, slurs

T, S, D = F(1, 3), F(2, 3), F(3, 4)


def tup(nid, pitch="C5", dur=2, kind="eighth", marks=(), ratio=(3, 2), **kw):
    mod = f"<time-modification><actual-notes>{ratio[0]}</actual-notes><normal-notes>{ratio[1]}</normal-notes></time-modification>"
    out = n(nid, pitch, dur, kind, extra=mod, **kw)
    if marks:
        out = out.replace("<!--", "<notations>" + "".join(f'<tuplet type="{m}"/>' for m in marks) + "</notations><!--")
    return out


def times(root, voice="1", index=0):
    return [(F(a).limit_denominator(96), F(b).limit_denominator(96)) for a, b, _ in events(root, index, voice=voice)]


def names(root, voice="1", index=0):
    return [x for _, _, (x, *_) in events(root, index, voice=voice)]


def brackets(root):
    return [(x.get("id"), t.get("type")) for x in root.iter("note") for t in x.iter("tuplet")]


def ids(root, voice="1"):
    return [x.get("id") for x in root.iter("note") if (x.findtext("voice") or "1") == voice]


def right(root, tmp_path, index=0):
    """The bar adds up, and Verovio draws and plays it at the times it has here."""
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    assert not barcheck.wrong_bars(path)
    plain(root)
    drawn = engrave.engrave(path, expressive=False)
    div = edit.divisions_at(root.find("part"), index)
    ons = {i: e["qstamp"] for e in drawn["timemap"] for i in e.get("on", [])}
    start = min(ons.values())
    got = sorted(ons.values())
    want = sorted(
        e.onset / div for e in edit.read_bar_safely(root.find("part").findall("measure")[index]).events for x in e.notes if not e.is_rest
    )
    if index == 0 and len(root.find("part").findall("measure")) == 1:
        assert [g - start for g in got] == pytest.approx([w - want[0] for w in want], abs=0.01)
    return drawn


def plain(root):
    """Durations are what notes say, in whole numbers, and every bracket has both ends."""
    for part in root.findall("part"):
        for i, measure in enumerate(part.findall("measure")):
            div = edit.divisions_at(part, i)
            for x in measure.findall("note"):
                if x.find("grace") is None and x.findtext("type"):
                    assert F(int(x.findtext("duration")), div) == edit._quarters(x), x.get("id")
            open_ = 0
            for event in sorted(edit.read_bar_safely(measure).events, key=lambda e: (e.key, e.onset)):
                for mark in (t for x in event.notes for t in x.iter("tuplet")):
                    open_ += 1 if mark.get("type") == "start" else -1
                    assert open_ in (0, 1)
            assert open_ == 0


EIGHT = [n(x, f"{p}4", 2, "eighth") for x, p in zip("abcdefghi", "CDEFGABCD")]


# ---------- making triplets and duplets ----------


def test_three_eighths_read_without_their_triplet(tmp_path):
    root = score("".join(EIGHT[:3]) + n("q") + n("h", "E5", 8, "half"))
    assert place.apply(root, "a", "tuplet", 3) == "a"
    assert times(root) == [(0, T), (T, T), (S, T), (1, 1), (2, 2)]
    assert brackets(root) == [("a", "start"), ("c", "stop")] and beams(root, "abc") == ["begin", "continue", "end"]
    right(root, tmp_path)


def test_two_misread_triplets_one_after_the_other(tmp_path):
    root = score("".join(EIGHT[:6]) + n("h", "E5", 8, "half"))
    place.apply(root, "a", "tuplet", 3)
    place.apply(root, "d", "tuplet", 3)
    assert times(root) == [(k * T, T) for k in range(6)] + [(2, 2)]
    assert beams(root, "abcdef") == ["begin", "continue", "end"] * 2, "a beam each"
    right(root, tmp_path)


def test_of_several_that_fit_the_one_that_makes_the_bar_add_up(tmp_path):
    # swing: a quarter and an eighth in the time of a quarter
    root = score(n("a") + n("b", "D5", 2, "eighth") + n("c", "E5") + n("d", "F5") + n("e", "F5"))
    place.apply(root, "a", "tuplet", 3)
    assert times(root) == [(0, S), (S, T), (1, 1), (2, 1), (3, 1)]
    right(root, tmp_path)


def test_a_note_of_a_bar_that_adds_up_is_divided(tmp_path):
    root = score(n("a") + n("b") + n("c") + n("d"))
    place.apply(root, "b", "tuplet", 3)
    assert times(root) == [(0, 1), (1, T), (1 + T, T), (1 + S, T), (2, 1), (3, 1)]
    assert names(root)[1:4] == ["C5", "rest", "rest"]
    right(root, tmp_path)
    place.apply(root, "b", "tuplet", 3)  # and back
    assert times(root) == [(0, 1), (1, 1), (2, 1), (3, 1)] and not brackets(root)


def test_duplets_in_six_eight(tmp_path):
    root = score(EIGHT[0] + EIGHT[1] + n("q", "E4", 6, "quarter", dots=1), time="6/8")
    place.apply(root, "a", "tuplet", 2)
    assert times(root) == [(0, D), (D, D), (F(3, 2), F(3, 2))]
    right(root, tmp_path)
    root = score(n("a", "E4", 6, "quarter", dots=1) + n("q", "E4", 6, "quarter", dots=1), time="6/8")
    place.apply(root, "q", "tuplet", 2)
    assert times(root) == [(0, F(3, 2)), (F(3, 2), D), (F(9, 4), D)] and names(root)[2] == "rest"
    right(root, tmp_path)


def test_rests_take_up_what_a_triplet_leaves(tmp_path):
    root = score("".join(EIGHT[:3]) + n("r", None, 2, "eighth") + n("s", None, 8, "half"))
    place.apply(root, "a", "tuplet", 3)
    assert times(root)[:3] == [(0, T), (T, T), (S, T)] and times(root)[3][0] == 1
    right(root, tmp_path)


def test_taking_a_triplet_off():
    root = score(tup("a", dur=2, marks=["start"]) + tup("b", dur=2) + tup("c", dur=2, marks=["stop"]) + n("q", dur=6), divisions=6)
    place.apply(root, "b", "tuplet", 3)
    assert times(root) == [(0, F(1, 2)), (F(1, 2), F(1, 2)), (1, F(1, 2)), (F(3, 2), 1)]
    assert not brackets(root) and root.find(".//time-modification") is None


def test_what_cant_be_a_triplet():
    root = score(n("a", "C5", 6, "quarter", dots=1) + n("b", "C5", 2, "eighth") + n("c", "C5", 8, "half"))
    with pytest.raises(edit.EditError, match="plain value"):
        place.apply(root, "a", "tuplet", 3)
    with pytest.raises(edit.EditError, match="dotted value"):
        place.apply(root, "c", "tuplet", 2)
    with pytest.raises(edit.EditError, match="triplets and duplets"):
        place.apply(root, "c", "tuplet", 7)
    whole = score('<note id="r"><rest measure="yes"/><duration>16</duration><voice>1</voice></note>')
    with pytest.raises(edit.EditError, match="length first"):
        place.apply(whole, "r", "tuplet", 3)


def test_a_divided_note_loses_the_tie_to_the_next():
    root = score(n("a", tie=["start"]) + n("b", tie=["stop"]) + n("c") + n("d"))
    place.apply(root, "a", "tuplet", 3)
    assert root.find(".//tie") is None


def test_directions_keep_their_times():
    wedge = '<direction><direction-type><words>x</words></direction-type><offset>2</offset></direction>'
    root = score(n("a") + wedge + n("b") + n("c") + n("d"))
    place.apply(root, "a", "tuplet", 3)
    measure = root.find(".//measure")
    bar = edit.read_bar(measure)
    div = edit.divisions_at(root.find("part"), 0)
    assert [F(t, div) for t, o in bar.others if o.tag == "direction"] == [F(3, 2)]


def test_a_direction_stays_when_a_note_near_it_is_taken_out():
    wedge = '<direction><direction-type><words>x</words></direction-type><offset>2</offset></direction>'
    root = score(n("a") + wedge + n("b") + n("c") + n("d"))
    place.apply(root, "d", "delete")
    assert root.findtext(".//offset") == "2"


# ---------- notes in tuplets ----------


def triplet():
    return score(tup("a", dur=2, marks=["start"]) + tup("b", "D5", dur=2) + tup("c", "E5", dur=2, marks=["stop"]) + n("q", dur=6) + n("h", dur=12, kind="half"), divisions=6)


def test_a_longer_note_uses_the_rests_of_its_triplet(tmp_path):
    root = score(n("a") + n("b") + n("h", dur=8, kind="half"))
    place.apply(root, "a", "tuplet", 3)
    place.apply(root, "a", "type", "quarter")
    assert times(root) == [(0, S), (S, T), (1, 1), (2, 2)] and names(root)[1] == "rest"
    right(root, tmp_path)
    place.apply(root, "a", "type", "eighth")
    assert times(root) == [(0, T), (T, T), (S, T), (1, 1), (2, 2)]
    right(root, tmp_path)


def test_a_shorter_note_leaves_a_rest_in_its_triplet(tmp_path):
    root = triplet()
    place.apply(root, "b", "type", "16th")
    assert times(root)[:4] == [(0, T), (T, F(1, 6)), (F(1, 2), F(1, 6)), (S, T)]
    right(root, tmp_path)


def test_a_note_taken_out_of_a_triplet_is_a_rest(tmp_path):
    root = triplet()
    place.apply(root, "a", "delete")
    assert names(root)[:3] == ["rest", "D5", "E5"] and times(root)[:3] == [(0, T), (T, T), (S, T)]
    assert [k for _, k in brackets(root)] == ["start", "stop"]
    right(root, tmp_path)


def test_one_note_too_many_can_be_taken_out(tmp_path):
    root = triplet()
    place.apply(root, "a", "type", "quarter")  # quarter, eighth, eighth: too long
    place.apply(root, "c", "delete")
    assert times(root)[:3] == [(0, S), (S, T), (1, 1)]
    right(root, tmp_path)


def test_a_dot_in_a_triplet(tmp_path):
    root = triplet()
    place.apply(root, "a", "dot")
    place.apply(root, "b", "type", "16th")
    right_now = times(root)
    assert right_now[0] == (0, F(1, 2)) and right_now[1] == (F(1, 2), F(1, 6))


def test_a_note_after_a_full_triplet_is_outside(tmp_path):
    root = triplet()
    new = place.apply(root, "b", "insert")
    assert get(root, new).find("time-modification") is None
    assert times(root)[:4] == [(0, T), (T, T), (S, T), (1, F(1, 2))]
    plain(root)


def test_a_chord_in_a_triplet(tmp_path):
    root = triplet()
    new = place.apply(root, "a", "chord", 2)
    assert get(root, new).find("time-modification") is not None
    place.apply(root, "a", "delete")
    assert [k for _, k in brackets(root)] == ["start", "stop"]
    right(root, tmp_path)


def test_a_triplet_whose_bracket_wasnt_read(tmp_path):
    root = score("".join(tup(x, dur=2) for x in "abcdef") + n("h", dur=12, kind="half"), divisions=6)
    bar = edit.read_bar_safely(root.find(".//measure"))
    assert [len(g) for g in edit.tuplet_groups(bar, ("1", "1"))] == [3, 3]


# ---------- placing ----------


def test_placing_a_triplet_note_by_note(tmp_path):
    root = score(n("r", None, 16, "whole"))
    place.put(root, 0, 1, F(1), 4, "eighth", tuplet=3)
    assert times(root)[:4] == [(0, 1), (1, T), (1 + T, T), (1 + S, T)]
    place.put(root, 0, 1, F(4, 3), 5, "quarter")  # whatever the pen's length, it has its place
    place.put(root, 0, 1, F(5, 3), 6, "eighth", tuplet=3)
    assert names(root)[1:4] == ["B4", "C5", "D5"]
    assert beams(root, [i for i in ids(root) if get(root, i).find("rest") is None]) == ["begin", "continue", "end"]
    right(root, tmp_path)


def test_a_triplet_for_the_lower_voice():
    root = score("".join(EIGHT[:8]))
    place.put(root, 0, 1, F(2), -2, "eighth", voice=2, tuplet=3)
    assert times(root, voice="2") == [(2, T), (2 + T, T), (2 + S, T)]
    assert len(times(root)) == 8
    plain(root)


def test_a_note_doesnt_cut_a_triplet():
    root = triplet()
    with pytest.raises(edit.EditError, match="lasts longer|tuplet"):
        place.put(root, 0, 1, F(1, 2), 4, "quarter")
    root = score(n("r", None, 16, "whole"))
    first = place.put(root, 0, 1, F(0), 4, "eighth", tuplet=3)
    place.apply(root, first, "rest")  # an empty triplet gives way
    place.put(root, 0, 1, F(0), 4, "half")
    assert times(root)[0] == (0, T), "its rests are places of the triplet"


# ---------- slurs ----------


def drawn_slurs(root, tmp_path):
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    return "".join(engrave.engrave(path, expressive=False)["pages"]).count(' class="slur')


def spans(root):
    return [(a.note.get("id"), b.note.get("id")) for a, b in slurs.pairs(root.find("part"))]


FOUR = n("a") + n("b", "D5") + n("c", "E5") + n("d", "F5")
NEXT = n("e") + n("f", "D5") + n("g", "E5") + n("h", "F5")


def test_a_slur_is_put_up_and_taken_off(tmp_path):
    root = score(FOUR, NEXT)
    assert place.apply(root, "b", "slur", "f") == "b"
    assert spans(root) == [("b", "f")] and drawn_slurs(root, tmp_path) == 1
    assert place.layout(root, 0)["slurs"] == {"b": "f"} and place.layout(root, 1)["slurs"] == {}
    place.apply(root, "b", "slur", None)
    assert spans(root) == [] and root.find(".//slur") is None and root.find(".//notations") is None


def test_chosen_backwards_it_is_the_same_slur():
    root = score(FOUR)
    place.apply(root, "d", "slur", "a")
    assert spans(root) == [("a", "d")]


def test_slurs_that_follow_lie_over_each_other_or_meet_on_a_note(tmp_path):
    root = score(FOUR, NEXT)
    for one, two in (("a", "c"), ("c", "e"), ("a", "h"), ("b", "c")):
        place.apply(root, one, "slur", two)
    assert sorted(spans(root)) == [("a", "c"), ("a", "h"), ("b", "c"), ("c", "e")]
    assert drawn_slurs(root, tmp_path) == 4


def test_slurs_in_both_voices(tmp_path):
    low = "".join(n(x, "C4", 4, voice=2) for x in "wxyz")
    root = score(FOUR + "<backup><duration>16</duration></backup>" + low)
    place.apply(root, "a", "slur", "d")
    place.apply(root, "w", "slur", "z")
    assert sorted(spans(root)) == [("a", "d"), ("w", "z")] and drawn_slurs(root, tmp_path) == 2


def test_a_slur_from_the_lower_voice_to_the_upper(tmp_path):
    root = score(FOUR + "<backup><duration>16</duration></backup>" + n("w", "C4", 4, voice=2))
    place.apply(root, "w", "slur", "d")
    assert spans(root) == [("w", "d")] and drawn_slurs(root, tmp_path) == 1


def test_half_a_slur_that_was_read_is_completed(tmp_path):
    def half(text, kind):
        return text.replace("<!--", f'<notations><slur type="{kind}" number="{1 + (kind == "stop")}"/></notations><!--', 1)

    root = score(FOUR.replace(n("a"), half(n("a"), "start")), NEXT.replace(n("g", "E5"), half(n("g", "E5"), "stop")))
    place.apply(root, "a", "slur", "c")
    place.apply(root, "e", "slur", "g")
    assert spans(root) == [("a", "c"), ("e", "g")] and drawn_slurs(root, tmp_path) == 2


def test_what_cant_be_slurred():
    root = score(n("a") + n("r", None) + n("c") + n("d"))
    for value, message in (("a", "later note"), ("r", "note to note"), ("zz", "part it starts"), (None, "No slur")):
        with pytest.raises(edit.EditError, match=message):
            place.apply(root, "a", "slur", value)
    place.apply(root, "a", "slur", "c")
    with pytest.raises(edit.EditError, match="already"):
        place.apply(root, "c", "slur", "a")


@pytest.mark.parametrize("op", ["delete", "rest"])
def test_a_slur_keeps_its_place_when_an_end_goes(op, tmp_path):
    root = score(FOUR, NEXT)
    place.apply(root, "b", "slur", "e")
    place.apply(root, "b", op)
    assert spans(root) == [("c", "e")]
    place.apply(root, "e", op)
    assert spans(root) == [("c", "d")]
    place.apply(root, "d", op)
    assert spans(root) == [] and root.find(".//slur") is None


def test_a_slur_on_a_chord_stays_with_the_chord():
    root = score(n("a") + n("a2", "E5", chord=True) + n("b") + n("c") + n("d"))
    place.apply(root, "a2", "slur", "c")
    assert place.layout(root, 0)["slurs"] == {"a": "c", "a2": "c"}
    place.apply(root, "a", "delete")
    assert spans(root) == [("a2", "c")]
    place.apply(root, "a2", "slur", None)
    assert spans(root) == []


def test_resetting_a_bar_takes_the_other_end_of_its_slurs_off():
    root = score(FOUR, NEXT)
    original = ET.fromstring(ET.tostring(root), edit.parse())
    place.apply(root, "c", "slur", "f")
    edit.reset_bar(root, original, 0)
    assert root.find(".//slur") is None


def test_a_slur_plays_legato(tmp_path):
    def ends(root):
        path = tmp_path / "s.musicxml"
        path.write_bytes(ET.tostring(root))
        at, out = 0, []
        for m in mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(path))).tracks[1]:
            at += m.time
            if m.type == "note_off":
                out.append(at)
        return out

    root = score(FOUR, NEXT)
    plain_ends = ends(root)
    place.apply(root, "a", "slur", "d")
    assert ends(root)[0] > plain_ends[0]


# ---------- together ----------


OPS = [("tuplet", 3), ("tuplet", 2), ("type", "quarter"), ("type", "eighth"), ("type", "16th"), ("dot", None), ("delete", None)]
OPS += [("rest", None), ("insert", None), ("chord", 2), ("step", 1), ("tie", None), ("slur", "?"), ("slur", None), ("voice", 2), ("voice", 1)]


@pytest.mark.parametrize("seed", range(25))
def test_any_corrections_leave_a_score_that_holds_together(seed, tmp_path):
    rng = random.Random(seed)  # noqa: S311
    count = itertools.count()
    root = score(*("".join(n(f"n{next(count)}", f"{rng.choice('CDEFGAB')}4") for _ in range(4)) for _ in range(3)))
    done = 0
    for _ in range(40):
        notes = [x.get("id") for x in root.iter("note")]
        op, value = rng.choice(OPS)
        before = ET.tostring(root)
        try:
            if rng.random() < 0.15:
                place.put(root, rng.randrange(3), 1, F(rng.randrange(12), 3), rng.randrange(8), "eighth", 0, rng.choice([1, 2]), rng.choice([0, 2, 3]))
            else:
                place.apply(root, rng.choice(notes), op, rng.choice(notes) if value == "?" else value)
            done += 1
        except edit.EditError:
            root = ET.fromstring(before, edit.parse())
        plain(root)
        all_ids = [x.get("id") for x in root.iter("note")]
        assert len(all_ids) == len(set(all_ids))
        part = root.find("part")
        for i, measure in enumerate(part.findall("measure")):
            voices = {}
            for e in sorted(edit.read_bar_safely(measure).events, key=lambda e: e.onset):
                assert e.onset >= voices.get(e.key, 0), f"overlap in bar {i}"
                voices[e.key] = e.end
        assert len(list(root.iter("slur"))) == 2 * len(slurs.pairs(part)), "no half slurs"
    assert done > 10
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    engrave.engrave(path)
    engrave.midi_bytes(path)


def test_over_the_api():
    with TestClient(main.app) as client:
        xml = ET.tostring(score(n("a") + n("b") + n("c") + n("d")))
        sid = client.post("/api/scores/upload", files={"file": ("s.musicxml", xml, "text/xml")}).json()["id"]
        base = f"/api/scores/{sid}/edit"
        client.post(base)
        assert client.post(f"{base}/note", json={"note": "a", "op": "tuplet", "value": 3}).status_code == 200
        assert client.post(f"{base}/note", json={"note": "a", "op": "slur", "value": "c"}).status_code == 200
        layout = client.get(f"{base}/bar/0").json()
        assert layout["slurs"] == {"a": "c"}
        body = {"bar": 0, "staff": 1, "onset": 0.3333333, "position": 2, "type": "eighth", "tuplet": 3}
        placed = client.post(f"{base}/place", json=body)
        assert placed.status_code == 200 and placed.json()["checkBars"] == []
        assert client.post(f"{base}/place", json={**body, "tuplet": 5}).status_code == 422
        assert client.post(f"{base}/undo").status_code == 200
