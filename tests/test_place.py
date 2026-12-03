"""Notes put on a staff, chords, two voices, beams, and the clef or key of a stretch of bars."""

import xml.etree.ElementTree as ET
from fractions import Fraction as F

import pytest
from fastapi.testclient import TestClient
from test_edit import FOUR, n, score

from app import barcheck, edit, engrave, main, place


def events(root, index=0, staff="1", voice="1", part=0):
    p = root.findall("part")[part]
    bar = edit.read_bar_safely(p.findall("measure")[index])
    div = edit.divisions_at(p, index)
    found = sorted((e for e in bar.events if e.key == (staff, voice)), key=lambda e: e.onset)
    return [(e.onset / div, e.duration / div, [name(x) for x in e.notes]) for e in found]


def name(note):
    pitch = edit._pitch(note)
    return "rest" if pitch is None else f"{pitch[0]}{'#' if pitch[2] > 0 else 'b' if pitch[2] < 0 else ''}{pitch[1]}"


def get(root, nid):
    return next(x for x in root.iter("note") if x.get("id") == nid)


def stem(root, nid):
    return get(root, nid).findtext("stem")


def ties(root, nid):
    return sorted(edit._tie_types(get(root, nid)))


def beams(root, ids):
    return [next((b.text for b in get(root, x).findall("beam") if b.get("number") == "1"), None) for x in ids]


def eighths(names="abcdefgh", pitches="FGFEEEFG"):
    return "".join(n(x, f"{p}4", 2, "eighth") for x, p in zip(names, pitches))


@pytest.fixture
def root():
    return score(eighths())


# ---------- placing ----------


def test_a_note_goes_to_its_place_and_beat():
    root = score(n("a") + n("b") + n("r", None, 8, "half"))
    new = place.put(root, 0, 1, F(5, 2), 4, "eighth")
    assert events(root) == [(0, 1, ["C5"]), (1, 1, ["C5"]), (2, 0.5, ["rest"]), (2.5, 0.5, ["B4"]), (3, 1, ["rest"])]
    assert get(root, new).findtext("type") == "eighth"


def test_on_a_note_of_its_voice_it_becomes_a_chord(root):
    place.put(root, 0, 1, F(0), -2, "half")
    assert events(root)[0] == (0, 0.5, ["F4", "C4"])
    with pytest.raises(edit.EditError, match="already there"):
        place.put(root, 0, 1, F(0), 1, "eighth")


def test_a_second_voice_starts_anywhere_and_has_its_own_stems(root):
    low = place.put(root, 0, 1, F(0), -1, "quarter", 1, 2)
    later = place.put(root, 0, 1, F(3), 0, "quarter", 0, 2)
    assert events(root, voice="2") == [(0, 1.5, ["D4"]), (3, 1, ["E4"])]
    assert (stem(root, "a"), stem(root, low), stem(root, later)) == ("up", "down", "down")
    assert len(events(root)) == 8, "the upper voice stays"


def test_a_place_past_what_is_there_is_filled_with_rests():
    root = score(n("a"))
    place.put(root, 0, 1, F(3), 0, "quarter")
    assert [e[:2] for e in events(root)] == [(0, 1), (1, 2), (3, 1)] and events(root)[1][2] == ["rest"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ((0, 1, F(1, 4), 0, "16th"), "lasts longer"),
        ((0, 1, F(9), 0, "quarter"), "beyond the end"),
        ((7, 1, F(0), 0, "quarter"), "no such bar"),
        ((0, 4, F(0), 0, "quarter"), "no such staff"),
        ((0, 1, F(0), 40, "quarter", 0, 2), "piano"),
        ((0, 1, F(0), 0, "breve"), "value"),
    ],
)
def test_what_cannot_be_placed(root, args, message):
    before = ET.tostring(root)
    with pytest.raises(edit.EditError, match=message):
        place.put(root, *args)
    assert ET.tostring(root) == before


def test_a_longer_note_needs_room(root):
    place.put(root, 0, 1, F(1), -1, "quarter", 0, 2)
    with pytest.raises(edit.EditError, match="room"):
        place.put(root, 0, 1, F(0), -1, "half", 0, 2)


def test_short_notes_make_finer_divisions():
    root = score(n("a", dur=1) + n("r", None, 3, "half"), divisions=1)
    place.put(root, 0, 1, F(5, 4), 0, "16th")
    assert (1.25, 0.25, ["E4"]) in events(root)
    assert sum(e[1] for e in events(root)) == 4


