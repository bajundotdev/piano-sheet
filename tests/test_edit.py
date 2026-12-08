"""Corrections on the sheet: one note at a time, in the MusicXML."""

import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app import barcheck, edit, engrave, main


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def n(nid, pitch="C5", dur=4, kind="quarter", voice=1, staff=1, extra="", chord=False, alter=0, dots=0, tie=()):
    body = (
        "<rest/>"
        if pitch is None
        else f"<pitch><step>{pitch[0]}</step>{f'<alter>{alter}</alter>' if alter else ''}<octave>{pitch[1]}</octave></pitch>"
    )
    ties = "".join(f'<tie type="{t}"/>' for t in tie)
    tied = f"<notations>{''.join(f'<tied type={chr(34)}{t}{chr(34)}/>' for t in tie)}</notations>" if tie else ""
    return (
        f'<note id="{nid}">{"<chord/>" if chord else ""}{body}<duration>{dur}</duration>{ties}<voice>{voice}</voice>'
        f"<type>{kind}</type>{'<dot/>' * dots}{extra}<staff>{staff}</staff>{tied}<!-- imgpos: 1, 2 --></note>"
    )


def score(*bars, time="4/4", fifths=0, divisions=4, staves=1):
    beats, beat_type = time.split("/")
    head = (
        f"<attributes><divisions>{divisions}</divisions><key><fifths>{fifths}</fifths></key>"
        f"<time><beats>{beats}</beats><beat-type>{beat_type}</beat-type></time><staves>{staves}</staves>"
        + "".join(f'<clef number="{k}"><sign>G</sign><line>2</line></clef>' for k in range(1, staves + 1))
        + "</attributes>"
    )
    xml = '<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>V</part-name></score-part></part-list><part id="P1">'
    for i, bar in enumerate(bars, 1):
        xml += f'<measure number="{i}">{head if i == 1 else ""}{bar}</measure>'
    return ET.fromstring(xml + "</part></score-partwise>", edit.parse())


FOUR = n("a") + n("b", "D5") + n("c", "E5") + n("d", "F5")


def bar(root, index=0):
    """What a bar sounds like: (id, onset, duration, pitch) in quarters."""
    part = root.find("part")
    div = edit.divisions_at(part, index)
    out = []
    for e in edit.read_bar_safely(part.findall("measure")[index]).events:
        for note in e.notes:
            p = edit._pitch(note)
            out.append((note.get("id"), float(Fraction(e.onset, div)), float(Fraction(e.duration, div)), p and f"{p[0]}{'#' * p[2] if p[2] > 0 else 'b' * -p[2]}{p[1]}"))
    return out


def note(root, nid):
    return next(x for x in root.iter("note") if x.get("id") == nid)


# ---------- pitch ----------


def test_up_and_down_the_staff_in_the_key():
    root = score(FOUR, fifths=1)  # G major: F is sharp
    edit.apply(root, "c", "step", 1)
    assert bar(root)[2][3] == "F#5" and note(root, "c").find("accidental") is None
    edit.apply(root, "a", "step", -1)
    assert bar(root)[0][3] == "B4", "over the octave"
    edit.apply(root, "a", "step", 7)
    assert bar(root)[0][3] == "B5"


def test_accidentals_are_printed_where_they_are_needed():
    root = score(n("a", "F4") + n("b", "F4") + n("c", "F4") + n("d", "F5"), fifths=1)
    edit.apply(root, "a", "alter", 1)
    # The others were natural F in G major without saying so: now they need a sign
    signs = [(x, note(root, x).findtext("accidental")) for x in "abcd"]
    assert signs == [("a", None), ("b", "natural"), ("c", None), ("d", "natural")]
    edit.apply(root, "b", "alter", 1)
    assert [note(root, x).findtext("accidental") for x in "abcd"] == [None, None, "natural", "natural"]


@pytest.mark.parametrize(("midi", "fifths", "spelled"), [(66, 0, "F#4"), (70, -3, "Bb4"), (70, 2, "A#4"), (61, -5, "Db4"), (60, 0, "C4")])
def test_a_piano_key_is_spelled_by_the_key(midi, fifths, spelled):
    root = score(FOUR, fifths=fifths)
    edit.apply(root, "b", "midi", midi)
    assert bar(root)[1][3] == spelled


