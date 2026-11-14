# Sheet Piano

Open MusicXML, MXL, ABC or MEI (or a PNG/JPG/PDF scan, read with homr) in the browser. The score is engraved with Verovio and played on the Salamander Grand Piano through FluidSynth. While it plays, the notes sounding at the playhead are highlighted on the score and on an 88-key keyboard strip.

## Run

```bash
docker compose up -d --build
```

Open http://localhost:8000. On first start, the `soundfont` service downloads the Salamander SF2 (310 MB download, 1.27 GB on disk) into `./soundfonts`. Later starts skip the download.

## Stack (checked 2026-11-14)

| Piece | Version | Role |
|---|---|---|
| Python | 3.12 (slim-trixie) | homr needs ≥3.11 |
| verovio | 6.4.1 | SVG engraving, MIDI, timemap for highlighting, transposition |
| music21 | 10.5.2 | multi-voice ABC → MusicXML, key/range analysis, MusicXML export |
| homr[cpu] | 0.7.1 | OMR for PNG/JPG/PDF; models baked into the image (`homr --init`) |
| FluidSynth | 2.4.4 | offline MIDI → 44.1 kHz WAV |
| FastAPI / uvicorn | 0.162 / 0.54 | API and static UI |

## Gotchas found while building

- Verovio's ABC importer is single-voice: it ignores `V:` lines. Multi-voice ABC is regrouped (`app/abc.py`), converted with music21, then engraved.
- Verovio's default resource path is thread-local. Each toolkit sets `setResourcePath` explicitly, otherwise fonts fail to load in FastAPI worker threads.
- The tempo slider uses `playbackRate` with pitch preserved. Highlighting stays in sync because `currentTime` is in media time.

## Settings

`SYNTH_GAIN` (default 1.2), `SOUNDFONT` (any .sf2 in `./soundfonts`), `PORT` (default 8000), `WITH_OMR=0` for a lean build without homr.

## Batch CLI

```bash
docker compose run --rm app python -m app.cli /work/my_sheet.png --transpose -2
```

Put inputs in `./work`. SVG pages, MIDI and the grand piano WAV are written to `./work/output`.