def test_the_key_and_earlier_accidentals_count():
    root = score(n("a", "B4", alter=0) + n("r", None, 12, "half", extra="<dot/>"), fifths=-2)
    place.put(root, 0, 1, F(2), 4, "quarter")
    assert events(root)[-2][2] == ["B4"], "a natural lasts for the bar"
    place.put(root, 0, 1, F(3), 0, "quarter")
    assert events(root)[-1][2] == ["Eb4"]


def test_staves_of_several_parts():
    two = score(n("a") + n("b"))
    extra = ET.fromstring(ET.tostring(score(n("p") + "<backup><duration>4</duration></backup>" + n("q", voice=5, staff=2), staves=2).find("part")))
    extra.set("id", "P2")
    two.append(extra)
    place.put(two, 0, 3, F(1), 0, "quarter")
    assert events(two, staff="2", voice="5", part=1) == [(0, 1, ["C5"]), (1, 1, ["E4"])]


# ---------- chords and voices ----------


def test_chord_note_by_steps(root):
    new = place.apply(root, "a", "chord", -2)
    assert events(root)[0][2] == ["F4", "D4"] and get(root, new).find("chord") is not None


def test_a_note_of_a_chord_moves_to_the_lower_voice(root):
    new = place.apply(root, "a", "chord", -2)
    place.apply(root, new, "voice", 2)
    assert events(root)[0][2] == ["F4"] and events(root, voice="2") == [(0, 0.5, ["D4"])]
    place.apply(root, new, "voice", 1)
    assert events(root)[0][2] == ["F4", "D4"] and events(root, voice="2") == []


def test_a_single_note_leaves_a_rest_in_the_upper_voice(root):
    place.apply(root, "c", "voice", 2)
    assert events(root)[2] == (1, 0.5, ["rest"]) and events(root, voice="2") == [(1, 0.5, ["F4"])]


def test_a_lower_voice_keeps_its_times(root):
    a = place.put(root, 0, 1, F(0), -1, "quarter", 0, 2)
    place.put(root, 0, 1, F(2), -1, "quarter", 0, 2)
    place.apply(root, a, "dot")
    assert [e[:2] for e in events(root, voice="2")] == [(0, 1.5), (2, 1)]
    place.apply(root, a, "type", "whole")
    assert [e[:2] for e in events(root, voice="2")] == [(0, 4), (4, 1)], "it gives way only where it must"
    place.apply(root, a, "type", "quarter")
    place.apply(root, a, "delete")
    assert [e[0] for e in events(root, voice="2")] == [4]


# ---------- stems, beams and ties ----------


def test_four_eighths_share_a_beam(root):
    place.put(root, 0, 1, F(0), -1, "quarter", 0, 2)
    place.apply(root, "a", "type", "eighth")
    assert beams(root, "abcdefgh") == ["begin", "continue", "continue", "end"] * 2


def test_shorter_notes_are_beamed_by_the_beat():
    root = score(eighths("abcdef") + n("x", dur=1, kind="16th") + n("y", dur=1, kind="16th") + n("z", dur=2, kind="eighth"))
    place.apply(root, "a", "type", "eighth")
    assert beams(root, "abcdefxyz") == ["begin", "continue", "continue", "end", "begin", "end", "begin", "continue", "end"]


def test_beams_by_hand(root):
    place.apply(root, "a", "type", "eighth")
    place.apply(root, "b", "beam")
    assert beams(root, "abcd") == ["begin", "end", "begin", "end"]
    place.apply(root, "b", "beam")
    assert beams(root, "abcd") == ["begin", "continue", "continue", "end"]
    place.apply(root, "d", "beam")
    assert beams(root, "abcdefgh") == ["begin"] + ["continue"] * 6 + ["end"]
    with pytest.raises(edit.EditError):
        place.apply(root, "h", "beam")


def test_stems_of_a_beam_turn_together(root):
    place.apply(root, "a", "type", "eighth")
    place.apply(root, "b", "stem", "down")
    assert [stem(root, x) for x in "abcde"] == ["down"] * 4 + [None]