def test_beyond_the_piano():
    with pytest.raises(edit.EditError, match="beyond"):
        edit.apply(score(FOUR), "a", "step", 40)


def test_changing_one_note_of_a_chord():
    root = score(n("a") + n("a2", "E5", chord=True) + n("b", dur=12, kind="half", dots=1))
    edit.apply(root, "a2", "step", 1)
    assert [x[3] for x in bar(root)] == ["C5", "F5", "C5"]
    assert note(root, "a2").find("chord") is not None


# ---------- rhythm ----------


def test_a_shorter_note_moves_what_follows():
    root = score(FOUR)
    edit.apply(root, "b", "type", "eighth")
    assert [(x[0], x[1], x[2]) for x in bar(root)] == [("a", 0, 1), ("b", 1, 0.5), ("c", 1.5, 1), ("d", 2.5, 1)]


def test_a_dot_on_and_off():
    root = score(FOUR)
    edit.apply(root, "a", "dot")
    assert bar(root)[0][2] == 1.5 and len(note(root, "a").findall("dot")) == 1
    edit.apply(root, "a", "dot")
    assert bar(root)[0][2] == 1 and bar(root)[1][1] == 1


def test_values_finer_than_the_divisions():
    root = score(n("a", dur=1) + n("b", dur=1), n("c", dur=2, kind="half"), time="2/4", divisions=1)
    edit.apply(root, "a", "type", "16th")
    assert [(x[1], x[2]) for x in bar(root)] == [(0, 0.25), (0.25, 1)]
    assert bar(root, 1)[0][2] == 2, "the other bars keep their length"


def test_other_voices_stay_where_they_are():
    second = "<backup><duration>16</duration></backup>" + n("x", "C4", 8, "half", voice=2) + n("y", "D4", 8, "half", voice=2)
    root = score(FOUR + second)
    edit.apply(root, "a", "type", "half")
    assert [(x[0], x[1], x[2]) for x in bar(root) if x[0] in "xy"] == [("x", 0, 2), ("y", 2, 2)]
    edit.apply(root, "x", "type", "quarter")
    assert [(x[0], x[1]) for x in bar(root)] == [("a", 0), ("b", 2), ("c", 3), ("d", 4), ("x", 0), ("y", 2)], "a lower voice keeps its times"


def test_a_tuplet_note_given_a_plain_value_leaves_the_tuplet():
    mod = "<time-modification><actual-notes>2</actual-notes><normal-notes>3</normal-notes></time-modification>"
    root = score(n("a", dur=12, kind="quarter", dots=1) + n("b", dur=12, kind="eighth", extra=mod) + n("c", dur=12, kind="eighth", extra=mod), time="6/8", divisions=8)
    edit.apply(root, "b", "type", "quarter")
    assert note(root, "b").find("time-modification") is None and bar(root)[1][2] == 1


def test_beams_follow_the_beat():
    eighths = "".join(n(x, dur=2, kind="eighth") for x in "abcdefgh")
    root = score(eighths)
    edit.apply(root, "b", "rest")
    states = {x: note(root, x).findtext("beam") for x in "abcdefgh"}
    assert states == {"a": None, "b": None, "c": "begin", "d": "end", "e": "begin", "f": "continue", "g": "continue", "h": "end"}
    compound = score("".join(n(x, dur=2, kind="eighth") for x in "abcdef"), time="6/8")
    edit.apply(compound, "a", "dot")
    edit.apply(compound, "a", "dot")
    assert [note(compound, x).findtext("beam") for x in "abcdef"] == ["begin", "continue", "end"] * 2


# ---------- rests, adding, taking out ----------


def test_a_note_becomes_a_rest_and_a_note_again():
    root = score(FOUR)
    edit.apply(root, "b", "rest")
    assert bar(root)[1] == ("b", 1, 1, None) and note(root, "b").find("pitch") is None
    edit.apply(root, "b", "rest")
    assert bar(root)[1][3] == "C5", "like its neighbour"


