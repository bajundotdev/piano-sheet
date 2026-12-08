"""HTTP API + static UI."""

import hashlib
import importlib.metadata
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
import weakref
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi import Path as Path_
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, StringConstraints
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import abc, access, analysis, barcheck, config, edit, engrave, guesses, login, omr, place, printed, silent, staffnames, stems, synth
from .config import MAX_UPLOAD_MB, NOTATION_EXT, SAMPLES_DIR, SCAN_EXT, SCORES_DIR, SOUNDFONT, WEB_DIR

log = logging.getLogger("uvicorn.error")  # shows in `docker compose logs app`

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
    if config.WARM_NOTES:
        threading.Thread(target=_warm_notes, daemon=True, name="warm-notes").start()
    yield
    _sweep_temp_files()


app = FastAPI(title="Piano Sheet", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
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
    meta = _meta(d)
    if meta.get("unread"):
        raise HTTPException(409, "This scan hasn't been read yet. Choose it under Saved to read it.")
    return d / meta["source"]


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


def _write_meta(d: Path, meta: dict[str, Any]) -> None:
    _write_bytes_atomic(d / "meta.json", json.dumps(meta).encode("utf-8"))


def _save(
    name: str, ext: str, data: bytes, origin: str, upload_key: str | None = None, handwritten: bool = False
) -> dict[str, Any]:
    """Keep a file as a score. A scan is kept before it is read, so a failed reading doesn't cost the upload."""
    score_id = uuid.uuid4().hex
    d = SCORES_DIR / score_id
    d.mkdir(parents=True)
    src = d / f"source{ext}"
    _write_bytes_atomic(src, data)
    meta: dict[str, Any] = {
        "id": score_id,
        "name": name,
        "format": NOTATION_EXT.get(ext, ext.lstrip(".")),
        "origin": origin,
        "source": src.name,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if upload_key:
        meta["uploadKey"] = upload_key
    if ext in SCAN_EXT:
        meta.update(origin="omr", scan=src.name, unread=True)
        if handwritten:
            meta["handwritten"] = True
    _write_meta(d, meta)
    return meta


class _ScanFailed(HTTPException):
    """A scan that couldn't be read. no_staff: the picture has no staff to read."""

    def __init__(self, detail: str, no_staff: bool = False) -> None:
        super().__init__(422, detail)
        self.no_staff = no_staff


def _read_scan(score_id: str, progress: Callable[[str, int, int], None] | None = None) -> dict[str, Any]:
    """Turn a kept scan into notation."""
    d = _score_dir(score_id)
    meta = _meta(d)
    src = d / Path(meta["scan"]).name
    try:
        xml, reader = omr.scan_to_musicxml(src, progress, bool(meta.get("handwritten", False)))
    except omr.OmrError as exc:
        log.warning(
            "Scan %s%s (%d bytes) could not be read: %s", meta["name"], src.suffix, src.stat().st_size, exc
        )
        with _lock(score_id):
            _write_meta(d, {**_meta(d), "error": str(exc)})
        raise _ScanFailed(str(exc), no_staff=exc.no_staff) from exc
    try:
        if changed := silent.mend(xml):
            log.info("Scan %s%s: %d silent bars follow the other parts now", meta["name"], src.suffix, changed)
    except (ET.ParseError, ValueError, OSError) as exc:
        log.warning("The silent bars of %s couldn't be checked: %s", meta["name"], exc)
    with _lock(score_id):
        meta = _meta(d)  # it may have been renamed during the reading
        meta.update(format="musicxml", source=xml.name)
        meta.pop("unread", None)
        meta.pop("error", None)
        if reader:
            meta["reader"] = reader
        else:
            meta.pop("reader", None)
        _write_meta(d, meta)
    return meta


def _create(name: str, ext: str, data: bytes, origin: str) -> dict[str, Any]:
    meta = _save(name, ext, data, origin)
    return _read_scan(meta["id"]) if meta.get("unread") else meta


def _safe_name(filename: str | None) -> tuple[str, str]:
    p = Path(filename or "score")
    return (p.stem[:120] or "score"), p.suffix.lower()


# ---------- who is there ----------


def _role(request: Request) -> str:
    return request.scope.get("role", access.GUEST)


Role = Annotated[str, Depends(_role)]


def _for_guests(meta: dict[str, Any]) -> bool:
    """Guests have every score of the admin's that can be read, except the ones hidden from them."""
    return meta.get("shared", True) is True and not meta.get("unread")


def _shared(score_id: str) -> bool:
    try:
        meta = _meta(_score_dir(score_id))
    except (HTTPException, OSError, ValueError):
        return False
    return _for_guests(meta)


def _for(role: str, meta: dict[str, Any]) -> dict[str, Any]:
    """What a role is told about a score."""
    if role == access.ADMIN:
        return meta
    return {k: meta[k] for k in ("id", "name", "format", "origin", "renamed", "created") if k in meta} | {"source": ""}


# ---------- API ----------


@app.get("/api/session")
def session(request: Request, role: Role) -> JSONResponse:
    signed_in = {"signedIn": True} if request.scope.get("signed_in") else {}
    return JSONResponse({"role": role} | signed_in, headers={"Cache-Control": "no-store"})


_PRIVATE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}


def _by_https(request: Request) -> bool:
    return "https" in (request.url.scheme, request.headers.get("x-forwarded-proto", "").lower())


@app.get("/admin", include_in_schema=False)
def admin_page(role: Role) -> Response:
    """The app for who is the admin, and the way to sign in for everyone else."""
    if role == access.ADMIN and _INDEX.is_file():
        return FileResponse(_INDEX, media_type="text/html", headers=_PRIVATE)
    if not login.available():
        raise HTTPException(404, "Not Found")
    return HTMLResponse(login.page(), headers=_PRIVATE)


@app.get("/admin/login", include_in_schema=False)
def admin_login_page() -> Response:
    """Where a wrong try leaves the address."""
    return RedirectResponse("/admin", 303, headers=_PRIVATE)


@app.post("/admin/login", include_in_schema=False)
async def admin_login(request: Request) -> Response:
    if not login.available():
        raise HTTPException(404, "Not Found")
    if not _by_https(request):
        raise HTTPException(403, "Signing in needs https.")
    length = request.headers.get("content-length", "")
    if not length.isdigit() or int(length) > 4096:
        raise HTTPException(413, "Too long")
    sent = parse_qs((await request.body()).decode("utf-8", "replace"), max_num_fields=8)
    name, password = (sent.get(k, [""])[0][:200] for k in ("name", "password"))
    who = login.caller(request.client.host if request.client else "", request.headers.get("cf-connecting-ip"))
    try:
        token = await run_in_threadpool(login.sign_in, name, password, who)
    except login.Busy:
        log.warning("Signing in refused after too many tries, from %s", who)
        return HTMLResponse(login.page("Too many tries. Wait 15 minutes and try again."), 429, headers=_PRIVATE)
    if token is None:
        log.warning("Wrong name or password, from %s", who)
        return HTMLResponse(login.page("The name or the password is wrong."), 401, headers=_PRIVATE)
    log.info("Signed in, from %s", who)
    answer = RedirectResponse("/admin", 303, headers=_PRIVATE)
    answer.set_cookie(login.COOKIE, token, max_age=login.SESSION_S, path="/", secure=True, httponly=True, samesite="lax")
    return answer


@app.post("/admin/logout", include_in_schema=False)
def admin_logout(request: Request) -> Response:
    login.sign_out(access.cookie(request.scope))
    answer = RedirectResponse("/admin", 303, headers=_PRIVATE)
    answer.delete_cookie(login.COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return answer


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
def health(role: Role) -> dict[str, Any]:
    if role != access.ADMIN:
        return {"ok": True, "soundfont": {"ready": synth.soundfont_ready()}, "expressive": True}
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


def _sample_for_all(f: Path) -> dict[str, Any]:
    """The one copy of a sample that all guests open; the admin gets copies to change."""
    data = f.read_bytes()
    score_id = hashlib.blake2b(b"sample\0" + f.name.encode() + b"\0" + data, digest_size=16).hexdigest()
    with _lock(f"sample:{score_id}"):
        d = SCORES_DIR / score_id
        if (d / "meta.json").exists():
            return _meta(d)
        d.mkdir(parents=True, exist_ok=True)
        ext = f.suffix.lower()
        _write_bytes_atomic(d / f"source{ext}", data)
        meta = {
            "id": score_id,
            "name": _sample_title(f),
            "format": NOTATION_EXT[ext],
            "origin": "sample",
            "source": f"source{ext}",
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
            "shared": True,
        }
        _write_meta(d, meta)
        return meta


@app.post("/api/samples/{file}")
def open_sample(file: str, role: Role) -> dict[str, Any]:
    f = (SAMPLES_DIR / file).resolve()
    if f.parent != SAMPLES_DIR.resolve() or not f.is_file() or f.suffix.lower() not in NOTATION_EXT:
        raise HTTPException(404, "Unknown sample")
    if role != access.ADMIN:
        return _for(role, _sample_for_all(f))
    return _create(_sample_title(f), f.suffix.lower(), f.read_bytes(), "sample")


@app.post("/api/scores/upload")
def upload(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    name, ext, data = _receive(file)
    return _create(name, ext, data, "upload")


def _receive(file: UploadFile) -> tuple[str, str, bytes]:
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
        return name, ext, b"".join(chunks)
    finally:
        file.file.close()


# Reading a scan takes minutes, so it runs in the background. The page lists these jobs to show progress, which
# is why a refresh or another tab doesn't disturb a scan. Finished ones stay until opened or dismissed.
SCAN_TTL_S = 24 * 3600.0
_scans: dict[str, dict[str, Any]] = {}
_scans_lock = threading.Lock()


def _scan_percent(stage: str, page: int, pages: int) -> float:
    """Overall progress: the browser's upload is the first 10 %, reading the pages 15 to 90 %."""
    if stage == "reading":
        return 15 + 75 * (max(page, 1) - 0.5) / max(pages, 1)
    return {"sending": 10.0, "queued": 12.0, "starting": 15.0, "annotating": 92.0}.get(stage, 10.0)


def _public_scan(scan: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in scan.items() if k != "updated"}


def _run_scan(scan_id: str, score_id: str, name: str) -> None:
    def update(**kw: Any) -> None:
        with _scans_lock:
            if scan_id in _scans:
                _scans[scan_id].update(kw, updated=time.monotonic())

    def progress(stage: str, page: int, pages: int) -> None:
        with _scans_lock:
            before = _scans[scan_id]["percent"] if scan_id in _scans else 0.0
        update(stage=stage, page=page, pages=pages, percent=round(max(before, _scan_percent(stage, page, pages)), 1))

    started = time.monotonic()
    try:
        meta = _read_scan(score_id, progress)
        log.info("Scan %s read in %.0f s", name, time.monotonic() - started)
        update(status="done", percent=100.0, score=meta)
    except HTTPException as exc:
        update(status="error", error=str(exc.detail), **({"noStaff": True} if getattr(exc, "no_staff", False) else {}))
    except Exception:
        log.exception("Scan %s failed", name)
        update(status="error", error="Reading this scan failed unexpectedly. The app's log has the details.")


def _all_meta() -> Iterator[tuple[Path, dict[str, Any]]]:
    for meta_file in SCORES_DIR.glob("*/meta.json"):
        try:
            yield meta_file.parent, json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue


def _kept_upload(key: str) -> dict[str, Any] | None:
    """What an upload was already kept as, e.g. before the app restarted."""
    return next((meta for _, meta in _all_meta() if meta.get("uploadKey") == key), None)


def _start_job(key: str, meta: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Register a job for a kept scan; call with _scans_lock held. Says whether a reading must be started."""
    now = time.monotonic()
    for old in [k for k, v in _scans.items() if v["status"] != "running" and now - v["updated"] > SCAN_TTL_S]:
        del _scans[old]
    for scan_id, v in list(_scans.items()):
        if v["scoreId"] == meta["id"]:
            if v["status"] == "running":
                return v, False
            del _scans[scan_id]  # an earlier attempt
    unread = bool(meta.get("unread"))
    scan_id = uuid.uuid4().hex
    scan = _scans[scan_id] = {
        "id": scan_id,
        "key": key,
        "scoreId": meta["id"],
        "name": f"{meta['name']}{Path(meta['scan']).suffix}",
        "status": "running" if unread else "done",
        "stage": "sending",
        "page": 0,
        "pages": 0,
        "percent": _scan_percent("sending", 0, 0) if unread else 100.0,
        "updated": now,
    }
    if not unread:
        scan["score"] = meta
    return scan, unread


def _launch(scan: dict[str, Any]) -> None:
    args = (scan["id"], scan["scoreId"], scan["name"])
    threading.Thread(target=_run_scan, args=args, daemon=True, name=f"scan-{scan['id'][:8]}").start()


@app.post("/api/scans", status_code=202)
def start_scan(
    file: Annotated[UploadFile, File()],
    x_upload_key: Annotated[str | None, Header(pattern=r"^[0-9a-f]{32}$")] = None,
    kind: Annotated[Literal["handwritten"] | None, Form()] = None,
) -> dict[str, Any]:
    """Start reading a PNG, JPG or PDF. Sending the same X-Upload-Key again returns the scan already started.

    kind=handwritten reads it as handwritten music, on the ROG.
    """
    name, ext, data = _receive(file)
    if ext not in SCAN_EXT:
        raise HTTPException(415, "Only PNG, JPG and PDF files are scans.")
    key = x_upload_key or uuid.uuid4().hex
    with _scans_lock:
        known = next((v for v in _scans.values() if v["key"] == key), None)
        if known is not None:
            return _public_scan(known)
        kept = _kept_upload(key) if x_upload_key else None
        scan, unread = _start_job(key, kept or _save(name, ext, data, "upload", key, kind == "handwritten"))
        answer = _public_scan(scan)
    if unread:
        _launch(answer)
    return answer


class ReadAgain(BaseModel):
    handwritten: bool | None = None


@app.post("/api/scores/{score_id}/read", status_code=202)
def read_again(score_id: str, body: ReadAgain | None = None) -> dict[str, Any]:
    """Read a kept scan that couldn't be read before, without sending the file again.

    {"handwritten": true} reads it as handwritten music from now on.
    """
    d = _score_dir(score_id)
    if body is not None and body.handwritten is not None:
        with _lock(score_id):
            kept = _meta(d)
            if kept.get("unread"):
                if body.handwritten:
                    kept["handwritten"] = True
                else:
                    kept.pop("handwritten", None)
                _write_meta(d, kept)
    with _scans_lock:
        meta = _meta(d)
        if not meta.get("unread"):
            raise HTTPException(409, "This score has already been read.")
        scan, unread = _start_job(uuid.uuid4().hex, meta)
        answer = _public_scan(scan)
    if unread:
        _launch(answer)
    return answer


@app.get("/api/scans")
def list_scans() -> list[dict[str, Any]]:
    with _scans_lock:
        return [_public_scan(v) for v in _scans.values()]


@app.get("/api/scans/{scan_id}")
def get_scan(scan_id: str) -> dict[str, Any]:
    with _scans_lock:
        scan = _scans.get(scan_id)
        if scan is None:
            raise HTTPException(404, "Unknown scan. The app may have restarted; open the file again.")
        return _public_scan(scan)


@app.delete("/api/scans/{scan_id}", status_code=204)
def dismiss_scan(scan_id: str) -> None:
    """Take a finished scan off the list. Its score is kept."""
    with _scans_lock:
        scan = _scans.get(scan_id)
        if scan is not None and scan["status"] == "running":
            raise HTTPException(409, "This scan is still being read.")
        _scans.pop(scan_id, None)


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
    with _lock(score_id):
        d = _score_dir(score_id)
        meta = _meta(d)
        if meta["origin"] == "omr":
            raise HTTPException(409, "Scanned scores are edited as MusicXML; download and re-upload instead.")
        old = d / meta["source"]
        new = d / f"source{EXT_FOR[body.format]}"
        _write_bytes_atomic(new, body.text.encode("utf-8"))
        meta.update(source=new.name, format=body.format, edited=True)
        if not meta.get("renamed"):  # a name the user chose wins over the tune's T: line
            meta["name"] = body.name[:120] or meta["name"]
        _write_meta(d, meta)
        if old != new:
            old.unlink(missing_ok=True)
        _clear_cache(d)
    return meta


@app.get("/api/scores")
def saved_scores(role: Role) -> list[dict[str, Any]]:
    """Everything opened or written so far, newest first; for guests what isn't hidden. Samples are listed only once they've
    been edited."""
    with _scans_lock:
        reading = {v["scoreId"] for v in _scans.values() if v["status"] == "running"}
    rows = []
    for d, meta in _all_meta():
        if meta["origin"] == "sample" and not meta.get("edited"):
            continue
        if role != access.ADMIN and not _for_guests(meta):
            continue
        told = ("scan", "error") if role == access.ADMIN else ()
        row = {k: meta[k] for k in ("id", "name", "format", "origin", "created", *told) if k in meta}
        if role == access.ADMIN:
            row["shared"] = meta.get("shared", True)
        if "created" not in row:  # kept before the date was recorded
            kept = d / Path(meta.get("scan") or meta["source"]).name
            stamp = (kept if kept.exists() else d / "meta.json").stat().st_mtime
            row["created"] = datetime.fromtimestamp(stamp, UTC).isoformat(timespec="seconds")
        row["status"] = "reading" if meta["id"] in reading else "unread" if meta.get("unread") else "ready"
        rows.append(row)
    return sorted(rows, key=lambda r: r["created"], reverse=True)


class Rename(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


@app.patch("/api/scores/{score_id}")
def rename_score(score_id: str, body: Rename) -> dict[str, Any]:
    with _lock(score_id):
        d = _score_dir(score_id)
        meta = {**_meta(d), "name": body.name, "renamed": True}
        _write_meta(d, meta)
    with _scans_lock:
        for v in _scans.values():
            if v["scoreId"] == score_id:
                v["name"] = f"{body.name}{Path(meta['scan']).suffix}"
                if "score" in v:
                    v["score"] = meta
    return meta


class Share(BaseModel):
    shared: bool


@app.put("/api/scores/{score_id}/shared")
def share_score(score_id: str, body: Share) -> dict[str, Any]:
    """Hide a score from guests, or let them see it again."""
    with _lock(score_id):
        d = _score_dir(score_id)
        meta = _meta(d)
        if body.shared and meta.get("unread"):
            raise HTTPException(409, "This scan hasn't been read yet.")
        meta["shared"] = body.shared
        _write_meta(d, meta)
    return meta


class StaffNames(BaseModel):
    """Staff numbers with their new names; an empty one gives the name back that was there."""

    names: dict[int, Annotated[str, Field(max_length=200)]] = Field(max_length=200)


def _staff_names(d: Path) -> dict[int, str]:
    return {int(n): name for n, name in _meta(d).get("staffNames", {}).items()}


@app.patch("/api/scores/{score_id}/staves")
def rename_staves(score_id: str, body: StaffNames) -> dict[str, Any]:
    if any(not 1 <= n <= 200 for n in body.names):
        raise HTTPException(422, "Staves are numbered from 1.")
    with _lock(score_id):
        d = _score_dir(score_id)
        names = staffnames.clean({**_staff_names(d), **body.names})
        _write_meta(d, {**_meta(d), "staffNames": {str(n): name for n, name in names.items()}})
        # What the names are written in; the sound is the same
        for pattern in ("cache_t*.mid", "cache_thumb.svg", "cache_named_*"):
            for f in d.glob(pattern):
                f.unlink(missing_ok=True)
    return {"names": names}


@app.delete("/api/scores/{score_id}", status_code=204)
def delete_score(score_id: str) -> None:
    """Delete a score with its uploaded file and cached audio, for good."""
    with _scans_lock:
        jobs = [k for k, v in _scans.items() if v["scoreId"] == score_id]
        if any(_scans[k]["status"] == "running" for k in jobs):
            raise HTTPException(409, "This scan is still being read. Delete it once that has finished.")
        with _lock(score_id):
            d = _score_dir(score_id)
            # Off the list first, so a deletion cut short leaves no half score behind
            (d / "meta.json").unlink()
            shutil.rmtree(d, ignore_errors=True)
        for k in jobs:
            del _scans[k]


# ---------- corrections ----------

UNDO_STEPS = 100


class Correction(BaseModel):
    note: str = Field(min_length=1, max_length=80)
    op: str = Field(min_length=1, max_length=20)
    value: int | str | None = None


class NewNote(BaseModel):
    bar: int = Field(ge=0, le=100_000)
    staff: int = Field(ge=1, le=200)
    onset: float = Field(ge=0, le=64)  # in quarters from the start of the bar
    position: int = Field(ge=-40, le=48)  # in steps from the lowest line
    type: str = Field(max_length=10)
    dots: int = Field(default=0, ge=0, le=2)
    voice: Literal[1, 2] = 1
    tuplet: Literal[0, 2, 3] = 0
    grace: bool = False
    rest: bool = False


class Meter(BaseModel):
    bar: int = Field(ge=0, le=100_000)  # the index of the bar, from 0, as in /edit/bar/{index}/reset
    beats: int = Field(ge=-1_000, le=1_000)  # the range is checked by edit.set_meter, which says what is allowed
    beatType: int = Field(ge=-1_000, le=1_000)  # noqa: N815 - as the web sends it


def _editable(d: Path) -> Path:
    src = _source(d)
    if src.suffix.lower() not in (".musicxml", ".xml"):
        raise HTTPException(409, "Only MusicXML scores can be corrected on the sheet. ABC is edited in its own tab.")
    return src


def _edit_state(d: Path, src: Path, **more: Any) -> dict[str, Any]:
    history = d / "edits"
    return {
        "undo": len(list(history.glob("undo-*.musicxml"))),
        "redo": len(list(history.glob("redo-*.musicxml"))),
        "checkBars": _wrong_bars(src),
        **more,
    }


def _push(history: Path, stack: str, data: bytes) -> None:
    steps = sorted(history.glob(f"{stack}-*.musicxml"))
    number = int(steps[-1].stem.split("-")[1]) + 1 if steps else 1
    _write_bytes_atomic(history / f"{stack}-{number:06d}.musicxml", data)
    for old in steps[: max(0, len(steps) + 1 - UNDO_STEPS)]:
        old.unlink(missing_ok=True)


def _save_edit(d: Path, src: Path, before: bytes, data: bytes) -> None:
    history = d / "edits"
    _push(history, "undo", before)
    for step in history.glob("redo-*.musicxml"):
        step.unlink(missing_ok=True)
    _write_bytes_atomic(src, data)
    _clear_cache(d)


def _scan_of(d: Path) -> Path:
    meta = _meta(d)
    scan = d / Path(meta.get("scan") or "").name
    if not meta.get("scan") or not scan.is_file():
        raise HTTPException(404, "This score wasn't read from a scan.")
    return scan


@app.get("/api/scores/{score_id}/print")
def printed_bars(score_id: str) -> dict[str, Any]:
    """Where every bar of a scan stands on its pages."""
    d = _score_dir(score_id)
    scan = _scan_of(d)
    with _lock(score_id):
        # As it was read: what is corrected later doesn't move on the page
        original = d / "edits" / "original.musicxml"
        src = original if original.exists() else _editable(d)
        try:
            return printed.load(d / "print.json", ET.fromstring(src.read_bytes(), edit.parse()), scan)  # noqa: S314
        except printed.NoPrint as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:  # a damaged file mustn't get in the way of correcting
            log.exception("The bars of %s could not be found", scan.name)
            raise HTTPException(422, "The bars couldn't be found on this scan.") from exc


@app.get("/api/scores/{score_id}/print/{page}.jpg")
def printed_page(score_id: str, page: Annotated[int, Path_(ge=0, le=2000)]) -> FileResponse:
    """A page of the scan as a picture."""
    d = _score_dir(score_id)
    scan = _scan_of(d)
    kept = d / f"print_{page}.jpg"
    with _lock(score_id):
        if not kept.exists():
            try:
                if page >= printed.page_count(scan):
                    raise HTTPException(404, "This scan has no such page.")
                _write_bytes_atomic(kept, printed.page_jpeg(scan, page))
            except HTTPException:
                raise
            except Exception as exc:
                log.exception("Page %d of %s could not be drawn", page + 1, scan.name)
                raise HTTPException(422, "This page couldn't be drawn.") from exc
    return FileResponse(kept, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/scores/{score_id}/edit")
def open_for_edit(score_id: str) -> dict[str, Any]:
    """Get a score ready for corrections: every note gets an id, and the reading as it is now is kept."""
    with _lock(score_id):
        d = _score_dir(score_id)
        src = _editable(d)
        try:
            root = ET.fromstring(src.read_bytes(), edit.parse())  # noqa: S314 - the user's own score
        except ET.ParseError as exc:
            raise HTTPException(422, f"This score can't be read: {exc}") from exc
        history = d / "edits"
        history.mkdir(exist_ok=True)
        changed = edit.add_ids(root)
        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        if changed:
            _write_bytes_atomic(src, data)
            _clear_cache(d)
        if not (history / "original.musicxml").exists():
            _write_bytes_atomic(history / "original.musicxml", data)
        return _edit_state(d, src, changed=changed)


@app.post("/api/scores/{score_id}/edit/note")
def correct_note(score_id: str, body: Correction) -> dict[str, Any]:
    with _lock(score_id):
        d = _score_dir(score_id)
        src = _editable(d)
        before = src.read_bytes()
        root = ET.fromstring(before, edit.parse())  # noqa: S314
        try:
            selected = place.apply(root, body.note, body.op, body.value)
        except (edit.EditError, ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        _save_edit(d, src, before, ET.tostring(root, encoding="utf-8", xml_declaration=True))
        _log_edit(d, {"op": body.op, "note": body.note, "value": body.value})
        return _edit_state(d, src, selected=selected)


@app.get("/api/scores/{score_id}/edit/bar/{index}")
def bar_layout(score_id: str, index: Annotated[int, Path_(ge=0, le=100_000)]) -> dict[str, Any]:
    """The times of the notes of a bar, for putting another one between them."""
    with _lock(score_id):
        root = ET.fromstring(_editable(_score_dir(score_id)).read_bytes(), edit.parse())  # noqa: S314
    try:
        return place.layout(root, index)
    except edit.EditError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/scores/{score_id}/edit/place")
def place_note(score_id: str, body: NewNote) -> dict[str, Any]:
    """Put a note on a staff, at a time of a bar."""
    with _lock(score_id):
        d = _score_dir(score_id)
        src = _editable(d)
        before = src.read_bytes()
        root = ET.fromstring(before, edit.parse())  # noqa: S314
        try:
            onset = Fraction(body.onset).limit_denominator(48)
            selected = place.put(
                root, body.bar, body.staff, onset, body.position, body.type, body.dots, body.voice, body.tuplet, body.grace, body.rest
            )
        except edit.EditError as exc:
            raise HTTPException(422, str(exc)) from exc
        _save_edit(d, src, before, ET.tostring(root, encoding="utf-8", xml_declaration=True))
        _log_edit(d, {"op": "place", "note": selected, "value": body.model_dump()})
        return _edit_state(d, src, selected=selected)


def _log_edit(d: Path, entry: dict[str, Any]) -> None:
    """What was corrected, for learning from it later."""
    with (d / "edits" / "log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), **entry}) + "\n")


@app.post("/api/scores/{score_id}/edit/bar/{index}/reset")
def reset_bar(score_id: str, index: Annotated[int, Path_(ge=0, le=100_000)]) -> dict[str, Any]:
    """A bar back to how it was read."""
    with _lock(score_id):
        d = _score_dir(score_id)
        src = _editable(d)
        original = d / "edits" / "original.musicxml"
        if not original.exists():
            raise HTTPException(409, "Nothing was corrected here yet.")
        before = src.read_bytes()
        root = ET.fromstring(before, edit.parse())  # noqa: S314
        edit.reset_bar(root, ET.fromstring(original.read_bytes(), edit.parse()), index)  # noqa: S314
        _save_edit(d, src, before, ET.tostring(root, encoding="utf-8", xml_declaration=True))
        _log_edit(d, {"op": "reset", "bar": index})
        return _edit_state(d, src)


@app.post("/api/scores/{score_id}/edit/meter")
def correct_meter(score_id: str, body: Meter) -> dict[str, Any]:
    """Set the time signature of a bar, and of the bars after it up to the next one that has its own."""
    with _lock(score_id):
        d = _score_dir(score_id)
        src = _editable(d)
        before = src.read_bytes()
        root = ET.fromstring(before, edit.parse())  # noqa: S314
        try:
            edit.set_meter(root, body.bar, body.beats, body.beatType)
        except edit.EditError as exc:
            raise HTTPException(422, str(exc)) from exc
        _save_edit(d, src, before, ET.tostring(root, encoding="utf-8", xml_declaration=True))
        _log_edit(d, {"op": "meter", "bar": body.bar, "beats": body.beats, "beatType": body.beatType})
        return _edit_state(d, src)


@app.post("/api/scores/{score_id}/edit/{direction}")
def undo_or_redo(score_id: str, direction: Literal["undo", "redo"]) -> dict[str, Any]:
    with _lock(score_id):
        d = _score_dir(score_id)
        src = _editable(d)
        history = d / "edits"
        steps = sorted(history.glob(f"{direction}-*.musicxml"))
        if not steps:
            raise HTTPException(409, f"Nothing to {direction}.")
        _push(history, "redo" if direction == "undo" else "undo", src.read_bytes())
        _write_bytes_atomic(src, steps[-1].read_bytes())
        steps[-1].unlink(missing_ok=True)
        _clear_cache(d)
        _log_edit(d, {"op": direction})
        return _edit_state(d, src)


@app.get("/api/scores/{score_id}")
def get_score(score_id: str, role: Role) -> dict[str, Any]:
    return _for(role, _meta(_score_dir(score_id)))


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
    layout: Literal["tall", "page", "wide"] = "tall",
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
            layout=layout,
            names=_staff_names(d),
        )
    except engrave.EngraveError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/scores/{score_id}/thumb.svg")
def thumbnail(score_id: str) -> FileResponse:
    """The first page, for the list of projects. Opened as a picture, so nothing in it can run."""
    d = _score_dir(score_id)
    kept = d / "cache_thumb.svg"
    with _lock(score_id):
        if not kept.exists():
            try:
                _write_bytes_atomic(kept, engrave.first_page(_notation(d), _staff_names(d)).encode("utf-8"))
            except engrave.EngraveError as exc:
                raise HTTPException(422, str(exc)) from exc
    headers = {"Cache-Control": "no-cache", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"}
    return FileResponse(kept, media_type="image/svg+xml", headers=headers)


@app.get("/api/scores/{score_id}/info")
def info(score_id: str, role: Role) -> dict[str, Any]:
    d = _score_dir(score_id)
    try:
        facts = analysis.describe(_notation(d))
        if role == access.ADMIN and _meta(d)["origin"] == "omr":
            facts["checkBars"] = _wrong_bars(_source(d))
        if reader := _meta(d).get("reader"):
            facts["reader"] = reader
        if role == access.ADMIN and _meta(d).get("handwritten"):
            facts["guesses"] = _guesses(_source(d))
        return facts
    except HTTPException as exc:
        return {"error": exc.detail}
    except Exception as exc:  # music21 raises many exception types for odd input
        log.warning("Score %s couldn't be analysed: %s", score_id, exc)
        return {"error": f"Couldn't analyse this score: {exc}" if role == access.ADMIN else "Couldn't analyse this score."}


def _guesses(source: Path) -> list[dict[str, Any]]:
    """The reader's guesses, from the file the corrections are made in: it carries the note ids."""
    if source.suffix.lower() not in (".musicxml", ".xml"):
        return []
    try:
        return guesses.find(ET.fromstring(source.read_bytes(), edit.parse()))  # noqa: S314 - the user's own score
    except (ET.ParseError, ValueError, OSError) as exc:
        log.warning("The guesses of %s couldn't be listed: %s", source, exc)
        return []


def _wrong_bars(source: Path) -> list[dict[str, Any]]:
    try:
        return barcheck.wrong_bars(source)
    except (ET.ParseError, ValueError, OSError) as exc:
        log.warning("The bars of %s couldn't be checked: %s", source, exc)
        return []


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


def _parse_levels(value: str, muted: frozenset[int]) -> dict[int, int]:
    """Volumes that change something: 100 % is how a staff plays anyway, and a muted staff can't be heard."""
    out: dict[int, int] = {}
    for item in filter(None, value.split(",")):
        n, _, percent = item.partition(":")
        if not (n.isdecimal() and percent.isdecimal() and int(percent) <= 100):
            raise HTTPException(422, "levels is a comma-separated list of staff:percent, e.g. 1:40,3:75")
        out[int(n)] = int(percent)
    return {n: v for n, v in sorted(out.items()) if v < 100 and n not in muted}


Mute = Annotated[str, Query(max_length=200, description="staff numbers to silence, e.g. 5,6")]
Levels = Annotated[str, Query(max_length=400, description="staff volumes in percent, e.g. 1:40,3:75")]


def _mix_key(
    transpose: int, mute: frozenset[int], expressive: bool = True, levels: dict[int, int] | None = None
) -> str:
    return (
        f"t{transpose}"
        + (f"_m{'-'.join(map(str, sorted(mute)))}" if mute else "")
        + (f"_v{'-'.join(f'{n}.{v}' for n, v in levels.items())}" if levels else "")
        + ("" if expressive else "_straight")
    )


def _engine_id() -> str:
    """What decides how a score sounds, apart from the score: this code, its libraries and the piano."""
    h = hashlib.blake2b(digest_size=8)
    for module in (engrave, engrave.expressive_mod, engrave.gracetime, synth, stems):
        h.update(Path(module.__file__).read_bytes())
    for package in ("verovio", "partitura"):
        h.update(importlib.metadata.version(package).encode())
    h.update(f"{config.SOUNDFONT}|{config.SYNTH_GAIN}|{config.SAMPLE_RATE}".encode())
    return h.hexdigest()


_ENGINE = _engine_id()


def _drop_old_mixes(d: Path, transpose: int, expressive: bool) -> None:
    """Mixes play against the timing the page gets from /render, so those made by another version of the app, or with
    another phrasing (the ROG comes and goes), are made again."""
    made_with = _ENGINE + (f" {engrave.expressive_mod.phrasing_id(_notation(d), transpose)}" if expressive else "")
    mode = f"t{transpose}" + ("" if expressive else "_straight")
    note = d / f"cache_mixes_{mode}.txt"
    if note.exists() and note.read_text(encoding="utf-8") == made_with:
        return
    for f in (*d.glob(f"cache_t{transpose}.*"), *d.glob(f"cache_t{transpose}_*")):
        if f.suffix in (".mid", ".wav") and f.stem.endswith("_straight") != expressive:
            f.unlink(missing_ok=True)
    _write_bytes_atomic(note, made_with.encode("utf-8"))


KEPT_VOLUME_MIXES = 4  # per score and file type; a long score's WAV is some 75 MB and sliders make many
KEPT_MIXES = 12  # with other keys or without some parts


def _used_mix(path: Path) -> None:
    """Keep only the mixes used last, and the score as it is written."""
    if path.stem in ("cache_t0", "cache_t0_straight", "cache_t0_stems", "cache_t0_stems_straight"):
        return
    os.utime(path, (time.time(), path.stat().st_mtime))  # not mtime: the ETag comes from it
    kept = ("cache_t0", "cache_t0_straight", "cache_t0_stems", "cache_t0_stems_straight")
    mixes = [(p.stat().st_atime, p) for p in path.parent.glob(f"cache_t*{path.suffix}") if p.stem not in kept]
    for volume, keep in ((True, KEPT_VOLUME_MIXES), (False, KEPT_MIXES)):
        for _, old in sorted((m for m in mixes if ("_v" in m[1].stem) == volume), reverse=True)[keep:]:
            old.unlink(missing_ok=True)


def _midi(
    d: Path,
    transpose: int,
    mute: frozenset[int] = frozenset(),
    expressive: bool = True,
    levels: dict[int, int] | None = None,
) -> Path:
    out = d / f"cache_{_mix_key(transpose, mute, expressive, levels)}.mid"
    if not out.exists():
        try:
            _write_bytes_atomic(
                out,
                engrave.midi_bytes(
                    _notation(d),
                    transpose=transpose,
                    mute=mute,
                    levels=levels,
                    expressive=expressive,
                    names=_staff_names(d),
                ),
            )
        except engrave.EngraveError as exc:
            raise HTTPException(422, str(exc)) from exc
    _used_mix(out)
    return out


@app.get("/api/scores/{score_id}/score.mid")
def midi(
    score_id: str, transpose: Transpose = 0, mute: Mute = "", levels: Levels = "", expressive: bool = True
) -> FileResponse:
    d = _score_dir(score_id)
    muted = _parse_mute(mute)
    with _lock(score_id):
        _drop_old_mixes(d, transpose, expressive)
        path = _midi(d, transpose, muted, expressive, _parse_levels(levels, muted))
    return FileResponse(
        path, media_type="audio/midi", filename=f"{_meta(d)['name']}.mid", headers={"Cache-Control": "no-cache"}
    )


@app.get("/api/scores/{score_id}/audio.wav")
def audio(
    score_id: str,
    transpose: Transpose = 0,
    mute: Mute = "",
    levels: Levels = "",
    download: bool = False,
    expressive: bool = True,
) -> FileResponse:
    d = _score_dir(score_id)
    muted = _parse_mute(mute)
    volumes = _parse_levels(levels, muted)
    wav = d / f"cache_{_mix_key(transpose, muted, expressive, volumes)}.wav"
    with _lock(score_id):
        _drop_old_mixes(d, transpose, expressive)
        if not wav.exists():
            try:
                synth.render_wav(_midi(d, transpose, muted, expressive, volumes), wav)
            except synth.SynthError as exc:
                raise HTTPException(503, str(exc)) from exc
        _used_mix(wav)
    return FileResponse(
        wav,
        media_type="audio/wav",
        filename=f"{_meta(d)['name']} (grand piano).wav" if download else None,
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/api/scores/{score_id}/stems.wav")
def stems_wav(score_id: str, transpose: Transpose = 0, expressive: bool = True) -> FileResponse:
    """Every staff on its own, for the parts mixer: the page mutes a staff, solos it or makes it quieter by itself,
    while it plays, so nothing is rendered again. One file, so that the staves keep together; see app/stems.py."""
    d = _score_dir(score_id)
    wav = d / f"cache_t{transpose}_stems{'' if expressive else '_straight'}.wav"
    with _lock(score_id):
        _drop_old_mixes(d, transpose, expressive)
        if not wav.exists():
            try:
                midis = engrave.stem_midis(
                    _notation(d), transpose=transpose, expressive=expressive, names=_staff_names(d)
                )
                stems.render([m for _, m in midis], wav)
            except engrave.EngraveError as exc:
                raise HTTPException(422, str(exc)) from exc
            except stems.StemError as exc:
                raise HTTPException(422, str(exc)) from exc
            except synth.SynthError as exc:
                raise HTTPException(503, str(exc)) from exc
        _used_mix(wav)
    return FileResponse(wav, media_type="audio/wav", headers={"Cache-Control": "no-cache"})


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
    if names := _staff_names(d):
        with _lock(score_id):
            out = staffnames.named_copy(out, d / f"cache_named_{transpose}.musicxml", names)
    return FileResponse(out, media_type="application/vnd.recordare.musicxml+xml", filename=f"{meta['name']}.musicxml")


@app.get("/api/note/{pitch}.wav")
def note(pitch: Annotated[int, Path_(ge=21, le=108)]) -> FileResponse:
    """One Salamander piano note (A0..C8) for auditioning notes, chords and keys. Rendered once, then cached."""
    try:
        wav = _note_wav(pitch)
    except synth.SynthError as exc:
        raise HTTPException(503, str(exc)) from exc
    return FileResponse(wav, media_type="audio/wav", headers={"Cache-Control": "public, max-age=31536000, immutable"})


def _note_wav(pitch: int) -> Path:
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    wav = NOTES_DIR / f"{pitch}.wav"
    with _lock(f"note:{pitch}"):
        if not wav.exists():
            mid = NOTES_DIR / f"{pitch}.mid"
            mid.write_bytes(engrave.single_note_midi(pitch))
            try:
                synth.render_wav(mid, wav)
            finally:
                mid.unlink(missing_ok=True)
    return wav


def _warm_notes() -> None:
    """Render every key ahead, from the middle outwards: one takes about a second, which is long for a key press."""
    for pitch in sorted(range(21, 109), key=lambda p: abs(p - 60)):
        try:
            _note_wav(pitch)
        except (synth.SynthError, OSError) as exc:
            log.warning("The piano keys couldn't be prepared: %s", exc)
            return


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
_INDEX = WEB_DIR / "index.html"
app.add_middleware(
    access.AccessMiddleware,
    admin_port=config.ADMIN_PORT,
    admin_hosts=config.ADMIN_HOSTS,
    shared=_shared,
    page_policy=access.page_policy(_INDEX.read_text(encoding="utf-8")) if _INDEX.is_file() else "",
    jobs=config.GUEST_JOBS,
)


def _mount_frontend(target_app: FastAPI, directory: Path) -> None:
    # Low-priority routes: API paths above always win. Mounted only when the built UI directory exists,
    # avoiding Starlette StaticFiles.check_config() RuntimeError on 404s before `npm run build` has run.
    if directory.is_dir():
        target_app.frontend("/", directory=directory)


_mount_frontend(app, WEB_DIR)