def test_every_note_of_a_chord_is_tied():
    root = score(n("a") + n("b") + n("c") + n("d"))
    for x in "ab":
        place.apply(root, x, "chord", -2)
    place.apply(root, "a", "tie-all")
    chord = [x.get("id") for x in root.iter("note")][:4]
    assert [ties(root, x) for x in chord] == [["start"], ["start"], ["stop"], ["stop"]]
    place.apply(root, "a", "tie-all")
    assert all(not ties(root, x) for x in chord)


def test_a_tie_goes_to_the_other_voice_where_the_note_is(root):
    low = place.put(root, 0, 1, F(3), 0, "quarter", 0, 2)
    place.apply(root, "f", "tie")
    assert (ties(root, "f"), ties(root, low)) == (["start"], ["stop"])
    place.apply(root, low, "step", 1)
    assert (ties(root, "f"), ties(root, low)) == ([], [])


# ---------- clef and key ----------


def three_bars(**kw):
    bar = [n(f"{x}{i}", p) for i in range(3) for x, p in zip("abcd", ("E2", "F2", "G2", "A2"))]
    return score("".join(bar[:4]), "".join(bar[4:8]), "".join(bar[8:]), **kw)


def add(root, index, xml):
    root.find("part").findall("measure")[index].insert(0, ET.fromstring(f"<attributes>{xml}</attributes>"))


BASS = '<clef number="1"><sign>F</sign><line>4</line></clef>'
TREBLE = '<clef number="1"><sign>G</sign><line>2</line></clef>'


def test_a_misread_clef_keeps_the_notes_where_they_stand():
    root = three_bars(fifths=-3)
    add(root, 1, BASS)
    add(root, 2, TREBLE)
    for note in root.find("part").findall("measure")[1].findall("note"):
        if note.findtext("pitch/step") in "EA":
            edit._set_pitch(note, note.findtext("pitch/step"), 2, -1)
    place.apply(root, "a1", "clef", "treble")
    assert [e[2][0] for e in events(root, 1)] == ["C4", "D4", "Eb4", "F4"]
    assert [e[2][0] for e in events(root, 0)] == ["E2", "F2", "G2", "A2"], "the bar before keeps its clef"
    assert [e[2][0] for e in events(root, 2)] == ["E2", "F2", "G2", "A2"], "and so does what has its own"
    clefs = [c for c in root.iter("clef")]
    assert len(clefs) == 1, "a clef that is already there isn't printed again"


def test_a_clef_lasts_to_the_end():
    root = three_bars()
    place.apply(root, "a1", "clef", "bass")
    assert place.clef_at(root.find("part"), 2, "1", 0) == place.CLEFS["bass"]
    assert events(root, 0)[0][2] == ["E2"] and events(root, 2)[0][2][0] != "E2"


def test_a_misread_key_keeps_the_notes_where_they_stand():
    root = score(n("a", "B4") + n("b", "E4") + n("c", "F4", alter=1) + n("d", "G4"), n("e", "B4") + n("f") + n("g") + n("h"), fifths=0)
    place.apply(root, "a", "key", -3)
    assert [e[2][0] for e in events(root, 0)] == ["Bb4", "Eb4", "F#4", "G4"]
    assert events(root, 1)[0][2] == ["Bb4"]
    assert get(root, "a").find("accidental") is None and get(root, "c").findtext("accidental") == "sharp"


def test_a_key_stops_at_the_next_one():
    root = three_bars(fifths=-3)
    add(root, 1, "<key><fifths>0</fifths></key>")
    add(root, 2, "<key><fifths>-3</fifths></key>")
    place.apply(root, "a1", "key", -3)
    assert [k.text for k in root.iter("fifths")] == ["-3"]
    assert [e[2][0] for e in events(root, 1)] == ["Eb2", "F2", "G2", "Ab2"]


def test_a_tie_into_a_bar_with_another_key_goes():
    root = score(n("a") + n("b") + n("c") + n("d", "B4", tie=("start",)), n("e", "B4", tie=("stop",)) + n("f") + n("g") + n("h"))
    place.apply(root, "e", "key", -1)
    assert (ties(root, "d"), ties(root, "e")) == ([], [])


def test_grace_notes_tied_to_their_note_stay_tied_unless_it_changes():
    grace = '<note id="g"><grace/><pitch><step>B</step><octave>4</octave></pitch><tie type="start"/><voice>1</voice><staff>1</staff></note>'
    root = score(grace + n("a", "B4", tie=("stop",)) + n("b") + n("c") + n("d"))
    place.apply(root, "a", "key", -1)
    assert (ties(root, "g"), ties(root, "a")) == (["start"], ["stop"])
    assert name(get(root, "g")) == name(get(root, "a")) == "Bb4"
    place.apply(root, "a", "step", 1)
    assert (ties(root, "g"), ties(root, "a")) == ([], [])


