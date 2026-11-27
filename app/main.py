"""HTTP API + static UI."""

import json
import re
import shutil
import threading
import uuid
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi import Path as Path_
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import abc, analysis, engrave, omr, synth
from .config import MAX_UPLOAD_MB, NOTATION_EXT, SAMPLES_DIR, SCAN_EXT, SCORES_DIR, SOUNDFONT, WEB_DIR

NOTES_DIR = SCORES_DIR.parent / "notes"


def _sweep_temp_files() -> None:
    for root in (SCORES_DIR, NOTES_DIR):
        if root.is_dir():
            for tmp in root.rglob("*.part*"):
                if tmp.is_file() and (tmp.name.endswith(".part") or tmp.name.endswith(".part.wav")):
                    tmp.unlink(missing_ok=True)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    SCORES_DIR.mkdir(parents=True, exist_ok=True)
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    _sweep_temp_files()
    yield
    _sweep_temp_files()


app = FastAPI(title="Sheet Piano", version="1.0.0", lifespan=lifespan)
SCORES_DIR.mkdir(parents=True, exist_ok=True)

_locks: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()
_locks_guard = threading.Lock()
ID_RE = re.compile(r"^[0-9a-f]{32}$")
Transpose = Annotated[int, Query(ge=-24, le=24)]


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _score_dir(score_id: str) -> Path:
    if not ID_RE.match(score_id):
        raise HTTPException(404, "Unknown score")
    d = SCORES_DIR / score_id
    if not (d / "meta.json").exists():
        raise HTTPException(404, "Unknown score")
    return d


def _meta(d: Path) -> dict[str, Any]:
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def _source(d: Path) -> Path:
    return d / _meta(d)["source"]


def _notation(d: Path) -> Path:
    """The file Verovio should engrave. Multi-voice ABC goes through music21 -> MusicXML first."""
    src = _source(d)
    if src.suffix != ".abc" or abc.voice_count(src) <= 1:
        return src
    out = d / "cache_src.musicxml"
    with _lock(d.name + ":abc"):
        if not out.exists() or out.stat().st_mtime_ns < src.stat().st_mtime_ns:
            try:
                abc.to_musicxml(src, out)
            except Exception as exc:
                out.unlink(missing_ok=True)
                raise HTTPException(422, f"Couldn't read this ABC: {str(exc).split('. tPrev')[0][:300]}") from exc
    return out


def _clear_cache(d: Path) -> None:
    for f in d.glob("cache_*"):
        f.unlink(missing_ok=True)


def _create(name: str, ext: str, data: bytes, origin: str) -> dict[str, Any]:
    score_id = uuid.uuid4().hex
    d = SCORES_DIR / score_id
    d.mkdir(parents=True)
    src = d / f"source{ext}"
    src.write_bytes(data)
    meta: dict[str, Any] = {
        "id": score_id,
        "name": name,
        "format": NOTATION_EXT.get(ext, ext.lstrip(".")),
        "origin": origin,
        "source": src.name,
    }
    if ext in SCAN_EXT:
        try:
            xml = omr.scan_to_musicxml(src)
        except omr.OmrError as exc:
            shutil.rmtree(d, ignore_errors=True)
            raise HTTPException(422, str(exc)) from exc
        meta.update(format="musicxml", origin="omr", source=xml.name, scan=src.name)
    _write_bytes_atomic(d / "meta.json", json.dumps(meta).encode("utf-8"))
    return meta


def _safe_name(filename: str | None) -> tuple[str, str]:
    p = Path(filename or "score")
    return (p.stem[:120] or "score"), p.suffix.lower()


# ---------- API ----------


def _ai_worker_status(force: bool = False) -> dict[str, Any]:
    try:
        from . import rog_client  # type: ignore[attr-defined]
    except ImportError:
        return {
            "configured": False,
            "online": False,
            "url": None,
            "gpu": None,
            "models": [],
            "latencyMs": None,
            "error": None,
        }
    return rog_client.status(force=force)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "soundfont": {"ready": synth.soundfont_ready(), "file": SOUNDFONT.name},
        "omr": omr.available(),
        "expressive": True,
        "aiWorker": _ai_worker_status(force=False),
        "formats": sorted(set(NOTATION_EXT) | SCAN_EXT),
        "clefs": list(engrave.CLEFS),
    }


@app.get("/api/ai/status")
def ai_status() -> dict[str, Any]:
    return _ai_worker_status(force=True)


