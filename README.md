# Sheet Piano

Open MusicXML, MXL, ABC or MEI (or a PNG/JPG/PDF scan, read with homr) in the browser. The score is engraved with Verovio and played on the Salamander Grand Piano through FluidSynth. While it plays, the notes sounding at the playhead are highlighted on the score and on an 88-key keyboard strip.

## What you can do

- **Open** a file, a scan, or a sample: piano pieces plus four SATB choir + piano arrangements with lyrics and C clefs.
- **Play** with the playhead highlighted on the score and keyboard, one colour per voice. The tempo slider runs 50–175% with pitch held.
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

## Stack (checked 2026-11-14)

| Piece | Version | Role |
|---|---|---|
| Python | 3.12 (slim-trixie) | homr needs ≥3.11 |
| verovio | 6.4.1 | SVG engraving, MIDI, timemap for highlighting, transposition |
| music21 | 10.5.2 | multi-voice ABC → MusicXML, key/range analysis, MusicXML export |
| homr[cpu] | 0.7.1 | OMR for PNG/JPG/PDF; models baked into the image (`homr --init`) |
| FluidSynth | 2.4.4 | offline MIDI → 44.1 kHz WAV |
| mido | 1.3.3 | per-staff muting of Verovio MIDI, single-note audition files |
| FastAPI / uvicorn | 0.162 / 0.54 | API and static UI |

## Gotchas found while building

- Verovio's ABC importer is single-voice: it ignores `V:` lines. Multi-voice ABC is regrouped (`app/abc.py`), converted with music21, then engraved.
- Verovio's default resource path is thread-local. Each toolkit sets `setResourcePath` explicitly, otherwise fonts fail to load in FastAPI worker threads.
- music21's ABC reader drops `name=`/`sname=`, C clefs (`clef=alto`), `%%score` brackets and braces, and `w:` lyrics. `app/abc.py` puts them back after parsing.
- Verovio writes MIDI track 0 for tempo and track *n* for staff *n*. Muting sets that track's note-on velocities to 0, so timing is untouched.
- Clef changes go through Verovio's MEI (`getMEI` → edit opening `staffDef` → reload). Note ids stay the same, so highlighting and audio caches still line up.
- The tempo slider uses `playbackRate` with pitch preserved. Highlighting stays in sync because `currentTime` is in media time.

## API

| Endpoint | Notes |
|---|---|
| `GET /api/scores/{id}/render?transpose=&width=&scale=&clefs=2:alto,3:tenor` | SVG pages, timemap, pitches, staves, note→staff map |
| `GET /api/scores/{id}/audio.wav?transpose=&mute=5,6` | FluidSynth mix, cached per transpose + mute set |
| `GET /api/scores/{id}/score.mid?transpose=&mute=` | Verovio MIDI |
| `GET /api/note/{21..108}.wav` | one Salamander note, cached |

## Settings

`SYNTH_GAIN` (default 1.2), `SOUNDFONT` (any .sf2 in `./soundfonts`), `PORT` (default 8000), `WITH_OMR=0` for a lean build without homr.

## Batch CLI

```bash
docker compose run --rm app python -m app.cli /work/my_sheet.png --transpose -2
```

Put inputs in `./work`. SVG pages, MIDI and the grand piano WAV are written to `./work/output`.

## Tests

The full suite, including the FluidSynth audio tests, runs in the test image:

```bash
docker compose --profile test run --rm test
```

Without Docker, `uv run pytest` runs everything except the three audio tests, which are skipped when FluidSynth or the SoundFont is missing.

The tests cover multi-voice ABC (voice regrouping, names, clefs, lyrics, brackets and braces), engraving (timemap, pitches, staves, clef changes, transposition), MIDI muting, and every API endpoint.
