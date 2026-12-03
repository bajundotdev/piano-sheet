"""Stems: every staff rendered on its own, put together in one file for the parts mixer."""

import io
import struct
import wave
from pathlib import Path

import mido
import numpy as np
import pytest
from conftest import SATB
from fastapi.testclient import TestClient

from app import engrave, main, stems

GUEST = "http://testserver:8080"


def write_float_wav(path: Path, samples: np.ndarray, extensible: bool = False) -> Path:
    """A stereo float WAV as FluidSynth writes one with `-O float`."""
    data = np.asarray(samples, "<f4").tobytes()
    channels = samples.shape[1]
    if extensible:
        fmt = struct.pack("<HHIIHHHHIH14s", 0xFFFE, channels, 44100, 44100 * channels * 4, channels * 4, 32, 22, 32, 3, 3, b"\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x008\x9bq")
    else:
        fmt = struct.pack("<HHIIHH", 3, channels, 44100, 44100 * channels * 4, channels * 4, 32)
    fact = b"fact" + struct.pack("<II", 4, samples.shape[0])
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + fact + b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def frames_of(content: bytes) -> tuple[int, np.ndarray]:
    with wave.open(io.BytesIO(content)) as w:
        channels = w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, channels)
    return channels, x.astype(np.float64) / 32767


# ---------- reading and putting together ----------


@pytest.mark.parametrize("extensible", [False, True])
def test_float_wavs_are_read(tmp_path, extensible):
    x = np.array([[0.5, -0.25], [0.125, 1.0]], np.float32)
    got = stems.read_wav(write_float_wav(tmp_path / "a.wav", x, extensible))
    assert got.shape == (2, 2) and np.array_equal(np.asarray(got), x)


def test_16_bit_wavs_are_read(tmp_path):
    p = tmp_path / "a.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(np.array([[100, -100], [7, 8]], "<i2").tobytes())
    assert np.asarray(stems.read_wav(p)).tolist() == [[100, -100], [7, 8]]


def test_what_isnt_a_wav_is_refused(tmp_path):
    p = tmp_path / "a.wav"
    p.write_bytes(b"MThd" + bytes(40))
    with pytest.raises(stems.StemError):
        stems.read_wav(p)


def test_the_whole_comes_first_then_every_staff_but_the_first(tmp_path):
    a = np.full((10, 2), 0.1, np.float32)
    b = np.full((6, 2), 0.2, np.float32)  # a staff that ends sooner is filled out with silence
    c = np.tile(np.array([[0.3, -0.3]], np.float32), (10, 1))
    paths = [write_float_wav(tmp_path / f"{n}.wav", x) for n, x in (("a", a), ("b", b), ("c", c))]
    out = stems.combine(paths, tmp_path / "stems.wav")
    channels, x = frames_of(out.read_bytes())
    assert channels == 6 and len(x) == 10
    assert np.allclose(x[:6, 0], 0.6, atol=1e-4) and np.allclose(x[6:, 0], 0.4, atol=1e-4)
    assert np.allclose(x[:6, 2:4], 0.2, atol=1e-4) and np.allclose(x[6:, 2:4], 0, atol=1e-4)
    assert np.allclose(x[:, 4], 0.3, atol=1e-4) and np.allclose(x[:, 5], -0.3, atol=1e-4)
    first = x[:, 0:2] - x[:, 2:4] - x[:, 4:6]
    assert np.allclose(first, 0.1, atol=2e-4), "the page finds the first staff by taking the others from the whole"
    assert not list(tmp_path.glob("*.part*"))


def test_loud_stems_clip_only_where_they_add_up(tmp_path):
    loud = np.full((4, 2), 0.8, np.float32)
    paths = [write_float_wav(tmp_path / f"{n}.wav", loud) for n in "ab"]
    _, x = frames_of(stems.combine(paths, tmp_path / "stems.wav").read_bytes())
    assert np.allclose(x[:, :2], 1.0, atol=1e-4) and np.allclose(x[:, 2:], 0.8, atol=1e-4)


