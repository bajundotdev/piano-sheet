"""bench/r1/measure.py scoring any set (R1 or H1), and the staves found on handwritten pages.
Needs homr's scoring (editdistance), so run with the homr fork's Python:
    ../homr/.venv/bin/python -m pytest tests/test_bench_measure.py
"""

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO.parent / "homr"))
# homr's scoring lives in its checkout (validation/), not in the installed package, so the test
# image skips this file.
pytest.importorskip("validation.ned_score", reason="needs a homr checkout beside this repo (validation/ and editdistance)")
sys.path.insert(0, str(REPO / "bench" / "r1"))

import measure  # noqa: E402

NOTE = "<note><pitch><step>{}</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>"


def _answer(path: Path) -> Path:
    bar = "".join(NOTE.format(step) for step in "CDEF")
    attributes = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>"
    path.write_text(
        '<?xml version="1.0"?><score-partwise version="4.0"><part-list><score-part id="P1">'
        '<part-name>Voice</part-name></score-part></part-list><part id="P1">'
        f'<measure number="1">{attributes}{bar}</measure><measure number="2">{bar}</measure></part></score-partwise>',
        encoding="utf-8",
    )
    return path


def _page(pages: Path, name: str, source: dict | None = None) -> Path:
    folder = pages / name
    folder.mkdir(parents=True)
    _answer(folder / "answer.musicxml")
    if source is not None:
        (folder / "source.json").write_text(json.dumps(source), encoding="utf-8")
    return folder


def _run(tmp_path: Path, names: list[str]) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    (run / "timings.json").write_text(json.dumps({n: {"seconds": 1.0} for n in names}), encoding="utf-8")
    for name in names:
        _answer(run / f"{name}.musicxml")
    return run


def test_score_uses_the_pages_of_the_chosen_set(tmp_path: Path) -> None:
    pages = tmp_path / "h1" / "pages"
    _page(pages, "h1-01-scale", {"kind": "freeform", "staves": 1, "blocks": 1, "mistakes": []})
    report = measure.score(_run(tmp_path, ["h1-01-scale"]), pages)
    row = report["pages"][0]
    assert row["page"] == "h1-01-scale"
    assert row["notes"] > 0
    assert row["wrong_or_missed"] == 0
    assert row["group"] == "freeform"
    assert report["summary"]["by_group"]["freeform"]["pages"] == 1


def test_staves_found_is_reported_beside_staves_drawn(tmp_path: Path) -> None:
    pages = tmp_path / "h1" / "pages"
    _page(pages, "h1-01-x", {"kind": "photo", "staves": 2, "blocks": 1, "mistakes": []})
    run = _run(tmp_path, ["h1-01-x"])
    (run / "h1-01-x.staves.json").write_text(json.dumps({"staves": 1, "blocks": 1, "systems": [[1]]}), encoding="utf-8")
    report = measure.score(run, pages)
    row = report["pages"][0]
    assert row["staves"] == 2
    assert row["staves_found"] == 1
    assert "staves found: 1 of 2" in (run / "report.md").read_text(encoding="utf-8")


def test_r1_runs_still_score_as_before(tmp_path: Path) -> None:
    pages = tmp_path / "r1" / "pages"
    _page(pages, "r1-01-chorale")
    report = measure.score(_run(tmp_path, ["r1-01-chorale"]), pages)
    assert set(report["summary"]) == {"pages", "read", "wrong_or_missed_per_page", "extra_per_page",
                                      "note_accuracy", "by_group"}
    assert report["pages"][0]["group"] == "engraved"
    assert "staves_found" not in report["pages"][0]


def test_an_unread_page_counts_all_its_notes_as_missed(tmp_path: Path) -> None:
    pages = tmp_path / "h1" / "pages"
    source = {"kind": "freeform", "staves": 1, "blocks": 1, "mistakes": []}
    _page(pages, "h1-01-a", source)
    _page(pages, "h1-02-b", source)
    run = _run(tmp_path, ["h1-01-a"])  # h1-02-b has no reading
    timings = json.loads((run / "timings.json").read_text(encoding="utf-8"))
    timings["h1-02-b"] = {"seconds": 1.0, "error": "No staff found"}
    (run / "timings.json").write_text(json.dumps(timings), encoding="utf-8")
    report = measure.score(run, pages)
    s = report["summary"]
    assert (s["read"], s["pages"]) == (1, 2)
    assert s["note_accuracy"] == 50.0
    assert s["wrong_or_missed_per_page"] == 4.0
    assert s["by_group"]["freeform"]["ned"] == 50.0
    assert s["failed_pages"] == ["h1-02-b"]
    failed = report["pages"][1]
    assert failed["notes"] == 8 and failed["wrong_or_missed"] == 8 and failed["ned"] == 100.0
    text = (run / "report.md").read_text(encoding="utf-8")
    assert "1 of 2 pages read" in text
    assert "Pages not read (counted as all notes missed): h1-02-b" in text


def test_h1_report_counts_stem_flags(tmp_path: Path) -> None:
    pages = tmp_path / "h1" / "pages"
    stemless = {"kind": "freeform", "staves": 1, "blocks": 1, "mistakes": ["notes without stems"]}
    plain = {"kind": "freeform", "staves": 1, "blocks": 1, "mistakes": []}
    _page(pages, "h1-01-scale", stemless)
    _page(pages, "h1-02-melody", plain)
    run = _run(tmp_path, ["h1-01-scale", "h1-02-melody"])
    reading = run / "h1-01-scale.musicxml"
    reading.write_text(reading.read_text(encoding="utf-8").replace("<note>", "<!-- stem: none --><note>", 1),
                       encoding="utf-8")
    report = measure.score(run, pages)
    assert report["summary"]["stem_flags"] == {"flagged": 1, "stemless_pages": 1, "flagged_without": 0}
    line = "Stem flags: 1 of 1 pages with stemless notes flagged, 0 pages flagged without any."
    assert line in (run / "report.md").read_text(encoding="utf-8")
