"""HTTP API, end to end through FastAPI's TestClient."""

import io
import re
import xml.etree.ElementTree as ET

import mido
import pytest
from fastapi.testclient import TestClient

from app import main, synth
from conftest import SATB


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def satb_id(client) -> str:
    r = client.post("/api/scores/text", json={"text": SATB, "format": "abc", "name": "Chorale"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def midi_of(response) -> mido.MidiFile:
    return mido.MidiFile(file=io.BytesIO(response.content))


# ---------- health, samples, UI ----------


def test_health(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["expressive"] is True
    assert "configured" in body["aiWorker"] and "online" in body["aiWorker"]
    assert set(body["clefs"]) >= {"treble", "alto", "tenor", "bass", "treble8vb"}
    assert ".abc" in body["formats"] and ".pdf" in body["formats"]

    ai = client.get("/api/ai/status").json()
    assert "configured" in ai and "online" in ai


def test_samples_use_the_abc_title(client):
    names = {s["file"]: s["name"] for s in client.get("/api/samples").json()}
    assert len(names) == 6
    assert names["minuet-in-g.abc"] == "Minuet in G"


def test_open_every_sample_and_render_it(client):
    for s in client.get("/api/samples").json():
        meta = client.post(f"/api/samples/{s['file']}").json()
        assert meta["origin"] == "sample"
        r = client.get(f"/api/scores/{meta['id']}/render")
        assert r.status_code == 200, (s["file"], r.text)
        assert r.json()["pitches"], s["file"]


def test_unknown_sample_is_404(client):
    assert client.post("/api/samples/nope.abc").status_code == 404


@pytest.mark.parametrize("name", ["..%2Fpyproject.toml", "..%2F..%2Fetc%2Fpasswd", "%2E%2E%2Fcompose.yaml"])
def test_sample_paths_cannot_escape_the_samples_folder(client, name):
    # The decoded "/" means the route no longer matches (static files answer 405); either way nothing is read.
    r = client.post(f"/api/samples/{name}")
    assert r.status_code in (404, 405)
    assert "id" not in r.text


needs_ui = pytest.mark.skipif(not (main.WEB_DIR / "index.html").is_file(), reason="UI not built (cd web && npm run build)")


@needs_ui
def test_ui_is_served_and_revalidated(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "<title>Piano Sheet</title>" in r.text
    assert r.headers["cache-control"] == "no-cache"
    assert "no-cache" not in client.get("/api/health").headers.get("cache-control", "")


@needs_ui
def test_hashed_assets_are_cached_for_a_year(client):
    import re

    asset = re.search(r'/assets/[\w.-]+\.js', client.get("/").text)
    assert asset, "index.html links its bundle"
    r = client.get(asset.group(0))
    assert r.status_code == 200
    assert "immutable" in r.headers["cache-control"]


def test_api_404_is_json_not_the_ui(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


def test_frontend_mount_and_cache_middleware_with_synthetic_ui(tmp_path):
    from fastapi import FastAPI

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Piano Sheet</title><script src='/assets/app-1a2b.js'></script>")
    (dist / "assets" / "app-1a2b.js").write_text("console.log('ok');")

    sub = FastAPI()
    sub.add_middleware(main._CacheUIMiddleware)

    @sub.get("/api/ping")
    def ping() -> dict[str, bool]:
        return {"ok": True}

    main._mount_frontend(sub, dist)

    with TestClient(sub) as c:
        home = c.get("/")
        assert home.status_code == 200
        assert "<title>Piano Sheet</title>" in home.text
        assert home.headers["cache-control"] == "no-cache"

        asset = c.get("/assets/app-1a2b.js")
        assert asset.status_code == 200
        assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"

        missing_asset = c.get("/assets/missing.js")
        assert missing_asset.status_code == 404

        api_ok = c.get("/api/ping")
        assert api_ok.status_code == 200
        assert "no-cache" not in api_ok.headers.get("cache-control", "")

        api_404 = c.get("/api/missing")
        assert api_404.status_code == 404
        assert api_404.headers["content-type"].startswith("application/json")


# ---------- creating and editing ----------


def test_get_score_and_its_text(client, satb_id):
    assert client.get(f"/api/scores/{satb_id}").json()["name"] == "Chorale"
    body = client.get(f"/api/scores/{satb_id}/text").json()
    assert body == {"text": SATB, "format": "abc"}


@pytest.mark.parametrize("score_id", ["0" * 32, "not-an-id", "../../etc"])
def test_unknown_score_is_404(client, score_id):
    assert client.get(f"/api/scores/{score_id}/render").status_code == 404


def test_upload_notation(client):
    r = client.post("/api/scores/upload", files={"file": ("my tune.abc", b"X:1\nT:Up\nK:C\nCDEF|]\n", "text/plain")})
    assert r.status_code == 200
    meta = r.json()
    assert (meta["name"], meta["format"], meta["origin"]) == ("my tune", "abc", "upload")
    assert client.get(f"/api/scores/{meta['id']}/render").status_code == 200


def test_upload_rejects_unknown_types(client):
    r = client.post("/api/scores/upload", files={"file": ("song.docx", b"PK", "application/octet-stream")})
    assert r.status_code == 415


def test_upload_rejects_large_files(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_MB", 0)
    r = client.post("/api/scores/upload", files={"file": ("big.abc", b"X:1\nK:C\nC|]\n", "text/plain")})
    assert r.status_code == 413


def test_upload_rejects_empty_files(client):
    r = client.post("/api/scores/upload", files={"file": ("empty.abc", b"", "text/plain")})
    assert r.status_code == 422


def test_lifespan_sweeps_orphaned_part_files():
    orphan_meta = main.SCORES_DIR / ".meta.json.deadbeef.part"
    orphan_wav = main.NOTES_DIR / ".60.deadbeef.part.wav"
    main.NOTES_DIR.mkdir(parents=True, exist_ok=True)
    orphan_meta.write_bytes(b"partial")
    orphan_wav.write_bytes(b"partial")
    main._sweep_temp_files()
    assert not orphan_meta.exists()
    assert not orphan_wav.exists()


def test_weak_locks_preserve_identity_while_held_and_reclaim_when_idle():
    import gc

    held = main._lock("active-lock-key")
    assert main._lock("active-lock-key") is held
    del held
    gc.collect()
    assert "active-lock-key" not in main._locks


def test_text_that_is_not_music_is_422(client):
    r = client.post("/api/scores/text", json={"text": "hello there", "format": "musicxml"})
    sid = r.json()["id"]
    r = client.get(f"/api/scores/{sid}/render")
    assert r.status_code == 422
    assert "No notes found" in r.json()["detail"]


def test_editing_the_text_redraws_and_clears_cached_audio(client, satb_id):
    before = client.get(f"/api/scores/{satb_id}/render").json()
    client.get(f"/api/scores/{satb_id}/score.mid")
    longer = SATB.replace("c4 |]", "c4 | c4 |]").replace("G4 |]", "G4 | G4 |]").replace("[CEG]4 |]", "[CEG]4 | [CEG]4 |]").replace("C,4 |]", "C,4 | C,4 |]")
    r = client.put(f"/api/scores/{satb_id}/text", json={"text": longer, "format": "abc", "name": ""})
    assert r.status_code == 200
    assert r.json()["name"] == "Chorale", "a blank name keeps the old one"
    after = client.get(f"/api/scores/{satb_id}/render").json()
    assert after["durationMs"] > before["durationMs"]
    assert midi_of(client.get(f"/api/scores/{satb_id}/score.mid")).length > 0
    assert len(midi_of(client.get(f"/api/scores/{satb_id}/score.mid")).tracks[1]) > 0


def test_bad_abc_is_a_readable_422_not_a_crash(client):
    sid = client.post("/api/scores/text", json={"text": "X:1\nK:C\nV:1\nC D|]\nV:2\n((((\n", "format": "abc"}).json()["id"]
    r = client.get(f"/api/scores/{sid}/render")
    assert r.status_code in (200, 422)


# ---------- render options ----------


def test_render_returns_staves_with_part_names(client, satb_id):
    body = client.get(f"/api/scores/{satb_id}/render").json()
    assert [s["label"] for s in body["staves"]][:2] == ["Soprano", "Alto"]
    assert [s["clef"] for s in body["staves"]] == ["treble", "alto", "treble", "bass"]


def test_render_with_clefs(client, satb_id):
    body = client.get(f"/api/scores/{satb_id}/render", params={"clefs": "1:soprano,2:tenor"}).json()
    assert [s["clef"] for s in body["staves"]][:2] == ["soprano", "tenor"]


@pytest.mark.parametrize("clefs", ["1:kazoo", "x:alto", "alto"])
def test_render_rejects_bad_clefs(client, satb_id, clefs):
    assert client.get(f"/api/scores/{satb_id}/render", params={"clefs": clefs}).status_code == 422


@pytest.mark.parametrize("params", [{"transpose": 25}, {"transpose": -25}, {"scale": 5}, {"width": 100}])
def test_render_rejects_out_of_range_options(client, satb_id, params):
    assert client.get(f"/api/scores/{satb_id}/render", params=params).status_code == 422


def test_info(client, satb_id):
    info = client.get(f"/api/scores/{satb_id}/info").json()
    assert info["title"] == "Test Chorale"
    assert info["composer"] == "Tester"
    assert info["parts"] == 4
    assert info["time"] == "4/4"
    assert info["bpm"] == 90
    assert info["measures"] == 2
    assert info["annotations"] == []


def test_info_reports_detected_annotations_and_expressive_toggle_caches_separately(client):
    annotated_abc = 'X:1\nT:Marked\nM:4/4\nL:1/4\nQ:"Allegro" 1/4=132\nK:C\n!mp! "^dolce" C D !crescendo(! E F !crescendo)! | "^rit." !f! G2 !fermata!c2 |]\n'
    sid = client.post("/api/scores/text", json={"text": annotated_abc, "format": "abc", "name": "Marked"}).json()["id"]
    info = client.get(f"/api/scores/{sid}/info").json()
    assert "Allegro" in info["annotations"]
    assert "dolce" in info["annotations"]
    assert "rit." in info["annotations"]
    assert "fermata" in info["annotations"]

    exp_r = client.get(f"/api/scores/{sid}/render", params={"expressive": "true"}).json()
    str_r = client.get(f"/api/scores/{sid}/render", params={"expressive": "false"}).json()
    assert exp_r["durationMs"] > str_r["durationMs"]

    exp_mid = midi_of(client.get(f"/api/scores/{sid}/score.mid", params={"expressive": "true"}))
    str_mid = midi_of(client.get(f"/api/scores/{sid}/score.mid", params={"expressive": "false"}))
    assert exp_mid.length != pytest.approx(str_mid.length)
    files = {p.name for p in (main.SCORES_DIR / sid).glob("cache_*.mid")}
    assert {"cache_t0.mid", "cache_t0_straight.mid"} <= files


# ---------- MIDI, MusicXML, audio ----------


def test_midi_download(client, satb_id):
    r = client.get(f"/api/scores/{satb_id}/score.mid")
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/midi"
    assert 'filename="Chorale.mid"' in r.headers["content-disposition"]
    assert len(midi_of(r).tracks) == 5


def _view_box(page):
    return [float(x) for x in re.search(r'viewBox="([^"]+)"', page).group(1).split()][2:]


def test_layouts(client):
    tune = "X:1\nT:Long\nM:4/4\nL:1/8\nK:C\n" + "CDEF GABc|" * 160 + "\n"
    sid = client.post("/api/scores/text", json={"text": tune, "format": "abc", "name": "Long"}).json()["id"]
    drawn = {x: client.get(f"/api/scores/{sid}/render", params={"layout": x, "width": 2100}).json() for x in ("tall", "page", "wide")}
    for r in drawn.values():  # the same music, at the same times
        assert sum(len(set(re.findall(r'data-id="([^"]+)" data-class="measure"', p))) for p in r["pages"]) == 160
        assert [e["tstamp"] for e in r["timemap"]] == [e["tstamp"] for e in drawn["tall"]["timemap"]]
    assert len(drawn["page"]["pages"]) > 1 and len(drawn["wide"]["pages"]) == 1
    for page in drawn["page"]["pages"]:
        width, height = _view_box(page)
        assert height / width == pytest.approx(297 / 210, rel=0.005), "A4"
    width, height = _view_box(drawn["wide"]["pages"][0])
    assert width > 40 * height
    assert "Long" in drawn["page"]["pages"][0] and "Long" not in drawn["wide"]["pages"][0]
    assert client.get(f"/api/scores/{sid}/render", params={"layout": "round"}).status_code == 422


def test_thumbnail_is_the_first_page_and_follows_edits(client, satb_id):
    r = client.get(f"/api/scores/{satb_id}/thumb.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert b"<svg" in r.content and b"<script" not in r.content
    again = client.get(f"/api/scores/{satb_id}/thumb.svg", headers={"If-None-Match": r.headers["etag"]})
    assert again.headers["etag"] == r.headers["etag"]
    client.put(f"/api/scores/{satb_id}/text", json={"text": SATB.replace("M:", "M:3/4%", 1) + "\nw: la", "format": "abc", "name": "x"})
    assert not (main.SCORES_DIR / satb_id / "cache_thumb.svg").exists()
    assert client.get(f"/api/scores/{'0' * 32}/thumb.svg").status_code == 404


def test_midi_mute(client, satb_id):
    mid = midi_of(client.get(f"/api/scores/{satb_id}/score.mid", params={"mute": "3,4"}))
    sounding = [any(m.type == "note_on" and m.velocity for m in t) for t in mid.tracks]
    assert sounding == [False, True, True, False, False]


def test_midi_mute_must_be_numbers(client, satb_id):
    assert client.get(f"/api/scores/{satb_id}/score.mid", params={"mute": "bass"}).status_code == 422


def test_midi_levels(client, satb_id):
    mid = midi_of(client.get(f"/api/scores/{satb_id}/score.mid", params={"levels": "2:30,1:100,3:0"}))
    volumes = [[m.value for m in t if m.type == "control_change" and m.control == 7] for t in mid.tracks]
    assert volumes == [[], [], [30], [0], []]


@pytest.mark.parametrize("levels", ["2", "bass:30", "2:101", "2:-5", "2:1.5", "2:30:1", ":5"])
def test_levels_must_be_staff_and_percent(client, satb_id, levels):
    assert client.get(f"/api/scores/{satb_id}/score.mid", params={"levels": levels}).status_code == 422


def test_levels_that_change_nothing_reuse_the_plain_mix(client, satb_id):
    client.get(f"/api/scores/{satb_id}/score.mid", params={"levels": "1:100"})
    client.get(f"/api/scores/{satb_id}/score.mid", params={"mute": "1", "levels": "1:50"})
    assert not list((main.SCORES_DIR / satb_id).glob("cache_*_v*"))


def _phrasing(monkeypatch, bpm):
    plan = {"tempo_curve": [{"qstamp": 0.0, "bpm": bpm}]} if bpm else None
    monkeypatch.setattr(main.engrave.expressive_mod, "_fetch_rog_expressive_plan", lambda *a, **k: plan)


@pytest.mark.parametrize("params", [{}, {"mute": "2"}, {"levels": "1:40"}, {"transpose": 2}])
def test_a_mix_follows_the_phrasing_the_score_is_shown_with(client, satb_id, monkeypatch, params):
    """The ROG phrases a score differently, and it comes and goes."""
    shown, played = [], []
    for bpm in (40, None):
        _phrasing(monkeypatch, bpm)
        q = {"transpose": params.get("transpose", 0)}
        shown.append(client.get(f"/api/scores/{satb_id}/render", params=q).json()["durationMs"] / 1000)
        at, end = 0.0, 0.0
        for msg in midi_of(client.get(f"/api/scores/{satb_id}/score.mid", params=params)):
            at += msg.time
            if msg.type == "note_off":
                end = at
        played.append(end)
    assert shown[0] > shown[1] + 1, "the phrasings differ"
    assert played == pytest.approx(shown, rel=0.03)


def test_a_new_version_of_the_app_renders_mixes_again(client, satb_id, monkeypatch):
    d = main.SCORES_DIR / satb_id
    names = ("cache_t0.mid", "cache_t0.wav", "cache_t0_m1.wav", "cache_t0_v1.40.wav", "cache_t0_straight.mid", "cache_t2.mid")
    for name in names:
        (d / name).write_bytes(b"made by an older version")
    assert midi_of(client.get(f"/api/scores/{satb_id}/score.mid")).length > 0
    left = {n for n in names if (d / n).exists()}
    assert left == {"cache_t0.mid", "cache_t0_straight.mid", "cache_t2.mid"}, "its old mixes go, those of other keys and modes wait"
    made = (d / "cache_t0.mid").stat().st_mtime_ns
    client.get(f"/api/scores/{satb_id}/score.mid")
    assert (d / "cache_t0.mid").stat().st_mtime_ns == made, "a current mix is reused"
    monkeypatch.setattr(main, "_ENGINE", "next version")
    client.get(f"/api/scores/{satb_id}/score.mid")
    assert (d / "cache_t0.mid").stat().st_mtime_ns != made
    for params in ({"expressive": False}, {"transpose": 2}):
        assert midi_of(client.get(f"/api/scores/{satb_id}/score.mid", params=params)).length > 0


def test_using_a_volume_mix_again_keeps_its_etag(client, satb_id):
    """The player asks for parts of the file; a new ETag would make it start over."""
    first, again = (client.get(f"/api/scores/{satb_id}/score.mid", params={"levels": "1:40"}) for _ in range(2))
    assert first.headers["etag"] == again.headers["etag"]
    assert first.headers["cache-control"] == "private, no-cache"


def test_only_the_volume_mixes_used_last_are_kept(client, satb_id):
    import os

    d = main.SCORES_DIR / satb_id
    client.get(f"/api/scores/{satb_id}/score.mid", params={"mute": "2"})
    for i, percent in enumerate(range(10, 80, 10)):
        client.get(f"/api/scores/{satb_id}/score.mid", params={"levels": f"1:{percent}"})
        os.utime(d / f"cache_t0_v1.{percent}.mid", (1000 + i, 1000 + i))
    client.get(f"/api/scores/{satb_id}/score.mid", params={"levels": "1:40"})  # used again
    client.get(f"/api/scores/{satb_id}/score.mid", params={"levels": "1:90"})
    assert {p.name for p in d.glob("cache_*_v*.mid")} == {f"cache_t0_v1.{v}.mid" for v in (90, 40, 70, 60)}
    assert (d / "cache_t0_m2.mid").exists(), "other mixes stay"


def test_mixes_are_cached_separately(client, satb_id):
    client.get(f"/api/scores/{satb_id}/score.mid", params={"mute": "1"})
    client.get(f"/api/scores/{satb_id}/score.mid", params={"transpose": 2})
    files = {p.name for p in (main.SCORES_DIR / satb_id).glob("cache_*.mid")}
    assert {"cache_t0_m1.mid", "cache_t2.mid"} <= files


def test_musicxml_export_of_abc(client, satb_id):
    r = client.get(f"/api/scores/{satb_id}/score.musicxml", params={"transpose": -2})
    assert r.status_code == 200
    assert b"<score-partwise" in r.content
    assert b"<part-name>Soprano</part-name>" in r.content


def test_scan_of_a_non_scan_is_404(client, satb_id):
    assert client.get(f"/api/scores/{satb_id}/scan").status_code == 404


def test_audio_without_a_soundfont_is_503(client, satb_id, monkeypatch, tmp_path):
    monkeypatch.setattr(synth, "SOUNDFONT", tmp_path / "missing.sf2")
    r = client.get(f"/api/scores/{satb_id}/audio.wav")
    assert r.status_code == 503
    assert "SoundFont" in r.json()["detail"]


@pytest.mark.parametrize("pitch", [20, 109])
def test_note_outside_the_piano_is_422(client, pitch):
    assert client.get(f"/api/note/{pitch}.wav").status_code == 422


@pytest.mark.synth
def test_audio_render(client, satb_id):
    r = client.get(f"/api/scores/{satb_id}/audio.wav")
    assert r.status_code == 200
    assert r.content[:4] == b"RIFF" and r.content[8:12] == b"WAVE"
    assert len(r.content) > 44_100  # more than a quarter second of 16-bit stereo
    straight = client.get(f"/api/scores/{satb_id}/audio.wav", params={"expressive": "false"})
    assert straight.status_code == 200
    assert straight.content[:4] == b"RIFF" and straight.content != r.content


@pytest.mark.synth
def test_muted_audio_is_a_separate_render(client, satb_id):
    full = client.get(f"/api/scores/{satb_id}/audio.wav").content
    voices = client.get(f"/api/scores/{satb_id}/audio.wav", params={"mute": "3,4", "download": "true"})
    assert voices.status_code == 200
    assert "Chorale%20%28grand%20piano%29.wav" in voices.headers["content-disposition"]
    assert voices.content != full


@pytest.mark.synth
def test_a_quieter_staff_is_quieter_in_the_audio(client, satb_id):
    import array
    import io
    import wave

    def rms(levels):
        params = {"mute": "2,3,4", "levels": levels}
        with wave.open(io.BytesIO(client.get(f"/api/scores/{satb_id}/audio.wav", params=params).content)) as w:
            x = array.array("h", w.readframes(w.getnframes()))
        return (sum(v * v for v in x) / len(x)) ** 0.5

    full, half, low, silent = rms("1:100"), rms("1:50"), rms("1:20"), rms("1:0")
    assert 0.15 * full < half < 0.4 * full
    assert 0.005 * full < low < 0.1 * full
    assert silent < 0.002 * full


def test_every_key_is_prepared_from_the_middle_outwards(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(main, "NOTES_DIR", tmp_path)

    def render(mid, wav):
        made.append(int(wav.stem))
        wav.write_bytes(b"RIFF")

    monkeypatch.setattr(main.synth, "render_wav", render)
    main._warm_notes()
    assert len(made) == 88 and made[0] == 60 and set(made) == set(range(21, 109))
    main._warm_notes()
    assert len(made) == 88, "what is there isn't made again"


def test_preparing_the_keys_gives_up_quietly(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "NOTES_DIR", tmp_path)

    def render(mid, wav):
        raise synth.SynthError("no SoundFont")

    monkeypatch.setattr(main.synth, "render_wav", render)
    main._warm_notes()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.synth
def test_note_audition(client):
    r = client.get("/api/note/60.wav")
    assert r.status_code == 200
    assert r.content[:4] == b"RIFF"
    assert "immutable" in r.headers["cache-control"]


# ---------- background scans ----------


def _await_scan(client, scan_id):
    import time

    for _ in range(200):
        job = client.get(f"/api/scans/{scan_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("scan never ended")


def test_scan_runs_in_the_background_and_becomes_a_score(client, monkeypatch):
    def read(src, progress=None, handwritten=False):
        progress("reading", 2, 3)
        out = src.with_suffix(".musicxml")
        main.abc.to_musicxml(main.SAMPLES_DIR / "ode-to-joy-satb.abc", out)
        return out, None

    monkeypatch.setattr(main.omr, "scan_to_musicxml", read)
    r = client.post("/api/scans", files={"file": ("page.pdf", b"%PDF", "application/pdf")})
    assert r.status_code == 202
    job = _await_scan(client, r.json()["id"])
    assert job["status"] == "done", job
    assert (job["page"], job["pages"], job["percent"]) == (2, 3, 100.0)
    assert job["name"] == "page.pdf"
    assert job["score"]["origin"] == "omr"
    assert client.get(f"/api/scores/{job['score']['id']}/render").status_code == 200


def test_failed_scan_is_reported_and_logged(client, monkeypatch, caplog):
    def read(src, progress=None, handwritten=False):
        raise main.omr.OmrError("The ROG laptop couldn't be reached")

    monkeypatch.setattr(main.omr, "scan_to_musicxml", read)
    monkeypatch.setattr(main.log, "propagate", True)
    job = _await_scan(client, client.post("/api/scans", files={"file": ("p.png", b"png", "image/png")}).json()["id"])
    assert job["status"] == "error" and "couldn't be reached" in job["error"]
    assert "couldn't be reached" in caplog.text


def test_only_scans_are_accepted_and_unknown_scans_are_404(client):
    assert client.post("/api/scans", files={"file": ("a.abc", b"X:1", "text/plain")}).status_code == 415
    assert client.get("/api/scans/nope").status_code == 404


def _scan_upload(client, key=None):
    headers = {"X-Upload-Key": key} if key else {}
    return client.post("/api/scans", files={"file": ("p.png", b"png", "image/png")}, headers=headers)


def _fake_read(src, progress=None, handwritten=False):
    out = src.with_suffix(".musicxml")
    main.abc.to_musicxml(main.SAMPLES_DIR / "ode-to-joy-satb.abc", out)
    return out, ("h-1" if handwritten else None)


def test_scan_percent_rises_with_the_pages():
    steps = [("sending", 0, 0), ("queued", 0, 0), ("starting", 0, 0), *(("reading", p, 10) for p in range(1, 11)), ("annotating", 0, 0)]
    values = [main._scan_percent(*s) for s in steps]
    assert values == sorted(values) and values[0] == 10 and values[-1] < 100


def test_running_scans_are_listed_so_a_refreshed_page_finds_them(client, monkeypatch):
    import threading

    release = threading.Event()

    def read(src, progress=None, handwritten=False):
        progress("reading", 5, 10)
        assert release.wait(10)
        return _fake_read(src)

    monkeypatch.setattr(main.omr, "scan_to_musicxml", read)
    started = _scan_upload(client).json()
    try:
        for _ in range(100):
            row = next(j for j in client.get("/api/scans").json() if j["id"] == started["id"])
            if row["page"] == 5:
                break
            __import__("time").sleep(0.02)
        assert (row["status"], row["page"], row["pages"], row["percent"]) == ("running", 5, 10, 48.8)
        assert client.delete(f"/api/scans/{started['id']}").status_code == 409, "a running scan can't be dismissed"
    finally:
        release.set()
    _await_scan(client, started["id"])
    assert client.delete(f"/api/scans/{started['id']}").status_code == 204
    assert all(j["id"] != started["id"] for j in client.get("/api/scans").json())


def test_sending_an_upload_again_returns_the_same_scan(client, monkeypatch):
    import uuid

    reads = []
    monkeypatch.setattr(main.omr, "scan_to_musicxml", lambda src, progress=None, handwritten=False: (reads.append(1), _fake_read(src))[1])
    key = uuid.uuid4().hex
    first = _scan_upload(client, key).json()
    job = _await_scan(client, first["id"])
    assert _scan_upload(client, key).json()["id"] == first["id"]
    # The app restarted after the scan had become a score: found by its key, not read again
    main._scans.clear()
    again = _scan_upload(client, key).json()
    assert again["status"] == "done" and again["score"]["id"] == job["score"]["id"]
    assert len(reads) == 1
    assert _scan_upload(client, "not-a-key").status_code == 422


def _saved(client, score_id):
    return next((r for r in client.get("/api/scores").json() if r["id"] == score_id), None)


def test_saved_scores_list_uploads_newest_first_and_leaves_samples_out(client):
    sample = client.post("/api/samples/ode-to-joy-satb.abc").json()
    first = client.post("/api/scores/upload", files={"file": ("First.abc", SATB.encode(), "text/plain")}).json()
    second = client.post("/api/scores/upload", files={"file": ("Second.abc", SATB.encode(), "text/plain")}).json()
    for meta, day in ((first, "2026-01-01"), (second, "2026-01-02")):
        d = main.SCORES_DIR / meta["id"]
        main._write_meta(d, {**meta, "created": f"{day}T00:00:00+00:00"})
    rows = client.get("/api/scores").json()
    ids = [r["id"] for r in rows]
    assert sample["id"] not in ids
    assert ids.index(second["id"]) < ids.index(first["id"])
    assert [r["created"] for r in rows] == sorted((r["created"] for r in rows), reverse=True)
    assert _saved(client, first["id"])["status"] == "ready"
    assert "uploadKey" not in rows[0]


def test_an_edited_sample_is_saved(client):
    meta = client.post("/api/samples/ode-to-joy-satb.abc").json()
    client.put(f"/api/scores/{meta['id']}/text", json={"text": SATB, "format": "abc", "name": "Mine"})
    assert _saved(client, meta["id"])["name"] == "Mine"


def test_scores_from_before_the_date_was_recorded_are_listed(client):
    meta = client.post("/api/scores/upload", files={"file": ("Old.abc", SATB.encode(), "text/plain")}).json()
    d = main.SCORES_DIR / meta["id"]
    main._write_meta(d, {k: v for k, v in meta.items() if k != "created"})
    assert _saved(client, meta["id"])["created"].startswith("20")


def _failing_read(src, progress=None, handwritten=False):
    raise main.omr.OmrError("The ROG laptop couldn't be reached")


def test_a_scan_that_fails_is_kept_and_read_again_without_uploading(client, monkeypatch):
    monkeypatch.setattr(main.omr, "scan_to_musicxml", _failing_read)
    job = _await_scan(client, _scan_upload(client).json()["id"])
    score_id = job["scoreId"]
    row = _saved(client, score_id)
    assert (job["status"], row["status"]) == ("error", "unread") and "couldn't be reached" in row["error"]
    assert client.get(f"/api/scores/{score_id}/render").status_code == 409
    assert client.get(f"/api/scores/{score_id}/scan").content == b"png"

    monkeypatch.setattr(main.omr, "scan_to_musicxml", _fake_read)
    again = client.post(f"/api/scores/{score_id}/read")
    assert again.status_code == 202
    done = _await_scan(client, again.json()["id"])
    assert done["status"] == "done" and done["score"]["id"] == score_id
    assert client.get(f"/api/scores/{score_id}/render").status_code == 200
    row = _saved(client, score_id)
    assert row["status"] == "ready" and "error" not in row
    assert [j["scoreId"] for j in client.get("/api/scans").json()].count(score_id) == 1, "the failed attempt is replaced"
    assert client.post(f"/api/scores/{score_id}/read").status_code == 409


def test_reading_again_twice_starts_one_reading(client, monkeypatch):
    import threading

    monkeypatch.setattr(main.omr, "scan_to_musicxml", _failing_read)
    score_id = _await_scan(client, _scan_upload(client).json()["id"])["scoreId"]
    release, reads = threading.Event(), []

    def read(src, progress=None, handwritten=False):
        reads.append(1)
        assert release.wait(10)
        return _fake_read(src)

    monkeypatch.setattr(main.omr, "scan_to_musicxml", read)
    try:
        ids = {client.post(f"/api/scores/{score_id}/read").json()["id"] for _ in range(2)}
        assert len(ids) == 1
        assert _saved(client, score_id)["status"] == "reading"
    finally:
        release.set()
    _await_scan(client, ids.pop())
    assert len(reads) == 1


def test_an_upload_sent_again_after_a_restart_uses_the_kept_scan(client, monkeypatch):
    import uuid

    monkeypatch.setattr(main.omr, "scan_to_musicxml", _failing_read)
    key = uuid.uuid4().hex
    first = _await_scan(client, _scan_upload(client, key).json()["id"])
    main._scans.clear()
    monkeypatch.setattr(main.omr, "scan_to_musicxml", _fake_read)
    again = _await_scan(client, _scan_upload(client, key).json()["id"])
    assert again["status"] == "done" and again["score"]["id"] == first["scoreId"]


def test_reading_an_unknown_or_notation_score_is_refused(client, satb_id):
    assert client.post("/api/scores/nope/read").status_code == 404
    assert client.post(f"/api/scores/{satb_id}/read").status_code == 409


def _upload(client, name="Mine.abc"):
    return client.post("/api/scores/upload", files={"file": (name, SATB.encode(), "text/plain")}).json()["id"]


def test_rename(client):
    score_id = _upload(client)
    r = client.patch(f"/api/scores/{score_id}", json={"name": "  Evening hymn "})
    assert r.status_code == 200 and r.json()["name"] == "Evening hymn" and r.json()["renamed"] is True
    assert _saved(client, score_id)["name"] == "Evening hymn"
    # Editing the tune afterwards doesn't undo it
    client.put(f"/api/scores/{score_id}/text", json={"text": SATB, "format": "abc", "name": "From the T line"})
    assert client.get(f"/api/scores/{score_id}").json()["name"] == "Evening hymn"


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
def test_rename_needs_a_sensible_name(client, satb_id, name):
    assert client.patch(f"/api/scores/{satb_id}", json={"name": name}).status_code == 422


def test_renaming_or_deleting_an_unknown_score_is_404(client):
    for score_id in ("nope", "0" * 32):
        assert client.patch(f"/api/scores/{score_id}", json={"name": "a"}).status_code == 404
        assert client.delete(f"/api/scores/{score_id}").status_code == 404


def test_delete_removes_only_that_score_and_its_files(client):
    gone, kept = _upload(client, "Gone.abc"), _upload(client, "Kept.abc")
    client.get(f"/api/scores/{gone}/score.mid")
    assert client.delete(f"/api/scores/{gone}").status_code == 204
    assert not (main.SCORES_DIR / gone).exists()
    assert _saved(client, gone) is None and client.get(f"/api/scores/{gone}").status_code == 404
    assert _saved(client, kept) and client.get(f"/api/scores/{kept}/render").status_code == 200


def test_a_scan_being_read_can_be_renamed_but_not_deleted(client, monkeypatch):
    import threading

    release, started = threading.Event(), threading.Event()

    def read(src, progress=None, handwritten=False):
        started.set()
        assert release.wait(10)
        return _fake_read(src)

    monkeypatch.setattr(main.omr, "scan_to_musicxml", read)
    job = _scan_upload(client).json()
    score_id = job["scoreId"]
    try:
        assert started.wait(10)
        assert client.delete(f"/api/scores/{score_id}").status_code == 409
        assert client.patch(f"/api/scores/{score_id}", json={"name": "Renamed"}).status_code == 200
    finally:
        release.set()
    done = _await_scan(client, job["id"])
    assert done["score"]["name"] == "Renamed" and done["name"] == "Renamed.png"
    assert client.delete(f"/api/scores/{score_id}").status_code == 204
    assert all(j["scoreId"] != score_id for j in client.get("/api/scans").json()), "its finished job goes too"


def test_a_scan_lists_the_bars_that_do_not_add_up(client, monkeypatch, satb_id):
    def read(src, progress=None, handwritten=False):
        out, reader = _fake_read(src)
        xml = out.read_text()
        at = xml.index("<duration>", xml.index('<measure', xml.index("<measure") + 1))
        out.write_text(xml[:at] + "<duration>99" + xml[xml.index("</duration>", at) :])
        return out, reader

    monkeypatch.setattr(main.omr, "scan_to_musicxml", read)
    score_id = _await_scan(client, _scan_upload(client).json()["id"])["score"]["id"]
    bars = client.get(f"/api/scores/{score_id}/info").json()["checkBars"]
    assert [b["index"] for b in bars] == [1] and bars[0]["parts"][0]["part"] == 1
    assert "checkBars" not in client.get(f"/api/scores/{satb_id}/info").json(), "only scans are checked"


def _spy_read(monkeypatch):
    seen = []

    def read(src, progress=None, handwritten=False):
        seen.append(handwritten)
        return _fake_read(src, progress, handwritten)

    monkeypatch.setattr(main.omr, "scan_to_musicxml", read)
    return seen


def test_upload_as_handwriting_reads_with_the_handwriting_route(client, monkeypatch):
    seen = _spy_read(monkeypatch)
    r = client.post("/api/scans", files={"file": ("p.png", b"png", "image/png")}, data={"kind": "handwritten"})
    assert r.status_code == 202
    job = _await_scan(client, r.json()["id"])
    assert job["status"] == "done", job
    assert seen == [True]
    assert job["score"]["handwritten"] is True and job["score"]["reader"] == "h-1"
    plain = _await_scan(client, _scan_upload(client).json()["id"])
    assert seen == [True, False] and "reader" not in plain["score"] and "handwritten" not in plain["score"]
    assert client.post("/api/scans", files={"file": ("p.png", b"png", "image/png")}, data={"kind": "x"}).status_code == 422


def test_read_again_as_handwriting(client, monkeypatch):
    monkeypatch.setattr(main.omr, "scan_to_musicxml", _failing_read)
    score_id = _await_scan(client, _scan_upload(client).json()["id"])["scoreId"]
    seen = _spy_read(monkeypatch)
    again = client.post(f"/api/scores/{score_id}/read", json={"handwritten": True})
    assert again.status_code == 202
    done = _await_scan(client, again.json()["id"])
    assert done["status"] == "done", done
    assert seen == [True]
    assert done["score"]["handwritten"] is True and done["score"]["reader"] == "h-1"


def test_score_info_names_the_reader(client, monkeypatch):
    _spy_read(monkeypatch)
    hw = client.post("/api/scans", files={"file": ("p.png", b"png", "image/png")}, data={"kind": "handwritten"}).json()
    hw_id = _await_scan(client, hw["id"])["score"]["id"]
    assert client.get(f"/api/scores/{hw_id}/info").json()["reader"] == "h-1"
    printed_id = _await_scan(client, _scan_upload(client).json()["id"])["score"]["id"]
    assert "reader" not in client.get(f"/api/scores/{printed_id}/info").json()


def test_printed_scan_without_staff_says_no_staff(client, monkeypatch, tmp_path):
    import subprocess

    monkeypatch.setattr(main.omr, "_rog_client", lambda: None)
    monkeypatch.setattr(main.omr, "_homr", lambda: "/usr/bin/homr")
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="RuntimeError: No staffs found")
    )
    job = _await_scan(client, _scan_upload(client).json()["id"])
    assert job["status"] == "error" and job["noStaff"] is True
    monkeypatch.setattr(main.omr, "_homr", lambda: None)
    other = _await_scan(client, _scan_upload(client).json()["id"])
    assert other["status"] == "error" and "noStaff" not in other


def test_meter_edit_can_be_undone(client):
    xml = ET.tostring(
        ET.fromstring(
            '<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>V</part-name></score-part></part-list>'
            '<part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
            "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>"
            "</part></score-partwise>"
        )
    )
    sid = client.post("/api/scores/upload", files={"file": ("m.musicxml", xml, "application/xml")}).json()["id"]
    client.post(f"/api/scores/{sid}/edit")
    r = client.post(f"/api/scores/{sid}/edit/meter", json={"bar": 0, "beats": 3, "beatType": 4})
    assert r.status_code == 200 and r.json()["undo"] == 1
    src = main.SCORES_DIR / sid / "source.musicxml"
    assert "<beats>3</beats>" in src.read_text()
    assert client.post(f"/api/scores/{sid}/edit/meter", json={"bar": 0, "beats": 17, "beatType": 7}).status_code == 422
    assert client.post(f"/api/scores/{sid}/edit/undo").json()["undo"] == 0
    assert "<beats>4</beats>" in src.read_text()
