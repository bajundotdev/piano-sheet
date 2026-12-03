"""FluidSynth offline rendering of MIDI to a grand-piano WAV."""

import shutil
import subprocess
import uuid
from pathlib import Path

from .config import SAMPLE_RATE, SOUNDFONT, SYNTH_GAIN


class SynthError(RuntimeError):
    pass


def soundfont_ready() -> bool:
    return SOUNDFONT.is_file() and SOUNDFONT.stat().st_size > 1_000_000


def render_wav(midi_path: Path, wav_path: Path, *, sample_format: str = "s16") -> Path:
    """`sample_format` "float" keeps a stem from clipping, so stems can be added up as they would have sounded."""
    if not soundfont_ready():
        raise SynthError(
            f"No SoundFont at {SOUNDFONT}. Run `docker compose up soundfont` or drop an .sf2 into ./soundfonts."
        )
    fluidsynth = shutil.which("fluidsynth")
    if fluidsynth is None:
        raise SynthError("fluidsynth is not installed in this container.")
    tmp = wav_path.with_name(f".{wav_path.stem}.{uuid.uuid4().hex}.part.wav")
    cmd = [
        fluidsynth, "-ni", "-q",
        "-C", "0",
        "-R", "1",
        "-o", "synth.reverb.room-size=0.62",
        "-o", "synth.reverb.damp=0.28",
        "-o", "synth.reverb.width=0.8",
        "-o", "synth.reverb.level=0.55",
        "-g", str(SYNTH_GAIN),
        "-r", str(SAMPLE_RATE),
        "-T", "wav",
        "-O", sample_format,
        "-F", str(tmp),
        str(SOUNDFONT),
        str(midi_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not tmp.exists():
            raise SynthError(f"FluidSynth failed: {(proc.stderr or proc.stdout).strip()[-500:]}")
        tmp.replace(wav_path)
    except subprocess.TimeoutExpired as exc:
        tmp.unlink(missing_ok=True)
        raise SynthError("FluidSynth timed out after 600s.") from exc
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return wav_path
