"""Notes held into the next one: by a tie, or by a slur over the same pitch."""

from app import engrave, holds

HEAD = '<mei xmlns="http://www.music-encoding.org/ns/mei"><music><body><mdiv><score><section>'
TAIL = "</section></score></mdiv></body></music></mei>"


def mei(*bars: str) -> str:
    return HEAD + "".join(f'<measure n="{i}">{b}</measure>' for i, b in enumerate(bars, 1)) + TAIL


def note(i: str, pname: str, oct_: int = 4, **attrs: str) -> str:
    extra = "".join(f' {k.replace("_", ".")}="{v}"' for k, v in attrs.items())
    return f'<note xml:id="{i}" pname="{pname}" oct="{oct_}" dur="4"{extra}/>'


def layer(*notes: str) -> str:
    return '<staff n="1"><layer n="1">' + "".join(notes) + "</layer></staff>"


def test_a_tie_across_the_barline_joins_two_notes():
    m = mei(layer(note("a", "c"), note("b", "d")) + '<tie startid="#b" endid="#c"/>', layer(note("c", "d"), note("d", "e")))
    assert holds.joins(m) == {"b": "c"}


def test_ties_written_on_the_notes_are_followed_to_the_same_pitch():
    m = mei(layer(note("a", "c", tie="i"), note("b", "c", tie="m")), layer(note("c", "c", tie="t"), note("d", "c")))
    assert holds.joins(m) == {"a": "b", "b": "c"}


def test_a_slur_joins_only_notes_of_the_same_pitch_side_by_side():
    m = mei(
        layer(note("a", "e"), note("b", "e"), note("c", "f"), note("d", "f", accid="s"))
        + '<slur startid="#a" endid="#d"/>',
    )
    assert holds.joins(m) == {"a": "b"}


def test_a_slur_over_a_chord_joins_the_note_it_shares():
    chord = '<chord xml:id="ch" dur="4">' + note("x", "c") + note("y", "e") + "</chord>"
    m = mei(layer(note("a", "e"), chord) + '<slur startid="#a" endid="#ch"/>')
    assert holds.joins(m) == {"a": "y"}
    m = mei(layer(note("a", "e"), chord) + '<slur startid="#a" endid="#y"/>')
    assert holds.joins(m) == {"a": "y"}


def test_a_rest_or_grace_note_between_isnt_held_through():
    m = mei(layer(note("a", "e"), '<rest dur="4"/>', note("b", "e")) + '<slur startid="#a" endid="#b"/>')
    assert holds.joins(m) == {}


def test_the_pitches_verovio_heard_win_over_the_spelling():
    m = mei(layer(note("a", "f"), note("b", "f")) + '<slur startid="#a" endid="#b"/>')
    assert holds.joins(m, {"a": 66, "b": 65}) == {}


def test_engrave_names_the_joins(tmp_path):
    abc = tmp_path / "t.abc"
    abc.write_text("X:1\nM:4/4\nL:1/4\nK:C\nC2 D2-|D2 (EE)|(FG) A2|\n")
    r = engrave.engrave(abc, expressive=False)
    first = [e["on"][0] for e in r["timemap"] if e.get("on")]
    pitch = [r["pitches"][i] for i in first]
    # Tied D, slurred E E, slurred F G: only the same pitches are joined
    assert len(pitch) == 8 and pitch[1] == pitch[2] and pitch[3] == pitch[4] and pitch[5] != pitch[6]
    assert r["joins"] == {first[1]: first[2], first[3]: first[4]}
