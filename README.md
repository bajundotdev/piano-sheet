# Sheet Piano

Open MusicXML, MXL, ABC or MEI (or a PNG/JPG/PDF scan, read with homr) in the browser. The score is engraved with Verovio and played on the Salamander Grand Piano through FluidSynth. While it plays, the current bar and the sounding notes are highlighted on the sheet, notes fall towards a labelled 88-key keyboard, and the keys light up in each part's colour.

## What you can do

- **Open** a file, a scan, or a sample: piano pieces plus four SATB choir + piano arrangements with lyrics and C clefs.
- **Play** with the current bar banded and the playhead coloured per part (piano hands violet and amber, choir voices one colour each). Falling notes lead into the keyboard. Tempo runs 50–175% with pitch held.
- **Mix parts:** mute or solo any staff, or pick Everything / Voices only / Piano only. The piano re-renders without the muted staves, and they dim on the score.
- **Hear notes:** click one to hear it (or its chord). Shift-click hears every part at that beat. The keyboard strip plays too.
- **Re-clef:** set any staff to treble, treble 8vb, soprano, mezzo, alto, tenor, baritone or bass clef. Four choir clef layouts are included.
- **Transpose** by semitone, or pick the target key.
- **Sing along:** the microphone tuner shows your pitch and cents against the chosen part's current note.
- **Use a recording** in place of the piano; the score follows it from bar 1.
- **Export** WAV, MIDI (both respect the transpose and mutes), MusicXML and SVG.

## Run

```bash
docker compose up -d --build
```

Open http://localhost:8000. On first start, the `soundfont` service downloads the Salamander SF2 (310 MB download, 1.27 GB on disk) into `./soundfonts`. Later starts skip the download.

## Layout

- **Top bar:** File (open, new ABC), Samples, Export, View menus; the title, composer, key, time and bar count; theme and side-panel toggles.
- **Side panel** (beside the sheet only; `\` toggles it): Parts, Arrange, Practice, Audio and ABC tabs. On a phone it opens as an overlay above the dock.
- **Dock** (always full width): play, back to start, position, tempo (♩ = n), keyboard display menu (falling notes, note names), keyboard toggle (`K`), the falling-notes lane, "Measure n" with the notes sounding, and the keyboard.
- Shortcuts: Space play/pause, ←/→ 5 s, `+`/`-` zoom, `\` side panel, `K` keyboard.

## Stack (checked 2026-11-27)

| Piece | Version | Role |
|---|---|---|
| Python | 3.12 (slim-trixie) | homr needs ≥3.11; multi-stage `uv` 0.11 build |
| verovio | 6.4.1 | SVG engraving, MIDI, timemap for highlighting, transposition |
| music21 | 10.5.2 | multi-voice ABC → MusicXML, key/range analysis, MusicXML export |
| homr[cpu] | `0.7.1+74f2e11` | OMR for PNG/JPG/PDF (`bajundotdev/homr@74f2e11` for multi-page SATB parts); ONNX models baked into the image (`homr --init`) |
| Pillow | 13.0.0 | scan image decoding for OMR |
| FluidSynth | 2.4.4 | offline MIDI → 44.1 kHz WAV with recital-hall reverb (`-C 0 -R 1`) |
| mido | 1.3.3 | per-staff muting, GM piano normalisation, `CC91` reverb + unclipped 2.5-beat release tail, single-note audition |
| FastAPI / uvicorn | 0.165 / 0.54 | API + ASGI cache headers; mounts `web/dist` via `app.frontend()` when built |
| Vite | 8.4 | UI dev server and bundler (`web/`) |
| TypeScript | 7.0 | UI source, strict (`ES2025`); `tsc --noEmit` gates the build |
| Tailwind CSS | 4.3 | styling via `@tailwindcss/vite`, theme tokens in `web/src/style.css` |
| Node | 24 (Docker build stage only) | builds `web/dist` inside the image |

## Gotchas found while building

- Verovio's ABC importer is single-voice: it ignores `V:` lines. Multi-voice ABC is regrouped (`app/abc.py`), converted with music21, then engraved.
- Verovio's default resource path is thread-local. Each toolkit sets `setResourcePath` explicitly, otherwise fonts fail to load in FastAPI worker threads.
- music21's ABC reader drops `name=`/`sname=`, C clefs (`clef=alto`), `%%score` brackets and braces, and `w:` lyrics. `app/abc.py` puts them back after parsing.
- Verovio writes MIDI track 0 for tempo and track *n* for staff *n*. `app/engrave.py` normalises program changes to grand piano (`0`), adds `CC91` reverb send and a 2.5-beat trailing release marker so FluidSynth (`-C 0 -R 1` recital-hall reverb) renders full final-chord decay without clipping, and mutes staves by setting note-on velocities to 0 so timing is untouched.
- Clef changes go through Verovio's MEI (`getMEI` → edit opening `staffDef` → reload). Verovio gives MusicXML notes fresh ids on every load, so the SVG, timemap, pitches and staff map always come from one load and are never matched across loads.
- Tempo uses `playbackRate` with pitch preserved. Highlighting stays in sync because `currentTime` is in media time.

## API

| Endpoint | Notes |
|---|---|
| `GET /api/scores/{id}/render?transpose=&width=&scale=&clefs=2:alto,3:tenor` | SVG pages, timemap, pitches, staves, note→staff map |
| `GET /api/scores/{id}/audio.wav?transpose=&mute=5,6` | FluidSynth mix, cached per transpose + mute set |
| `GET /api/scores/{id}/score.mid?transpose=&mute=` | Verovio MIDI |
| `GET /api/note/{21..108}.wav` | one Salamander note, cached |

## Frontend development

The UI lives in `web/` (Vite + TypeScript + Tailwind). With the API running (`docker compose up -d`):

```bash
cd web && npm install && npm run dev
```

Open http://localhost:5173; `/api` is proxied to :8000 (set `API_URL` to change it). `npm run build` type-checks and writes `web/dist`, which FastAPI serves at `/`. Hashed files under `/assets/` are cached for a year; `index.html` revalidates. The Docker image builds the UI in a Node stage, so `docker compose up --build` needs no local Node.

## Settings

`SYNTH_GAIN` (default 1.2), `SOUNDFONT` (any .sf2 in `./soundfonts`), `PORT` (default 8000), `WITH_OMR=0` for a lean build without homr.

## Batch CLI

```bash
docker compose run --rm app python -m app.cli /work/my_sheet.png --transpose -2
```

Put inputs in `./work`. SVG pages, MIDI and the grand piano WAV are written to `./work/output`.

## Tests

The full 97-test suite — including the three FluidSynth + Salamander WAV audio tests and two built `web/dist` UI tests — runs in the test image:

```bash
docker compose --profile test run --rm --build test
```

Without Docker, `uv run pytest` runs everything locally except the three audio tests (skipped when FluidSynth or the SoundFont is missing) and the two built-UI tests when `web/dist` has not been built yet.

The 97 tests cover multi-voice ABC (voice regrouping, names, clefs, lyrics, brackets and braces, untrusted string safety), engraving (timemap, pitches, staves, clef changes, transposition), MIDI muting plus GM piano normalisation, `CC91` reverb and unclipped release tail, OMR/FluidSynth failure cleanup, CLI exit codes, UI cache headers, and every API endpoint.
