"""Verovio engraving, clef rewrites, and MIDI muting."""

import io
import xml.etree.ElementTree as ET

import mido
import pytest

from app import engrave
from conftest import SAMPLES

ODE = SAMPLES / "ode-to-joy.abc"  # 2-voice ABC, but Verovio reads single-voice ABC directly too


def note_ons(track) -> list[mido.Message]:
    return [m for m in track if m.type == "note_on" and m.velocity > 0]


# ---------- engrave ----------


@pytest.fixture(scope="module")
def satb_render(tmp_path_factory):
    from app import abc

    from conftest import SATB

    d = tmp_path_factory.mktemp("satb")
    (d / "satb.abc").write_text(SATB)
    xml = abc.to_musicxml(d / "satb.abc", d / "satb.musicxml")
    return xml, engrave.engrave(xml)


def test_engrave_returns_svg_timemap_and_pitches(satb_render):
    _, r = satb_render
    assert r["pages"] and all(p.lstrip().startswith("<svg") for p in r["pages"])
    assert r["durationMs"] > 0
    on = {i for entry in r["timemap"] for i in entry.get("on", [])}
    assert on, "timemap has no note-ons"
    assert on <= set(r["pitches"]), "every sounding note has a MIDI pitch"
    assert set(r["pitches"]) <= set(r["noteStaff"]), "every note is tied to a staff"
    assert all(21 <= p <= 108 for p in r["pitches"].values())


def test_engrave_reports_staves_with_labels_and_clefs(satb_render):
    _, r = satb_render
    assert [s["n"] for s in r["staves"]] == [1, 2, 3, 4]
    assert [s["clef"] for s in r["staves"]] == ["treble", "alto", "treble", "bass"]
    assert r["staves"][0]["label"] == "Soprano"
    assert r["staves"][1]["label"] == "Alto"


def test_note_ids_in_svg_match_the_timemap(satb_render):
    _, r = satb_render
    svg = "".join(r["pages"])
    first = r["timemap"][0]["on"][0]
    assert f'data-id="{first}"' in svg


def test_clef_change_keeps_pitches_and_timing(satb_render):
    # Verovio gives MusicXML notes fresh ids on every load, so compare values, not ids.
    xml, plain = satb_render
    changed = engrave.engrave(xml, clefs={1: "soprano", 4: "baritone"})
    assert [s["clef"] for s in changed["staves"]] == ["soprano", "alto", "treble", "baritone"]
    assert sorted(changed["pitches"].values()) == sorted(plain["pitches"].values())
    assert changed["durationMs"] == plain["durationMs"]


def test_clef_change_keeps_svg_timemap_and_pitch_ids_in_step(satb_render):
    xml, _ = satb_render
    changed = engrave.engrave(xml, clefs={2: "tenor"})
    svg = "".join(changed["pages"])
    on = {i for entry in changed["timemap"] for i in entry.get("on", [])}
    assert on == set(changed["pitches"])
    assert all(f'data-id="{i}"' in svg for i in on)


def test_transpose_moves_every_pitch(satb_render):
    xml, plain = satb_render
    up = engrave.engrave(xml, transpose=3)
    assert sorted(v + 3 for v in plain["pitches"].values()) == sorted(up["pitches"].values())


def test_unsupported_file_is_an_engrave_error(tmp_path):
    bad = tmp_path / "score.txt"
    bad.write_text("not music")
    with pytest.raises(engrave.EngraveError):
        engrave.engrave(bad)


@pytest.mark.parametrize("text", ["<nothing/>", "this is not xml at all", "<score-partwise/>"])
def test_text_without_notes_is_an_engrave_error(tmp_path, text):
    bad = tmp_path / "score.musicxml"
    bad.write_text(text)
    with pytest.raises(engrave.EngraveError, match="No notes found"):
        engrave.engrave(bad)


# ---------- clef MEI rewrite ----------

MEI = f"""<mei xmlns="{engrave.MEI_NS}"><music><body><mdiv><score><scoreDef><staffGrp>
<staffDef n="1" lines="5" clef.shape="G" clef.line="2"><label>Tenor</label></staffDef>
<staffDef n="2" lines="5"><clef shape="F" line="4"/></staffDef>
</staffGrp></scoreDef><section><staffDef n="1" clef.shape="F" clef.line="4"/></section></score></mdiv></body></music></mei>"""


