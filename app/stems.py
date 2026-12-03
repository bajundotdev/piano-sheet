"""
Stems: every staff rendered on its own, so the page can mute it, solo it or make it quieter while it plays, without a
new mix from the server.

They come as one WAV, so that one <audio> element plays them all on one clock and keeps its own speed control. Its
first stereo pair is the whole score and pair i (i >= 1) is staff i+1 by itself; the page gets staff 1 by taking the
others away from the whole. A browser that only plays the first two channels of a file still plays the whole score.
"""

import struct
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import synth
from .config import SAMPLE_RATE, STEM_JOBS

MAX_STEMS = 16  # 32 channels, as many as Chrome plays from one file
_PCM, _FLOAT, _EXTENSIBLE = 1, 3, 0xFFFE
BLOCK = SAMPLE_RATE * 4  # frames added up at a time, so that a long score needs little memory


class StemError(ValueError):
    pass


def read_wav(path: Path) -> np.ndarray:
    """The samples of a 16-bit or float WAV as (frames, channels), mapped from the file rather than read into memory."""
    with path.open("rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise StemError(f"{path.name} is not a WAV file")
        fmt: tuple[int, int, int] | None = None
        while True:
            chunk = f.read(8)
            if len(chunk) < 8:
                raise StemError(f"{path.name} has no samples")
            cid, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
            if cid == b"fmt ":
                body = f.read(size + (size & 1))
                tag, channels, _rate, _bps, _align, bits = struct.unpack("<HHIIHH", body[:16])
                if tag == _EXTENSIBLE and len(body) >= 26:
                    tag = struct.unpack("<H", body[24:26])[0]
                fmt = (tag, channels, bits)
            elif cid == b"data":
                if fmt is None:
                    raise StemError(f"{path.name} has samples before its format")
                tag, channels, bits = fmt
                if (tag, bits) == (_FLOAT, 32):
                    dtype = np.dtype("<f4")
                elif (tag, bits) == (_PCM, 16):
                    dtype = np.dtype("<i2")
                else:
                    raise StemError(f"{path.name}: format {tag} with {bits} bits isn't read here")
                frames = min(size, path.stat().st_size - f.tell()) // (dtype.itemsize * channels)
                if frames == 0:
                    return np.zeros((0, channels), dtype)
                return np.memmap(path, dtype=dtype, mode="r", offset=f.tell(), shape=(frames, channels))
            else:
                f.seek(size + (size & 1), 1)


def _as_float(block: np.ndarray) -> np.ndarray:
    return block.astype(np.float32) / 32768.0 if block.dtype.kind == "i" else block.astype(np.float32)


def combine(stems: Sequence[Path], out: Path) -> Path:
    """Write the stems file: the whole score, then every stem after the first. 16-bit, as the mixes are."""
    if not stems:
        raise StemError("there are no stems")
    if len(stems) > MAX_STEMS:
        raise StemError(f"at most {MAX_STEMS} staves are played as stems")
    data = [read_wav(p) for p in stems]
    if any(d.shape[1] != 2 for d in data):
        raise StemError("stems are stereo")
    frames = max(d.shape[0] for d in data)
    channels = 2 * len(data)
    tmp = out.with_name(f".{out.stem}.{uuid.uuid4().hex}.part.wav")
    try:
        with tmp.open("wb") as f:
            size = frames * channels * 2
            f.write(b"RIFF" + struct.pack("<I", 36 + size) + b"WAVE")
            f.write(b"fmt " + struct.pack("<IHHIIHH", 16, _PCM, channels, SAMPLE_RATE, SAMPLE_RATE * channels * 2, channels * 2, 16))
            f.write(b"data" + struct.pack("<I", size))
            for start in range(0, frames, BLOCK):
                stop = min(frames, start + BLOCK)
                block = np.zeros((stop - start, channels), np.float32)
                for i, d in enumerate(data):
                    part = _as_float(d[start:stop])
                    block[: len(part), 0:2] += part
                    if i:
                        block[: len(part), 2 * i : 2 * i + 2] = part
                f.write(np.clip(np.rint(block * 32767.0), -32768, 32767).astype("<i2").tobytes())
        tmp.replace(out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        del data
    return out


def render(
    midis: Sequence[bytes],
    out: Path,
    *,
    jobs: int = STEM_JOBS,
    render_wav: Callable[..., Path] | None = None,
) -> Path:
    """Render every staff's MIDI with FluidSynth, a few at a time, and put the stems together into `out`."""
    if not midis:
        raise StemError("there are no staves")
    if len(midis) > MAX_STEMS:
        raise StemError(f"at most {MAX_STEMS} staves are played as stems")
    render_wav = render_wav or synth.render_wav
    run = uuid.uuid4().hex
    work = out.parent
    mids = [work / f".stem{i}.{run}.mid.part" for i in range(len(midis))]
    wavs = [work / f".stem{i}.{run}.part.wav" for i in range(len(midis))]
    try:
        for path, data in zip(mids, midis, strict=True):
            path.write_bytes(data)
        with ThreadPoolExecutor(max_workers=max(1, min(jobs, len(midis)))) as pool:
            list(pool.map(lambda pair: render_wav(pair[0], pair[1], sample_format="float"), zip(mids, wavs, strict=True)))
        return combine(wavs, out)
    finally:
        for path in (*mids, *wavs):
            path.unlink(missing_ok=True)
