"""Batch pipeline: scan/score -> SVG pages + MIDI + grand-piano WAV.

    docker compose run --rm app python -m app.cli /work/my_sheet.png [--transpose -2]

Outputs go to /work/output (./work/output on the host).
"""

import argparse
import sys
from pathlib import Path

from . import abc, engrave, omr, synth
from .config import NOTATION_EXT, SCAN_EXT


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path)
    ap.add_argument("--out", type=Path, default=None, help="output folder (default: <input dir>/output)")
    ap.add_argument("--transpose", type=int, default=0, help="semitones, e.g. -2")
    args = ap.parse_args()

    src: Path = args.input.resolve()
    out_dir = (args.out or src.parent / "output").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = src.stem + (f"_t{args.transpose:+d}" if args.transpose else "")

    if src.suffix.lower() in SCAN_EXT:
        print(f"[1/3] Reading {src.name} with homr…")
        src = omr.scan_to_musicxml(src)
        print(f"      -> {src}")
    elif src.suffix.lower() not in NOTATION_EXT:
        print(f"Unsupported input: {src.suffix}", file=sys.stderr)
        return 2

    if src.suffix.lower() == ".abc" and abc.voice_count(src) > 1:
        src = abc.to_musicxml(src, out_dir / f"{src.stem}.musicxml")
        print(f"      multi-voice ABC converted with music21 -> {src.name}")

    print(f"[2/3] Engraving {src.name} with Verovio…")
    result = engrave.engrave(src, transpose=args.transpose)
    for i, svg in enumerate(result["pages"], 1):
        (out_dir / f"{stem}_page_{i}.svg").write_text(svg, encoding="utf-8")
    midi = out_dir / f"{stem}.mid"
    midi.write_bytes(engrave.midi_bytes(src, transpose=args.transpose))
    print(f"      -> {len(result['pages'])} SVG page(s), {midi.name}")

    print("[3/3] Rendering grand piano with FluidSynth…")
    wav = synth.render_wav(midi, out_dir / f"{stem}_grand_piano.wav")
    print(f"      -> {wav}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
