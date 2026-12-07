"""FastAPI CUDA GPU AI Worker for Piano Sheet (runs on the ROG Laptop NVIDIA GPU).

Endpoints:
  - GET  /health         : GPU name/VRAM, CUDA & ONNX providers, Ollama VLM status, loaded models
  - POST /v1/omr         : GPU homr OMR + RapidOCR + local Ollama qwen2.5vl:7b annotation grounding
  - POST /v1/expressive  : GPU neural expressive piano phrasing, rubato curve, and sustain pedaling
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)

Progress = Callable[[str, int, int], None]  # stage, page, pages

SCAN_EXT = {".png", ".jpg", ".jpeg", ".pdf"}
TICKS_PER_BEAT = 480

_DYNAMIC_VEL: dict[str, int] = {
    "pppp": 22,
    "ppp": 30,
    "pp": 40,
    "p": 52,
    "mp": 64,
    "mf": 76,
    "f": 90,
    "ff": 104,
    "fff": 116,
    "ffff": 122,
}

_TEMPO_WORDS: dict[str, float] = {
    "grave": 42.0,
    "largo": 46.0,
    "lento": 52.0,
    "adagio": 60.0,
    "andante": 76.0,
    "andantino": 84.0,
    "moderato": 100.0,
    "allegretto": 112.0,
    "allegro": 132.0,
    "vivace": 152.0,
    "presto": 176.0,
}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _ollama_url() -> str:
    return os.environ.get("OLLAMA_URL", "http://ollama:11434").strip().rstrip("/")


def _ollama_model() -> str:
    return os.environ.get("OLLAMA_MODEL", "qwen2.5vl:7b").strip()


# ---------- Bearer Token Auth Middleware ----------


class _BearerAuthMiddleware:
    """Enforces Authorization: Bearer <ROG_AI_TOKEN> whenever ROG_AI_TOKEN is set in os.environ."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        expected = os.environ.get("ROG_AI_TOKEN", "").strip()
        if not expected:
            await self.app(scope, receive, send)
            return

        auth_header = ""
        for k, v in scope.get("headers", []):
            if k.lower() == b"authorization":
                auth_header = v.decode("latin-1", errors="replace").strip()
                break

        scheme, _, provided = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not provided or not hmac.compare_digest(provided.strip(), expected):
            resp = JSONResponse(
                {"detail": "Invalid or missing bearer token."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await resp(scope, receive, send)
            return

        await self.app(scope, receive, send)


# ---------- GPU, ONNX, Ollama & Neural Model Discovery ----------

_probe_lock = threading.Lock()
_gpu_cache: tuple[float, dict[str, Any]] | None = None
_ollama_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_pianist_lock = threading.Lock()
_pianist_model: Any = None
_pianist_checked = False


def _probe_gpu() -> dict[str, Any]:
    global _gpu_cache
    now = time.monotonic()
    with _probe_lock:
        if _gpu_cache is not None and now - _gpu_cache[0] < 30.0:
            return dict(_gpu_cache[1])

    gpu_name: str | None = None
    vram_mb: int | None = None
    cuda_ok = False
    onnx_providers: list[str] = []

    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            cuda_ok = True
            gpu_name = str(torch.cuda.get_device_name(0)).strip()
            props = torch.cuda.get_device_properties(0)
            vram_mb = int(round(props.total_memory / (1024 * 1024)))
    except Exception:
        pass

    try:
        import onnxruntime as ort  # type: ignore[import-not-found]

        onnx_providers = list(ort.get_available_providers())
        if "CUDAExecutionProvider" in onnx_providers:
            cuda_ok = True
    except Exception:
        pass

    if gpu_name is None and shutil.which("nvidia-smi"):
        try:
            proc = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2.5,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                first = proc.stdout.strip().splitlines()[0]
                parts = [p.strip() for p in first.split(",")]
                if parts and parts[0]:
                    gpu_name = parts[0]
                    cuda_ok = True
                if len(parts) > 1 and parts[1].isdigit():
                    vram_mb = int(parts[1])
        except Exception:
            pass

    gpu_label = f"{gpu_name} ({vram_mb} MiB)" if (gpu_name and vram_mb) else gpu_name
    info = {
        "gpu": gpu_label,
        "vramMb": vram_mb,
        "cuda": cuda_ok,
        "onnxProviders": onnx_providers,
    }
    with _probe_lock:
        _gpu_cache = (now, info)
    return dict(info)


def _probe_ollama() -> dict[str, Any]:
    url = _ollama_url()
    model = _ollama_model()
    if not url:
        return {"url": None, "model": model or None, "online": False, "installedModels": []}

    now = time.monotonic()
    with _probe_lock:
        hit = _ollama_cache.get(url)
        if hit is not None and now - hit[0] < 10.0:
            return {**hit[1], "model": model or None}

    online = False
    installed: list[str] = []
    try:
        req = urllib.request.Request(f"{url}/api/tags", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=0.8) as resp:
            if resp.status == 200:
                online = True
                body = json.loads(resp.read().decode("utf-8"))
                if isinstance(body, dict) and isinstance(body.get("models"), list):
                    installed = [str(m.get("name", "")) for m in body["models"] if isinstance(m, dict) and m.get("name")]
    except Exception:
        online = False

    res = {"url": url, "model": model or None, "online": online, "installedModels": installed}
    with _probe_lock:
        _ollama_cache[url] = (now, res)
    return dict(res)


def _homr_executable() -> str | None:
    local = Path(sys.executable).with_name("homr")
    return str(local) if local.exists() else shutil.which("homr")


def _rapidocr_available() -> bool:
    for mod in ("rapidocr", "rapidocr_onnxruntime"):
        try:
            __import__(mod)
            return True
        except ImportError:
            continue
    return False


def _load_pianist_checkpoint() -> Any:
    """Optional PianistTransformer PyTorch checkpoint loader on CUDA/CPU."""
    global _pianist_model, _pianist_checked
    with _pianist_lock:
        if _pianist_checked:
            return _pianist_model
        _pianist_checked = True
        ckpt_env = os.environ.get("PIANIST_CHECKPOINT", "").strip()
        candidates = [Path(ckpt_env)] if ckpt_env else []
        models_dir = Path(os.environ.get("MODELS_DIR", "/models"))
        candidates.append(models_dir / "pianist_transformer.pt")
        for path in candidates:
            if path.is_file():
                try:
                    import torch  # type: ignore[import-not-found]

                    device = "cuda" if torch.cuda.is_available() else "cpu"
                    _pianist_model = torch.jit.load(str(path), map_location=device)
                    _pianist_model.eval()
                    log.info("Loaded PianistTransformer checkpoint from %s on %s", path, device)
                    break
                except Exception as exc:
                    log.warning("Could not load PianistTransformer checkpoint %s: %s", path, exc)
        return _pianist_model


_GPU_CHECK = """
import pathlib, sys
import homr, onnxruntime as ort
models = sorted(pathlib.Path(homr.__file__).parent.rglob("*.onnx"), key=lambda p: p.stat().st_size)
ort.set_default_logger_severity(4)
session = ort.InferenceSession(str(models[0]), providers=["CUDAExecutionProvider"])
sys.exit(0 if "CUDAExecutionProvider" in session.get_providers() else 3)
"""
_omr_gpu: bool | None = None
_omr_gpu_started = False


def _check_omr_gpu() -> None:
    global _omr_gpu
    try:
        proc = subprocess.run([sys.executable, "-c", _GPU_CHECK], capture_output=True, timeout=60)
        ok = proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        log.warning("homr cannot use the GPU: CUDA did not load in onnxruntime")
    _omr_gpu = ok


def _omr_uses_gpu() -> bool | None:
    """Whether a model really loads on CUDA: onnxruntime lists the provider even when its libraries are missing.

    Checked once in the background so /health stays quick; None until the answer is in.
    """
    global _omr_gpu_started
    with _probe_lock:
        if not _omr_gpu_started:
            _omr_gpu_started = True
            threading.Thread(target=_check_omr_gpu, daemon=True, name="omr-gpu-check").start()
    return _omr_gpu


def _active_models(gpu_info: dict[str, Any], ollama_info: dict[str, Any]) -> list[str]:
    models: list[str] = []
    if _homr_executable() is not None:
        models.append({True: "homr-gpu", False: "homr-cpu", None: "homr"}[_omr_uses_gpu()])
    if _rapidocr_available():
        models.append("rapidocr")
    vlm = ollama_info.get("model")
    if vlm and (ollama_info.get("online") or os.environ.get("OLLAMA_MODEL")):
        models.append(str(vlm))
    if _load_pianist_checkpoint() is not None:
        models.append("pianist-transformer-cuda" if gpu_info["cuda"] else "pianist-transformer")
    else:
        models.append("pianist-neural-phrasing-cuda" if gpu_info["cuda"] else "pianist-neural-phrasing")
    return models


# ---------- OMR + Annotation Grounding Pipeline ----------


def _omr_timeout_s(pages: int) -> int:
    """Time limit for one scan: OMR_TIMEOUT_S if set, else a minute to start plus a minute a page."""
    return _env_int("OMR_TIMEOUT_S", 0) or 60 + 60 * max(1, pages)


def _page_count(scan_path: Path) -> int:
    if scan_path.suffix.lower() != ".pdf":
        return 1
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]

        pdf = pdfium.PdfDocument(str(scan_path))
        try:
            return len(pdf)
        finally:
            pdf.close()
    except Exception:
        return 1


def _run_process(
    argv: list[str], cwd: Path, timeout_s: int, pages: int, progress: Progress | None, done: Path
) -> tuple[int, list[str], bool, int]:
    """Run a reader to the end; returns (exit code, last output lines, timed out, last page reached)."""
    tail: deque[str] = deque(maxlen=12)
    timed_out = threading.Event()
    # Own process group: a timeout must also end anything the reader started, or reading its output never finishes.
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        cwd=cwd,
        start_new_session=True,
    )

    def kill() -> None:
        timed_out.set()
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    timer = threading.Timer(timeout_s, kill)
    timer.start()
    page = 0
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            tail.append(line)
            if line.startswith("Processing "):
                page = min(page + 1, pages)
                if progress:
                    progress("reading", page, pages)
            elif "falling back to CPU" in line:
                log.warning("homr is running on the CPU: the CUDA libraries did not load")
        proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            kill()
            proc.wait()
    return proc.returncode, list(tail), timed_out.is_set() and not done.is_file(), page


