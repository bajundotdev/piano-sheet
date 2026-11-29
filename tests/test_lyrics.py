"""Lyrics: found on the page, matched to noteheads and written as MusicXML."""

import xml.etree.ElementTree as ET

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from app import annotate, lyrics  # noqa: E402
from app.lyrics import Column, Staff, Syllable, Word  # noqa: E402

U = 20


def _page(height: int = 900, width: int = 1600):
    return np.full((height, width), 255, np.uint8)


def _staff(page, top: int) -> None:
    for k in range(5):
        cv2.line(page, (100, top + k * U), (1500, top + k * U), 0, 2)


def _head(page, x: int, y: int, hollow: bool = False) -> None:
    cv2.ellipse(page, (x, y), (13, 9), -20, 0, 360, 0, 4 if hollow else -1)
    cv2.line(page, (x + 12, y - 3), (x + 12, y - 65), 0, 3)


def _note(x, y, duration=2, *, tie="", voice=1, chord=False, staff=1):
    ties = f'<tie type="{tie}"/>' if tie else ""
    return (
        f"<note>{'<chord/>' if chord else ''}<pitch><step>C</step><octave>5</octave></pitch><duration>{duration}</duration>"
        f"{ties}<voice>{voice}</voice><staff>{staff}</staff><!-- imgpos: {x}, {y} --></note>"
    )


def _root(*parts):
    """Parts are lists of bars, bars are the XML of their notes."""
    xml = "<score-partwise>"
    for n, bars in enumerate(parts, start=1):
        xml += f'<part id="P{n}">' + "".join(f'<measure number="{i}">{b}</measure>' for i, b in enumerate(bars, 1)) + "</part>"
    return ET.fromstring(xml + "</score-partwise>", ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))


def _words(text: str, places, y: int = 330, size: int = 28):
    return [Word(t, x - 7 * len(t), x + 7 * len(t), y - size, y) for t, x in zip(text.split(), places)]


def _sung(root, part: int = 0):
    found = []
    for note in root.findall("part")[part].iter("note"):
        for lyric in note.findall("lyric"):
            found.append((lyric.findtext("syllabic"), lyric.findtext("text")))
    return found


def _four_notes(tie_last: bool = False):
    page = _page()
    _staff(page, 150)
    xs = [300, 500, 900, 1200]
    for x in xs:
        _head(page, x, 190)
    cv2.line(page, (700, 150), (700, 230), 0, 3)
    for x in (100, 1500):
        cv2.line(page, (x, 150), (x, 230), 0, 3)
    # homr's own positions are off by a lot: only the bar and the order count
    root = _root(
        [_note(360, 190) + _note(420, 185), _note(760, 190) + _note(1100, 190, tie="stop" if tie_last else "")]
    )
    return page, root, xs


def test_syllables_go_under_their_noteheads_and_hyphens_join_them():
    page, root, xs = _four_notes()
    words = _words("Hal - le lu", [300, 400, 500, 900]) + _words("sing", [1200])
    assert lyrics.add_lyrics(root, [page], [words]) == {"placed": 4, "missed": 0}
    assert _sung(root) == [("begin", "Hal"), ("end", "le"), ("single", "lu"), ("single", "sing")]
    note = root.find("part/measure/note")
    assert [c.tag for c in note if c.tag is not ET.Comment][-1] == "lyric"


def test_hollow_noteheads_and_stacked_chords_are_found():
    page = _page()
    _staff(page, 150)
    for x, y, hollow in ((300, 190, True), (500, 200, True), (700, 180, False), (700, 220, False), (900, 240, True)):
        _head(page, x, y, hollow)
    staff = lyrics.find_staves(page)[0]
    assert (round(staff.top), round(staff.bottom), round(staff.unit)) == (150, 230, 20)
    found = lyrics.find_noteheads(page, staff, 70, 310)
    assert [round(x / 100) for x in found] == [3, 5, 7, 9]


def test_a_held_note_gets_no_syllable_unless_one_stands_there():
    page, root, xs = _four_notes(tie_last=True)
    lyrics.add_lyrics(root, [page], [_words("a b c", xs[:3])])
    assert [t for _, t in _sung(root)] == ["a", "b", "c"]
    page, root, xs = _four_notes(tie_last=True)
    lyrics.add_lyrics(root, [page], [_words("ni - ght", [900, 1050, 1200])])
    assert _sung(root) == [("begin", "ni"), ("end", "ght")]


