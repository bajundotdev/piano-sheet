"""Tests for the Mac-side ROG GPU client (app/rog_client.py) and ROG CUDA worker (rog/server.py)."""

from __future__ import annotations

import base64
import email
import http.server
import io
import json
import socket
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import rog_client
from conftest import SATB
from rog import server as rog_server


SAMPLE_XML = """<?xml version="1.0" encoding="utf-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1">
      <part-name>Vocal</part-name>
      <score-instrument id="P1-I1"><instrument-name>Choir</instrument-name></score-instrument>
      <midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>54</midi-program></midi-instrument>
    </score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <!-- imgpos: 240, 180 -->
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <note><chord/><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
    </measure>
  </part>
</score-partwise>
"""


@pytest.fixture(autouse=True)
def _clean_rog_env(monkeypatch: pytest.MonkeyPatch):
    for var in (
        "ROG_AI_URL",
        "ROG_AI_TOKEN",
        "ROG_OMR_TIMEOUT_S",
        "ROG_EXP_TIMEOUT_S",
        "ROG_HEALTH_TTL_S",
        "ROG_CONNECT_TIMEOUT_S",
        "OLLAMA_URL",
        "OLLAMA_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)
    rog_client.reset_cache()
    with rog_server._probe_lock:
        rog_server._gpu_cache = None
        rog_server._ollama_cache.clear()
    yield
    rog_client.reset_cache()


class _MockRogServer:
    """Threaded HTTP/1.1 keep-alive mock server exercising rog_client pooling, auth, and endpoints."""

    def __init__(self, *, required_token: str = "", drop_first_post: bool = False) -> None:
        self.required_token = required_token
        self.drop_first_post = drop_first_post
        self._dropped_once = False
        self.requests: list[dict[str, Any]] = []
        self.omr_status = 200
        self.omr_body: dict[str, Any] = {
            "filename": "page.musicxml",
            "musicxml": SAMPLE_XML,
            "musicxml_b64": base64.b64encode(SAMPLE_XML.encode("utf-8")).decode("ascii"),
            "summary": {
                "gpu": "NVIDIA GeForce RTX 2070 (8192 MiB)",
                "added": 2,
                "annotations": ["Allegro", "dolce"],
            },
        }
        self.exp_status = 200
        self.exp_body: dict[str, Any] = {
            "engine": "rog-neural-phrasing-cuda",
            "device": "cuda",
            "gpu": "NVIDIA GeForce RTX 2070 (8192 MiB)",
            "baseBpm": 108.0,
            "tempoCurve": [{"beat": 0.0, "bpm": 108.0, "scale": 1.0}],
            "notes": [{"key": "1:0:60:0", "velocity": 78, "onsetShiftMs": -3.5, "durationRatio": 0.95}],
            "pedals": [{"beat": 0.06, "cc": 64, "value": 96}],
        }

        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def _check_auth(self) -> bool:
                if not outer.required_token:
                    return True
                auth = self.headers.get("Authorization", "")
                if auth == f"Bearer {outer.required_token}":
                    return True
                payload = json.dumps({"detail": "Unauthorized"}).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return False

            def _send_json(self, code: int, obj: dict[str, Any]) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                outer.requests.append(
                    {
                        "method": "GET",
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "client_port": self.client_address[1],
                    }
                )
                if not self._check_auth():
                    return
                if self.path == "/health":
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "gpu": "NVIDIA GeForce RTX 2070 (8192 MiB)",
                            "models": ["homr-gpu", "rapidocr", "qwen2.5vl:7b", "pianist-neural-phrasing-cuda"],
                        },
                    )
                else:
                    self._send_json(404, {"detail": "Not found"})

            def do_POST(self) -> None:
                if outer.drop_first_post and not outer._dropped_once:
                    outer._dropped_once = True
                    self.connection.close()
                    return

                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length > 0 else b""
                outer.requests.append(
                    {
                        "method": "POST",
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "content_type": self.headers.get("Content-Type", ""),
                        "body": body,
                        "client_port": self.client_address[1],
                    }
                )
                if not self._check_auth():
                    return
                if self.path == "/v1/omr":
                    self._send_json(outer.omr_status, outer.omr_body)
                elif self.path == "/v1/expressive":
                    self._send_json(outer.exp_status, outer.exp_body)
                else:
                    self._send_json(404, {"detail": "Not found"})

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)


@pytest.fixture
def mock_rog():
    srv = _MockRogServer()
    try:
        yield srv
    finally:
        srv.close()


# ---------- Mac-side app/rog_client.py tests ----------


