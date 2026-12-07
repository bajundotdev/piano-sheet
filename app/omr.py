"""Optical music recognition: PNG/JPG/PDF scan -> MusicXML via ROG GPU worker or local homr + annotate."""

import logging
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable
from pathlib import Path

from . import config
from .annotate import enrich_scan_musicxml
from .config import ANNOTATE_SCANS, OMR_TIMEOUT_S
from .rog_client import RogUnavailableError

log = logging.getLogger(__name__)
_INIT_ANNOTATE_SCANS = ANNOTATE_SCANS


class OmrError(RuntimeError):
    def __init__(self, message: str = "", no_staff: bool = False) -> None:
        super().__init__(message)
        self.no_staff = no_staff


def _says_no_staff(text: str) -> bool:
    return "No staffs found" in text or "Found 0 staffs" in text


def _homr() -> str | None:
    # Prefer the homr installed next to this interpreter (the venv), then PATH.
    local = Path(sys.executable).with_name("homr")
    return str(local) if local.exists() else shutil.which("homr")


def _rog_client():
    try:
        from . import rog_client
    except ImportError:
        return None
    return rog_client


def _rog_configured() -> bool:
    rc = _rog_client()
    if rc is not None:
        return bool(rc.configured())
    return bool(os.environ.get("ROG_AI_URL", "").strip())


def available() -> bool:
    return _rog_configured() or _homr() is not None


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _should_annotate() -> bool:
    if ANNOTATE_SCANS != _INIT_ANNOTATE_SCANS:
        return bool(ANNOTATE_SCANS)
    return bool(config.ANNOTATE_SCANS)


def scan_to_musicxml(
    scan: Path, progress: Callable[[str, int, int], None] | None = None, handwritten: bool = False
) -> tuple[Path, str | None]:
    """Write <stem>.musicxml next to the input scan (PDF pages merged into one file).

    Returns the file and the name of the reader that read handwriting (None for printed music).
    Handwriting is read only on the ROG, so it has no local fallback.
    """
    resolved = scan.resolve()
    out = resolved.with_suffix(".musicxml")

    rc = _rog_client()
    if handwritten:
        unreachable = OmrError("Handwritten music is read on the ROG, which couldn't be reached. Try again when it's on.")
        if rc is None or not rc.configured():
            raise unreachable
        try:
            xml_bytes, summary = rc.omr_and_annotate(resolved, progress, route="handwritten")
        except Exception as exc:
            said = getattr(exc, "detail", None)  # the worker's own plain sentence, e.g. "No staff found on this picture."
            if said:
                raise OmrError(said) from exc
            if isinstance(exc, RogUnavailableError):
                raise unreachable from exc
            raise OmrError(f"ROG GPU OMR could not read this scan: {exc}") from exc
        _write_bytes_atomic(out, xml_bytes)
        reader = summary.get("reader")
        return out, str(reader) if reader else None

    if rc is not None and rc.configured():
        try:
            xml_bytes, _summary = rc.omr_and_annotate(resolved, progress)
        except RogUnavailableError as exc:
            if _homr() is None:
                raise OmrError(f"The ROG laptop couldn't be reached, so this scan wasn't read. {exc}") from exc
            log.warning("ROG worker unavailable (%s); reading %s with the local homr", exc, resolved.name)
        except Exception as exc:
            raise OmrError(f"ROG GPU OMR could not read this scan: {exc}", no_staff=_says_no_staff(str(exc))) from exc
        else:
            _write_bytes_atomic(out, xml_bytes)
            return out, None

    exe = _homr()
    if exe is None:
        raise OmrError("homr is not installed in this image (build with WITH_OMR=1 or set ROG_AI_URL).")
    try:
        proc = subprocess.run(
            [exe, str(resolved)], capture_output=True, text=True, timeout=OMR_TIMEOUT_S, cwd=resolved.parent
        )
    except subprocess.TimeoutExpired as exc:
        raise OmrError(f"homr took longer than {OMR_TIMEOUT_S}s and was stopped.") from exc
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-6:]
        raise OmrError("homr could not read this scan. " + " ".join(tail), no_staff=_says_no_staff(" ".join(tail)))

    if _should_annotate():
        try:
            enrich_scan_musicxml(resolved, out)
        except Exception as exc:
            log.warning("Scan annotation enrichment skipped for %s: %s", resolved.name, exc)
    return out, None
