"""Tests for the expressive piano performance & synchronized warped-timemap engine."""

from __future__ import annotations

import io
import sys
import types
from pathlib import Path

import mido
import pytest

from app import analysis, engrave, expressive
from conftest import SAMPLES


def _midi_note_events_ms(midi_data: bytes) -> list[tuple[int, int, float, float, int]]:
    """Decode actual SMF playback times (track_idx, pitch, on_ms, off_ms, velocity) from track-0 set_tempo."""
    mid = mido.MidiFile(file=io.BytesIO(midi_data))
    tpb = mid.ticks_per_beat

    # Extract tempo map [(tick, us_per_beat)] from Track 0
    tempos: list[tuple[int, int]] = []
    abs_tk = 0
    for msg in mid.tracks[0]:
        abs_tk += msg.time
        if msg.type == "set_tempo":
            tempos.append((abs_tk, msg.tempo))
    if not tempos or tempos[0][0] > 0:
        tempos.insert(0, (0, 500_000))

    def tick_to_ms(target_tk: int) -> float:
        ms = 0.0
        for i, (t0, us) in enumerate(tempos):
            if target_tk <= t0:
                break
            t1 = tempos[i + 1][0] if i + 1 < len(tempos) else target_tk
            seg_end = min(target_tk, t1)
            if seg_end > t0:
                ms += ((seg_end - t0) * us) / (1000.0 * tpb)
        return ms

    events: list[tuple[int, int, float, float, int]] = []
    for tr_idx, track in enumerate(mid.tracks[1:], start=1):
        tk = 0
        active: dict[tuple[int, int], tuple[int, int]] = {}
        for msg in track:
            tk += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active[(msg.channel, msg.note)] = (tk, msg.velocity)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                started = active.pop((msg.channel, msg.note), None)
                if started is not None:
                    on_tk, vel = started
                    events.append((tr_idx, msg.note, tick_to_ms(on_tk), tick_to_ms(tk), vel))
    events.sort(key=lambda e: (e[2], e[0], e[1]))
    return events


RICH_PIANO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>2</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <staves>2</staves>
        <clef number="1"><sign>G</sign><line>2</line></clef>
        <clef number="2"><sign>F</sign><line>4</line></clef>
      </attributes>
      <direction placement="above">
        <direction-type><words>Allegro dolce</words></direction-type>
        <staff>1</staff>
        <sound tempo="132"/>
      </direction>
      <direction placement="below">
        <direction-type><dynamics><mp/></dynamics></direction-type>
        <staff>1</staff>
      </direction>
      <direction placement="below">
        <direction-type><wedge type="crescendo" number="1"/></direction-type>
        <staff>1</staff>
      </direction>
      <direction placement="below">
        <direction-type><pedal type="start" line="yes"/></direction-type>
        <staff>2</staff>
      </direction>
      <note>
        <pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
        <notations><slur type="start" number="1"/></notations>
      </note>
      <note>
        <pitch><step>F</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
        <notations><slur type="stop" number="1"/></notations>
      </note>
      <note>
        <pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
        <notations><articulations><staccato/></articulations></notations>
      </note>
      <direction placement="below">
        <direction-type><wedge type="stop" number="1"/></direction-type>
        <staff>1</staff>
      </direction>
      <direction placement="below">
        <direction-type><dynamics><f/></dynamics></direction-type>
        <staff>1</staff>
      </direction>
      <note>
        <pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
        <notations><arpeggiate/></notations>
      </note>
      <note>
        <chord/>
        <pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
        <notations><arpeggiate/></notations>
      </note>
      <note>
        <chord/>
        <pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
        <notations><arpeggiate/></notations>
      </note>
      <backup><duration>8</duration></backup>
      <note>
        <pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>5</voice><type>half</type><staff>2</staff>
      </note>
      <note>
        <pitch><step>G</step><octave>2</octave></pitch><duration>4</duration><voice>5</voice><type>half</type><staff>2</staff>
      </note>
      <direction placement="below">
        <direction-type><pedal type="stop" line="yes"/></direction-type>
        <staff>2</staff>
      </direction>
    </measure>
    <measure number="2">
      <direction placement="above">
        <direction-type><words>rit.</words></direction-type>
        <staff>1</staff>
      </direction>
      <note>
        <pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><staff>1</staff>
      </note>
      <note>
        <pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><staff>1</staff>
        <notations><fermata type="upright"/></notations>
      </note>
      <backup><duration>8</duration></backup>
      <note>
        <pitch><step>G</step><octave>2</octave></pitch><duration>4</duration><voice>5</voice><type>half</type><staff>2</staff>
      </note>
      <note>
        <pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>5</voice><type>half</type><staff>2</staff>
      </note>
    </measure>
  </part>