def test_rog_client_unconfigured_defaults(monkeypatch: pytest.MonkeyPatch):
    assert rog_client.configured() is False
    st = rog_client.status()
    assert st == {
        "configured": False,
        "online": False,
        "url": None,
        "gpu": None,
        "models": [],
        "latencyMs": None,
        "error": None,
    }
    assert rog_client.expressive_plan(b"X:1\nK:C\nCDEF|]\n", "abc") is None

    monkeypatch.setenv("ROG_AI_URL", "ftp://rog-ai:8090")
    assert rog_client.configured() is False

    with pytest.raises(rog_client.RogUnavailableError, match="not configured"):
        rog_client.omr_and_annotate(Path("nonexistent.png"))


def test_rog_client_status_caching_and_keepalive_pooling(monkeypatch: pytest.MonkeyPatch, mock_rog: _MockRogServer):
    monkeypatch.setenv("ROG_AI_URL", f"{mock_rog.url}///")
    monkeypatch.setenv("ROG_HEALTH_TTL_S", "30")

    assert rog_client.configured() is True
    first = rog_client.status()
    assert first["configured"] is True
    assert first["online"] is True
    assert first["url"] == mock_rog.url
    assert first["gpu"] == "NVIDIA GeForce RTX 2070 (8192 MiB)"
    assert "qwen2.5vl:7b" in first["models"]
    assert isinstance(first["latencyMs"], float) and first["latencyMs"] >= 0.0
    assert first["error"] is None
    assert len(mock_rog.requests) == 1

    # Mutating caller copy must not pollute cached state, and cached call must not hit network.
    first["models"].append("tampered")
    second = rog_client.status()
    assert "tampered" not in second["models"]
    assert len(mock_rog.requests) == 1

    # Force refresh bypasses TTL AND reuses the pooled keep-alive socket (same ephemeral client port).
    forced = rog_client.status(force=True)
    assert forced["online"] is True
    assert len(mock_rog.requests) == 2
    assert mock_rog.requests[0]["client_port"] == mock_rog.requests[1]["client_port"]


def test_rog_client_retries_automatically_on_dropped_keepalive_socket(monkeypatch: pytest.MonkeyPatch):
    srv = _MockRogServer(drop_first_post=True)
    try:
        monkeypatch.setenv("ROG_AI_URL", srv.url)
        # Warm the keep-alive pool with GET /health, then trigger server drop on reused POST socket.
        assert rog_client.status()["online"] is True
        plan = rog_client.expressive_plan(b"X:1\nK:C\nCDEF|]\n", "abc", transpose=2)
        assert plan is not None
        assert plan["engine"] == "rog-neural-phrasing-cuda"
        assert srv._dropped_once is True
    finally:
        srv.close()