def test_set_clefs_replaces_only_the_opening_clef():
    root = ET.fromstring(engrave._set_clefs(MEI, {1: "treble8vb", 2: "tenor"}))
    defs = list(root.iter(engrave._q("staffDef")))
    opening1, opening2, later1 = defs
    assert not [a for a in opening1.attrib if a.startswith("clef.")]
    children = [c.tag.split("}")[1] for c in opening1]
    assert children == ["label", "clef"], "clef goes after the label"
    assert engrave._clef_name(opening1) == "treble8vb"
    assert engrave._clef_name(opening2) == "tenor"
    assert len(opening2.findall(engrave._q("clef"))) == 1
    assert later1.get("clef.shape") == "F", "mid-score clef changes are left alone"


def test_set_clefs_ignores_unknown_names():
    root = ET.fromstring(engrave._set_clefs(MEI, {1: "kazoo"}))
    assert engrave._clef_name(next(root.iter(engrave._q("staffDef")))) == "treble"


@pytest.mark.parametrize("name", list(engrave.CLEFS))
def test_clef_names_round_trip(name):
    root = ET.fromstring(engrave._set_clefs(MEI, {2: name}))
    assert engrave._clef_name(list(root.iter(engrave._q("staffDef")))[1]) == name


# ---------- MIDI ----------


def test_midi_has_a_tempo_track_and_one_track_per_staff(satb_render):
    xml, _ = satb_render
    mid = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml)))
    assert len(mid.tracks) == 5
    assert not note_ons(mid.tracks[0])
    assert all(note_ons(t) for t in mid.tracks[1:])


def test_mute_silences_only_the_chosen_staves(satb_render):
    xml, _ = satb_render
    full = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml)))
    muted = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, mute=frozenset({3, 4}))))
    assert [len(note_ons(t)) for t in muted.tracks] == [0, len(note_ons(full.tracks[1])), len(note_ons(full.tracks[2])), 0, 0]
    # Velocity 0 keeps every event in place, so timing and length don't change.
    assert [len(t) for t in muted.tracks] == [len(t) for t in full.tracks]
    assert muted.length == pytest.approx(full.length)


@pytest.mark.parametrize("expressive", [True, False])
def test_levels_set_each_staffs_own_volume(satb_render, expressive):
    xml, _ = satb_render
    full = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, expressive=expressive)))
    mixed = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, levels={1: 40, 4: 75}, expressive=expressive)))
    volumes = [[m.value for m in t if m.type == "control_change" and m.control == 7] for t in mixed.tracks]
    assert volumes == [[], [40], [], [], [75]]
    # One channel each, or one staff's volume would change another's
    channels = [{m.channel for m in t if hasattr(m, "channel")} for t in mixed.tracks[1:]]
    assert all(len(c) == 1 for c in channels) and len(set.union(*channels)) == len(channels)
    # The notes keep their dynamics and timing
    notes = [[(m.note, m.velocity) for m in note_ons(t)] for t in mixed.tracks]
    assert notes == [[(m.note, m.velocity) for m in note_ons(t)] for t in full.tracks]
    assert mixed.length == pytest.approx(full.length)


def test_both_hands_of_one_part_get_their_own_volume(tmp_path):
    """Verovio gives the two staves of a piano part one channel."""
    xml = tmp_path / "piano.musicxml"
    xml.write_text(
        """<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
        <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
        <staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
        <backup><duration>4</duration></backup>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>5</voice><type>whole</type><staff>2</staff></note>
        </measure></part></score-partwise>"""
    )
    plain = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, expressive=False)))
    assert len({m.channel for t in plain.tracks for m in t if m.type == "note_on"}) == 1, "the case this test is about"
    for kw in ({"levels": {2: 30}}, {"mute": frozenset({2})}):
        mixed = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, expressive=False, **kw)))
        assert len({m.channel for t in mixed.tracks for m in t if m.type == "note_on"}) == 2


def test_grace_notes_are_named(tmp_path):
    abc = tmp_path / "t.abc"
    abc.write_text("X:1\nM:4/4\nL:1/4\nK:C\n{g}C {fe}D E F|\n")
    r = engrave.engrave(abc, expressive=False)
    assert len(r["graces"]) == 3 and set(r["graces"]) <= set(r["pitches"])