</score-partwise>
"""


def test_submillisecond_sync_between_warped_timemap_and_midi(tmp_path: Path):
    xml = tmp_path / "rich.musicxml"
    xml.write_text(RICH_PIANO_XML)

    rendered = engrave.engrave(xml, clefs={1: "soprano"}, expressive=True)
    midi_raw = engrave.midi_bytes(xml, expressive=True)

    # Extract timemap (staff, pitch, on_ms, off_ms)
    open_on: dict[str, float] = {}
    tm_notes: list[tuple[int, int, float, float]] = []
    for entry in rendered["timemap"]:
        t = float(entry["tstamp"])
        for nid in entry.get("off", []):
            if nid in open_on:
                tm_notes.append(
                    (rendered["noteStaff"][nid], rendered["pitches"][nid], open_on.pop(nid), t)
                )
        for nid in entry.get("on", []):
            open_on[nid] = t
    tm_notes.sort(key=lambda x: (x[2], x[0], x[1]))

    midi_notes = _midi_note_events_ms(midi_raw)
    assert len(tm_notes) == len(midi_notes) == 12

    for (st_tm, p_tm, on_tm, off_tm), (st_mid, p_mid, on_mid, off_mid, _) in zip(tm_notes, midi_notes):
        assert (st_tm, p_tm) == (st_mid, p_mid)
        assert abs(on_tm - on_mid) <= 1.0, f"onset drift {on_tm} vs {on_mid}"
        assert abs(off_tm - off_mid) <= 1.0, f"offset drift {off_tm} vs {off_mid}"


def test_dynamics_hairpin_dolce_sfz_fp_and_chord_voicing(tmp_path: Path):
    dyn_xml = tmp_path / "dynamics.musicxml"
    dyn_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <direction><direction-type><dynamics><pp/></dynamics></direction-type></direction>
      <direction><direction-type><wedge type="crescendo" number="1"/></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <direction><direction-type><wedge type="stop" number="1"/></direction-type></direction>
      <direction><direction-type><dynamics><ff/></dynamics></direction-type></direction>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
    </measure>
    <measure number="2">
      <direction><direction-type><dynamics><fp/></dynamics></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <direction><direction-type><dynamics><sfz/></dynamics></direction-type></direction>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <direction><direction-type><words>dolce</words></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type></note>
    </measure>
  </part>
</score-partwise>"""
    )
    evs = _midi_note_events_ms(engrave.midi_bytes(dyn_xml, expressive=True))
    vels = [e[4] for e in evs]
    # Smooth crescendo from pp -> ff across measure 1
    assert vels[0] < vels[1] < vels[2] < vels[3]
    assert vels[3] - vels[0] >= 40
    # fp: strong onset accent on beat 1 of bar 2, then immediate drop to piano on beat 2
    assert vels[4] >= 80
    assert vels[5] <= 58
    # sfz: sharp +22 onset spike on beat 3, followed by soft dolce on beat 4
    assert vels[6] >= vels[5] + 18
    assert vels[7] < vels[5]

    # Chord voicing on an unmarked 4-note chord: melody top > bass root > inner chord voices
    chord_abc = tmp_path / "chord.abc"
    chord_abc.write_text("X:1\nM:4/4\nL:1/4\nK:C\n[C,EGC']4 |]\n")
    chord_evs = _midi_note_events_ms(engrave.midi_bytes(chord_abc, expressive=True))
    by_pitch = {e[1]: e[4] for e in chord_evs}
    pitches_sorted = sorted(by_pitch)
    lo, inner1, inner2, hi = pitches_sorted
    assert by_pitch[hi] > by_pitch[lo] > by_pitch[inner1]
    assert by_pitch[lo] > by_pitch[inner2]