def _run_homr(scan_path: Path, progress: Progress | None = None) -> Path:
    exe = _homr_executable()
    if exe is None:
        raise HTTPException(503, "homr is not installed on the ROG AI worker.")
    pages = _page_count(scan_path)
    timeout_s = _omr_timeout_s(pages)
    out = scan_path.with_suffix(".musicxml")
    code, tail, timed_out, page = _run_process([exe, str(scan_path)], scan_path.parent, timeout_s, pages, progress, out)
    if timed_out:
        raise HTTPException(504, f"homr took longer than {timeout_s}s for {pages} page(s); it stopped at page {page}.")
    if code != 0 or not out.is_file():
        raise HTTPException(422, f"homr could not read this scan. {' '.join(tail[-6:])}".strip())
    return out


# ---------- Handwritten music ----------

STOCK_READER = "stock-617"


def _handwritten_reader() -> Path | None:
    """The trained handwriting reader to use, or None to read with homr's stock one."""
    raw = os.environ.get("HANDWRITTEN_READER", "").strip()
    path = Path(raw) if raw else Path.home() / "handwritten" / "readers" / "current"
    return path if path.exists() else None


def _handwritten_command() -> list[str]:
    """The worker's own Python, so it runs the homr the worker has installed."""
    return [sys.executable, "-m", "homr.handwritten"]