def test_a_melisma_leaves_the_notes_it_covers_empty():
    page, root, xs = _four_notes()
    words = _words("Ah", [300]) + [Word("_", 330, 900, 322, 325)] + _words("men", [1200])
    lyrics.add_lyrics(root, [page], [words])
    assert _sung(root) == [("single", "Ah"), ("single", "men")]
    assert root.find(".//lyric/extend") is not None


def test_two_verses():
    page, root, xs = _four_notes()
    words = _words("one two three four", xs) + _words("eins zwei drei vier", xs, y=375)
    lyrics.add_lyrics(root, [page], [words])
    first = root.find("part/measure/note")
    assert [(x.get("number"), x.findtext("text")) for x in first.findall("lyric")] == [("1", "one"), ("2", "eins")]


@pytest.mark.parametrize("text", ["mf", "rit.", "Gm7 C/E Dm N.C.", "unis. cresc.", "12"])
def test_directions_and_chords_are_not_sung(text):
    page, root, xs = _four_notes()
    lyrics.add_lyrics(root, [page], [_words(text, xs)])
    assert _sung(root) == []


def test_a_direction_among_the_words_is_left_out():
    found = lyrics.syllables(_words("Come mf let 2. us", [100, 200, 300, 400, 500]))
    assert [s.text for s in found] == ["Come", "let", "us"]


def test_hyphens_inside_a_word_from_ocr():
    found = lyrics.syllables([Word("gath-er", 100, 170, 0, 20), Word("a-round_", 200, 280, 0, 20)])
    assert [(s.text, s.hyphen, s.extend) for s in found] == [
        ("gath", True, False),
        ("er", False, False),
        ("a", True, False),
        ("round", False, True),
    ]
    assert found[0].x < found[1].x < found[2].x


def test_a_voice_that_rests_at_the_start_of_the_system():
    page = _page()
    _staff(page, 150)
    _staff(page, 500)
    for x in (100, 700, 1500):
        for y in (150, 500):
            cv2.line(page, (x, y), (x, y + 80), 0, 3)
    for x in (300, 900):
        _head(page, x, 190)
    for x in (900, 1200):
        _head(page, x, 540)
    root = _root(
        [_note(310, 190, 4), _note(910, 190, 4)],
        ["<note><rest/><duration>4</duration></note>", _note(800, 540) + _note(1000, 540)],
    )
    assert lyrics.add_lyrics(root, [page], [_words("here now", [900, 1200], y=680)])["missed"] == 0
    assert [t for _, t in _sung(root, 1)] == ["here", "now"]


def test_words_between_two_voices_that_only_the_lower_one_sings():
    page = _page()
    _staff(page, 150)
    _staff(page, 500)
    _head(page, 300, 190)
    for x in (900, 1200):
        _head(page, x, 540)
    root = _root([_note(310, 190, 4)], [_note(900, 540) + _note(1190, 540)])
    lyrics.add_lyrics(root, [page], [_words("Glo only men", [300, 900, 1200], y=300)])
    assert [t for _, t in _sung(root, 0)] == ["Glo"]
    assert [t for _, t in _sung(root, 1)] == ["only", "men"]
    assert root.findall("part")[1].find(".//lyric").get("placement") == "above"


def test_a_word_goes_on_into_the_next_system():
    page = _page(1200)
    for top in (150, 600):
        _staff(page, top)
        _head(page, 400, top + 40)
        _head(page, 1200, top + 40)
    root = _root([_note(400, 190) + _note(1200, 190), _note(400, 640) + _note(1200, 640)])
    words = _words("Ho sau -", [400, 1200, 1350]) + _words("na now", [400, 1200], y=780)
    lyrics.add_lyrics(root, [page], [words])
    assert _sung(root) == [("single", "Ho"), ("begin", "sau"), ("end", "na"), ("single", "now")]


def test_the_piano_has_no_lyrics():
    page = _page()
    _staff(page, 150)
    _staff(page, 400)
    _head(page, 300, 190)
    _head(page, 300, 440)
    root = _root([_note(300, 190) + _note(300, 440, staff=2)])
    lyrics.add_lyrics(root, [page], [_words("not sung", [300, 500], y=300)])
    assert _sung(root) == []