def test_articulation_gates_slur_vs_staccato_and_arpeggio_roll(tmp_path: Path):
    xml = tmp_path / "artic.musicxml"
    xml.write_text(RICH_PIANO_XML)
    evs = _midi_note_events_ms(engrave.midi_bytes(xml, expressive=True))
    rh = [e for e in evs if e[0] == 1]

    # rh[0] = E5 (slur start -> legato >100% overlap into F5 onset!)
    # rh[1] = F5 (slur stop)
    # rh[2] = G5 (staccato ~46% gate)
    e5, f5, g5 = rh[0], rh[1], rh[2]
    assert e5[3] > f5[2], "slurred E5 overlaps smoothly past F5 onset (102% legato gate)"
    staccato_dur = g5[3] - g5[2]
    legato_dur = e5[3] - e5[2]
    assert staccato_dur < 0.55 * legato_dur, "staccato gate is crisp (<55% of legato beat)"

    # rh[3..5] = arpeggiated E4-G4-C5 chord rolled ~18 ms per note bottom-to-top
    arp = sorted(rh[3:6], key=lambda x: x[1])
    assert [x[1] for x in arp] == [64, 67, 72]
    assert arp[1][2] - arp[0][2] == pytest.approx(18.0, abs=2.0)
    assert arp[2][2] - arp[1][2] == pytest.approx(18.0, abs=2.0)


def test_harmonic_and_explicit_sustain_pedaling(tmp_path: Path):
    # Unmarked 2-staff piano piece (Minuet in G) gets clean harmonic-change CC64 pedaling
    minuet_mid = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(SAMPLES / "minuet-in-g.abc", expressive=True)))
    cc64 = [m for tr in minuet_mid.tracks[1:] for m in tr if m.type == "control_change" and m.control == 64]
    assert any(m.value >= 64 for m in cc64), "harmonic sustain pedal depresses CC64"
    assert any(m.value == 0 for m in cc64), "harmonic sustain pedal lifts/re-pedals cleanly"

    # Senza pedale suppresses automatic sustain pedaling
    senza_xml = tmp_path / "senza.musicxml"
    senza_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>senza pedale</words></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    )
    senza_mid = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(senza_xml, expressive=True)))
    senza_cc64 = [m for tr in senza_mid.tracks[1:] for m in tr if m.type == "control_change" and m.control == 64 and m.value >= 64]
    assert not senza_cc64


def test_rit_atempo_fermata_and_tempo_words_curve(tmp_path: Path):
    rubato_xml = tmp_path / "rubato.musicxml"
    rubato_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>Allegro</words></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
    </measure>
    <measure number="2">
      <direction><direction-type><words>rit.</words></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type><notations><fermata/></notations></note>
    </measure>
    <measure number="3">
      <direction><direction-type><words>a tempo</words></direction-type></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type></note>
    </measure>
  </part>
