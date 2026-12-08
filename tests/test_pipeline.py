"""Unit tests for analysis, OMR, synth, soundfont fetcher, and CLI pipeline."""

import subprocess
from pathlib import Path

import pytest

from app import analysis, cli, fetch_soundfont, omr, synth
from conftest import SAMPLES


def test_analysis_describe_reflects_immediate_file_edits_without_stale_pickle(tmp_path: Path):
    score_file = tmp_path / "editable.abc"
    score_file.write_text("X:1\nT:First Title\nM:4/4\nL:1/4\nQ:1/4=80\nK:C\nC D E F |]\n")
    first = analysis.describe(score_file)
    assert first["title"] == "First Title"
    assert first["measures"] == 1
    assert first["bpm"] == 80

    # Immediate overwrite in the same directory/filename must not return a cached music21 pickle.
    score_file.write_text("X:1\nT:Second Title\nM:3/4\nL:1/4\nQ:1/4=120\nK:G\nG A B | c B A |]\n")
    second = analysis.describe(score_file)
    assert second["title"] == "Second Title"
    assert second["measures"] == 2
    assert second["bpm"] == 120
    assert second["time"] == "3/4"


def test_omr_missing_binary_raises_omr_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(omr, "_homr", lambda: None)
    assert omr.available() is False
    scan = tmp_path / "page.png"
    scan.write_bytes(b"fake")
    with pytest.raises(omr.OmrError, match="not installed"):
        omr.scan_to_musicxml(scan)


def test_omr_timeout_raises_omr_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(omr, "_homr", lambda: "/usr/bin/homr")

    def fake_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="homr", timeout=5)

    monkeypatch.setattr(subprocess, "run", fake_run)
    scan = tmp_path / "page.png"
    scan.write_bytes(b"fake")
    with pytest.raises(omr.OmrError, match="took longer"):
        omr.scan_to_musicxml(scan)


def test_omr_resolves_dash_prefixed_scan_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(omr, "_homr", lambda: "/usr/bin/homr")
    seen_cmd: list[str] = []

    def fake_run(cmd, **kwargs):
        seen_cmd.extend(cmd)
        out = Path(kwargs["cwd"]) / "-tricky.musicxml"
        out.write_text("<score-partwise/>")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    scan = tmp_path / "-tricky.png"
    scan.write_bytes(b"png")
    out, _ = omr.scan_to_musicxml(scan)
    assert out == scan.resolve().with_suffix(".musicxml")
    assert seen_cmd[1].startswith("/"), "resolved absolute path cannot be parsed as a CLI flag"


def test_synth_cleans_up_part_wav_on_failure_and_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    fake_sf = tmp_path / "piano.sf2"
    fake_sf.write_bytes(b"0" * 1_500_000)
    monkeypatch.setattr(synth, "SOUNDFONT", fake_sf)
    monkeypatch.setattr(synth.shutil, "which", lambda _name: "/usr/bin/fluidsynth")

    midi = tmp_path / "in.mid"
    midi.write_bytes(b"MThd")
    wav = tmp_path / "out.wav"

    def failing_run(cmd, **_kwargs):
        assert "-C" in cmd and cmd[cmd.index("-C") + 1] == "0"
        assert "-R" in cmd and cmd[cmd.index("-R") + 1] == "1"
        assert any(arg.startswith("synth.reverb.room-size=") for arg in cmd)
        part_path = Path(cmd[cmd.index("-F") + 1])
        part_path.write_bytes(b"corrupt partial wav")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="fluidsynth boom")

    monkeypatch.setattr(subprocess, "run", failing_run)
    with pytest.raises(synth.SynthError, match="fluidsynth boom"):
        synth.render_wav(midi, wav)
    assert not list(tmp_path.glob("*.part.wav"))

    def timeout_run(cmd, **_kwargs):
        part_path = Path(cmd[cmd.index("-F") + 1])
        part_path.write_bytes(b"stalled partial wav")
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=600)

    monkeypatch.setattr(subprocess, "run", timeout_run)
    with pytest.raises(synth.SynthError, match="timed out"):
        synth.render_wav(midi, wav)
    assert not list(tmp_path.glob("*.part.wav"))


def test_fetch_soundfont_rejects_non_http_scheme(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(fetch_soundfont, "SOUNDFONT", tmp_path / "piano.sf2")
    monkeypatch.setattr(fetch_soundfont, "SOUNDFONT_URL", "file:///etc/passwd")
    assert fetch_soundfont.main() == 2


def test_cli_pipeline_and_exit_codes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    assert cli.main([str(tmp_path / "missing.abc")]) == 2

    bad_ext = tmp_path / "notes.docx"
    bad_ext.write_bytes(b"PK")
    assert cli.main([str(bad_ext)]) == 2

    def fake_render_wav(midi_path: Path, wav_path: Path) -> Path:
        assert midi_path.is_file()
        wav_path.write_bytes(b"RIFFfakeWAVE")
        return wav_path

    monkeypatch.setattr(synth, "render_wav", fake_render_wav)
    out_dir = tmp_path / "rendered"
    rc = cli.main([str(SAMPLES / "minuet-in-g.abc"), "--out", str(out_dir), "--transpose", "2"])
    assert rc == 0
    assert any(out_dir.glob("minuet-in-g_t+2_page_*.svg"))
    assert (out_dir / "minuet-in-g_t+2.mid").is_file()
    assert (out_dir / "minuet-in-g_t+2_grand_piano.wav").is_file()

    def broken_render_wav(_midi_path: Path, _wav_path: Path) -> Path:
        raise synth.SynthError("no soundfont")

    monkeypatch.setattr(synth, "render_wav", broken_render_wav)
    assert cli.main([str(SAMPLES / "ode-to-joy.abc"), "--out", str(tmp_path / "err")]) == 1