def _sample_title(f: Path) -> str:
    if f.suffix.lower() == ".abc":
        m = re.search(r"^T:\s*(.+)$", f.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            return m.group(1).strip()
    return f.stem.replace("-", " ").replace("_", " ").capitalize()


@app.get("/api/samples")
def samples() -> list[dict[str, str]]:
    return [
        {"file": f.name, "name": _sample_title(f), "format": NOTATION_EXT[f.suffix.lower()]}
        for f in sorted(SAMPLES_DIR.glob("*"))
        if f.suffix.lower() in NOTATION_EXT
    ]


@app.post("/api/samples/{file}")
def open_sample(file: str) -> dict[str, Any]:
    f = (SAMPLES_DIR / file).resolve()
    if f.parent != SAMPLES_DIR.resolve() or not f.is_file() or f.suffix.lower() not in NOTATION_EXT:
        raise HTTPException(404, "Unknown sample")
    return _create(_sample_title(f), f.suffix.lower(), f.read_bytes(), "sample")


@app.post("/api/scores/upload")
def upload(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    try:
        name, ext = _safe_name(file.filename)
        if ext not in NOTATION_EXT and ext not in SCAN_EXT:
            raise HTTPException(
                415,
                f"Can't open {ext or 'files without an extension'}. Use MusicXML, MXL, ABC, MEI, Humdrum, PNG, JPG or PDF.",
            )
        max_bytes = MAX_UPLOAD_MB * 1024 * 1024
        chunks: list[bytes] = []
        total = 0
        while chunk := file.file.read(1 << 20):
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB.")
            chunks.append(chunk)
        if total == 0:
            raise HTTPException(422, "Uploaded file is empty.")
        return _create(name, ext, b"".join(chunks), "upload")
    finally:
        file.file.close()


class TextScore(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    format: Literal["abc", "musicxml", "mei", "humdrum"] = "abc"
    name: str = ""


EXT_FOR = {"abc": ".abc", "musicxml": ".musicxml", "mei": ".mei", "humdrum": ".krn"}


@app.post("/api/scores/text")
def create_text(body: TextScore) -> dict[str, Any]:
    return _create(body.name[:120] or "Untitled", EXT_FOR[body.format], body.text.encode("utf-8"), "editor")


@app.put("/api/scores/{score_id}/text")
def update_text(score_id: str, body: TextScore) -> dict[str, Any]:
    d = _score_dir(score_id)
    meta = _meta(d)
    if meta["origin"] == "omr":
        raise HTTPException(409, "Scanned scores are edited as MusicXML; download and re-upload instead.")
    with _lock(score_id):
        old = d / meta["source"]
        new = d / f"source{EXT_FOR[body.format]}"
        _write_bytes_atomic(new, body.text.encode("utf-8"))
        meta.update(source=new.name, format=body.format, name=body.name[:120] or meta["name"])
        _write_bytes_atomic(d / "meta.json", json.dumps(meta).encode("utf-8"))
        if old != new:
            old.unlink(missing_ok=True)
        _clear_cache(d)
    return meta


@app.get("/api/scores/{score_id}")
def get_score(score_id: str) -> dict[str, Any]:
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
    expressive: bool = True,
) -> dict[str, Any]:
    d = _score_dir(score_id)
    try:
        return engrave.engrave(
            _notation(d),
            transpose=transpose,
            page_width=width,
            scale=scale,
            clefs=_parse_clefs(clefs),
            expressive=expressive,
        )
    except engrave.EngraveError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/scores/{score_id}/info")
def info(score_id: str) -> dict[str, Any]:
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


def _mix_key(transpose: int, mute: frozenset[int], expressive: bool = True) -> str:
    return (
        f"t{transpose}"
        + (f"_m{'-'.join(map(str, sorted(mute)))}" if mute else "")
        + ("" if expressive else "_straight")
    )


def _midi(d: Path, transpose: int, mute: frozenset[int] = frozenset(), expressive: bool = True) -> Path:
    out = d / f"cache_{_mix_key(transpose, mute, expressive)}.mid"
    if not out.exists():
        try:
            _write_bytes_atomic(
                out, engrave.midi_bytes(_notation(d), transpose=transpose, mute=mute, expressive=expressive)
            )
        except engrave.EngraveError as exc:
            raise HTTPException(422, str(exc)) from exc
    return out


@app.get("/api/scores/{score_id}/score.mid")
def midi(score_id: str, transpose: Transpose = 0, mute: Mute = "", expressive: bool = True) -> FileResponse:
    d = _score_dir(score_id)
    with _lock(score_id):
        path = _midi(d, transpose, _parse_mute(mute), expressive=expressive)
    return FileResponse(path, media_type="audio/midi", filename=f"{_meta(d)['name']}.mid")


@app.get("/api/scores/{score_id}/audio.wav")
def audio(
    score_id: str,
    transpose: Transpose = 0,
    mute: Mute = "",
    download: bool = False,
    expressive: bool = True,
) -> FileResponse:
    d = _score_dir(score_id)
    muted = _parse_mute(mute)
    wav = d / f"cache_{_mix_key(transpose, muted, expressive)}.wav"
    with _lock(score_id):
        if not wav.exists():
            try:
                synth.render_wav(_midi(d, transpose, muted, expressive=expressive), wav)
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
    scan_path = d / Path(meta["scan"]).name
    if not scan_path.is_file():
        raise HTTPException(404, "Scan file not found.")
    return FileResponse(scan_path)


class _CacheUIMiddleware:
    """Pure ASGI cache header middleware: zero task/buffering overhead on /api/* streams."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        async def send_with_cache(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if path.startswith("/assets/") and message["status"] == 200:
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
                else:
                    headers.setdefault("Cache-Control", "no-cache")
            await send(message)

        await self.app(scope, receive, send_with_cache)


app.add_middleware(_CacheUIMiddleware)


def _mount_frontend(target_app: FastAPI, directory: Path) -> None:
    # Low-priority routes: API paths above always win. Mounted only when the built UI directory exists,
    # avoiding Starlette StaticFiles.check_config() RuntimeError on 404s before `npm run build` has run.
    if directory.is_dir():
        target_app.frontend("/", directory=directory)


_mount_frontend(app, WEB_DIR)