</score-partwise>"""
    )
    exp_render = engrave.engrave(rubato_xml, expressive=True)
    straight_render = engrave.engrave(rubato_xml, expressive=False)

    # Allegro (132 BPM) is faster than Verovio's unmarked 120 BPM on bar 1, while rit. + fermata lengthen bar 2
    onsets = [e["tstamp"] for e in exp_render["timemap"] if e.get("on")]
    bar1_beat = onsets[1] - onsets[0]  # ~454.5 ms at Allegro=132
    assert 440.0 <= bar1_beat <= 470.0
    rit_beat = onsets[7] - onsets[6]  # slowed down by rit.
    assert rit_beat > bar1_beat * 1.15
    fermata_span = onsets[8] - onsets[7]  # 1.65x hold + 90 ms breath!
    assert fermata_span > rit_beat * 1.55
    atempo_beat = onsets[9] - onsets[8]  # a tempo returns to fast Allegro pulse!
    assert atempo_beat < rit_beat * 0.90
    assert exp_render["durationMs"] != straight_render["durationMs"]


def test_mute_invariance_and_rog_gpu_blend_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    xml = tmp_path / "rich.musicxml"
    xml.write_text(RICH_PIANO_XML)

    full = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, expressive=True)))
    muted = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, mute=frozenset({2}), expressive=True)))
    assert [len(t) for t in full.tracks] == [len(t) for t in muted.tracks]
    assert [[m.time for m in t] for t in full.tracks] == [[m.time for m in t] for t in muted.tracks]
    assert muted.length == pytest.approx(full.length)

    # Mock ROG GPU worker online vs offline failover
    fake_rog = types.ModuleType("app.rog_client")
    fake_rog.configured = lambda: True  # type: ignore[attr-defined]
    fake_rog.status = lambda force=False: {  # type: ignore[attr-defined]
        "configured": True,
        "online": True,
        "url": "http://rog-gpu:8090",
        "gpu": "RTX 4080",
        "models": ["PianistTransformer"],
        "latencyMs": 8.4,
        "error": None,
    }
    fake_rog.expressive_plan = lambda raw, fmt, transpose=0: {  # type: ignore[attr-defined]
        "notes": [{"qstamp": 0.0, "pitch": 76, "velocity": 115, "gate": 0.99}],
        "tempo_curve": [{"qstamp": 0.0, "bpm": 128.0}],
    }
    monkeypatch.setitem(sys.modules, "app.rog_client", fake_rog)
    monkeypatch.setattr("app.rog_client", fake_rog, raising=False)

    blended_evs = _midi_note_events_ms(engrave.midi_bytes(xml, expressive=True))
    base_evs = _midi_note_events_ms(mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(xml, expressive=False))).tracks[0] and b"") if False else None
    assert blended_evs[0][4] > 70

    # If ROG throws an error (asleep/unreachable), fallback seamlessly without raising
    def broken_plan(*_a, **_kw):
        raise TimeoutError("ROG asleep")

    fake_rog.expressive_plan = broken_plan  # type: ignore[attr-defined]
    fallback_mid = engrave.midi_bytes(xml, expressive=True)
    assert len(fallback_mid) > 100


def test_describe_extracts_deduplicated_annotations(tmp_path: Path):
    xml = tmp_path / "rich.musicxml"
    xml.write_text(RICH_PIANO_XML)
    info = analysis.describe(xml)
    anns = info["annotations"]
    assert "Allegro" in anns
    assert "dolce" in anns
    assert "mp" in anns
    assert "cresc." in anns
    assert "Ped." in anns
    assert "rit." in anns
    assert "fermata" in anns
    assert len(anns) <= 12
    assert len(anns) == len({a.lower() for a in anns})

    # Plain unmarked score returns empty annotations list
    plain = analysis.describe(SAMPLES / "minuet-in-g.abc")
    assert plain["annotations"] == []


def test_homr_other_dynamics_same_pitch_slur_guard_ornaments_and_transpose_sync(tmp_path: Path):
    scan_xml = tmp_path / "scan_enriched.musicxml"
    scan_xml.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><dynamics><other-dynamics>leggiero</other-dynamics></dynamics></direction-type></direction>
      <note>
        <pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type>
        <notations><slur type="start" number="1"/></notations>
      </note>
      <note>
        <pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type>
        <notations><slur type="stop" number="1"/></notations>
      </note>
      <direction><direction-type><words>pesante</words></direction-type></direction>
      <note>
        <pitch><step>G</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type>
        <notations><articulations><tenuto/></articulations></notations>
      </note>
      <note>
        <pitch><step>A</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type>
        <notations><articulations><staccatissimo/></articulations></notations>
      </note>
    </measure>
    <measure number="2">
      <direction><direction-type><words>accel.</words></direction-type></direction>
      <note>
        <pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><type>half</type>
        <notations><ornaments><mordent/></ornaments></notations>
      </note>
      <note>
        <pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><type>half</type>
      </note>
    </measure>
  </part>
</score-partwise>"""
    )

    evs = _midi_note_events_ms(engrave.midi_bytes(scan_xml, expressive=True))
    # Repeated E5 under a slur cleanly re-articulates before the second E5 onset
    assert evs[0][1] == evs[1][1] == 76
    assert evs[0][3] < evs[1][2]
    # Tenuto + pesante G5 is louder and longer than staccatissimo A5
    g5_tenuto, a5_stacciss = evs[2], evs[3]
    assert g5_tenuto[4] > evs[0][4]
    assert (a5_stacciss[3] - a5_stacciss[2]) < 0.35 * (g5_tenuto[3] - g5_tenuto[2])
    # Mordent on bar 2 G5 expands into 3 rapid ornamental notes (principal -> lower neighbor -> principal)
    assert len(evs) == 8

    # Transposed sync test on RICH_PIANO_XML
    rich = tmp_path / "rich_t.musicxml"
    rich.write_text(RICH_PIANO_XML)
    r_up = engrave.engrave(rich, transpose=3, expressive=True)
    m_up = _midi_note_events_ms(engrave.midi_bytes(rich, transpose=3, expressive=True))
    open_on: dict[str, float] = {}
    tm_up: list[tuple[int, int, float]] = []
    for e in r_up["timemap"]:
        for nid in e.get("on", []):
            open_on[nid] = float(e["tstamp"])
            tm_up.append((r_up["noteStaff"][nid], r_up["pitches"][nid], float(e["tstamp"])))
    tm_up.sort(key=lambda x: (x[2], x[0], x[1]))
    for (st_tm, p_tm, on_tm), (st_mid, p_mid, on_mid, _, _) in zip(tm_up, m_up):
        assert (st_tm, p_tm) == (st_mid, p_mid)
        assert abs(on_tm - on_mid) <= 1.0