def test_long_scores_are_put_together_a_block_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(stems, "BLOCK", 3)
    a = np.linspace(-0.5, 0.5, 20, dtype=np.float32).reshape(10, 2)
    paths = [write_float_wav(tmp_path / f"{n}.wav", a) for n in "ab"]
    _, x = frames_of(stems.combine(paths, tmp_path / "stems.wav").read_bytes())
    assert np.allclose(x[:, :2], 2 * a, atol=1e-4) and np.allclose(x[:, 2:], a, atol=1e-4)


def test_too_many_staves_for_one_file(tmp_path):
    with pytest.raises(stems.StemError):
        stems.render([b""] * (stems.MAX_STEMS + 1), tmp_path / "stems.wav")


# ---------- rendering ----------


def fake_render(calls: list[Path] | None = None):
    """Each stem sounds at a level that says which staff it is: 0.1 for staff 1, 0.2 for staff 2, ..."""

    def render(mid: Path, wav: Path, *, sample_format: str = "s16") -> Path:
        assert sample_format == "float"
        if calls is not None:
            calls.append(mid)
        playing = [n for n, t in enumerate(mido.MidiFile(mid).tracks) if any(m.type == "note_on" and m.velocity for m in t)]
        assert len(playing) == 1, "a stem is one staff"
        return write_float_wav(wav, np.full((100, 2), playing[0] / 10, np.float32))

    return render


def test_stems_are_rendered_and_the_parts_cleared_away(tmp_path, satb_xml):
    tmp_path = tmp_path / "out"
    tmp_path.mkdir()
    calls: list[Path] = []
    midis = [m for _, m in engrave.stem_midis(satb_xml)]
    out = stems.render(midis, tmp_path / "stems.wav", jobs=3, render_wav=fake_render(calls))
    channels, x = frames_of(out.read_bytes())
    assert len(calls) == 4 and channels == 8
    assert np.allclose(x[:, 0], 1.0, atol=1e-3)  # 0.1 + 0.2 + 0.3 + 0.4
    assert [round(float(x[0, 2 * i]), 3) for i in range(1, 4)] == [0.2, 0.3, 0.4]
    assert [p.name for p in tmp_path.iterdir()] == ["stems.wav"]


def test_a_failed_render_leaves_nothing_behind(tmp_path, satb_xml):
    tmp_path = tmp_path / "out"
    tmp_path.mkdir()
    def broken(mid, wav, *, sample_format="s16"):
        raise main.synth.SynthError("FluidSynth failed")

    with pytest.raises(main.synth.SynthError):
        stems.render([m for _, m in engrave.stem_midis(satb_xml)], tmp_path / "stems.wav", render_wav=broken)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("expressive", [True, False])
def test_every_stem_is_one_staff_on_the_same_clock(satb_xml, expressive):
    whole = mido.MidiFile(file=io.BytesIO(engrave.midi_bytes(satb_xml, expressive=expressive)))
    made = engrave.stem_midis(satb_xml, expressive=expressive)
    assert [n for n, _ in made] == [1, 2, 3, 4]
    for n, data in made:
        mid = mido.MidiFile(file=io.BytesIO(data))
        sounding = [i for i, t in enumerate(mid.tracks) if any(m.type == "note_on" and m.velocity for m in t)]
        assert sounding == [n]
        assert mid.length == pytest.approx(whole.length, abs=1e-6), "every stem lasts as long as the whole"
        notes = [m.note for m in mid.tracks[n] if m.type == "note_on" and m.velocity]
        assert notes == [m.note for m in whole.tracks[n] if m.type == "note_on" and m.velocity]