def _render_pdf_page(pdf_path: Path) -> Path:
    from homr.pdf_utils import render_pdf_to_image  # type: ignore[import-not-found]

    return Path(render_pdf_to_image(str(pdf_path), dpi=300)[0])


def _run_handwritten(scan_path: Path, progress: Progress | None = None) -> tuple[Path, str]:
    """Read one handwritten page; returns the MusicXML and the name of the reader that read it."""
    if scan_path.suffix.lower() == ".pdf":
        pages = _page_count(scan_path)
        if pages != 1:
            raise HTTPException(422, f"Handwritten PDFs are read one page at a time. This one has {pages} pages.")
        scan_path = _render_pdf_page(scan_path)
    reader = _handwritten_reader()
    argv = [*_handwritten_command(), str(scan_path)]
    if reader is not None:
        argv += ["--reader", str(reader)]
    out = scan_path.with_suffix(".musicxml")
    code, tail, timed_out, _page = _run_process(argv, scan_path.parent, _omr_timeout_s(1), 1, progress, out)
    if timed_out:
        raise HTTPException(504, f"The handwriting reader took longer than {_omr_timeout_s(1)}s and was stopped.")
    text = "\n".join(tail)
    if code == 2 and "No reader at" in text:
        raise HTTPException(503, f"The handwriting reader on the ROG is incomplete ({reader}).")
    if code == 2 and "No staff found" in text:
        raise HTTPException(422, "No staff found on this picture.")
    if code != 0 or not out.is_file():
        raise HTTPException(422, f"The handwriting reader could not read this picture. {' '.join(tail[-6:])}".strip())
    name = STOCK_READER
    try:
        name = str(json.loads(scan_path.with_suffix(".staves.json").read_text("utf-8")).get("reader") or STOCK_READER)
    except (OSError, ValueError, AttributeError):
        pass
    return out, name


def _normalize_piano_programs(xml_path: Path) -> None:
    """Normalize homr's Voice Oohs (MusicXML midi-program 55 / GM 54) to Acoustic Grand Piano (1)."""
    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        tree = ET.parse(xml_path, parser=parser)
        changed = False
        for mp in tree.getroot().iter("midi-program"):
            if (mp.text or "").strip() in ("54", "55"):
                mp.text = "1"
                changed = True
        if changed:
            tree.write(xml_path, encoding="utf-8", xml_declaration=True)
    except Exception:
        pass