def test_pages_are_told_apart():
    pages = []
    for _ in range(2):
        page = _page()
        _staff(page, 150)
        _head(page, 400, 190)
        _head(page, 900, 190)
        pages.append(page)
    bar = _note(400, 190) + _note(900, 190)
    root = _root(["<!-- page: 0 -->" + bar, "<!-- page: 1 -->" + bar])
    lyrics.add_lyrics(root, pages, [_words("one two", [400, 900]), _words("three four", [400, 900])])
    assert [t for _, t in _sung(root)] == ["one", "two", "three", "four"]


def test_without_positions_or_staves_nothing_is_written():
    page, root, xs = _four_notes()
    plain = ET.fromstring(ET.tostring(root))  # without the comments
    assert lyrics.add_lyrics(plain, [page], [_words("a b", xs[:2])]) == {"placed": 0, "missed": 0}
    assert lyrics.add_lyrics(root, [_page()], [_words("a b", xs[:2])]) == {"placed": 0, "missed": 0}


class _Ocr:
    def __init__(self, words):
        self.words = words

    def __call__(self, image, return_word_box):
        assert return_word_box
        words, self.words = self.words.pop(0) if self.words else [], self.words
        line = tuple((t, 0.99, [[x1, 30], [x2, 30], [x2, 55], [x1, 55]]) for t, x1, x2 in words)
        return type("Out", (), {"boxes": [1] if line else None, "word_results": [line] if line else ("", 1.0, None)})()


def test_ocr_words_hyphens_and_nothing_found():
    page, root, xs = _four_notes()
    top = int(230 + 0.4 * U)
    left = 100 - 2 * U
    cv2.rectangle(page, (395, top + 42), (410, top + 45), 0, -1)  # a printed hyphen OCR didn't read
    ocr = _Ocr([[], [("glo", 280 - left, 320 - left), ("ry", 480 - left, 520 - left)]])  # above and below the staff
    lyrics.add_lyrics(root, [page], [[]], ocr)
    assert _sung(root) == [("begin", "glo"), ("end", "ry")]
    page, root, xs = _four_notes()
    assert lyrics.add_lyrics(root, [page], [], _Ocr([])) == {"placed": 0, "missed": 0}


def test_aligning_skips_what_fits_nowhere():
    columns = [Column(0, i, [], None, False, x) for i, x in enumerate((100.0, 200.0, 300.0))]
    found = [Syllable("a", 95, 105), Syllable("far", 900, 940)]
    assert [(s.text, c.x) for s, c in lyrics.place_syllables(found, columns, 10)] == [("a", 100.0)]


def test_a_failure_keeps_the_notes(tmp_path, monkeypatch, caplog):
    def broken(*_):
        raise RuntimeError("no")

    monkeypatch.setattr(annotate.lyrics, "add_lyrics", broken)
    monkeypatch.setattr(annotate, "_get_ocr_engine", lambda: None)
    assert annotate._add_lyrics(tmp_path / "x.png", _root([_note(1, 1)]), []) == {"placed": 0, "missed": 0}


def test_staves_must_be_evenly_spaced():
    page = _page()
    for y in (100, 120, 150, 160, 180):
        cv2.line(page, (100, y), (1500, y), 0, 2)
    assert lyrics.find_staves(page) == []
    assert Staff(0, 80, 20, 0, 100).center == 40


def test_systems_of_an_introduction_only_one_part_plays():
    rest = "<note><rest/><duration>4</duration></note>"
    piano = [_note(300, 100), _note(900, 100), _note(300, 500), _note(900, 500)]
    assert lyrics._system_starts(_root([rest] * 4, [rest] * 4, piano)) == [0, 2]
    # A voice which enters with the new system
    assert lyrics._system_starts(_root([rest, rest, _note(400, 500), _note(900, 500)], piano)) == [0, 2]
    # Where others play on, one part alone doesn't make a system
    steady = [_note(x, 100) for x in (300, 600, 900, 1200)]
    odd = [_note(x, 100) for x in (300, 600, 200, 1200)]
    assert lyrics._system_starts(_root(steady, steady, odd)) == [0]