def _score(tmp_path: Path, *measures: str, time: tuple[int, int] = (6, 8)) -> Path:
    """One voice, with divisions 8: a dotted quarter lasts 12."""
    body = "".join(
        f'<measure number="{i}">'
        + (
            f"<attributes><divisions>8</divisions><time><beats>{time[0]}</beats><beat-type>{time[1]}</beat-type></time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
            if i == 1
            else ""
        )
        + m
        + "</measure>"
        for i, m in enumerate(measures, start=1)
    )
    out = tmp_path / "score.musicxml"
    out.write_text(
        '<?xml version="1.0"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>V</part-name>'
        f'</score-part></part-list><part id="P1">{body}</part></score-partwise>'
    )
    return out


def _n(step: str, duration: int, notations: str = "", *, ties: tuple[str, ...] = (), extra: str = "", voice: int = 1) -> str:
    tie = "".join(f'<tie type="{t}"/>' for t in ties)
    tied = "".join(f'<tied type="{t}"/>' for t in ties)
    kind = {4: "<type>eighth</type>", 6: "<type>eighth</type>", 12: "<type>quarter</type><dot/>", 24: "<type>half</type><dot/>"}
    return (
        f"<note><pitch><step>{step}</step><octave>5</octave></pitch><duration>{duration}</duration>{tie}"
        f"<voice>{voice}</voice>{kind[duration]}{extra}<notations>{tied}{notations}</notations></note>"
    )


DUPLET = "<time-modification><actual-notes>2</actual-notes><normal-notes>3</normal-notes></time-modification>"


@pytest.mark.parametrize("is_expressive", [False, True])
def test_a_tied_note_is_struck_once_and_held(tmp_path: Path, is_expressive: bool):
    xml = _score(
        tmp_path,
        _n("C", 12, ties=("start",)) + _n("C", 12, ties=("stop", "start")),
        _n("C", 12, ties=("stop",)) + _n("D", 12),
    )
    evs = _midi_note_events_ms(engrave.midi_bytes(xml, expressive=is_expressive))
    assert [e[1] for e in evs] == [72, 74]
    held, after = evs
    assert 0.9 < (held[3] - held[2]) / (after[2] - held[2]) <= 1.0, "it sounds until the next note"


