"""HTTP API + static UI."""

import json
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi import Path as Path_
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import abc, analysis, engrave, omr, synth
from .config import MAX_UPLOAD_MB, NOTATION_EXT, SAMPLES_DIR, SCAN_EXT, SCORES_DIR, SOUNDFONT, WEB_DIR

app = FastAPI(title="Sheet Piano", version="1.0.0")
SCORES_DIR.mkdir(parents=True, exist_ok=True)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
ID_RE = re.compile(r"^[0-9a-f]{32}$")
Transpose = Annotated[int, Query(ge=-24, le=24)]


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _score_dir(score_id: str) -> Path:
    if not ID_RE.match(score_id):
        raise HTTPException(404, "Unknown score")
    d = SCORES_DIR / score_id
    if not (d / "meta.json").exists():
        raise HTTPException(404, "Unknown score")
    return d


def _meta(d: Path) -> dict:
    return json.loads((d / "meta.json").read_text())


def _source(d: Path) -> Path:
    return d / _meta(d)["source"]


def _notation(d: Path) -> Path:
    """The file Verovio should engrave. Multi-voice ABC goes through music21 -> MusicXML first."""
    src = _source(d)
    if src.suffix != ".abc" or abc.voice_count(src) <= 1:
        return src
    out = d / "cache_src.musicxml"
    with _lock(d.name + ":abc"):
        if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
            try:
                abc.to_musicxml(src, out)
            except Exception as exc:
                out.unlink(missing_ok=True)
                raise HTTPException(422, f"Couldn't read this ABC: {str(exc).split('. tPrev')[0][:300]}") from exc
    return out


def _clear_cache(d: Path) -> None:
    for f in d.glob("cache_*"):
        f.unlink(missing_ok=True)


def _create(name: str, ext: str, data: bytes, origin: str) -> dict:
    score_id = uuid.uuid4().hex
    d = SCORES_DIR / score_id
    d.mkdir(parents=True)
    src = d / f"source{ext}"
    src.write_bytes(data)
    meta = {"id": score_id, "name": name, "format": NOTATION_EXT.get(ext, ext.lstrip(".")), "origin": origin, "source": src.name}
    if ext in SCAN_EXT:
        try:
            xml = omr.scan_to_musicxml(src)
        except omr.OmrError as exc:
            shutil.rmtree(d, ignore_errors=True)
            raise HTTPException(422, str(exc)) from exc
        meta.update(format="musicxml", origin="omr", source=xml.name, scan=src.name)
    (d / "meta.json").write_text(json.dumps(meta))
    return meta


def _safe_name(filename: str | None) -> tuple[str, str]:
    p = Path(filename or "score")
    return (p.stem[:120] or "score"), p.suffix.lower()


# ---------- API ----------


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "soundfont": {"ready": synth.soundfont_ready(), "file": SOUNDFONT.name},
        "omr": omr.available(),
        "formats": sorted(set(NOTATION_EXT) | SCAN_EXT),
        "clefs": list(engrave.CLEFS),
    }


