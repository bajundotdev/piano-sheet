"""Optical music recognition with homr: PNG/JPG/PDF scan -> MusicXML."""

import shutil
import subprocess
import sys
from pathlib import Path

from .config import OMR_TIMEOUT_S


class OmrError(RuntimeError):
    pass


def _homr() -> str | None:
    # Prefer the homr installed next to this interpreter (the venv), then PATH.
    local = Path(sys.executable).with_name("homr")
    return str(local) if local.exists() else shutil.which("homr")


def available() -> bool:
    return _homr() is not None


def scan_to_musicxml(scan: Path) -> Path:
    """homr writes <stem>.musicxml next to the input (PDF pages are merged into one file)."""
    if not available():
        raise OmrError("homr is not installed in this image (build with WITH_OMR=1).")
    out = scan.with_suffix(".musicxml")
    try:
        proc = subprocess.run(
            [_homr(), str(scan)], capture_output=True, text=True, timeout=OMR_TIMEOUT_S, cwd=scan.parent
        )
    except subprocess.TimeoutExpired as exc:
        raise OmrError(f"homr took longer than {OMR_TIMEOUT_S}s and was stopped.") from exc
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-6:]
        raise OmrError("homr could not read this scan. " + " ".join(tail))
    return out