def test_a_bar_rest_becomes_notes():
    root = score('<note id="r"><rest measure="yes"/><duration>16</duration><voice>1</voice><staff>1</staff></note>', FOUR)
    edit.apply(root, "r", "rest")
    assert bar(root)[0][2] == 4 and note(root, "r").findtext("type") == "whole"
    edit.apply(root, "r", "type", "quarter")
    selected = edit.apply(root, "r", "insert")
    assert [(x[1], x[2]) for x in bar(root)] == [(0, 1), (1, 1)] and bar(root)[1][0] == selected


def test_taking_out_moves_the_rest_up():
    root = score(FOUR)
    assert edit.apply(root, "b", "delete") == "c"
    assert [(x[0], x[1]) for x in bar(root)] == [("a", 0), ("c", 1), ("d", 2)]
    for x in "acd":
        edit.apply(root, x, "delete")
    (left,) = bar(root)
    assert left[1:] == (0, 4, None), "an empty bar is a bar's rest"


def test_taking_the_first_note_out_of_a_chord():
    root = score(n("a") + n("a2", "E5", chord=True) + n("b", dur=12, kind="half", dots=1))
    edit.apply(root, "a", "delete")
    assert [(x[0], x[1]) for x in bar(root)] == [("a2", 0), ("b", 1)] and note(root, "a2").find("chord") is None


def test_adding_a_note():
    root = score(n("a") + n("b", "D5") + n("c", "E5"))
    new = edit.apply(root, "b", "insert")
    assert [(x[0], x[1], x[3]) for x in bar(root)] == [("a", 0, "C5"), ("b", 1, "D5"), (new, 2, "D5"), ("c", 3, "E5")]


# ---------- ties ----------


def test_tying_and_untying_over_the_barline():
    root = score(n("a", dur=16, kind="whole"), n("b", dur=16, kind="whole"))
    edit.apply(root, "a", "tie")
    assert [t.get("type") for t in root.iter("tied")] == ["start", "stop"]
    edit.apply(root, "a", "tie")
    assert list(root.iter("tie")) == list(root.iter("tied")) == []


def test_a_note_that_moves_loses_its_tie_at_both_ends():
    root = score(n("a", dur=16, kind="whole", tie=("start",)), n("b", dur=16, kind="whole", tie=("stop",)))
    edit.apply(root, "b", "step", 1)
    assert list(root.iter("tie")) == []


def test_what_cannot_be_tied():
    with pytest.raises(edit.EditError, match="another pitch"):
        edit.apply(score(FOUR), "a", "tie")


# ---------- the rest of the bar ----------


def test_directions_clefs_and_positions_stay():
    direction = '<direction><direction-type><dynamics><p/></dynamics></direction-type><offset>2</offset><staff>1</staff></direction>'
    clef = "<attributes><clef><sign>F</sign><line>4</line></clef></attributes>"
    root = score(n("a") + direction + n("b", "D5") + clef + n("c", "E5") + n("d", "F5") + '<barline location="right"><bar-style>light-heavy</bar-style></barline>')
    edit.apply(root, "d", "step", 1)
    measure = root.find("part/measure")
    position, found = 0, []
    for item in measure:
        if item.tag == "note":
            position += int(item.findtext("duration"))
        elif item.tag in ("direction", "attributes"):
            found.append((item.tag, position + int(item.findtext("offset") or 0)))
    assert found == [("attributes", 0), ("direction", 6), ("attributes", 8)]
    assert measure[-1].tag == "barline"
    assert sum(1 for x in root.iter() if x.tag is ET.Comment) == 4


def test_a_bar_goes_back_to_how_it_was_read():
    root, original = score(FOUR, FOUR.replace('"a"', '"e"')), score(FOUR, FOUR.replace('"a"', '"e"'))
    edit.apply(root, "a", "type", "32nd")
    edit.apply(root, "b", "step", 3)
    edit.reset_bar(root, original, 0)
    assert bar(root) == bar(original)


def test_ids_are_added_once_and_are_unique():
    root = score(FOUR.replace(' id="a"', "").replace('id="c"', 'id="b"'))
    assert edit.add_ids(root) and not edit.add_ids(root)
    ids = [x.get("id") for x in root.iter("note")]
    assert len(set(ids)) == 4