@pytest.mark.parametrize(("op", "value"), [("clef", "treble"), ("clef", "x"), ("key", 0), ("key", 9), ("voice", 3), ("chord", 99), ("stem", "left")])
def test_what_is_refused(root, op, value):
    with pytest.raises(edit.EditError):
        place.apply(root, "a", op, value)


# ---------- all of it ----------


def test_a_bar_of_two_voices_as_it_is_printed(tmp_path):
    """Eight eighths above; dotted quarter, eighth tied to a quarter, and a quarter tied from the upper voice below."""
    root = score(eighths())
    place.put(root, 0, 1, F(0), -1, "quarter", 1, 2)
    e = place.put(root, 0, 1, F(3, 2), -2, "eighth", 0, 2)
    q = place.put(root, 0, 1, F(2), -2, "quarter", 0, 2)
    for x in (e, q):
        place.apply(root, x, "chord", -2)
    place.put(root, 0, 1, F(3), 0, "quarter", 0, 2)
    place.apply(root, "a", "type", "eighth")  # beams the upper voice
    for x, op in ((e, "tie-all"), ("d", "tie"), ("f", "tie")):
        place.apply(root, x, op)
    assert events(root, voice="2") == [(0, 1.5, ["D4"]), (1.5, 0.5, ["C4", "A3"]), (2, 1, ["C4", "A3"]), (3, 1, ["E4"])]
    assert len(list(root.iter("tied"))) == 8
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    svg = "".join(engrave.engrave(path)["pages"])
    assert svg.count(' class="tie"') == 4 and svg.count('data-class="beam"') == 2
    assert barcheck.wrong_bars(path) == []


def test_endpoints():
    with TestClient(main.app) as client:
        xml = ET.tostring(score(eighths()))
        sid = client.post("/api/scores/upload", files={"file": ("s.musicxml", xml, "application/xml")}).json()["id"]
        base = f"/api/scores/{sid}/edit"
        client.post(base)
        layout = client.get(f"{base}/bar/0").json()
        assert layout["length"] == 4 and layout["notes"]["c"] == 1
        assert client.get(f"{base}/bar/9").status_code == 404
        body = {"bar": 0, "staff": 1, "onset": 1.5, "position": -2, "type": "eighth", "voice": 2}
        r = client.post(f"{base}/place", json=body).json()
        assert r["undo"] == 1 and client.get(f"{base}/bar/0").json()["notes"][r["selected"]] == 1.5
        assert client.post(f"{base}/place", json=body).status_code == 422
        assert client.post(f"{base}/note", json={"note": "a", "op": "key", "value": -2}).json()["undo"] == 2
        assert client.post(f"{base}/undo").json()["undo"] == 1
        assert client.post(f"{base}/place", json={**body, "voice": 3}).status_code == 422


# ---------- rests ----------


@pytest.mark.parametrize(("kind", "dots", "length"), [("whole", 0, 4), ("half", 0, 2), ("quarter", 0, 1), ("eighth", 0, 0.5), ("16th", 0, 0.25), ("32nd", 0, 0.125), ("quarter", 1, 1.5), ("eighth", 1, 0.75)])
def test_every_rest_can_be_placed_and_the_bar_still_adds_up(tmp_path, kind, dots, length):
    root = score('<note id="r"><rest measure="yes"/><duration>16</duration><voice>1</voice><staff>1</staff></note>', FOUR)
    new = place.put(root, 0, 1, F(0), 4, kind, dots, rest=True)
    found = events(root)
    assert found[0] == (0, length, ["rest"]) and get(root, new).findtext("type") == kind
    assert len(get(root, new).findall("dot")) == dots and get(root, new).find("rest").get("measure") is None
    assert sum(e[1] for e in found) == 4, "the rest of the bar is filled with rests"
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    assert barcheck.wrong_bars(path) == []
    svg = "".join(engrave.engrave(path)["pages"])
    assert f'id="{new}"' in svg or f'data-id="{new}"' in svg