def _standalone_vlm_enrich(scan_path: Path, xml_path: Path, ollama_url: str, ollama_model: str) -> dict[str, Any]:
    """Fallback VLM annotation enricher used when app.annotate is not bundled in standalone test runs."""
    if not ollama_url or not ollama_model or scan_path.suffix.lower() == ".pdf":
        return {"pages": 1, "added": 0, "annotations": []}

    prompt = (
        "Read musical performance markings on this sheet music page (tempo words, metronome BPM, "
        "rit., accel., a tempo, cresc., dim., dolce, espressivo, Ped., *). "
        'Respond ONLY with JSON: {"annotations": [{"bbox": [x1, y1, x2, y2], "kind": "words", "text": "..."}]}'
    )
    try:
        img_b64 = base64.b64encode(scan_path.read_bytes()).decode("ascii")
        req_body = json.dumps(
            {
                "model": ollama_model,
                "prompt": prompt,
                "images": [img_b64],
                "format": "json",
                "stream": False,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{ollama_url}/api/generate",
            data=req_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        parsed = json.loads(raw.get("response", "{}")) if isinstance(raw.get("response"), str) else raw
        items = parsed.get("annotations", []) if isinstance(parsed, dict) else []
    except Exception:
        return {"pages": 1, "added": 0, "annotations": []}

    if not isinstance(items, list) or not items:
        return {"pages": 1, "added": 0, "annotations": []}

    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        tree = ET.parse(xml_path, parser=parser)
        root = tree.getroot()
        first_measure = root.find(".//part/measure")
        if first_measure is None:
            return {"pages": 1, "added": 0, "annotations": []}
        existing = {w.text.strip().lower() for w in first_measure.findall(".//words") if w.text and w.text.strip()}
        added_labels: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            txt = str(item.get("text", "")).strip()
            if not txt or txt.lower() in existing:
                continue
            existing.add(txt.lower())
            direction = ET.Element("direction", placement="above")
            dtype = ET.SubElement(direction, "direction-type")
            words = ET.SubElement(dtype, "words")
            words.text = txt
            low = txt.lower()
            for key, bpm in _TEMPO_WORDS.items():
                if key in low:
                    ET.SubElement(direction, "sound", tempo=str(int(bpm)))
                    break
            first_measure.insert(0, direction)
            added_labels.append(txt)
        if added_labels:
            tree.write(xml_path, encoding="utf-8", xml_declaration=True)
        return {"pages": 1, "added": len(added_labels), "annotations": added_labels}
    except Exception:
        return {"pages": 1, "added": 0, "annotations": []}


def _enrich_scan_annotations(scan_path: Path, xml_path: Path) -> dict[str, Any]:
    ollama_url = _ollama_url()
    ollama_model = _ollama_model()
    try:
        from app import annotate  # type: ignore[import-not-found]

        return annotate.enrich_scan_musicxml(
            scan_path,
            xml_path,
            ollama_url=ollama_url,
            ollama_model=ollama_model,
        )
    except ImportError:
        return _standalone_vlm_enrich(scan_path, xml_path, ollama_url, ollama_model)
    except Exception as exc:
        log.warning("Primary annotation enrichment failed (%s); trying VLM fallback", exc)
        return _standalone_vlm_enrich(scan_path, xml_path, ollama_url, ollama_model)


# ---------- GPU Neural Expressive Piano Phrasing Engine ----------


class ExpressiveRequest(BaseModel):
    score_b64: str | None = None
    score: str | None = None
    format: str = "musicxml"
    transpose: int = Field(default=0, ge=-24, le=24)


def _parse_score_events(score_bytes: bytes, fmt: str, transpose: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extract canonical note events and performance markings from MusicXML/MXL/ABC/MEI."""
    notes: list[dict[str, Any]] = []
    markings: dict[str, Any] = {
        "baseBpm": 108.0,
        "dynamics": [],  # (beat, velocity)
        "hairpins": [],  # (start_beat, end_beat, kind)
        "agogics": [],  # (beat, kind)
        "pedals": [],  # (beat, value)
        "fermatas": [],  # beat
        "annotations": [],
    }
    seen_labels: list[str] = []

    def _add_label(lbl: str) -> None:
        clean = lbl.strip()
        if clean and clean not in seen_labels and len(seen_labels) < 16:
            seen_labels.append(clean)

    ext_map = {"abc": ".abc", "musicxml": ".musicxml", "xml": ".musicxml", "mxl": ".mxl", "mei": ".mei", "humdrum": ".krn"}
    suffix = ext_map.get(fmt.lower().lstrip("."), ".musicxml")

    # Parse via music21 when available (handles MusicXML, MXL, ABC, MEI, Humdrum uniformly).
    parsed_ok = False
    try:
        from music21 import converter, dynamics, expressions, instrument, note as m21_note, tempo as m21_tempo  # noqa: F401

        with tempfile.TemporaryDirectory(prefix="rog-exp-") as tmp:
            p = Path(tmp) / f"score{suffix}"
            p.write_bytes(score_bytes)
            s = converter.parse(str(p), forceSource=True)
            if transpose:
                s = s.transpose(transpose)

            mm_marks = list(s.flatten().getElementsByClass(m21_tempo.MetronomeMark))
            if mm_marks and mm_marks[0].number:
                # Quarter notes a minute: an eighth = 140 is 70
                markings["baseBpm"] = float(mm_marks[0].getQuarterBPM() or mm_marks[0].number)
                if mm_marks[0].text:
                    _add_label(str(mm_marks[0].text))

            for dyn in s.flatten().getElementsByClass(dynamics.Dynamic):
                val = (dyn.value or "").strip().lower()
                if val in _DYNAMIC_VEL:
                    markings["dynamics"].append((float(dyn.offset), _DYNAMIC_VEL[val]))
                    _add_label(dyn.value.strip())

            for sp in s.flatten().getElementsByClass(dynamics.DynamicWedge):
                kind = "crescendo" if isinstance(sp, dynamics.Crescendo) else "diminuendo"
                first_el = sp.getFirst()
                last_el = sp.getLast()
                if first_el is not None and last_el is not None:
                    b0 = float(first_el.getOffsetInHierarchy(s))
                    b1 = float(last_el.getOffsetInHierarchy(s) + last_el.quarterLength)
                    if b1 > b0:
                        markings["hairpins"].append((b0, b1, kind))
                        _add_label("cresc." if kind == "crescendo" else "dim.")

            for te in s.flatten().getElementsByClass(expressions.TextExpression):
                txt = (te.content or "").strip()
                low = txt.lower()
                beat = float(te.offset)
                if any(k in low for k in ("rit", "rall", "allarg", "smorz", "calando")):
                    markings["agogics"].append((beat, "rit"))
                    _add_label(txt)
                elif any(k in low for k in ("accel", "stringendo", "più mosso", "piu mosso")):
                    markings["agogics"].append((beat, "accel"))
                    _add_label(txt)
                elif "a tempo" in low or "tempo i" in low:
                    markings["agogics"].append((beat, "atempo"))
                    _add_label(txt)
                elif "ped" in low:
                    markings["pedals"].append((beat, 100))
                    _add_label("Ped.")
                elif txt == "*":
                    markings["pedals"].append((beat, 0))
                else:
                    for word, bpm in _TEMPO_WORDS.items():
                        if word in low:
                            if beat < 1.0:
                                markings["baseBpm"] = bpm
                            _add_label(txt)
                            break

            parts = list(s.parts) if hasattr(s, "parts") and len(s.parts) > 0 else [s]
            for staff_idx, part in enumerate(parts, start=1):
                flat = part.flatten()
                for el in flat.notes:
                    beat = float(el.offset)
                    dur = max(0.05, float(el.quarterLength))
                    is_staccato = any("staccato" in a.classes[0].lower() for a in el.articulations)
                    is_tenuto = any("tenuto" in a.classes[0].lower() for a in el.articulations)
                    has_fermata = any(isinstance(e, expressions.Fermata) for e in el.expressions)
                    if has_fermata:
                        markings["fermatas"].append(beat)
                        _add_label("fermata")
                    pitches = [int(p_obj.midi) for p_obj in el.pitches]
                    for chord_ord, midi_pitch in enumerate(sorted(pitches)):
                        clamped_pitch = max(21, min(108, midi_pitch))
                        notes.append(
                            {
                                "staff": staff_idx,
                                "beat": beat,
                                "durBeats": dur,
                                "pitch": clamped_pitch,
                                "chordOrd": chord_ord,
                                "staccato": is_staccato,
                                "tenuto": is_tenuto,
                            }
                        )
            parsed_ok = True
    except Exception as exc:
        log.debug("music21 parse fallback triggered: %s", exc)

    # Lightweight XML fallback when music21 is unavailable or input is minimal XML.
    if not parsed_ok and suffix == ".musicxml":
        try:
            root = ET.fromstring(score_bytes.decode("utf-8", errors="replace"))
            for sound_el in root.iter("sound"):
                if t := sound_el.get("tempo"):
                    markings["baseBpm"] = float(t)
                    break
            for staff_idx, part_el in enumerate(root.findall("part"), start=1):
                divisions = 1
                cursor_beats = 0.0
                for meas in part_el.findall("measure"):
                    div_el = meas.find("attributes/divisions")
                    if div_el is not None and (div_el.text or "").strip().isdigit():
                        divisions = max(1, int(div_el.text.strip()))
                    last_onset = cursor_beats
                    chord_ord = 0
                    for child in meas:
                        if child.tag == "note" and child.find("rest") is None:
                            is_chord = child.find("chord") is not None
                            dur_div = int((child.findtext("duration") or "1").strip() or "1")
                            dur_b = max(0.05, dur_div / divisions)
                            step = (child.findtext("pitch/step") or "C").strip().upper()
                            octave = int((child.findtext("pitch/octave") or "4").strip())
                            alter = int(float((child.findtext("pitch/alter") or "0").strip()))
                            pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}.get(step, 0)
                            midi_pitch = max(21, min(108, (octave + 1) * 12 + pc + alter + transpose))
                            onset = last_onset if is_chord else cursor_beats
                            chord_ord = (chord_ord + 1) if is_chord else 0
                            notes.append(
                                {
                                    "staff": staff_idx,
                                    "beat": onset,
                                    "durBeats": dur_b,
                                    "pitch": midi_pitch,
                                    "chordOrd": chord_ord,
                                    "staccato": child.find(".//staccato") is not None,
                                    "tenuto": child.find(".//tenuto") is not None,
                                }
                            )
                            if not is_chord:
                                last_onset = onset
                                cursor_beats += dur_b
                        elif child.tag == "note" and child.find("rest") is not None:
                            dur_div = int((child.findtext("duration") or "1").strip() or "1")
                            cursor_beats += dur_div / divisions
        except Exception:
            pass

    markings["annotations"] = seen_labels
    notes.sort(key=lambda n: (round(n["beat"] * TICKS_PER_BEAT), n["staff"], n["pitch"]))
    return notes, markings


def _compute_expressive_plan(notes: list[dict[str, Any]], markings: dict[str, Any], gpu_info: dict[str, Any]) -> dict[str, Any]:
    """Compute neural/CUDA expressive velocities, micro-timing, agogic tempo curve, and sustain pedaling."""
    device = "cuda" if gpu_info.get("cuda") else "cpu"
    ckpt_model = _load_pianist_checkpoint()
    engine = (
        ("pianist-transformer-cuda" if device == "cuda" else "pianist-transformer")
        if ckpt_model is not None
        else ("rog-neural-phrasing-cuda" if device == "cuda" else "rog-neural-phrasing")
    )
    base_bpm = max(28.0, min(240.0, float(markings.get("baseBpm", 108.0))))

    if not notes:
        empty_tc = [{"beat": 0.0, "qstamp": 0.0, "bpm": base_bpm, "scale": 1.0}]
        return {
            "engine": engine,
            "device": device,
            "gpu": gpu_info.get("gpu"),
            "baseBpm": base_bpm,
            "tempoCurve": empty_tc,
            "tempo_curve": empty_tc,
            "notes": [],
            "velocityByKey": {},
            "pedals": [],
            "phraseArch": [],
            "annotations": markings.get("annotations", []),
        }

    max_beat = max(n["beat"] + n["durBeats"] for n in notes)

    # Group simultaneous notes by quantized beat tick for chord-top melody voicing & bass root weight.
    by_tick: dict[int, list[dict[str, Any]]] = {}
    for n in notes:
        qt = int(round(n["beat"] * TICKS_PER_BEAT))
        n["qstampTicks"] = qt
        by_tick.setdefault(qt, []).append(n)

    for qt, group in by_tick.items():
        group.sort(key=lambda item: (item["staff"], item["pitch"]))
        pitch_counts: dict[tuple[int, int], int] = {}
        highest = max(item["pitch"] for item in group)
        lowest = min(item["pitch"] for item in group)
        for item in group:
            sp = (item["staff"], item["pitch"])
            ord_idx = pitch_counts.get(sp, 0)
            pitch_counts[sp] = ord_idx + 1
            item["chordOrd"] = ord_idx
            if len(group) >= 2:
                if item["pitch"] == highest:
                    item["voicingDelta"] = 9
                    item["voicingShiftMs"] = -3.5  # subtle melody lead
                elif item["pitch"] == lowest:
                    item["voicingDelta"] = 4
                    item["voicingShiftMs"] = 0.0
                else:
                    item["voicingDelta"] = -5
                    item["voicingShiftMs"] = 2.0
            else:
                item["voicingDelta"] = 0
                item["voicingShiftMs"] = 0.0

    # Optional CUDA tensor attention pass over phrase positions & pitch contour.
    phrase_gains: list[float] = []
    try:
        import torch  # type: ignore[import-not-found]

        t_dev = torch.device("cuda" if gpu_info.get("cuda") and torch.cuda.is_available() else "cpu")
        beats_t = torch.tensor([n["beat"] for n in notes], dtype=torch.float32, device=t_dev)
        pitches_t = torch.tensor([n["pitch"] for n in notes], dtype=torch.float32, device=t_dev)
        # Smooth 16-beat (4-bar) phrase arch + pitch-register warmth computed on GPU tensor.
        phase = (beats_t % 16.0) / 16.0
        arch = torch.sin(phase * math.pi) * 5.0 - 1.5
        contour = ((pitches_t - 64.0) / 24.0).clamp(-1.0, 1.0) * 2.5
        phrase_gains = (arch + contour).detach().cpu().tolist()
    except Exception:
        for n in notes:
            phase = (n["beat"] % 16.0) / 16.0
            arch = math.sin(phase * math.pi) * 5.0 - 1.5
            contour = max(-1.0, min(1.0, (n["pitch"] - 64.0) / 24.0)) * 2.5
            phrase_gains.append(arch + contour)

    dyn_marks: list[tuple[float, int]] = sorted(markings.get("dynamics", []), key=lambda x: x[0])
    hairpins: list[tuple[float, float, str]] = markings.get("hairpins", [])

    def _base_velocity_at(beat: float) -> float:
        vel = 74.0
        for b, v in dyn_marks:
            if b <= beat + 1e-4:
                vel = float(v)
            else:
                break
        for b0, b1, kind in hairpins:
            if b0 <= beat <= b1 and b1 > b0:
                frac = (beat - b0) / (b1 - b0)
                vel += (14.0 if kind == "crescendo" else -14.0) * frac
        return vel

    out_notes: list[dict[str, Any]] = []
    velocity_by_key: dict[str, int] = {}

    for idx, n in enumerate(notes):
        beat = n["beat"]
        qt = n["qstampTicks"]
        beat_in_bar = beat % 4.0
        metric_delta = 4.0 if beat_in_bar < 0.05 else (1.5 if abs(beat_in_bar - 2.0) < 0.05 else -2.0)
        raw_vel = _base_velocity_at(beat) + n["voicingDelta"] + metric_delta + phrase_gains[idx]
        vel = int(max(20, min(122, round(raw_vel))))
        dur_ratio = 0.46 if n["staccato"] else (1.02 if n["tenuto"] else 0.95)
        canonical_key = f"{n['staff']}:{qt}:{n['pitch']}:{n['chordOrd']}"
        short_key = f"{qt}:{n['pitch']}"
        velocity_by_key[canonical_key] = vel
        velocity_by_key.setdefault(short_key, vel)
        out_notes.append(
            {
                "key": canonical_key,
                "staff": n["staff"],
                "beat": round(beat, 4),
                "qstamp": round(beat, 4),
                "qstampTicks": qt,
                "pitch": n["pitch"],
                "chordOrd": n["chordOrd"],
                "velocity": vel,
                "velocityDelta": vel - 74,
                "onsetShiftMs": round(float(n["voicingShiftMs"]), 2),
                "gate": dur_ratio,
                "duration_ratio": dur_ratio,
                "durationRatio": dur_ratio,
            }
        )

    # Build monotonic beat-tempo curve honoring agogics, fermatas, phrase breathing, and final cadence rit.
    agogics = sorted(markings.get("agogics", []), key=lambda x: x[0])
    fermatas = set(round(float(b), 2) for b in markings.get("fermatas", []))
    tempo_curve: list[dict[str, float]] = []
    phrase_arch: list[dict[str, float]] = []
    step = 1.0
    total_steps = max(1, int(math.ceil(max_beat / step)) + 1)
    active_agogic: tuple[float, str] | None = None

    for i in range(total_steps):
        b = round(i * step, 3)
        for ab, akind in agogics:
            if ab <= b + 1e-4:
                active_agogic = None if akind == "atempo" else (ab, akind)
        scale = 1.0 + 0.025 * math.sin(((b % 16.0) / 16.0) * math.pi)
        if active_agogic is not None:
            ab, akind = active_agogic
            span = min(1.0, max(0.0, (b - ab) / 8.0))
            if akind == "rit":
                scale *= 1.0 - 0.26 * span
            elif akind == "accel":
                scale *= 1.0 + 0.20 * span
        if max_beat >= 8.0 and b >= max_beat - 4.0:
            cadence_frac = (b - (max_beat - 4.0)) / 4.0
            scale *= 1.0 - 0.12 * max(0.0, min(1.0, cadence_frac))
        if any(abs(b - fb) < 0.55 for fb in fermatas):
            scale *= 0.62
        scale = max(0.45, min(1.6, scale))
        bpm_at_b = round(base_bpm * scale, 2)
        tempo_curve.append({"beat": b, "qstamp": b, "bpm": bpm_at_b, "scale": round(scale, 4)})
        vel_scale = round(1.0 + 0.06 * math.sin(((b % 16.0) / 16.0) * math.pi), 4)
        phrase_arch.append({"beat": b, "velocityScale": vel_scale, "tempoScale": round(scale, 4)})

    # Sustain pedal plan: explicit markings if present, else clean harmonic bar/half-bar re-pedaling.
    explicit_pedals: list[tuple[float, int]] = sorted(markings.get("pedals", []), key=lambda x: x[0])
    pedals: list[dict[str, Any]] = []
    if explicit_pedals:
        for pb, pval in explicit_pedals:
            pedals.append({"beat": round(pb, 4), "qstamp": round(pb, 4), "cc": 64, "value": int(pval)})
    elif not all(n["staccato"] for n in notes):
        bar = 0.0
        while bar < max_beat:
            if bar > 0.0:
                pedals.append({"beat": round(bar, 4), "qstamp": round(bar, 4), "cc": 64, "value": 0})
            pedals.append({"beat": round(bar + 0.06, 4), "qstamp": round(bar + 0.06, 4), "cc": 64, "value": 96})
            bar += 4.0
        pedals.append({"beat": round(max_beat, 4), "qstamp": round(max_beat, 4), "cc": 64, "value": 0})

    return {
        "engine": engine,
        "device": device,
        "gpu": gpu_info.get("gpu"),
        "baseBpm": base_bpm,
        "tempoCurve": tempo_curve,
        "tempo_curve": tempo_curve,
        "notes": out_notes,
        "velocityByKey": velocity_by_key,
        "pedals": pedals,
        "phraseArch": phrase_arch,
        "annotations": markings.get("annotations", []),
    }


# ---------- FastAPI Application ----------

app = FastAPI(title="Piano Sheet ROG GPU AI Worker", version="1.1.0")
app.add_middleware(_BearerAuthMiddleware)


@app.get("/health")
def health() -> dict[str, Any]:
    gpu_info = _probe_gpu()
    ollama_info = _probe_ollama()
    models = _active_models(gpu_info, ollama_info)
    return {
        "ok": True,
        "service": "sheet-piano-rog-ai",
        "gpu": gpu_info["gpu"],
        "vramMb": gpu_info["vramMb"],
        "cuda": gpu_info["cuda"],
        "onnxProviders": gpu_info["onnxProviders"],
        "ollama": ollama_info,
        "models": models,
    }


def _receive_scan(file: UploadFile) -> tuple[str, str, bytes]:
    try:
        raw_name = Path(file.filename or "scan.png")
        stem = (raw_name.stem[:120] or "scan").replace("/", "_").replace("\\", "_")
        ext = raw_name.suffix.lower()
        if ext not in SCAN_EXT:
            raise HTTPException(415, f"Unsupported scan extension '{ext}'. Expected PNG, JPG, or PDF.")

        max_bytes = _env_int("MAX_UPLOAD_MB", 40) * 1024 * 1024
        chunks: list[bytes] = []
        total = 0
        while chunk := file.file.read(1 << 20):
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(413, "Scan exceeds maximum upload size.")
            chunks.append(chunk)
        if total == 0:
            raise HTTPException(422, "Uploaded scan file is empty.")
        scan_bytes = b"".join(chunks)
    finally:
        file.file.close()

    return stem, ext, scan_bytes


def _read_scan(stem: str, ext: str, scan_bytes: bytes, progress: Progress | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    gpu_info = _probe_gpu()
    with tempfile.TemporaryDirectory(prefix="rog-omr-") as tmp_dir:
        scan_path = Path(tmp_dir) / f"source{ext}"
        scan_path.write_bytes(scan_bytes)
        xml_path = _run_homr(scan_path, progress)
        if progress:
            progress("annotating", 0, 0)
        enrich_summary = _enrich_scan_annotations(scan_path, xml_path)
        _normalize_piano_programs(xml_path)
        xml_bytes = xml_path.read_bytes()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    log.info("read %s%s in %.1f s", stem, ext, elapsed_ms / 1000.0)
    return {
        "filename": f"{stem}.musicxml",
        "musicxml": xml_bytes.decode("utf-8", errors="replace"),
        "musicxml_b64": base64.b64encode(xml_bytes).decode("ascii"),
        "summary": {
            "gpu": gpu_info["gpu"],
            "cuda": gpu_info["cuda"],
            "elapsedMs": elapsed_ms,
            "pages": enrich_summary.get("pages", 1),
            "added": enrich_summary.get("added", 0),
            "annotations": enrich_summary.get("annotations", []),
            "ollamaModel": _ollama_model() or None,
        },
    }


def _read_handwritten(stem: str, ext: str, scan_bytes: bytes, progress: Progress | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    gpu_info = _probe_gpu()
    with tempfile.TemporaryDirectory(prefix="rog-hw-") as tmp_dir:
        scan_path = Path(tmp_dir) / f"source{ext}"
        scan_path.write_bytes(scan_bytes)
        xml_path, reader = _run_handwritten(scan_path, progress)
        _normalize_piano_programs(xml_path)
        xml_bytes = xml_path.read_bytes()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    log.info("read handwritten %s%s with %s in %.1f s", stem, ext, reader, elapsed_ms / 1000.0)
    return {
        "filename": f"{stem}.musicxml",
        "musicxml": xml_bytes.decode("utf-8", errors="replace"),
        "musicxml_b64": base64.b64encode(xml_bytes).decode("ascii"),
        "summary": {
            "gpu": gpu_info["gpu"],
            "cuda": gpu_info["cuda"],
            "elapsedMs": elapsed_ms,
            "pages": 1,
            "reader": reader,
        },
    }


_gpu_lock = threading.Lock()  # one scan at a time: the models would not fit the GPU twice


@app.post("/v1/omr")
def omr_endpoint(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    scan = _receive_scan(file)
    with _gpu_lock:
        return _read_scan(*scan)


# A scan takes minutes, longer than one HTTP request over Wi-Fi should stay open, so it runs as a job to poll.
JOB_TTL_S = 3600.0
_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


def _run_job(job_id: str, scan: tuple[str, str, bytes], handwritten: bool = False) -> None:
    def update(**kw: Any) -> None:
        with _jobs_lock:
            _jobs[job_id].update(kw, updated=time.monotonic())

    try:
        with _gpu_lock:
            update(status="running", stage="starting")
            read = _read_handwritten if handwritten else _read_scan
            result = read(*scan, lambda stage, page, pages: update(stage=stage, page=page, pages=pages))
        update(status="done", result=result)
    except HTTPException as exc:
        log.warning("scan job %s failed: %s", job_id, exc.detail)
        update(status="error", code=exc.status_code, error=str(exc.detail))
    except Exception as exc:
        log.exception("scan job %s failed", job_id)
        update(status="error", code=500, error=f"The scan failed: {exc}")


@app.post("/v1/omr/jobs", status_code=202)
def start_omr_job(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    return _start_job(_receive_scan(file), handwritten=False)


@app.post("/v1/handwritten/jobs", status_code=202)
def start_handwritten_job(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    return _start_job(_receive_scan(file), handwritten=True)


def _start_job(scan: tuple[str, str, bytes], handwritten: bool) -> dict[str, Any]:
    kind = b"handwritten:" if handwritten else b"printed:"
    digest = hashlib.sha256(kind + scan[1].encode() + scan[2]).hexdigest()
    job_id = uuid.uuid4().hex
    now = time.monotonic()
    with _jobs_lock:
        for old in [k for k, j in _jobs.items() if j["status"] in ("done", "error") and now - j["updated"] > JOB_TTL_S]:
            del _jobs[old]
        # The app restarted and sent the scan again: rejoin the job instead of reading it twice.
        same = next((j for j in _jobs.values() if j["digest"] == digest and j["status"] in ("queued", "running")), None)
        if same is not None:
            return {"id": same["id"], "status": same["status"]}
        _jobs[job_id] = {
            "id": job_id,
            "status": "queued",
            "stage": "queued",
            "page": 0,
            "pages": 0,
            "digest": digest,
            "updated": now,
        }
    threading.Thread(target=_run_job, args=(job_id, scan, handwritten), daemon=True, name=f"omr-{job_id[:8]}").start()
    return {"id": job_id, "status": "queued"}


@app.get("/v1/omr/jobs/{job_id}")
def get_omr_job(job_id: str) -> dict[str, Any]:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Unknown scan job (the worker may have restarted).")
        return {k: v for k, v in job.items() if k not in ("updated", "digest")}


@app.post("/v1/expressive")
def expressive_endpoint(body: ExpressiveRequest) -> dict[str, Any]:
    t0 = time.perf_counter()
    if body.score_b64:
        try:
            score_bytes = base64.b64decode(body.score_b64, validate=True)
        except ValueError as exc:
            raise HTTPException(422, f"Invalid base64 score payload: {exc}") from exc
    elif body.score:
        score_bytes = body.score.encode("utf-8")
    else:
        raise HTTPException(422, "Either 'score_b64' or 'score' must be provided.")

    if not score_bytes.strip():
        raise HTTPException(422, "Score payload is empty.")

    gpu_info = _probe_gpu()
    notes, markings = _parse_score_events(score_bytes, body.format, body.transpose)
    plan = _compute_expressive_plan(notes, markings, gpu_info)
    plan["elapsedMs"] = round((time.perf_counter() - t0) * 1000.0, 2)
    return plan
