"""Streamlined persistent HTTP client from Piano Sheet (Mac) to the ROG Laptop GPU AI worker."""

from __future__ import annotations

import base64
import http.client
import json
import mimetypes
import os
import select
import ssl
import threading
import time
import urllib.parse
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

DEFAULT_CONNECT_TIMEOUT_S = 1.5
DEFAULT_OMR_TIMEOUT_S = 90.0
DEFAULT_EXP_TIMEOUT_S = 15.0
DEFAULT_HEALTH_TTL_S = 5.0
DEFAULT_OMR_MAX_S = 1800.0  # whole scan, queueing included
DEFAULT_OMR_CONNECT_TIMEOUT_S = 10.0  # a scan is worth waiting for; status checks are not
JOB_POLL_S = 1.0
JOB_LOST_S = 60.0  # how long the worker may be unreachable while it reads a scan
_MAX_IDLE_PER_ORIGIN = 4

Progress = Callable[[str, int, int], None]  # stage, page, pages


class RogError(RuntimeError):
    """Error returned by or while communicating with the ROG GPU AI worker.

    `detail` is the worker's own plain sentence when it sent one (None otherwise).
    """

    def __init__(self, message: str = "", detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail


class RogJobLostError(RogError):
    """The worker no longer knows a scan job, because it restarted."""


class RogUnavailableError(RogError):
    """Raised when the ROG GPU AI worker is unconfigured, asleep, or unreachable."""


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(minimum, val)


def _base_url() -> str:
    raw = os.environ.get("ROG_AI_URL", "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    return raw


def _token() -> str:
    return os.environ.get("ROG_AI_TOKEN", "").strip()


def _connect_timeout() -> float:
    return _env_float("ROG_CONNECT_TIMEOUT_S", DEFAULT_CONNECT_TIMEOUT_S, 0.05)


def _omr_timeout() -> float:
    return _env_float("ROG_OMR_TIMEOUT_S", DEFAULT_OMR_TIMEOUT_S, 0.1)


def _exp_timeout() -> float:
    return _env_float("ROG_EXP_TIMEOUT_S", DEFAULT_EXP_TIMEOUT_S, 0.1)


def _health_ttl() -> float:
    return _env_float("ROG_HEALTH_TTL_S", DEFAULT_HEALTH_TTL_S, 0.0)


class _SplitTimeoutHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection with fast TCP connect timeout followed by a separate response read timeout."""

    def __init__(self, host: str, port: int, *, connect_timeout: float, read_timeout: float) -> None:
        super().__init__(host, port, timeout=connect_timeout)
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout

    def connect(self) -> None:
        self.timeout = self.connect_timeout
        super().connect()
        if self.sock is not None:
            self.sock.settimeout(self.read_timeout)


class _SplitTimeoutHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection with fast TCP/TLS connect timeout followed by a separate response read timeout."""

    def __init__(self, host: str, port: int, *, connect_timeout: float, read_timeout: float) -> None:
        super().__init__(host, port, timeout=connect_timeout, context=ssl.create_default_context())
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout

    def connect(self) -> None:
        self.timeout = self.connect_timeout
        super().connect()
        if self.sock is not None:
            self.sock.settimeout(self.read_timeout)


_PoolKey = tuple[str, str, int]
_PoolConn = _SplitTimeoutHTTPConnection | _SplitTimeoutHTTPSConnection

_pool_lock = threading.Lock()
_pool: dict[_PoolKey, list[_PoolConn]] = {}

_health_lock = threading.Lock()
_health_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}


def _is_socket_stale(conn: _PoolConn) -> bool:
    sock = conn.sock
    if sock is None:
        return True
    try:
        readable, _, exceptional = select.select([sock], [], [sock], 0.0)
        return bool(readable or exceptional)
    except (OSError, ValueError):
        return True


def _acquire_conn(
    scheme: str,
    host: str,
    port: int,
    *,
    connect_timeout: float,
    read_timeout: float,
) -> tuple[_PoolConn, bool]:
    key: _PoolKey = (scheme, host, port)
    with _pool_lock:
        bucket = _pool.get(key)
        while bucket:
            conn = bucket.pop()
            if not _is_socket_stale(conn):
                assert conn.sock is not None
                conn.read_timeout = read_timeout
                conn.sock.settimeout(read_timeout)
                return conn, True
            try:
                conn.close()
            except OSError:
                pass
    cls = _SplitTimeoutHTTPSConnection if scheme == "https" else _SplitTimeoutHTTPConnection
    return cls(host, port, connect_timeout=connect_timeout, read_timeout=read_timeout), False


def _release_conn(key: _PoolKey, conn: _PoolConn) -> None:
    if conn.sock is None:
        return
    evicted: _PoolConn | None = None
    with _pool_lock:
        bucket = _pool.setdefault(key, [])
        bucket.append(conn)
        if len(bucket) > _MAX_IDLE_PER_ORIGIN:
            evicted = bucket.pop(0)
    if evicted is not None:
        try:
            evicted.close()
        except OSError:
            pass


def reset_cache() -> None:
    """Clear cached health status and close idle pooled keep-alive sockets."""
    with _health_lock:
        _health_cache.clear()
    conns: list[_PoolConn] = []
    with _pool_lock:
        for bucket in _pool.values():
            conns.extend(bucket)
        _pool.clear()
    for conn in conns:
        try:
            conn.close()
        except OSError:
            pass


def _copy_status(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "configured": bool(entry["configured"]),
        "online": bool(entry["online"]),
        "url": entry["url"],
        "gpu": entry["gpu"],
        "models": list(entry["models"]),
        "latencyMs": entry["latencyMs"],
        "error": entry["error"],
    }


def _store_health(url: str, tok: str, payload: dict[str, Any]) -> dict[str, Any]:
    snap = _copy_status(payload)
    ttl = _health_ttl()
    if ttl > 0:
        with _health_lock:
            _health_cache[(url, tok)] = (time.monotonic(), snap)
    return _copy_status(snap)


def _peek_health(url: str, tok: str) -> dict[str, Any] | None:
    ttl = _health_ttl()
    if ttl <= 0:
        return None
    with _health_lock:
        hit = _health_cache.get((url, tok))
        if hit is None:
            return None
        ts, snap = hit
        if time.monotonic() - ts >= ttl:
            _health_cache.pop((url, tok), None)
            return None
        return _copy_status(snap)


def _mark_offline(url: str, tok: str, error_msg: str) -> None:
    _store_health(
        url,
        tok,
        {
            "configured": True,
            "online": False,
            "url": url,
            "gpu": None,
            "models": [],
            "latencyMs": None,
            "error": error_msg,
        },
    )


def _request(
    url: str,
    tok: str,
    method: str,
    path: str,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
    read_timeout: float,
    connect_timeout: float | None = None,
) -> tuple[int, dict[str, str], bytes]:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if scheme == "https" else 80)
    base_path = parsed.path.rstrip("/")
    target = f"{base_path}{path}" if path.startswith("/") else f"{base_path}/{path}"
    connect_timeout = connect_timeout or _connect_timeout()

    req_headers: dict[str, str] = {
        "Connection": "keep-alive",
        "Accept": "application/json",
        "User-Agent": "sheet-piano-rog-client/1.1",
    }
    if body:
        req_headers["Content-Length"] = str(len(body))
    if tok:
        req_headers["Authorization"] = f"Bearer {tok}"
    if headers:
        req_headers.update(headers)

    key: _PoolKey = (scheme, host, port)
    conn, reused = _acquire_conn(
        scheme,
        host,
        port,
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
    )

    for attempt in range(2):
        try:
            conn.request(method, target, body=body if body else None, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            status_code = resp.status
            if not resp.will_close and status_code < 500:
                _release_conn(key, conn)
            else:
                conn.close()
            return status_code, resp_headers, raw
        except (http.client.HTTPException, TimeoutError, OSError) as exc:
            try:
                conn.close()
            except OSError:
                pass
            if attempt == 0 and reused:
                conn = (
                    _SplitTimeoutHTTPSConnection(host, port, connect_timeout=connect_timeout, read_timeout=read_timeout)
                    if scheme == "https"
                    else _SplitTimeoutHTTPConnection(
                        host, port, connect_timeout=connect_timeout, read_timeout=read_timeout
                    )
                )
                reused = False
                continue
            raise RogUnavailableError(f"ROG AI worker unreachable at {url}: {exc}") from exc

    raise RogUnavailableError(f"ROG AI worker unreachable at {url}")


def _plain_detail(raw: bytes) -> str | None:
    """The worker's own `detail` sentence from a JSON error body, if there is one."""
    try:
        obj = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    detail = obj.get("detail") if isinstance(obj, dict) else None
    return detail if isinstance(detail, str) and detail.strip() else None


def _extract_error_detail(status_code: int, raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    if text:
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                detail = obj.get("detail") or obj.get("error") or obj.get("message")
                if detail:
                    return f"HTTP {status_code}: {detail}"
        except ValueError:
            pass
        return f"HTTP {status_code}: {text[:240]}"
    return f"HTTP {status_code}"


def configured() -> bool:
    """Return True when ROG_AI_URL points at a valid http(s) ROG AI worker endpoint."""
    return bool(_base_url())


def status(force: bool = False) -> dict[str, Any]:
    """Return cached (or freshly probed when force=True) ROG GPU AI worker health status."""
    url = _base_url()
    if not url:
        return {
            "configured": False,
            "online": False,
            "url": None,
            "gpu": None,
            "models": [],
            "latencyMs": None,
            "error": None,
        }

    tok = _token()
    if not force:
        cached = _peek_health(url, tok)
        if cached is not None:
            return cached

    t0 = time.perf_counter()
    try:
        code, _hdrs, raw = _request(
            url,
            tok,
            "GET",
            "/health",
            read_timeout=min(5.0, _exp_timeout()),
        )
    except RogUnavailableError as exc:
        return _store_health(
            url,
            tok,
            {
                "configured": True,
                "online": False,
                "url": url,
                "gpu": None,
                "models": [],
                "latencyMs": None,
                "error": str(exc),
            },
        )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if code != 200:
        return _store_health(
            url,
            tok,
            {
                "configured": True,
                "online": False,
                "url": url,
                "gpu": None,
                "models": [],
                "latencyMs": latency_ms,
                "error": _extract_error_detail(code, raw),
            },
        )

    try:
        body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict):
            raise ValueError("Health response must be a JSON object")
    except ValueError as exc:
        return _store_health(
            url,
            tok,
            {
                "configured": True,
                "online": False,
                "url": url,
                "gpu": None,
                "models": [],
                "latencyMs": latency_ms,
                "error": f"Invalid /health JSON: {exc}",
            },
        )

    gpu_raw = body.get("gpu")
    gpu = str(gpu_raw).strip() if gpu_raw else None
    models_raw = body.get("models")
    models = [str(m) for m in models_raw if m] if isinstance(models_raw, list) else []
    online = bool(body.get("ok", True))
    err_raw = body.get("error")
    err = str(err_raw) if err_raw else None

    return _store_health(
        url,
        tok,
        {
            "configured": True,
            "online": online,
            "url": url,
            "gpu": gpu,
            "models": models,
            "latencyMs": latency_ms,
            "error": err,
        },
    )


def _encode_multipart_file(field: str, filename: str, content: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = f"----SheetPianoRogBoundary{uuid.uuid4().hex}"
    safe_name = filename.replace('"', "_").replace("\r", "").replace("\n", "") or "scan.png"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{safe_name}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return head + content + tail, f"multipart/form-data; boundary={boundary}"


def _omr_result(payload: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    xml_bytes: bytes = b""
    if isinstance(payload.get("musicxml_b64"), str) and payload["musicxml_b64"]:
        try:
            xml_bytes = base64.b64decode(payload["musicxml_b64"])
        except ValueError as exc:
            raise RogError(f"ROG OMR returned invalid base64 MusicXML: {exc}") from exc
    elif isinstance(payload.get("musicxml"), str):
        xml_bytes = payload["musicxml"].encode("utf-8")

    if not xml_bytes.strip():
        raise RogError("ROG OMR returned empty MusicXML.")

    summary_raw = payload.get("summary")
    summary_dict = dict(summary_raw) if isinstance(summary_raw, dict) else {}
    return xml_bytes, summary_dict


def _wait_for_job(url: str, tok: str, started: bytes, progress: Progress | None) -> tuple[bytes, dict[str, Any]]:
    """Poll a scan job until it ends. Short drops in the connection don't lose the scan."""
    try:
        job_id = str(json.loads(started.decode("utf-8"))["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise RogError("ROG OMR did not return a job id.") from exc
    path = f"/v1/omr/jobs/{urllib.parse.quote(job_id, safe='')}"
    deadline = time.monotonic() + _env_float("ROG_OMR_MAX_S", DEFAULT_OMR_MAX_S, 0.1)
    last_seen = time.monotonic()
    while True:
        job: dict[str, Any] | None = None
        try:
            code, _, raw = _request(url, tok, "GET", path, read_timeout=15.0, connect_timeout=5.0)
            if code == 200:
                parsed = json.loads(raw.decode("utf-8"))
                job = parsed if isinstance(parsed, dict) else None
            elif code < 500:
                raise (RogJobLostError if code == 404 else RogError)(f"ROG OMR lost the scan ({_extract_error_detail(code, raw)})")
        except (RogUnavailableError, ValueError):
            pass  # asleep, Wi-Fi drop or a cut-off answer: try again
        now = time.monotonic()
        if job is not None:
            last_seen = now
            state = job.get("status")
            if state == "done" and isinstance(job.get("result"), dict):
                return _omr_result(job["result"])
            if state == "error":
                said = job.get("error")
                raise RogError(f"ROG OMR failed ({said or 'unknown error'})", detail=said if isinstance(said, str) and said.strip() else None)
            if progress:
                progress(str(job.get("stage") or "reading"), int(job.get("page") or 0), int(job.get("pages") or 0))
        elif now - last_seen > JOB_LOST_S:
            raise RogUnavailableError(f"Lost contact with the ROG AI worker at {url} while it was reading the scan.")
        if now > deadline:
            raise RogError("The scan took too long and was given up on.")
        time.sleep(JOB_POLL_S)


def omr_and_annotate(
    scan: Path, progress: Progress | None = None, route: Literal["omr", "handwritten"] = "omr"
) -> tuple[bytes, dict[str, Any]]:
    """Send a PNG/JPG/PDF scan to POST {ROG_AI_URL}/v1/{route}/jobs and return (musicxml_bytes, summary).

    Only the printed route ("omr") falls back to the old synchronous /v1/omr on a worker without scan jobs.
    """
    url = _base_url()
    if not url:
        raise RogUnavailableError("ROG_AI_URL is not configured.")
    resolved = Path(scan).resolve()
    if not resolved.is_file():
        raise RogError(f"Scan file does not exist: {resolved}")

    scan_bytes = resolved.read_bytes()
    if not scan_bytes:
        raise RogError(f"Scan file is empty: {resolved.name}")

    mime = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
    body, content_type = _encode_multipart_file("file", resolved.name, scan_bytes, mime)
    tok = _token()

    headers = {"Content-Type": content_type}
    connect = _env_float("ROG_OMR_CONNECT_TIMEOUT_S", DEFAULT_OMR_CONNECT_TIMEOUT_S, 0.05)

    def post(path: str) -> tuple[int, dict[str, str], bytes]:
        return _request(url, tok, "POST", path, body=body, headers=headers, read_timeout=_omr_timeout(), connect_timeout=connect)

    try:
        code, hdrs, raw = post(f"/v1/{route}/jobs")
        if code == 202:
            try:
                return _wait_for_job(url, tok, raw, progress)
            except RogJobLostError:
                code, hdrs, raw = post(f"/v1/{route}/jobs")  # the worker restarted: send the scan once more
                if code == 202:
                    return _wait_for_job(url, tok, raw, progress)
        if route == "omr" and code in (404, 405):  # a worker from before scan jobs
            code, hdrs, raw = post("/v1/omr")
    except RogUnavailableError as exc:
        _mark_offline(url, tok, str(exc))
        raise

    if code in (502, 503, 504):
        detail = _extract_error_detail(code, raw)
        _mark_offline(url, tok, detail)
        raise RogUnavailableError(f"ROG AI worker unavailable ({detail})", detail=_plain_detail(raw))
    if code != 200:
        raise RogError(f"ROG OMR failed ({_extract_error_detail(code, raw)})", detail=_plain_detail(raw))

    ctype = hdrs.get("content-type", "")
    if "xml" in ctype and not ctype.startswith("application/json"):
        if not raw.strip():
            raise RogError("ROG OMR returned empty MusicXML.")
        summary: dict[str, Any] = {}
        if summary_hdr := hdrs.get("x-rog-summary"):
            try:
                parsed = json.loads(summary_hdr)
                if isinstance(parsed, dict):
                    summary = parsed
            except ValueError:
                pass
        return raw, summary

    try:
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("OMR response must be a JSON object")
    except ValueError as exc:
        raise RogError(f"ROG OMR returned invalid JSON: {exc}") from exc

    return _omr_result(payload)


def expressive_plan(score_bytes: bytes, fmt: str, transpose: int = 0) -> dict[str, Any] | None:
    """Request GPU neural expressive piano phrasing from POST {ROG_AI_URL}/v1/expressive.

    Returns None immediately when ROG_AI_URL is unset, cached offline, or unreachable so the Mac
    engine falls back seamlessly to local deterministic partitura rules without stalling playback.
    """
    url = _base_url()
    if not url or not score_bytes:
        return None

    tok = _token()
    cached = _peek_health(url, tok)
    if cached is not None and not cached["online"]:
        return None

    payload = json.dumps(
        {
            "score_b64": base64.b64encode(score_bytes).decode("ascii"),
            "format": fmt,
            "transpose": int(transpose),
        }
    ).encode("utf-8")

    try:
        code, _hdrs, raw = _request(
            url,
            tok,
            "POST",
            "/v1/expressive",
            body=payload,
            headers={"Content-Type": "application/json"},
            read_timeout=_exp_timeout(),
        )
    except RogUnavailableError as exc:
        _mark_offline(url, tok, str(exc))
        return None

    if code in (502, 503, 504):
        _mark_offline(url, tok, _extract_error_detail(code, raw))
        return None
    if code != 200:
        return None

    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None

    if not isinstance(data, dict):
        return None
    return data
