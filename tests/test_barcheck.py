"""Bars of a scan that don't add up to their time signature."""

from pathlib import Path

from app import barcheck


def _score(tmp_path: Path, *parts: list[str], time: str = "12/8") -> Path:
    beats, beat_type = time.split("/")
    attributes = (
        f"<attributes><divisions>2</divisions><time><beats>{beats}</beats><beat-type>{beat_type}</beat-type></time></attributes>"
    )
    xml = "<score-partwise>"
    for n, measures in enumerate(parts, start=1):
        xml += f'<part id="P{n}">'
        for i, m in enumerate(measures, start=1):
            xml += f'<measure number="{i}">{attributes if i == 1 else ""}{m}</measure>'
        xml += "</part>"
    out = tmp_path / "scan.musicxml"
    out.write_text(xml + "</score-partwise>")
    return out


def _n(eighths: int, extra: str = "") -> str:
    return f"<note>{extra}<pitch><step>C</step><octave>4</octave></pitch><duration>{eighths}</duration></note>"


FULL = _n(6) + _n(6)
REPEAT = '<barline location="right"><repeat direction="backward"/></barline>'


def test_short_and_long_bars_are_found_with_their_part(tmp_path):
    path = _score(tmp_path, [FULL, _n(11), FULL], [FULL, FULL, FULL + _n(1)])
    assert barcheck.wrong_bars(path) == [
        {"index": 1, "bar": "2", "parts": [{"part": 1, "got": "11/8", "want": "12/8"}]},
        {"index": 2, "bar": "3", "parts": [{"part": 2, "got": "13/8", "want": "12/8"}]},
    ]


def test_chords_grace_notes_and_voices_are_not_added_up(tmp_path):
    bar = _n(12) + _n(12, "<chord/>") + "<note><grace/></note>" + "<backup><duration>12</duration></backup>" + FULL
    assert barcheck.wrong_bars(_score(tmp_path, [bar, bar])) == []


def test_a_pickup_and_the_bars_that_make_up_for_it(tmp_path):
    assert barcheck.wrong_bars(_score(tmp_path, [_n(1), FULL, _n(11) + REPEAT, FULL, _n(11)])) == []
    found = barcheck.wrong_bars(_score(tmp_path, [_n(1), _n(11), FULL, _n(10)]))
    assert [b["bar"] for b in found] == ["2", "4"], "not in the middle, and not by another amount"


def test_the_meter_can_change(tmp_path):
    change = "<attributes><time><beats>6</beats><beat-type>8</beat-type></time></attributes>"
    path = _score(tmp_path, [FULL, change + _n(6), _n(6), FULL])
    assert [b["bar"] for b in barcheck.wrong_bars(path)] == ["4"]


def test_fractions_of_a_beat(tmp_path):
    path = _score(tmp_path, [_n(8), _n(7)], time="4/4")  # an eighth short
    assert barcheck.wrong_bars(path)[0]["parts"] == [{"part": 1, "got": "3.5/4", "want": "4/4"}]


def test_bars_without_notes_or_meter_are_left_alone(tmp_path):
    assert barcheck.wrong_bars(_score(tmp_path, [FULL, ""])) == []
    path = tmp_path / "x.musicxml"
    path.write_text(f'<score-partwise><part id="P1"><measure number="1">{FULL}</measure></part></score-partwise>')
    assert barcheck.wrong_bars(path) == []