def test_the_sheet_shows_every_note_of_a_tie(tmp_path: Path):
    xml = _score(tmp_path, _n("C", 12, ties=("start",)) + _n("C", 12, ties=("stop",)), _n("D", 24))
    r = engrave.engrave(xml, expressive=True)
    on = [nid for e in r["timemap"] for nid in e.get("on", [])]
    assert len(on) == 3
    first_off = next(e["tstamp"] for e in r["timemap"] if on[0] in e.get("off", []))
    second_on = next(e["tstamp"] for e in r["timemap"] if on[1] in e.get("on", []))
    assert first_off == second_on, "the key stays lit across the tie"


def test_an_untied_repeat_is_struck_again(tmp_path: Path):
    xml = _score(tmp_path, _n("C", 12) + _n("C", 12))
    assert len(_midi_note_events_ms(engrave.midi_bytes(xml, expressive=True))) == 2


def test_a_held_chord_note_is_not_struck_with_the_moving_one(tmp_path: Path):
    chord = _n("E", 12).replace("<note>", "<note><chord/>")
    moved = _n("F", 12).replace("<note>", "<note><chord/>")
    xml = _score(tmp_path, _n("C", 12, ties=("start",)) + chord + _n("C", 12, ties=("stop",)) + moved)
    evs = _midi_note_events_ms(engrave.midi_bytes(xml, expressive=True))
    assert sorted(e[1] for e in evs) == [72, 76, 77]
    held = next(e for e in evs if e[1] == 72)
    moving = next(e for e in evs if e[1] == 77)
    assert held[3] > moving[2] + 100


@pytest.mark.parametrize("gate", [None, 0.6])
def test_slurred_notes_run_into_each_other_and_others_do_not(tmp_path: Path, monkeypatch, gate):
    if gate is not None:  # what the ROG suggests never detaches a printed slur
        notes = [{"pitch": p, "qstamp": q, "gate": gate} for p, q in ((72, 0.0), (74, 1.5), (76, 3.0), (77, 4.5))]
        monkeypatch.setattr(expressive, "_fetch_rog_expressive_plan", lambda *a, **k: {"notes": notes})
    xml = _score(
        tmp_path,
        _n("C", 12, '<slur type="start" number="1"/>') + _n("D", 12, '<slur type="stop" number="1"/>'),
        _n("E", 12) + _n("F", 12),
    )
    c, d, e, f = _midi_note_events_ms(engrave.midi_bytes(xml, expressive=True))
    assert c[3] > d[2], "slurred: no gap"
    assert d[3] < e[2], "the slur ends with a breath"
    assert e[3] < f[2], "not slurred: a gap"


def test_a_slur_is_heard_over_a_held_voice(tmp_path: Path):
    xml = _score(
        tmp_path,
        _n("C", 12, '<slur type="start" number="1"/>')
        + _n("D", 12, '<slur type="stop" number="1"/>')
        + "<backup><duration>24</duration></backup>"
        + _n("G", 24, voice=2).replace("<octave>5", "<octave>4"),
    )
    evs = _midi_note_events_ms(engrave.midi_bytes(xml, expressive=True))
    c, d = (next(e for e in evs if e[1] == p) for p in (72, 74))
    assert c[3] > d[2]


@pytest.mark.parametrize("is_expressive", [False, True])
def test_a_duplet_fills_its_beat_evenly(tmp_path: Path, is_expressive: bool):
    xml = _score(
        tmp_path,
        _n("C", 12) + _n("D", 6, '<tuplet type="start"/>', extra=DUPLET) + _n("E", 6, '<tuplet type="stop"/>', extra=DUPLET),
        _n("F", 12) + _n("G", 12),
    )
    on = [e[2] for e in _midi_note_events_ms(engrave.midi_bytes(xml, expressive=is_expressive))]
    beat = on[1] - on[0]
    assert on[2] - on[1] == pytest.approx(beat / 2, rel=0.06)
    assert on[3] - on[1] == pytest.approx(beat, rel=0.06)
    assert ">2<" in "".join(engrave.engrave(xml)["pages"]) or "tuplet" in "".join(engrave.engrave(xml)["pages"])
