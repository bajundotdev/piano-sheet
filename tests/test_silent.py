"""Parts that aren't printed on a line follow the meter and key of those that are."""

import xml.etree.ElementTree as ET

import pytest

from app import barcheck, edit, engrave, silent

TYPE = {4: "<type>whole</type>", 2: "<type>half</type>", 3: "<type>half</type><dot/>", 1.5: "<type>quarter</type><dot/>"}
Q = {(2, 2): 4, (1, 2): 2, (6, 8): 3, (4, 4): 4, (3, 8): 1.5}


def bar(number, notes=None, time=None, key=None, length=4.0, symbol=""):
    attributes = ""
    if key is not None:
        attributes += f"<key><fifths>{key}</fifths></key>"
    if time:
        attributes += f"<time{symbol}><beats>{time[0]}</beats><beat-type>{time[1]}</beat-type></time>"
    attributes = f"<attributes>{'<divisions>2</divisions>' if number == 1 else ''}{attributes}</attributes>" if attributes or number == 1 else ""
    duration = int(length * 2)
    if notes is None:
        inside = f'<note><rest measure="yes"/><duration>{duration}</duration><voice>1</voice><staff>1</staff></note>'
    else:
        inside = f"<note><pitch><step>{notes}</step><octave>4</octave></pitch><duration>{duration}</duration><voice>1</voice>{TYPE[length]}</note>"
    return f'<measure number="{number}">{attributes}{inside}</measure>'


def score(*parts):
    names = "".join(f'<score-part id="P{i}"><part-name>V</part-name></score-part>' for i in range(1, len(parts) + 1))
    body = "".join(f'<part id="P{i}">{"".join(p)}</part>' for i, p in enumerate(parts, 1))
    return ET.fromstring(f'<score-partwise version="4.0"><part-list>{names}</part-list>{body}</score-partwise>', edit.parse())


def sung(meters, keys=None):
    out, before, key = [], None, None
    for i, m in enumerate(meters, 1):
        k = keys[i - 1] if keys else 0
        out.append(bar(i, "C", m if m != before else None, k if k != key else None, Q[m], ' symbol="cut"' if m == (2, 2) else ""))
        before, key = m, k
    return out


METERS = [(2, 2), (1, 2), (2, 2), (1, 2), (6, 8)]


def stale():
    """As homr reads it: the meter at the start of a line only."""
    return [bar(1, "E", (2, 2), 0, symbol=' symbol="cut"'), bar(2), bar(3), bar(4, None, (1, 2), None, 2), bar(5, None, None, None, 2)]


def meters(root, part=0):
    p = root.findall("part")[part]
    return [edit.meter_at(p, i) for i in range(len(p.findall("measure")))]


def keys(root, part=0):
    p = root.findall("part")[part]
    return [edit.fifths_at(p, i) for i in range(len(p.findall("measure")))]


def lengths(root, part=0):
    p = root.findall("part")[part]
    ms = p.findall("measure")
    return [max(e.end for e in edit.read_bar_safely(m).events) / edit.divisions_at(p, i) for i, m in enumerate(ms)]


def test_silent_bars_follow_the_meter_of_the_others(tmp_path):
    root = score(stale(), sung(METERS), sung(METERS))
    assert silent.follow(root) == 2
    assert meters(root) == METERS and lengths(root) == [4, 2, 4, 2, 3]
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(root))
    starts = [e["qstamp"] for e in engrave.engrave(path, expressive=False)["timemap"] if e.get("measureOn")]
    assert starts == pytest.approx([0, 4, 6, 10, 12])
    assert silent.follow(root) == 0, "nothing is left to do"


def test_the_sign_is_the_one_that_is_printed():
    root = score(stale(), sung(METERS), sung(METERS))
    silent.follow(root)
    assert [t.get("symbol") for t in root.find("part").iter("time")] == ["cut", None, "cut", None, None]


def test_a_bar_with_notes_is_left_alone():
    odd = stale()
    odd[1] = bar(2, "G")
    root = score(odd, sung(METERS), sung(METERS))
    silent.follow(root)
    assert meters(root)[1] == (2, 2) and lengths(root)[1] == 4


def test_a_finer_length_than_the_part_has():
    m = [(2, 2), (3, 8)]
    root = score([bar(1, "E", (2, 2), 0), bar(2)], sung(m), sung(m))
    for element in root.find("part").iter("divisions"):
        element.text = "1"
    for element in root.find("part").iter("duration"):
        element.text = str(int(element.text) // 2)
    silent.follow(root)
    assert lengths(root) == [4, 1.5]


def test_a_key_change_comes_when_the_others_have_it():
    ks = [1, 1, -4, -4, -4]
    late = [bar(1, "E", (4, 4), 1), bar(2), bar(3), bar(4, None, None, -4), bar(5, "F")]
    root = score(late, sung([(4, 4)] * 5, ks), sung([(4, 4)] * 5, ks))
    assert silent.follow(root) == 1
    assert keys(root) == ks


def test_a_part_in_another_key_keeps_it():
    other = [bar(1, "E", (4, 4), 3), bar(2), bar(3, "F")]
    root = score(other, sung([(4, 4)] * 3), sung([(4, 4)] * 3))
    assert silent.follow(root) == 0 and keys(root) == [3, 3, 3]


def test_where_the_others_dont_agree_nothing_changes():
    root = score([bar(1), bar(2)], sung([(4, 4), (6, 8)]), sung([(4, 4), (2, 2)]))
    before = meters(root)
    silent.follow(root)
    assert meters(root) == before


def test_one_part_alone():
    assert silent.follow(score(stale())) == 0


def test_bars_where_parts_disagree_are_listed(tmp_path):
    odd = stale()
    odd[1] = bar(2, "G")
    path = tmp_path / "s.musicxml"
    path.write_bytes(ET.tostring(score(odd, sung(METERS), sung(METERS))))
    found = {b["bar"]: b["parts"] for b in barcheck.wrong_bars(path)}
    assert found["2"] == [{"part": 1, "got": "4/4", "want": "1/2"}] or found["2"] == [{"part": 1, "got": "2/2", "want": "1/2"}]
    clean = score(sung(METERS), sung(METERS))
    path.write_bytes(ET.tostring(clean))
    assert barcheck.wrong_bars(path) == []