def _sample_title(f: Path) -> str:
    if f.suffix.lower() == ".abc":
        m = re.search(r"^T:\s*(.+)$", f.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            return m.group(1).strip()
    return f.stem.replace("-", " ").replace("_", " ").capitalize()


@app.get("/api/samples")
def samples() -> list[dict]:
    return [
        {"file": f.name, "name": _sample_title(f), "format": NOTATION_EXT[f.suffix.lower()]}
        for f in sorted(SAMPLES_DIR.glob("*"))
        if f.suffix.lower() in NOTATION_EXT
    ]


@app.post("/api/samples/{file}")
def open_sample(file: str) -> dict:
    f = (SAMPLES_DIR / file).resolve()
    if f.parent != SAMPLES_DIR.resolve() or not f.is_file() or f.suffix.lower() not in NOTATION_EXT:
        raise HTTPException(404, "Unknown sample")
    return _create(_sample_title(f), f.suffix.lower(), f.read_bytes(), "sample")


@app.post("/api/scores/upload")
def upload(file: Annotated[UploadFile, File()]) -> dict:
    name, ext = _safe_name(file.filename)
    if ext not in NOTATION_EXT and ext not in SCAN_EXT:
        raise HTTPException(415, f"Can't open {ext or 'files without an extension'}. Use MusicXML, MXL, ABC, MEI, PNG, JPG or PDF.")
    data = file.file.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB.")
    return _create(name, ext, data, "upload")


class TextScore(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    format: Literal["abc", "musicxml", "mei", "humdrum"] = "abc"
    name: str = ""


EXT_FOR = {"abc": ".abc", "musicxml": ".musicxml", "mei": ".mei", "humdrum": ".krn"}


@app.post("/api/scores/text")
def create_text(body: TextScore) -> dict:
    return _create(body.name[:120] or "Untitled", EXT_FOR[body.format], body.text.encode(), "editor")


@app.put("/api/scores/{score_id}/text")
def update_text(score_id: str, body: TextScore) -> dict:
    d = _score_dir(score_id)
    meta = _meta(d)
    if meta["origin"] == "omr":
        raise HTTPException(409, "Scanned scores are edited as MusicXML; download and re-upload instead.")
    with _lock(score_id):
        old = d / meta["source"]
        new = d / f"source{EXT_FOR[body.format]}"
        if old != new:
            old.unlink(missing_ok=True)
        new.write_text(body.text, encoding="utf-8")
        meta.update(source=new.name, format=body.format, name=body.name[:120] or meta["name"])
        (d / "meta.json").write_text(json.dumps(meta))
        _clear_cache(d)
    return meta


@app.get("/api/scores/{score_id}")
def get_score(score_id: str) -> dict:
    return _meta(_score_dir(score_id))


@app.get("/api/scores/{score_id}/text")
def get_text(score_id: str) -> JSONResponse:
    d = _score_dir(score_id)
    src = _source(d)
    if src.suffix == ".mxl":
        raise HTTPException(409, "Compressed MXL can't be shown as text.")
    return JSONResponse({"text": src.read_text(encoding="utf-8", errors="replace"), "format": _meta(d)["format"]})


@app.get("/api/scores/{score_id}/render")
def render(
    score_id: str,
    transpose: Transpose = 0,
    width: Annotated[int, Query(ge=300, le=60000)] = 2100,
    scale: Annotated[int, Query(ge=15, le=120)] = 40,
    clefs: Annotated[str, Query(max_length=400, description="per staff, e.g. 2:alto,3:tenor")] = "",
) -> dict:
    d = _score_dir(score_id)
    try:
        return engrave.engrave(
            _notation(d), transpose=transpose, page_width=width, scale=scale, clefs=_parse_clefs(clefs)
        )
    except engrave.EngraveError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/scores/{score_id}/info")
def info(score_id: str) -> dict:
    d = _score_dir(score_id)
    try:
        return analysis.describe(_notation(d))
    except HTTPException as exc:
        return {"error": exc.detail}
    except Exception as exc:  # music21 raises many exception types for odd input
        return {"error": f"Couldn't analyse this score: {exc}"}


def _parse_clefs(value: str) -> dict[int, str]:
    out: dict[int, str] = {}
    for item in filter(None, value.split(",")):
        n, _, name = item.partition(":")
        if not n.strip().isdigit() or name.strip() not in engrave.CLEFS:
            raise HTTPException(422, f"Unknown clef setting '{item}'. Use staff:clef with one of {', '.join(engrave.CLEFS)}.")
        out[int(n)] = name.strip()
    return out


def _parse_mute(value: str) -> frozenset[int]:
    try:
        return frozenset(int(v) for v in value.split(",") if v.strip())
    except ValueError as exc:
        raise HTTPException(422, "mute is a comma-separated list of staff numbers, e.g. 5,6") from exc


Mute = Annotated[str, Query(max_length=200, description="staff numbers to silence, e.g. 5,6")]


def _mix_key(transpose: int, mute: frozenset[int]) -> str:
    return f"t{transpose}" + (f"_m{'-'.join(map(str, sorted(mute)))}" if mute else "")


def _midi(d: Path, transpose: int, mute: frozenset[int] = frozenset()) -> Path:
    out = d / f"cache_{_mix_key(transpose, mute)}.mid"
    if not out.exists():
        try:
            out.write_bytes(engrave.midi_bytes(_notation(d), transpose=transpose, mute=mute))
        except engrave.EngraveError as exc:
            raise HTTPException(422, str(exc)) from exc
    return out


@app.get("/api/scores/{score_id}/score.mid")
def midi(score_id: str, transpose: Transpose = 0, mute: Mute = "") -> FileResponse:
    d = _score_dir(score_id)
    with _lock(score_id):
        path = _midi(d, transpose, _parse_mute(mute))
    return FileResponse(path, media_type="audio/midi", filename=f"{_meta(d)['name']}.mid")


@app.get("/api/scores/{score_id}/audio.wav")
def audio(score_id: str, transpose: Transpose = 0, mute: Mute = "", download: bool = False) -> FileResponse:
    d = _score_dir(score_id)
    muted = _parse_mute(mute)
    wav = d / f"cache_{_mix_key(transpose, muted)}.wav"
    with _lock(score_id):
        if not wav.exists():
            try:
                synth.render_wav(_midi(d, transpose, muted), wav)
            except synth.SynthError as exc:
                raise HTTPException(503, str(exc)) from exc
    return FileResponse(
        wav, media_type="audio/wav", filename=f"{_meta(d)['name']} (grand piano).wav" if download else None
    )


@app.get("/api/scores/{score_id}/score.musicxml")
def musicxml(score_id: str, transpose: Transpose = 0) -> FileResponse:
    d = _score_dir(score_id)
    meta = _meta(d)
    src = _source(d)
    if meta["format"] == "musicxml" and src.suffix != ".mxl" and transpose == 0:
        out = src
    else:
        out = d / f"cache_t{transpose}.musicxml"
        with _lock(score_id):
            if not out.exists():
                try:
                    if src.suffix == ".abc":
                        abc.to_musicxml(src, out, transpose)
                    else:
                        analysis.to_musicxml(src, out, transpose)
                except Exception as exc:
                    raise HTTPException(422, f"Couldn't convert to MusicXML: {exc}") from exc
    return FileResponse(out, media_type="application/vnd.recordare.musicxml+xml", filename=f"{meta['name']}.musicxml")


NOTES_DIR = SCORES_DIR.parent / "notes"


@app.get("/api/note/{pitch}.wav")
def note(pitch: Annotated[int, Path_(ge=21, le=108)]) -> FileResponse:
    """One Salamander piano note (A0..C8) for auditioning notes, chords and keys. Rendered once, then cached."""
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    wav = NOTES_DIR / f"{pitch}.wav"
    with _lock(f"note:{pitch}"):
        if not wav.exists():
            mid = NOTES_DIR / f"{pitch}.mid"
            mid.write_bytes(engrave.single_note_midi(pitch))
            try:
                synth.render_wav(mid, wav)
            except synth.SynthError as exc:
                raise HTTPException(503, str(exc)) from exc
            finally:
                mid.unlink(missing_ok=True)
    return FileResponse(wav, media_type="audio/wav", headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/api/scores/{score_id}/scan")
def scan(score_id: str) -> FileResponse:
    d = _score_dir(score_id)
    meta = _meta(d)
    if "scan" not in meta:
        raise HTTPException(404, "This score wasn't made from a scan.")
    return FileResponse(d / meta["scan"])


@app.middleware("http")
async def cache_ui(request, call_next):
    # Vite puts a content hash in every /assets/ file name, so those never change: cache them for a year.
    # index.html and the rest revalidate (ETag) so a rebuilt UI shows up on the next load.
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/assets/") and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif not path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


# Low-priority routes: API paths above always win. check_dir=False lets the API (and its tests) run
# before the UI has been built.
app.frontend("/", directory=WEB_DIR, check_dir=False)