# ---------- the route ----------


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def satb_id(client) -> str:
    r = client.post("/api/scores/text", json={"text": SATB, "format": "abc", "name": "Chorale"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_the_stems_of_a_score(client, satb_id, monkeypatch):
    calls: list[Path] = []
    monkeypatch.setattr(main.synth, "render_wav", fake_render(calls))
    first = client.get(f"/api/scores/{satb_id}/stems.wav")
    assert first.status_code == 200 and first.headers["content-type"] == "audio/wav"
    assert frames_of(first.content)[0] == 8 and len(calls) == 4
    again = client.get(f"/api/scores/{satb_id}/stems.wav")
    assert len(calls) == 4, "they are rendered once"
    assert again.headers["etag"] == first.headers["etag"]
    assert "content-disposition" not in first.headers


def test_stems_for_each_key_and_mode(client, satb_id, monkeypatch):
    monkeypatch.setattr(main.synth, "render_wav", fake_render())
    for params in ({}, {"expressive": "false"}, {"transpose": 2}):
        assert client.get(f"/api/scores/{satb_id}/stems.wav", params=params).status_code == 200
    names = {p.name for p in (main.SCORES_DIR / satb_id).glob("cache_*stems*.wav")}
    assert names == {"cache_t0_stems.wav", "cache_t0_stems_straight.wav", "cache_t2_stems.wav"}


def test_a_new_version_of_the_app_renders_the_stems_again(client, satb_id, monkeypatch):
    calls: list[Path] = []
    monkeypatch.setattr(main.synth, "render_wav", fake_render(calls))
    client.get(f"/api/scores/{satb_id}/stems.wav")
    monkeypatch.setattr(main, "_ENGINE", "next version")
    client.get(f"/api/scores/{satb_id}/stems.wav")
    assert len(calls) == 8


def test_an_edit_clears_the_stems(client, satb_id, monkeypatch):
    monkeypatch.setattr(main.synth, "render_wav", fake_render())
    client.get(f"/api/scores/{satb_id}/stems.wav")
    assert client.put(f"/api/scores/{satb_id}/text", json={"text": SATB.replace("E F G2", "F F G2"), "format": "abc", "name": ""}).status_code == 200
    assert not list((main.SCORES_DIR / satb_id).glob("cache_*stems*"))


def test_stems_without_a_soundfont_are_503(client, satb_id, monkeypatch, tmp_path):
    monkeypatch.setattr(main.synth, "SOUNDFONT", tmp_path / "missing.sf2")
    assert client.get(f"/api/scores/{satb_id}/stems.wav").status_code == 503
    assert not list((main.SCORES_DIR / satb_id).glob("*.part*"))


def test_guests_get_the_stems_of_a_shared_score(client, satb_id, monkeypatch):
    monkeypatch.setattr(main.synth, "render_wav", fake_render())
    assert client.put(f"/api/scores/{satb_id}/shared", json={"shared": True}).status_code == 200
    guest = TestClient(main.app, base_url=GUEST)
    assert guest.get(f"/api/scores/{satb_id}/stems.wav").status_code == 200
    assert client.put(f"/api/scores/{satb_id}/shared", json={"shared": False}).status_code == 200
    assert guest.get(f"/api/scores/{satb_id}/stems.wav").status_code == 404


# ---------- with FluidSynth ----------


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x**2)))


@pytest.mark.synth
def test_the_stems_add_up_to_the_mix(client, satb_id):
    channels, x = frames_of(client.get(f"/api/scores/{satb_id}/stems.wav").content)
    _, mix = frames_of(client.get(f"/api/scores/{satb_id}/audio.wav").content)
    assert channels == 8
    n = min(len(x), len(mix))
    whole = x[:n, :2]
    assert abs(len(x) - len(mix)) < 44100 * 0.05, "as long as the mix"
    assert rms(whole - mix[:n]) < 0.05 * rms(mix[:n]), "the first pair is the mix the server would make"


@pytest.mark.synth
def test_one_staff_from_the_stems_sounds_as_its_own_mix(client, satb_id):
    """The page makes a staff quieter by gain (percent/100)^2, which is what FluidSynth does with the volume the
    server sets for a downloaded mix: the two agree."""
    _, x = frames_of(client.get(f"/api/scores/{satb_id}/stems.wav").content)
    first = x[:, 0:2] - x[:, 2:4] - x[:, 4:6] - x[:, 6:8]

    def alone(levels: str) -> np.ndarray:
        r = client.get(f"/api/scores/{satb_id}/audio.wav", params={"mute": "2,3,4", "levels": levels})
        return frames_of(r.content)[1]

    full, half = alone("1:100"), alone("1:50")
    n = min(len(first), len(full))
    assert rms(first[:n] - full[:n]) < 0.05 * rms(full[:n])
    assert rms(half) / rms(full) == pytest.approx(0.25, rel=0.1)