def test_every_change_can_be_engraved(tmp_path):
    root = score(FOUR + "<backup><duration>16</duration></backup>" + n("x", "C4", 16, "whole", voice=2), FOUR.replace('id="', 'id="z'))
    for nid, op, value in [
        ("a", "type", "eighth"), ("b", "dot", None), ("c", "alter", -1), ("d", "rest", None), ("x", "insert", None),
        ("a", "delete", None), ("zd", "step", -5), ("b", "midi", 61), ("zc", "insert", None), ("zb", "type", "16th"),
    ]:
        edit.apply(root, nid, op, value)
        path = tmp_path / "s.musicxml"
        path.write_bytes(ET.tostring(root, encoding="utf-8"))
        drawn = engrave.engrave(path, expressive=False)
        shown = {x.get("id") for x in root.iter("note") if x.find("pitch") is not None}
        assert shown <= set(drawn["pitches"]), (nid, op)
        for e in root.iter("note"):
            p = edit._pitch(e)
            if p:
                assert drawn["pitches"][e.get("id")] == edit._midi(*p), (nid, op)


def test_unknown_notes_and_changes():
    with pytest.raises(edit.EditError, match="any more"):
        edit.apply(score(FOUR), "nope", "step", 1)
    with pytest.raises(edit.EditError, match="Unknown"):
        edit.apply(score(FOUR), "a", "explode")
    with pytest.raises(edit.EditError, match="rest"):
        root = score(FOUR)
        edit.apply(root, "a", "rest")
        edit.apply(root, "a", "step", 1)


# ---------- over HTTP ----------


@pytest.fixture
def score_id(client):
    xml = ET.tostring(score(n("a", dur=2, kind="eighth") + n("b", "D5") + n("c", "E5") + n("d", "F5")))
    r = client.post("/api/scores/upload", files={"file": ("s.musicxml", xml, "application/xml")})
    return r.json()["id"]


def test_correct_undo_redo_and_reset(client, score_id):
    assert client.post(f"/api/scores/{score_id}/edit").json()["undo"] == 0
    r = client.post(f"/api/scores/{score_id}/edit/note", json={"note": "a", "op": "type", "value": "quarter"}).json()
    assert (r["undo"], r["redo"], r["selected"], r["checkBars"]) == (1, 0, "a", [])
    r = client.post(f"/api/scores/{score_id}/edit/undo").json()
    assert (r["undo"], r["redo"]) == (0, 1) and [b["bar"] for b in r["checkBars"]] == []  # a short first bar is a pickup
    assert client.post(f"/api/scores/{score_id}/edit/redo").json()["undo"] == 1
    r = client.post(f"/api/scores/{score_id}/edit/bar/0/reset").json()
    assert r["undo"] == 2
    d = main.SCORES_DIR / score_id
    assert bar(ET.parse(d / "source.musicxml").getroot())[0][2] == 0.5
    assert len((d / "edits" / "log.jsonl").read_text().splitlines()) == 4
    assert client.post(f"/api/scores/{score_id}/edit/undo").json()["redo"] == 1


def test_a_change_after_undo_ends_the_redo(client, score_id):
    client.post(f"/api/scores/{score_id}/edit")
    client.post(f"/api/scores/{score_id}/edit/note", json={"note": "a", "op": "step", "value": 1})
    client.post(f"/api/scores/{score_id}/edit/undo")
    r = client.post(f"/api/scores/{score_id}/edit/note", json={"note": "b", "op": "step", "value": 1}).json()
    assert (r["undo"], r["redo"]) == (1, 0)
    assert client.post(f"/api/scores/{score_id}/edit/redo").status_code == 409


def test_what_is_refused(client, score_id):
    client.post(f"/api/scores/{score_id}/edit")
    r = client.post(f"/api/scores/{score_id}/edit/note", json={"note": "zz", "op": "step", "value": 1})
    assert r.status_code == 422 and "any more" in r.json()["detail"]
    assert client.post(f"/api/scores/{score_id}/edit/note", json={"note": "a", "op": "step", "value": "x"}).status_code == 422
    assert client.post(f"/api/scores/{score_id}/edit/sideways").status_code == 422
    abc = client.post("/api/scores/text", json={"text": "X:1\nK:C\nCDEF|", "format": "abc", "name": "t"}).json()["id"]
    assert client.post(f"/api/scores/{abc}/edit").status_code == 409
    assert client.post("/api/scores/nope/edit").status_code == 404


