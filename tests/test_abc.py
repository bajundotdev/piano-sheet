"""Multi-voice ABC: regrouping, and what music21 drops that app.abc restores."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app import abc
from conftest import SAMPLES


def parts(xml: Path) -> list[ET.Element]:
    return ET.parse(xml).getroot().findall("part")


def part_names(xml: Path) -> list[str | None]:
    return [sp.findtext("part-name") for sp in ET.parse(xml).getroot().iter("score-part")]


def first_clef(part: ET.Element) -> tuple[str | None, str | None]:
    c = part.find(".//attributes/clef")
    return c.findtext("sign"), c.findtext("line")


def lyrics(part: ET.Element) -> list[tuple[str | None, str | None]]:
    return [(ly.findtext("syllabic"), ly.findtext("text")) for ly in part.iter("lyric")]


# ---------- normalize / voice_count ----------


def test_normalize_regroups_interleaved_voices_into_blocks():
    text, order = abc.normalize(
        "X:1\nK:C\n[V:RH] c d e f |\n[V:LH] C, D, E, F, |\n[V:RH] g a b c' |]\n[V:LH] G, A, B, C |]\n"
    )
    assert order == ["RH", "LH"]
    lines = text.splitlines()
    assert lines[:2] == ["X:1", "K:C"]
    assert lines[2:] == ["V:1", "c d e f |", "g a b c' |]", "V:2", "C, D, E, F, |", "G, A, B, C |]"]


def test_normalize_keeps_voice_attributes_from_the_header_field():
    text, _ = abc.normalize('X:1\nK:C\nV:A clef=alto name="Alto"\nV:B clef=bass\n[V:A] c4 |]\n[V:B] C,4 |]\n')
    assert 'V:1 clef=alto name="Alto"' in text
    assert "V:2 clef=bass" in text


def test_single_voice_text_is_returned_unchanged():
    src = "X:1\nT:Tune\nK:G\nGABc dedB |]\n"
    assert abc.normalize(src) == (src, ["1"])


@pytest.mark.parametrize(
    ("sample", "voices"),
    [("ode-to-joy.abc", 2), ("minuet-in-g.abc", 2), ("ode-to-joy-satb.abc", 6), ("jesu-joy-satb.abc", 6)],
)
def test_voice_count_of_samples(sample, voices):
    assert abc.voice_count(SAMPLES / sample) == voices


# ---------- small helpers ----------


def test_attr_reads_quoted_and_bare_values():
    attrs = 'clef=alto name="Alto (C-Clef)" sname=A.'
    assert abc._attr(attrs, "name") == "Alto (C-Clef)"
    assert abc._attr(attrs, "sname") == "A."
    assert abc._attr(attrs, "clef") == "alto"
    assert abc._attr(attrs, "nm") is None


def test_lyric_tokens_handle_hyphens_holds_skips_and_bars():
    assert abc._lyric_tokens(["Hal-le-lu-jah _ | * sing"]) == ["Hal-", "le-", "lu-", "jah", "_", "*", "sing"]
    # A spaced hyphen joins the previous syllable to the next one.
    assert abc._lyric_tokens(["glo - ry"]) == ["glo-", "ry"]


# ---------- to_musicxml ----------


def test_voice_names_are_restored(satb_xml):
    assert part_names(satb_xml)[:3] == ["Soprano", "Alto", "Piano"]


def test_clefs_are_restored(satb_xml):
    assert [first_clef(p) for p in parts(satb_xml)] == [("G", "2"), ("C", "3"), ("G", "2"), ("F", "4")]


def test_lyrics_get_syllabic_types(satb_xml):
    soprano, alto = parts(satb_xml)[:2]
    assert lyrics(soprano) == [("begin", "Hal"), ("middle", "le"), ("middle", "lu"), ("end", "jah")]
    assert lyrics(alto) == [("begin", "Glo"), ("end", "ry,"), ("single", "praise")]


def test_score_directive_becomes_bracket_and_brace(satb_xml):
    symbols = [g.findtext("group-symbol") for g in ET.parse(satb_xml).getroot().iter("part-group") if g.get("type") == "start"]
    assert sorted(symbols) == ["brace", "bracket"]


def test_tempo_mark_only_on_the_top_staff(satb_xml):
    counts = [len(p.findall(".//metronome")) for p in parts(satb_xml)]
    assert counts[0] == 1
    assert counts[1:] == [0, 0, 0]


def test_treble_and_bass_pair_is_braced_as_piano(tmp_path):
    out = abc.to_musicxml(SAMPLES / "minuet-in-g.abc", tmp_path / "m.musicxml")
    root = ET.parse(out).getroot()
    assert [g.findtext("group-symbol") for g in root.iter("part-group") if g.get("type") == "start"] == ["brace"]
    assert part_names(out)[0] == "Piano"


def test_transpose_shifts_every_pitch(tmp_path, satb_abc):
    def steps(xml):
        return [(p.findtext("step"), p.findtext("alter")) for p in ET.parse(xml).getroot().iter("pitch")]

    plain = abc.to_musicxml(satb_abc, tmp_path / "a.musicxml")
    up = abc.to_musicxml(satb_abc, tmp_path / "b.musicxml", transpose=2)
    assert steps(plain)[0] == ("E", None)
    assert steps(up)[0] in {("F", "1"), ("G", "-1")}
    assert len(steps(plain)) == len(steps(up))


def test_single_voice_abc_gets_lyrics(tmp_path):
    src = tmp_path / "one.abc"
    src.write_text("X:1\nT:One\nL:1/4\nK:C\nC D E F |]\nw: sing a-long now\n")
    out = abc.to_musicxml(src, tmp_path / "one.musicxml")
    assert lyrics(parts(out)[0]) == [("single", "sing"), ("begin", "a"), ("end", "long"), ("single", "now")]


def test_to_musicxml_does_not_probe_local_file_paths(tmp_path):
    # music21.converter.parse() treats strings matching existing files on disk as file paths;
    # abc.to_musicxml uses converter.parseData() so user text never reads local files.
    target = SAMPLES / "minuet-in-g.abc"
    assert target.is_file()
    src = tmp_path / "untrusted.abc"
    src.write_text(str(target))
    out = tmp_path / "out.musicxml"
    try:
        abc.to_musicxml(src, out)
    except Exception:
        return
    # Even if music21 parses arbitrary characters as degenerate tokens, it must NOT have loaded Minuet in G.
    root = ET.parse(out).getroot()
    assert "Minuet" not in ET.tostring(root, encoding="unicode")
    assert part_names(out) != ["Piano", None]
