"""The H1 set of handwritten pages: bench/h1/h1.py add, check and freeze."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

H1 = Path(__file__).resolve().parents[1] / "bench" / "h1" / "h1.py"


def _answer(path: Path, quarters: list[int]) -> Path:
    """A one-part answer in 4/4 with one bar per entry, each bar holding that many quarters.
    Written by hand: music21 would re-bar the notes when writing and hide a short bar."""
    note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>"
    attributes = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
    bars = "".join(
        f'<measure number="{n}">{attributes if n == 1 else ""}{note * count}</measure>'
        for n, count in enumerate(quarters, 1)
    )
    path.write_text(
        '<?xml version="1.0"?><score-partwise version="4.0"><part-list><score-part id="P1">'
        f'<part-name>Voice</part-name></score-part></part-list><part id="P1">{bars}</part></score-partwise>',
        encoding="utf-8",
    )
    return path


def _image(path: Path) -> Path:
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    return path


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "H1_ROOT": str(root)}
    return subprocess.run([sys.executable, str(H1), *args], capture_output=True, text=True, env=env)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "h1").mkdir()
    return tmp_path / "h1"


def test_add_numbers_pages_and_writes_source(root: Path, tmp_path: Path) -> None:
    good = _answer(tmp_path / "a.musicxml", [4, 4, 4])
    first = _run(root, "add", str(_image(tmp_path / "scale.png")), str(good), "--kind", "freeform",
                 "--staves", "1", "--mistake", "notes without stems")
    second = _run(root, "add", str(_image(tmp_path / "board.png")), str(good), "--kind", "freeform-board",
                  "--staves", "3", "--blocks", "2")
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    pages = sorted(p.name for p in (root / "pages").iterdir())
    assert pages == ["h1-01-scale", "h1-02-board"]
    source = json.loads((root / "pages" / "h1-01-scale" / "source.json").read_text())
    assert source["kind"] == "freeform"
    assert source["staves"] == 1
    assert source["blocks"] == 1
    assert source["mistakes"] == ["notes without stems"]
    assert (root / "pages" / "h1-01-scale" / "page.png").exists()
    assert (root / "pages" / "h1-01-scale" / "answer.musicxml").exists()
    assert json.loads((root / "pages" / "h1-02-board" / "source.json").read_text())["blocks"] == 2


def test_check_refuses_an_answer_whose_bars_do_not_add_up(root: Path, tmp_path: Path) -> None:
    bad = _answer(tmp_path / "bad.musicxml", [4, 3, 4])
    added = _run(root, "add", str(_image(tmp_path / "short.png")), str(bad), "--kind", "photo", "--staves", "1")
    assert added.returncode == 0, added.stderr
    checked = _run(root, "check")
    assert checked.returncode != 0
    assert "h1-01-short" in checked.stdout + checked.stderr
    assert "bar 2" in checked.stdout + checked.stderr


def test_freeze_writes_the_manifest_and_add_then_refuses(root: Path, tmp_path: Path) -> None:
    good = _answer(tmp_path / "a.musicxml", [4, 4])
    assert _run(root, "add", str(_image(tmp_path / "one.png")), str(good), "--kind", "photo",
                "--staves", "1").returncode == 0
    frozen = _run(root, "freeze")
    assert frozen.returncode == 0, frozen.stderr
    manifest = (root / "MANIFEST.sha256").read_text()
    for name in ("page.png", "answer.musicxml", "source.json"):
        assert f"pages/h1-01-one/{name}" in manifest
    assert _run(root, "check").returncode == 0
    refused = _run(root, "add", str(_image(tmp_path / "two.png")), str(good), "--kind", "photo", "--staves", "1")
    assert refused.returncode != 0
    assert "frozen" in refused.stdout + refused.stderr