def test_rog_client_fast_offline_failover(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    # Bind and immediately close an ephemeral socket to guarantee a closed local port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    monkeypatch.setenv("ROG_AI_URL", f"http://127.0.0.1:{closed_port}")
    monkeypatch.setenv("ROG_CONNECT_TIMEOUT_S", "0.25")
    monkeypatch.setenv("ROG_HEALTH_TTL_S", "10")

    t0 = time.perf_counter()
    plan = rog_client.expressive_plan(b"X:1\nK:C\nCDEF|]\n", "abc")
    elapsed_first = time.perf_counter() - t0
    assert plan is None
    assert elapsed_first < 0.5

    # Subsequent calls within ROG_HEALTH_TTL_S short-circuit from offline health cache in <5 ms.
    t1 = time.perf_counter()
    assert rog_client.expressive_plan(b"X:1\nK:C\nCDEF|]\n", "abc") is None
    assert (time.perf_counter() - t1) < 0.02

    st = rog_client.status()
    assert st["configured"] is True
    assert st["online"] is False
    assert st["error"] is not None

    scan = tmp_path / "scan.png"
    scan.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    with pytest.raises(rog_client.RogUnavailableError):
        rog_client.omr_and_annotate(scan)


def test_rog_client_bearer_token_and_omr_and_expressive_payloads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    srv = _MockRogServer(required_token="super-secret-rog")
    try:
        monkeypatch.setenv("ROG_AI_URL", srv.url)
        scan = tmp_path / "etude-page1.png"
        scan_data = b"\x89PNG\r\n\x1a\nsynthetic-scan-bytes"
        scan.write_bytes(scan_data)

        # Without token: status reports offline w/ 401, OMR raises RogError, expressive_plan returns None.
        st_no_tok = rog_client.status(force=True)
        assert st_no_tok["online"] is False
        assert "401" in (st_no_tok["error"] or "")

        with pytest.raises(rog_client.RogError, match="401"):
            rog_client.omr_and_annotate(scan)

        rog_client.reset_cache()
        assert rog_client.expressive_plan(SATB.encode("utf-8"), "abc") is None

        # With matching ROG_AI_TOKEN: all 3 calls succeed and send Authorization: Bearer ...
        monkeypatch.setenv("ROG_AI_TOKEN", "super-secret-rog")
        st_ok = rog_client.status(force=True)
        assert st_ok["online"] is True

        xml_bytes, summary = rog_client.omr_and_annotate(scan)
        assert b"<score-partwise" in xml_bytes
        assert summary["annotations"] == ["Allegro", "dolce"]

        omr_req = next(r for r in reversed(srv.requests) if r["path"] == "/v1/omr")
        assert omr_req["auth"] == "Bearer super-secret-rog"
        msg = email.message_from_bytes(
            f"Content-Type: {omr_req['content_type']}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + omr_req["body"]
        )
        parts = [p for p in msg.walk() if p.get_content_disposition() == "form-data"]
        assert len(parts) == 1
        assert parts[0].get_filename() == "etude-page1.png"
        assert parts[0].get_payload(decode=True) == scan_data

        plan = rog_client.expressive_plan(SATB.encode("utf-8"), "abc", transpose=-3)
        assert plan is not None
        assert plan["pedals"] == [{"beat": 0.06, "cc": 64, "value": 96}]
        exp_req = next(r for r in reversed(srv.requests) if r["path"] == "/v1/expressive")
        sent_json = json.loads(exp_req["body"].decode("utf-8"))
        assert sent_json["format"] == "abc"
        assert sent_json["transpose"] == -3
        assert base64.b64decode(sent_json["score_b64"]) == SATB.encode("utf-8")
    finally:
        srv.close()


def test_rog_client_omr_error_handling(monkeypatch: pytest.MonkeyPatch, mock_rog: _MockRogServer, tmp_path: Path):
    monkeypatch.setenv("ROG_AI_URL", mock_rog.url)

    with pytest.raises(rog_client.RogError, match="does not exist"):
        rog_client.omr_and_annotate(tmp_path / "missing.png")

    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    with pytest.raises(rog_client.RogError, match="empty"):
        rog_client.omr_and_annotate(empty)

    valid = tmp_path / "bad-scan.png"
    valid.write_bytes(b"scan-bytes")

    mock_rog.omr_status = 422
    mock_rog.omr_body = {"detail": "homr could not read this scan."}
    with pytest.raises(rog_client.RogError, match="homr could not read"):
        rog_client.omr_and_annotate(valid)

    mock_rog.omr_status = 503
    mock_rog.omr_body = {"detail": "GPU worker warming up"}
    with pytest.raises(rog_client.RogUnavailableError, match="503"):
        rog_client.omr_and_annotate(valid)


# ---------- ROG-side rog/server.py FastAPI endpoint tests ----------


def test_rog_server_health_and_bearer_auth(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        rog_server,
        "_probe_gpu",
        lambda: {
            "gpu": "NVIDIA GeForce RTX 2070 (8192 MiB)",
            "vramMb": 8192,
            "cuda": True,
            "onnxProviders": ["CUDAExecutionProvider", "CPUExecutionProvider"],
        },
    )
    monkeypatch.setattr(
        rog_server,
        "_probe_ollama",
        lambda: {
            "url": "http://ollama:11434",
            "model": "qwen2.5vl:7b",
            "online": True,
            "installedModels": ["qwen2.5vl:7b"],
        },
    )
    monkeypatch.setattr(rog_server, "_homr_executable", lambda: "/opt/venv/bin/homr")
    monkeypatch.setattr(rog_server, "_omr_uses_gpu", lambda: True)

    with TestClient(rog_server.app) as c:
        r = c.get("/health")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["gpu"] == "NVIDIA GeForce RTX 2070 (8192 MiB)"
        assert body["vramMb"] == 8192
        assert body["cuda"] is True
        assert "homr-gpu" in body["models"]
        assert "qwen2.5vl:7b" in body["models"]

        # Enable bearer token auth dynamically via ROG_AI_TOKEN.
        monkeypatch.setenv("ROG_AI_TOKEN", "rog-tailnet-token")
        assert c.get("/health").status_code == 401
        assert c.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
        ok = c.get("/health", headers={"Authorization": "Bearer rog-tailnet-token"})
        assert ok.status_code == 200
        assert ok.json()["ok"] is True


def test_rog_server_omr_endpoint_with_ollama_vlm_grounding_and_piano_normalization(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OLLAMA_URL", "http://ollama.local:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5vl:7b")
    monkeypatch.setattr(
        rog_server,
        "_probe_gpu",
        lambda: {
            "gpu": "NVIDIA GeForce RTX 2070 (8192 MiB)",
            "vramMb": 8192,
            "cuda": True,
            "onnxProviders": ["CUDAExecutionProvider"],
        },
    )

    def fake_run_homr(scan_path: Path, progress=None) -> Path:
        out = scan_path.with_suffix(".musicxml")
        out.write_text(SAMPLE_XML, encoding="utf-8")
        return out

    monkeypatch.setattr(rog_server, "_run_homr", fake_run_homr)

    class _FakeOllamaResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            inner = json.dumps(
                {
                    "annotations": [
                        {"bbox": [120, 60, 260, 95], "kind": "tempo", "text": "Allegro"},
                        {"bbox": [220, 210, 310, 240], "kind": "words", "text": "dolce"},
                    ]
                }
            )
            return json.dumps({"response": inner}).encode("utf-8")

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: _FakeOllamaResp())

    with TestClient(rog_server.app) as c:
        bad_ext = c.post("/v1/omr", files={"file": ("notes.docx", b"PK", "application/octet-stream")})
        assert bad_ext.status_code == 415

        empty_scan = c.post("/v1/omr", files={"file": ("empty.png", b"", "image/png")})
        assert empty_scan.status_code == 422

        ok = c.post("/v1/omr", files={"file": ("sonata.png", b"\x89PNG\r\n\x1a\npage", "image/png")})
        assert ok.status_code == 200, ok.text
        payload = ok.json()
        assert payload["filename"] == "sonata.musicxml"
        xml_text = payload["musicxml"]
        assert base64.b64decode(payload["musicxml_b64"]).decode("utf-8") == xml_text
        # homr's midi-program 54 (Voice Oohs) normalized to 1 (Acoustic Grand Piano).
        assert "<midi-program>1</midi-program>" in xml_text
        assert "<midi-program>54</midi-program>" not in xml_text
        # VLM grounded markings injected when running standalone or via app.annotate.
        assert "Allegro" in xml_text
        assert payload["summary"]["gpu"] == "NVIDIA GeForce RTX 2070 (8192 MiB)"
        assert payload["summary"]["ollamaModel"] == "qwen2.5vl:7b"


def test_rog_server_expressive_endpoint_shapes_chords_tempo_and_pedals(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        rog_server,
        "_probe_gpu",
        lambda: {
            "gpu": "NVIDIA GeForce RTX 2070 (8192 MiB)",
            "vramMb": 8192,
            "cuda": True,
            "onnxProviders": ["CUDAExecutionProvider"],
        },
    )

    with TestClient(rog_server.app) as c:
        assert c.post("/v1/expressive", json={}).status_code == 422
        assert c.post("/v1/expressive", json={"score_b64": "!!!not-base64!!!"}).status_code == 422

        # Test MusicXML chord voicing (C4-E4-G4 chord at beat 0 -> G4 top note voiced brightest).
        r_xml = c.post(
            "/v1/expressive",
            json={
                "score_b64": base64.b64encode(SAMPLE_XML.encode("utf-8")).decode("ascii"),
                "format": "musicxml",
                "transpose": 0,
            },
        )
        assert r_xml.status_code == 200, r_xml.text
        plan = r_xml.json()
        assert plan["device"] == "cuda"
        assert plan["gpu"] == "NVIDIA GeForce RTX 2070 (8192 MiB)"
        assert len(plan["notes"]) == 4

        chord_notes = {n["pitch"]: n for n in plan["notes"] if n["qstampTicks"] == 0}
        assert set(chord_notes) == {60, 64, 67}
        assert chord_notes[67]["velocity"] > chord_notes[64]["velocity"], "melody top note voiced above inner chord tone"
        assert chord_notes[60]["velocity"] > chord_notes[64]["velocity"], "bass root voiced above inner chord tone"
        assert "gate" in chord_notes[67] and "duration_ratio" in chord_notes[67]
        assert plan["tempo_curve"] == plan["tempoCurve"]
        assert "qstamp" in plan["tempo_curve"][0] and "bpm" in plan["tempo_curve"][0]
        assert any(p["cc"] == 64 and p["value"] > 0 and "qstamp" in p for p in plan["pedals"])
        assert plan["pedals"][-1]["value"] == 0

        # Test multi-voice ABC score with transposition (+2 semitones).
        r_abc = c.post(
            "/v1/expressive",
            json={"score": SATB, "format": "abc", "transpose": 2},
        )
        assert r_abc.status_code == 200, r_abc.text
        abc_plan = r_abc.json()
        assert abc_plan["baseBpm"] == 90.0
        assert len(abc_plan["notes"]) >= 12
        assert len(abc_plan["tempoCurve"]) >= 2
        assert len(abc_plan["velocityByKey"]) >= 12


def test_mac_and_rog_compose_dockerfile_and_env_contracts():
    root = Path(__file__).resolve().parent.parent

    mac_compose = (root / "compose.yaml").read_text(encoding="utf-8")
    assert "WITH_OMR: ${WITH_OMR:-0}" in mac_compose
    assert "ROG_AI_URL: ${ROG_AI_URL:-}" in mac_compose
    assert "ROG_AI_TOKEN: ${ROG_AI_TOKEN:-}" in mac_compose

    env_example = (root / ".env.example").read_text(encoding="utf-8")
    assert "ROG_AI_URL=http://rog-ai:8090" in env_example
    assert "100.64.167.48" in env_example
    assert "WITH_OMR=0" in env_example

    rog_pyproject = (root / "rog" / "pyproject.toml").read_text(encoding="utf-8")
    assert "homr[cuda] @ git+https://github.com/bajundotdev/homr@c9136c6" in rog_pyproject
    assert "torch" not in rog_pyproject, "torch pulls in CUDA 12 libraries that break onnxruntime's CUDA 13 ones"
    assert "partitura" in rog_pyproject

    rog_dockerfile = (root / "rog" / "Dockerfile").read_text(encoding="utf-8")
    assert "nvidia/cuda:" in rog_dockerfile
    assert "pytorch_model_" not in rog_dockerfile, "the homr fork names its own models"
    assert "homr --init" in rog_dockerfile

    rog_compose = (root / "rog" / "compose.yaml").read_text(encoding="utf-8")
    assert "sheet-piano-rog-ai" in rog_compose
    assert "${ROG_AI_PORT:-8090}:8090" in rog_compose
    assert "driver: nvidia" in rog_compose
    assert "qwen2.5vl:7b" in rog_compose

    deploy_sh = root / "rog" / "deploy.sh"
    assert deploy_sh.is_file()
    assert deploy_sh.stat().st_mode & 0o111, "rog/deploy.sh must be executable"
    assert 'ROG_HOST="${ROG_HOST:-rog-ai}"' in deploy_sh.read_text(encoding="utf-8")


# ---------- scan jobs ----------


class _Jobs:
    """Stands in for rog_client._request: a worker that answers a fixed list of job states."""

    def __init__(self, *states):
        self.states = list(states)
        self.calls: list[tuple[str, str]] = []

    def __call__(self, url, tok, method, path, **_kw):
        self.calls.append((method, path))
        if method == "POST":
            return 202, {"content-type": "application/json"}, b'{"id": "abc", "status": "queued"}'
        state = self.states.pop(0)
        if isinstance(state, Exception):
            raise state
        code, body = state if isinstance(state, tuple) else (200, state)
        return code, {"content-type": "application/json"}, json.dumps(body).encode()


@pytest.fixture
def scan(monkeypatch, tmp_path):
    monkeypatch.setenv("ROG_AI_URL", "http://rog-ai:8090")
    monkeypatch.setattr(rog_client, "JOB_POLL_S", 0.0)
    p = tmp_path / "page.pdf"
    p.write_bytes(b"%PDF")
    return p


DONE = {"status": "done", "result": {"musicxml": "<score/>", "summary": {"pages": 10}}}


def test_client_polls_a_job_and_survives_a_dropped_connection(monkeypatch, scan):
    jobs = _Jobs(
        {"status": "running", "stage": "reading", "page": 3, "pages": 10},
        rog_client.RogUnavailableError("Wi-Fi drop"),
        {"status": "running", "stage": "annotating"},
        DONE,
    )
    monkeypatch.setattr(rog_client, "_request", jobs)
    seen = []
    xml, summary = rog_client.omr_and_annotate(scan, lambda *a: seen.append(a))
    assert (xml, summary) == (b"<score/>", {"pages": 10})
    assert seen == [("reading", 3, 10), ("annotating", 0, 0)]
    assert [m for m, _ in jobs.calls] == ["POST", "GET", "GET", "GET", "GET"]


@pytest.mark.parametrize(
    ("state", "match"),
    [
        ({"status": "error", "error": "homr took longer than 660s"}, "took longer"),
        ((404, {"detail": "Unknown scan job"}), "Unknown scan job"),
    ],
)
def test_client_reports_a_failed_or_lost_job(monkeypatch, scan, state, match):
    monkeypatch.setattr(rog_client, "_request", _Jobs(state, state))
    with pytest.raises(rog_client.RogError, match=match):
        rog_client.omr_and_annotate(scan)


def test_client_gives_up_when_the_worker_stays_away(monkeypatch, scan):
    monkeypatch.setattr(rog_client, "JOB_LOST_S", 0.0)
    monkeypatch.setattr(rog_client, "_request", _Jobs(rog_client.RogUnavailableError("gone")))
    with pytest.raises(rog_client.RogUnavailableError, match="Lost contact"):
        rog_client.omr_and_annotate(scan)


def _await_job(c, job_id):
    for _ in range(200):
        job = c.get(f"/v1/omr/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.02)
    raise AssertionError("job never ended")


def _fake_homr(tmp_path, body: str) -> str:
    exe = tmp_path / "homr"
    exe.write_text(f"#!/bin/sh\n{body}\n")
    exe.chmod(0o755)
    return str(exe)


def test_server_job_runs_homr_and_returns_the_score(monkeypatch, tmp_path):
    (tmp_path / "out.xml").write_text(SAMPLE_XML)
    exe = _fake_homr(tmp_path, f'echo "Processing source.png" >&2; cp {tmp_path}/out.xml "$(dirname "$1")/source.musicxml"')
    monkeypatch.setattr(rog_server, "_homr_executable", lambda: exe)
    monkeypatch.setattr(rog_server, "_enrich_scan_annotations", lambda *_: {"pages": 1})
    with TestClient(rog_server.app) as c:
        r = c.post("/v1/omr/jobs", files={"file": ("page.png", b"png", "image/png")})
        assert r.status_code == 202
        job = _await_job(c, r.json()["id"])
        assert job["status"] == "done", job
        assert (job["page"], job["pages"]) == (0, 0) and job["stage"] == "annotating"
        assert "<score-partwise" in job["result"]["musicxml"]
        assert c.get("/v1/omr/jobs/nope").status_code == 404


def test_server_job_reports_homr_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(rog_server, "_homr_executable", lambda: _fake_homr(tmp_path, "echo No staffs found; exit 1"))
    with TestClient(rog_server.app) as c:
        job = _await_job(c, c.post("/v1/omr/jobs", files={"file": ("p.png", b"png", "image/png")}).json()["id"])
    assert job["status"] == "error" and job["code"] == 422 and "No staffs found" in job["error"]


def test_server_timeout_also_ends_what_homr_started(monkeypatch, tmp_path):
    monkeypatch.setenv("OMR_TIMEOUT_S", "1")
    # The background child keeps homr's output open; killing only homr would leave the read hanging.
    monkeypatch.setattr(rog_server, "_homr_executable", lambda: _fake_homr(tmp_path, "sleep 30 & sleep 30"))
    started = time.monotonic()
    with pytest.raises(rog_server.HTTPException) as e:
        rog_server._run_homr(tmp_path / "source.png")
    assert e.value.status_code == 504 and time.monotonic() - started < 10


def test_time_limit_grows_with_the_pages(monkeypatch):
    monkeypatch.delenv("OMR_TIMEOUT_S", raising=False)
    assert rog_server._omr_timeout_s(1) == 120
    assert rog_server._omr_timeout_s(10) == 660


def test_server_rejoins_a_scan_that_is_sent_again(monkeypatch):
    release = threading.Event()

    def read(stem, ext, data, progress=None):
        assert release.wait(10)
        return {"musicxml": stem}

    monkeypatch.setattr(rog_server, "_read_scan", read)
    with TestClient(rog_server.app) as c:
        send = lambda data: c.post("/v1/omr/jobs", files={"file": ("p.png", data, "image/png")}).json()["id"]  # noqa: E731
        first = send(b"same")
        assert send(b"same") == first
        other = send(b"different")
        assert other != first
        release.set()
        assert _await_job(c, first)["status"] == "done" and _await_job(c, other)["status"] == "done"
        assert "digest" not in c.get(f"/v1/omr/jobs/{first}").json()
        assert send(b"same") != first, "a finished scan can be read again"


def test_client_sends_the_scan_again_when_the_worker_restarted(monkeypatch, scan):
    jobs = _Jobs((404, {"detail": "Unknown scan job"}), DONE)
    monkeypatch.setattr(rog_client, "_request", jobs)
    assert rog_client.omr_and_annotate(scan)[0] == b"<score/>"
    assert [m for m, _ in jobs.calls] == ["POST", "GET", "POST", "GET"]


@pytest.mark.parametrize(("unit", "quarters"), [("eighth", 70.0), ("quarter", 140.0), ("half", 280.0)])
def test_expressive_tempo_counts_the_printed_note(unit, quarters):
    mark = (
        f"<direction><direction-type><metronome><beat-unit>{unit}</beat-unit><per-minute>140</per-minute></metronome>"
        f'</direction-type><sound tempo="{quarters:g}"/></direction>'
    )
    xml = SAMPLE_XML.replace("<!-- imgpos", mark + "<!-- imgpos", 1)
    _notes, markings = rog_server._parse_score_events(xml.encode(), "musicxml", 0)
    assert markings["baseBpm"] == quarters


# ---------- handwritten reader ----------


def _fake_reader_cmd(monkeypatch, tmp_path, body: str) -> Path:
    """Replace `python -m homr.handwritten` with a script that logs its arguments, then runs body."""
    log = tmp_path / "args.log"
    script = tmp_path / "handwritten"
    script.write_text(f'#!/bin/sh\necho "$@" > {log}\n{body}\n')
    script.chmod(0o755)
    monkeypatch.setattr(rog_server, "_handwritten_command", lambda: [str(script)])
    return log


_WRITES_BOTH = (
    f"cat > \"${{1%.*}}.musicxml\" <<'XML'\n{SAMPLE_XML}\nXML\n"
    'echo \'{"reader": "h-1"}\' > "${1%.*}.staves.json"'
)


def _post_handwritten(c, name="page.png"):
    r = c.post("/v1/handwritten/jobs", files={"file": (name, b"png", "image/png")})
    assert r.status_code == 202
    return _await_job(c, r.json()["id"])


def test_handwritten_job_returns_musicxml_and_reader(monkeypatch, tmp_path):
    reader = tmp_path / "current"
    reader.mkdir()
    monkeypatch.setenv("HANDWRITTEN_READER", str(reader))
    log = _fake_reader_cmd(monkeypatch, tmp_path, _WRITES_BOTH)
    with TestClient(rog_server.app) as c:
        job = _post_handwritten(c)
    assert job["status"] == "done", job
    assert job["result"]["summary"]["reader"] == "h-1"
    assert "annotations" not in job["result"]["summary"] and "added" not in job["result"]["summary"]
    assert "<score-partwise" in job["result"]["musicxml"]
    assert f"--reader {reader}" in log.read_text()


def test_handwritten_without_staff_is_a_clear_422(monkeypatch, tmp_path):
    monkeypatch.setenv("HANDWRITTEN_READER", str(tmp_path / "none"))
    _fake_reader_cmd(monkeypatch, tmp_path, 'echo "No staff found on this picture." >&2; exit 2')
    with TestClient(rog_server.app) as c:
        job = _post_handwritten(c)
    assert (job["status"], job["code"]) == ("error", 422)
    assert job["error"] == "No staff found on this picture."


def test_missing_current_reader_falls_back_to_stock_and_says_so(monkeypatch, tmp_path):
    monkeypatch.setenv("HANDWRITTEN_READER", str(tmp_path / "none"))
    stock = _WRITES_BOTH.replace("h-1", "stock-617")
    log = _fake_reader_cmd(monkeypatch, tmp_path, stock)
    assert rog_server._handwritten_reader() is None
    with TestClient(rog_server.app) as c:
        job = _post_handwritten(c)
    assert job["status"] == "done", job
    assert "--reader" not in log.read_text()
    assert job["result"]["summary"]["reader"] == "stock-617"


def test_incomplete_reader_is_a_503(monkeypatch, tmp_path):
    reader = tmp_path / "current"
    reader.mkdir()
    monkeypatch.setenv("HANDWRITTEN_READER", str(reader))
    _fake_reader_cmd(monkeypatch, tmp_path, f'echo "No reader at {reader}" >&2; exit 2')
    with TestClient(rog_server.app) as c:
        job = _post_handwritten(c)
    assert (job["status"], job["code"]) == ("error", 503)
    assert job["error"] == f"The handwriting reader on the ROG is incomplete ({reader})."


def test_multi_page_pdf_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(rog_server, "_page_count", lambda _p: 2)
    log = _fake_reader_cmd(monkeypatch, tmp_path, _WRITES_BOTH)
    with TestClient(rog_server.app) as c:
        r = c.post("/v1/handwritten/jobs", files={"file": ("m.pdf", b"%PDF", "application/pdf")})
        job = _await_job(c, r.json()["id"])
    assert (job["status"], job["code"]) == ("error", 422)
    assert job["error"] == "Handwritten PDFs are read one page at a time. This one has 2 pages."
    assert not log.exists()


def test_single_page_pdf_is_rendered_then_read(monkeypatch, tmp_path):
    monkeypatch.setattr(rog_server, "_page_count", lambda _p: 1)

    def render(pdf: Path) -> Path:
        img = pdf.with_name("rendered.png")
        img.write_bytes(b"png")
        return img

    monkeypatch.setattr(rog_server, "_render_pdf_page", render)
    log = _fake_reader_cmd(monkeypatch, tmp_path, _WRITES_BOTH)
    with TestClient(rog_server.app) as c:
        r = c.post("/v1/handwritten/jobs", files={"file": ("one.pdf", b"%PDF", "application/pdf")})
        job = _await_job(c, r.json()["id"])
    assert job["status"] == "done", job
    assert "rendered.png" in log.read_text()


def test_same_bytes_on_the_two_endpoints_are_two_jobs(monkeypatch):
    release = threading.Event()

    def read(stem, ext, data, progress=None):
        assert release.wait(10)
        return {"musicxml": "printed"}

    def read_hw(stem, ext, data, progress=None):
        assert release.wait(10)
        return {"musicxml": "handwritten"}

    monkeypatch.setattr(rog_server, "_read_scan", read)
    monkeypatch.setattr(rog_server, "_read_handwritten", read_hw)
    with TestClient(rog_server.app) as c:
        files = {"file": ("p.png", b"same-bytes", "image/png")}
        a = c.post("/v1/omr/jobs", files=files).json()["id"]
        b = c.post("/v1/handwritten/jobs", files=files).json()["id"]
        assert a != b
        release.set()
        assert _await_job(c, a)["result"]["musicxml"] == "printed"
        assert _await_job(c, b)["result"]["musicxml"] == "handwritten"


def test_rog_client_posts_handwriting_to_its_route(monkeypatch, scan):
    jobs = _Jobs(DONE)
    monkeypatch.setattr(rog_client, "_request", jobs)
    rog_client.omr_and_annotate(scan, route="handwritten")
    assert jobs.calls[0] == ("POST", "/v1/handwritten/jobs")
    # a worker without the route is not asked for the printed reading instead
    seen = []

    def old_worker(url, tok, method, path, **_kw):
        seen.append(path)
        return 404, {"content-type": "application/json"}, b'{"detail": "Not found"}'

    monkeypatch.setattr(rog_client, "_request", old_worker)
    with pytest.raises(rog_client.RogError, match="404"):
        rog_client.omr_and_annotate(scan, route="handwritten")
    assert seen == ["/v1/handwritten/jobs"]


def test_handwritten_scan_has_no_local_fallback(monkeypatch, tmp_path):
    import subprocess
    import types

    from app import omr

    def unreachable(*_a, **_k):
        raise rog_client.RogUnavailableError("asleep")

    ran = []
    monkeypatch.setattr(omr, "_homr", lambda: "/usr/bin/homr")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(omr, "_rog_client", lambda: types.SimpleNamespace(configured=lambda: True, omr_and_annotate=unreachable))
    scan = tmp_path / "page.png"
    scan.write_bytes(b"png")
    with pytest.raises(omr.OmrError) as caught:
        omr.scan_to_musicxml(scan, handwritten=True)
    assert str(caught.value) == "Handwritten music is read on the ROG, which couldn't be reached. Try again when it's on."
    assert ran == []


# ---------- what the scan card says when the handwriting reader refuses ----------


def _handwritten_scan(tmp_path):
    scan = tmp_path / "hand.png"
    scan.write_bytes(b"\x89PNG not really")
    return scan


@pytest.mark.parametrize(
    "said",
    ["No staff found on this picture.", "The handwriting reader on the ROG is incomplete (/home/x/handwritten/readers/h-1)."],
)
def test_handwritten_refusal_reaches_the_card_as_the_workers_own_sentence(monkeypatch, tmp_path, said):
    from app import omr

    def refuse(scan, progress=None, route="omr"):
        raise rog_client.RogError(f"ROG OMR failed (HTTP 422: {said})", detail=said)

    monkeypatch.setattr(rog_client, "omr_and_annotate", refuse)
    monkeypatch.setattr(rog_client, "configured", lambda: True)
    with pytest.raises(omr.OmrError) as caught:
        omr.scan_to_musicxml(_handwritten_scan(tmp_path), handwritten=True)
    assert str(caught.value) == said


def test_handwritten_incomplete_reader_503_is_not_called_unreachable(monkeypatch, tmp_path):
    from app import omr

    said = "The handwriting reader on the ROG is incomplete (/home/x/handwritten/readers/h-1)."
    body = json.dumps({"detail": said}).encode()
    monkeypatch.setattr(rog_client, "_base_url", lambda: "http://rog.test")
    monkeypatch.setattr(rog_client, "_request", lambda *a, **k: (503, {}, body))
    with pytest.raises(omr.OmrError) as caught:
        omr.scan_to_musicxml(_handwritten_scan(tmp_path), handwritten=True)
    assert str(caught.value) == said


def test_handwritten_job_error_keeps_the_workers_sentence(monkeypatch, tmp_path):
    from app import omr

    job = json.dumps({"status": "error", "code": 422, "error": "No staff found on this picture."}).encode()

    def request(url, tok, method, path, **kw):
        return (202, {}, b'{"id": "j1"}') if method == "POST" else (200, {}, job)

    monkeypatch.setattr(rog_client, "_base_url", lambda: "http://rog.test")
    monkeypatch.setattr(rog_client, "_request", request)
    with pytest.raises(omr.OmrError) as caught:
        omr.scan_to_musicxml(_handwritten_scan(tmp_path), handwritten=True)
    assert str(caught.value) == "No staff found on this picture."


def test_printed_refusals_keep_their_messages(monkeypatch, tmp_path):
    from app import omr

    monkeypatch.setattr(rog_client, "configured", lambda: True)
    monkeypatch.setattr(
        rog_client, "omr_and_annotate", lambda *a, **k: (_ for _ in ()).throw(rog_client.RogError("ROG OMR failed (HTTP 422: No staffs found)", detail="No staffs found"))
    )
    with pytest.raises(omr.OmrError, match="ROG GPU OMR could not read this scan: ROG OMR failed"):
        omr.scan_to_musicxml(_handwritten_scan(tmp_path))