def test_a_rest_takes_the_place_of_rests_but_not_of_notes():
    root = score(n("a") + n("r", None, 12, "half", dots=1))
    new = place.put(root, 0, 1, F(2), 0, "eighth", rest=True)
    assert events(root) == [(0, 1, ["C5"]), (1, 1, ["rest"]), (2, 0.5, ["rest"]), (2.5, 1, ["rest"]), (3.5, 0.5, ["rest"])]
    assert get(root, new) is not None
    with pytest.raises(edit.EditError, match="press Rest"):
        place.put(root, 0, 1, F(0), 0, "quarter", rest=True)


def test_a_rest_in_the_lower_voice(root):
    new = place.put(root, 0, 1, F(1), 0, "quarter", voice=2, rest=True)
    assert events(root, voice="2") == [(1, 1, ["rest"])] and get(root, new).findtext("voice") == "2"
    assert len(events(root)) == 8, "the upper voice stays"


def test_a_whole_bar_rest_in_place_of_notes_ties_and_slurs(tmp_path):
    root = score(n("w") + n("x") + n("y") + n("z", tie=("start",)), n("a", tie=("stop",)) + n("b", "D5") + n("c", "E5") + n("d", "F5"))
    place.apply(root, "y", "slur", "z")  # a slur inside the bar
    place.apply(root, "z", "slur", "b")  # and one out of it
    rest = place.apply(root, "x", "bar-rest")
    assert events(root) == [(0, 4, ["rest"])] and get(root, rest).find("rest").get("measure") == "yes"
    assert ties(root, "a") == [], "the tie into the next bar went with its first note"
    starts = {s.get("number") for s in root.iter("slur") if s.get("type") == "start"}
    stops = {s.get("number") for s in root.iter("slur") if s.get("type") == "stop"}
    assert starts == stops, "no slur is left half"
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    assert barcheck.wrong_bars(path) == []
    assert 'class="mRest' in "".join(engrave.engrave(path)["pages"])
    edit.apply(root, rest, "rest")  # and back to a note, as any bar's rest
    assert events(root) == [(0, 4, ["C5"])]


def test_a_whole_bar_rest_keeps_the_other_voice_and_a_pickup_short():
    root = score(n("a", dur=4) + n("b", dur=4))
    place.put(root, 0, 1, F(0), 0, "eighth", voice=2)
    low = events(root, voice="2")
    assert low
    rest = place.apply(root, "a", "bar-rest")
    assert events(root) == [(0, 2, ["rest"])], "a pickup of two beats stays two beats"
    assert events(root, voice="2") == low and get(root, rest).find("rest").get("measure") == "yes"


def test_placing_a_rest_through_the_api_with_undo():
    with TestClient(main.app) as client:
        xml = ET.tostring(score(n("a") + n("r", None, 12, "half", dots=1)))
        sid = client.post("/api/scores/upload", files={"file": ("s.musicxml", xml, "application/xml")}).json()["id"]
        base = f"/api/scores/{sid}/edit"
        client.post(base)
        r = client.post(f"{base}/place", json={"bar": 0, "staff": 1, "onset": 1, "position": 4, "type": "quarter", "rest": True}).json()
        assert r["undo"] == 1 and client.get(f"{base}/bar/0").json()["notes"][r["selected"]] == 1
        r = client.post(f"{base}/note", json={"note": r["selected"], "op": "bar-rest"}).json()
        assert r["undo"] == 2 and r["checkBars"] == []
        assert client.post(f"{base}/undo").json()["undo"] == 1
        assert client.post(f"{base}/redo").json()["undo"] == 2


@pytest.mark.parametrize("layout", sorted(engrave.LAYOUTS))
def test_rests_are_drawn_in_every_layout(tmp_path, layout):
    empty = '<note id="{}"><rest measure="yes"/><duration>16</duration><voice>1</voice><staff>1</staff></note>'
    root = score(empty.format("r1"), empty.format("r2"), FOUR)
    for kind, at in (("half", 0), ("quarter", 2), ("eighth", 3), ("16th", F(7, 2)), ("32nd", F(15, 4))):
        place.put(root, 0, 1, F(at), 4, kind, rest=True)
    dotted = place.put(root, 1, 1, F(0), 4, "quarter", 1, rest=True)
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    assert barcheck.wrong_bars(path) == []
    svg = "".join(engrave.engrave(path, layout=layout)["pages"])
    rests = [x.get("id") for x in root.iter("note") if x.find("rest") is not None]
    assert dotted in rests and all(f'"{r}"' in svg for r in rests), "every rest is in the drawing"