def test_the_audio_is_made_anew(client, score_id):
    d = main.SCORES_DIR / score_id
    client.get(f"/api/scores/{score_id}/score.mid")
    assert list(d.glob("cache_*.mid"))
    client.post(f"/api/scores/{score_id}/edit")
    client.post(f"/api/scores/{score_id}/edit/note", json={"note": "b", "op": "step", "value": 2})
    assert not list(d.glob("cache_*"))


def test_bars_that_add_up_again_leave_the_list(client):
    good = n("e") + n("f") + n("g") + n("h")
    xml = ET.tostring(score(good, n("a") + n("b", dur=2, kind="eighth") + n("c") + n("d"), good.replace('id="', 'id="y')))
    sid = client.post("/api/scores/upload", files={"file": ("s.musicxml", xml, "application/xml")}).json()["id"]
    assert [b["bar"] for b in client.post(f"/api/scores/{sid}/edit").json()["checkBars"]] == ["2"]
    r = client.post(f"/api/scores/{sid}/edit/note", json={"note": "b", "op": "type", "value": "quarter"}).json()
    assert r["checkBars"] == [] == barcheck.wrong_bars(main.SCORES_DIR / sid / "source.musicxml")


# ---------- time signature ----------


def two_parts():
    def part(pid):
        bars = "".join(
            f'<measure number="{i}">'
            + (
                "<attributes><divisions>4</divisions><key><fifths>0</fifths></key>"
                "<time><beats>4</beats><beat-type>4</beat-type><!-- confidence: 0.30 --></time></attributes>"
                if i == 1
                else ""
            )
            + n(f"{pid}{i}")
            + "</measure>"
            for i in (1, 2, 3)
        )
        return f'<part id="{pid}">{bars}</part>'

    xml = (
        '<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>A</part-name></score-part>'
        '<score-part id="P2"><part-name>B</part-name></score-part></part-list>' + part("P1") + part("P2") + "</score-partwise>"
    )
    return ET.fromstring(xml, edit.parse())


def test_set_meter_changes_every_part_from_that_bar():
    root = two_parts()
    edit.set_meter(root, 1, 3, 4)
    for part in root.findall("part"):
        assert [edit.meter_at(part, i) for i in range(3)] == [(4, 4), (3, 4), (3, 4)]
    assert [x.get("id") for x in root.iter("note")] == ["P11", "P12", "P13", "P21", "P22", "P23"]


def test_set_meter_stops_at_the_next_time_signature():
    root = two_parts()
    edit.set_meter(root, 2, 6, 8)
    edit.set_meter(root, 1, 3, 4)
    part = root.find("part")
    assert [edit.meter_at(part, i) for i in range(3)] == [(4, 4), (3, 4), (6, 8)]


def test_set_meter_refuses_an_impossible_meter():
    root = two_parts()
    for beats, beat_type in ((17, 7), (33, 4), (0, 4), (4, 3)):
        with pytest.raises(edit.EditError, match="1 to 32 beats"):
            edit.set_meter(root, 1, beats, beat_type)
    assert edit.meter_at(root.find("part"), 1) == (4, 4)


def test_set_meter_clears_the_meter_guess():
    from app import guesses

    root = two_parts()
    assert [g["reason"] for g in guesses.find(root)].count("meter") == 2
    edit.set_meter(root, 0, 4, 4)
    assert [g for g in guesses.find(root) if g["reason"] == "meter"] == []


def test_set_meter_rewrites_every_time_of_the_bar():
    from app import guesses

    root = two_parts()
    attributes = root.find("part/measure/attributes")
    second = ET.fromstring("<time><beats>17</beats><beat-type>8</beat-type><!-- confidence: 0.20 --></time>", edit.parse())
    attributes.insert(list(attributes).index(attributes.find("time")) + 1, second)
    edit.set_meter(root, 0, 4, 4)
    times = list(root.find("part/measure").iter("time"))
    assert len(times) == 2 and all((t.findtext("beats"), t.findtext("beat-type")) == ("4", "4") for t in times)
    assert [g for g in guesses.find(root) if g["reason"] == "meter"] == []