def test_notes_held_on_by_a_tie_are_named(tmp_path):
    abc = tmp_path / "t.abc"
    abc.write_text("X:1\nM:4/4\nL:1/4\nK:C\nC-C D2|E4-|E2 F2|\n")
    r = engrave.engrave(abc, expressive=False)
    first = [e["on"][0] for e in r["timemap"] if e.get("on")]
    assert [n in r["held"] for n in first] == [False, True, False, False, True, False] and len(r["held"]) == 2


def test_midi_transpose(satb_render):
    xml, _ = satb_render
    plain = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml)))
    down = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, transpose=-5)))
    assert [m.note - 5 for m in note_ons(plain.tracks[1])] == [m.note for m in note_ons(down.tracks[1])]


def test_abc_reads_directly_in_verovio():
    r = engrave.engrave(SAMPLES / "ode-to-joy.abc")
    assert r["pages"] and r["pitches"]


def test_single_note_midi():
    mid = mido.MidiFile(file=io.BytesIO(engrave.single_note_midi(60, seconds=1.0)))
    ons = note_ons(mid.tracks[0])
    assert [m.note for m in ons] == [60]
    assert any(m.type == "control_change" and m.control == 91 for m in mid.tracks[0])
    assert mid.length > 1.0, "a trailing event keeps the release tail"


def test_midi_bytes_adds_release_tail_reverb_send_and_piano_program(satb_render, tmp_path):
    xml, rendered = satb_render
    mid = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml)))
    assert mid.length > rendered["durationMs"] / 1000.0, "trailing release tail prevents final-chord cutoff"
    assert any(m.type == "marker" and m.text == "tail" for t in mid.tracks for m in t)
    assert all(any(m.type == "control_change" and m.control == 91 for m in t) for t in mid.tracks[1:])

    # homr writes midi-program 54 ("Voice Oohs") on single-staff scans; midi_bytes normalizes to grand piano (0).
    choir_xml = tmp_path / "voice.musicxml"
    choir_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1">
      <part-name>Voice</part-name>
      <midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>54</midi-program></midi-instrument>
    </score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    )
    choir_mid = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(choir_xml)))
    programs = [m.program for t in choir_mid.tracks for m in t if m.type == "program_change"]
    assert all(p == 0 for p in programs)


def test_expressive_false_falls_back_to_straight_verovio(satb_render):
    xml, exp_rendered = satb_render
    straight_rendered = engrave.engrave(xml, expressive=False)
    assert straight_rendered["pages"] and straight_rendered["timemap"]
    assert exp_rendered["durationMs"] != straight_rendered["durationMs"]

    exp_mid = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, expressive=True)))
    straight_mid = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, expressive=False)))
    exp_vels = {m.velocity for t in exp_mid.tracks[1:] for m in note_ons(t)}
    straight_vels = {m.velocity for t in straight_mid.tracks[1:] for m in note_ons(t)}
    assert len(exp_vels) > len(straight_vels), "expressive voicing shapes multiple velocity layers"


# ---------- the tempo by the speed ----------

TEMPO = """X:1
T:Tempo
M:{meter}
L:1/8
{mark}
K:C
CDE FGA | cde fga |]
"""


@pytest.mark.parametrize(
    ("meter", "mark", "beat"),
    [
        ("6/8", "Q:3/8=54", {"unit": "quarter", "dots": 1, "bpm": 54, "marked": True}),
        ("6/8", "Q:1/8=140", {"unit": "eighth", "dots": 0, "bpm": 140, "marked": True}),
        ("3/4", "Q:1/4=84", {"unit": "quarter", "dots": 0, "bpm": 84, "marked": True}),
        ("2/2", "Q:1/2=60", {"unit": "half", "dots": 0, "bpm": 60, "marked": True}),
        ("3/4", "", {"unit": "quarter", "dots": 0, "bpm": 120, "marked": False}),
        ("6/8", "", {"unit": "quarter", "dots": 1, "bpm": 80, "marked": False}),
        ("2/2", "", {"unit": "half", "dots": 0, "bpm": 60, "marked": False}),
    ],
)
def test_the_beat_is_the_one_the_score_writes(tmp_path, meter, mark, beat):
    from app import abc, analysis

    src = tmp_path / "t.abc"
    src.write_text(TEMPO.format(meter=meter, mark=mark))
    assert analysis.describe(abc.to_musicxml(src, tmp_path / "t.musicxml"))["beat"] == beat
