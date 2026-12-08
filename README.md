# Piano Sheet

Open MusicXML, MXL, ABC, MEI or Humdrum (or a PNG/JPG/PDF scan read with `homr` + open-source annotation OCR) in the browser. The score is engraved with Verovio and played on the Salamander Grand Piano through FluidSynth with expressive phrasing, dynamics, rubato, and sustain pedaling. While it plays, the current bar and sounding notes stay locked to `<1 ms` on the sheet, notes fall towards a labelled 88-key keyboard, and the keys light up in each part's colour.

## What you can do

- **Open** a file, a scan, or a sample: piano pieces plus four SATB choir + piano arrangements with lyrics and C clefs.
- **Correct a misread note on the sheet:** the pencil (or `E`) turns on editing. Click a note, then drag it or use the arrow keys, `1`–`6` for its length, `.` for a dot, `#` `b` `n`, `R` for a rest, `T` for a tie, Enter to add a note, Delete to remove it, or a piano key for its pitch. **Place** (`A`) puts notes where you click: the height gives the pitch, the place in the bar the beat, in the upper or the lower voice (`V`), and on a note of that voice it makes a chord (`C`). Triplets (`X`) and duplets (Shift+`X`) are made of the notes that follow or in the time of one note, and stay together when one of them changes; a slur (`U`) goes from its first note to its last. A grace note (`Q`) goes before the chosen note, or where you click in Place; it is changed like a note, and `/` strikes it through. **Signs** go on and off a note: fermata (`H`), breath (`,`), caesura, staccato (`'`), staccatissimo, tenuto (`_`), accent (`>`), marcato (`^`), trill, mordents, turn and rolled chords. Beams join or split with `J`, stems turn with `S`, Shift+`T` ties a chord, and a misread clef or key is put right from a bar on without moving the notes. It shows whether the bar adds up, and every step can be undone. For a scan, the bar as it is printed stands beside the sheet (`P`).
- **Play expressively or straight:** toggle **Expressive rendition** in the Audio panel to shape 16-layer Salamander velocities, melody voicing, `<wedge>` hairpins, `rit.`/`accel.`/`<fermata>` tempo curves, breath marks and caesuras, ornaments, and harmonic `CC64` sustain pedaling from score markings — with beat-locked `timemap` sync and detected annotation pills (`Allegro`, `dolce`, `cresc.`, `rit.`, `Ped.`).
- **Offload heavy AI to an NVIDIA GPU worker (`rog/`):** the Mac container defaults to lean `WITH_OMR=0` and streams scan OMR + `RapidOCR` + `Ollama` `Qwen2.5-VL` grounding and neural phrasing to `ROG_AI_URL` (`http://rog-ai:8090`), falling back instantaneously (`<20 ms`) to local `CPJKU/partitura` rules when the GPU host is offline.
- **Mix parts:** set each staff's volume, mute or solo it, or pick Everything / Voices only / Piano only. Every change is heard at once while it plays: the page mixes the staves itself from one file of stems, and silent staves dim on the score.
- **Grace notes** are played quickly, just before the beat of their note, in both modes. One alone without a stroke is long, as it is written; in a scan, where strokes aren't read, only one made long in the editor (Shift+`Q`) is.
- **Go to a bar:** type its number beside the zoom and press Enter (`M` jumps there), in every mode.
- **Hear notes:** click one to hear it (or its chord). Shift-click hears every part at that beat. The keyboard strip plays too.
- **Re-clef:** set any staff to treble, treble 8vb, soprano, mezzo, alto, tenor, baritone or bass clef. Four choir clef layouts are included.
- **Transpose** by semitone, or pick the target key.
- **Use a recording** in place of the piano; the score follows it from bar 1.
- **Export** WAV, MIDI (both respect transpose, mutes, volumes, and the Expressive/Straight toggle), MusicXML and SVG.

## Run

```bash
cp .env.example .env   # optional: points ROG_AI_URL=http://rog-ai:8090 at the ROG GPU worker
docker compose up -d --build
```

Two pages, decided by the port a visitor comes in by:

| Page | Address | May |
|---|---|---|
| Admin | http://localhost:8000, on this computer only | everything: upload, edit, hide from guests, download, delete |
| Guests | `http://<this computer>:8080` | look, listen, practise and play along, in samples and in every score of the admin's |

**Hide a score from guests:** Projects, the dots of a score, *Hide from guests*. Until then guests have everything the admin uploads, so anyone who can open the guests' page can play it. The server refuses guests whatever isn't on its list (`app/access.py`), so a new route is closed to them until it is added; what they hear is streamed to the browser, so it can't be kept from a determined one. `ADMIN_BIND`, `ADMIN_HOSTS`, `GUEST_BIND`, `GUEST_PORT` and `GUEST_JOBS` are explained in `.env.example`. The container runs read-only, without capabilities.

For guests beyond your own network, put a reverse proxy with https in front of the guest port only: browsers give the microphone to https or localhost pages alone. The admin port must never be proxied to the internet; the admin signs in at `/admin` of the guest page instead, by https only, once a login is set (`python -m app.login set <name>`, password on standard input). It is off until then. Five wrong tries from one address make it wait 15 minutes, and a login lasts 7 days.

**On the ROG laptop, for now:** `./rog/host-app.sh` builds the app for the ROG, sends it there and starts it next to the AI worker: admin on `http://rog-ai:8100`, guests on `http://rog-ai:8101`, both reachable over Tailscale only. `--stop` takes it down; its scores stay in the volume `sheet-piano-scores` there.

`./rog/tunnel.sh` puts the guest page, and only that, on https://pianosheet.bajun.dev through a Cloudflare tunnel that runs on the ROG (setting it up once is in the script); `--stop` takes it offline. It works while the ROG is on. `./rog/admin-login.sh` makes the login for https://pianosheet.bajun.dev/admin, or a new one, which signs everyone out; `--off` removes it.

On first start, the `soundfont` service downloads the Salamander SF2 (310 MB download, 1.27 GB on disk) into `./soundfonts`. Later starts skip the download.

### Deploying the ROG Laptop NVIDIA GPU Worker (`rog/`)

All heavy AI weights (`homr[cuda]`, `RapidOCR`, `Ollama` `Qwen2.5-VL`, CUDA neural phrasing) live in `rog/` so the Mac container stays lean (`WITH_OMR=0`):

```bash
./rog/deploy.sh --check          # pre-flight check over SSH/Tailscale (rog-ai)
./rog/deploy.sh --bootstrap      # Docker + NVIDIA Container Toolkit deploy on :8090
./rog/deploy.sh --user-service   # non-root user-space uv + CUDA venv + systemd --user on :8090
```

Set `WITH_OMR=1` only if you want standalone CPU OMR baked directly into the Mac container without a remote GPU host.

## Layout

- **Rail:** New project, Projects, Search, the scores opened last, shortcuts (`?`), light or dark, and whether the ROG is there. It folds to icons; on a phone it slides in.
- **Home:** drop or upload a file, photograph a page, write a tune in ABC, or try a sample.
- **Projects** (`/` searches): every saved score with its first page, as a grid or a list; filter, sort, rename, share, delete. Guests see it as Music.
- **Score:** **Listen**, **Edit** (admin) and **Play along**; play, repeat, speed and key in the transport; Download (admin) and Settings. **Parts** (`\`) opens the inspector: parts and volumes, audio and ABC. **Edit** (`E`) adds the palette, undo and redo, and the printed bar. Rests are edited like notes: `R` turns a note into a rest and back (and, with **Place notes** on, places rests), `1`–`6` and `.` set the value and dot of either, and `Shift R` makes the whole bar a rest.
- **Sheet layout** (at the zoom, or in Settings): A4 pages (Shift+`A`), one line without end (Shift+`W`) or one page without end (Shift+`H`); remembered on this device. **Score only** (`O`, Esc to come back) hides everything else.
- **Play along** (`G`): choose one or more staves and play them with the on-screen keys, a piano or keyboard the microphone hears, or your voice (any octave counts); the input is one choice in the panel and can be changed while playing (the browser asks before it opens the microphone, and the sound stays in the page). The score waits for each note, and a note counts only when it is held for its written length at the current speed: ties, and notes of the same pitch under a slur, are one held note, and a fill grows on the sheet, the key, the falling note and the Hold bar while it sounds. A key held down, a piano note still ringing, or a voice within ¾ of a semitone (gaps up to 0.3 s) holds it; a note may end 150 ms plus a tenth of its length early (100 ms more by microphone), and notes under a quarter of a second need no hold. Let go too soon and the note is played again. Back, Skip, Show keys, Start over, Change part and Stop are named buttons; points, streaks, stars and your best score. → skips, ← goes back, a click on a note or a bar number goes on from there. The microphone works on localhost or over https.
- **Names:** click the name of a staff in Parts to rename it. It is on the sheet (short on the lines after the first), in Play along, and in the MIDI and MusicXML exports; an empty name gives the old one back, and the reading itself isn't changed.
- **Colours:** the dot of a staff in Parts is its colour on the sheet, the keys and the falling notes; click it to choose another.
- **Piano roll** (`K`): the falling notes and the keys, under the sheet.
- The layout follows the width of the workspace, not of the window, so it adapts with the rail and the inspector open or closed: from a 320 px phone to a wide screen.

## Stack (checked 2026-11-27)

| Piece | Version | Role |
|---|---|---|
| Python | 3.12 (slim-trixie) | homr needs ≥3.11; multi-stage `uv` 0.11 build (`WITH_OMR=0` lean Mac default) |
| verovio | 6.4.1 | SVG engraving, MIDI, timemap for highlighting, transposition |
| partitura | 1.9.0 | expressive MusicXML/MEI/ABC score interpretation, tempo curves, 16-layer velocities, `CC64` sustain |
| music21 | 10.5.2 | multi-voice ABC → MusicXML, key/range/annotation analysis, MusicXML export |
| homr + RapidOCR + Qwen2.5-VL | `0.7.1+c9136c6` | GPU OMR (`rog/`, `bajundotdev/homr@c9136c6` for multi-page SATB parts and handwriting) + `app/annotate.py` inter-staff OCR, OpenCV wedges & Ollama VLM grounding |
| Pillow | 13.0.0 | scan image decoding for OMR |
| FluidSynth | 2.4.4 | offline MIDI → 44.1 kHz WAV with recital-hall reverb (`-C 0 -R 1`) |
| mido | 1.3.3 | expressive `set_tempo` & `CC64` sustain, per-staff muting, GM piano normalisation, `CC91` reverb + 2.5-beat release tail |
| FastAPI / uvicorn | 0.165 / 0.54 | API + pooled `rog_client` GPU bridge + ASGI cache headers; mounts `web/dist` via `app.frontend()` |
| Vite | 8.4 | UI dev server and bundler (`web/`) |
| TypeScript | 7.0 | UI source, strict (`ES2025`); `tsc --noEmit` gates the build |
| Tailwind CSS | 4.3 | styling via `@tailwindcss/vite`, theme tokens in `web/src/style.css` |
| Node | 24 (Docker build stage only) | builds `web/dist` inside the image |

## Gotchas found while building

- Verovio's ABC importer is single-voice: it ignores `V:` lines. Multi-voice ABC is regrouped (`app/abc.py`), converted with music21, then engraved.
- Verovio's default resource path is thread-local. Each toolkit sets `setResourcePath` explicitly, otherwise fonts fail to load in FastAPI worker threads.
- music21's ABC reader drops `name=`/`sname=`, C clefs (`clef=alto`), `%%score` brackets and braces, and `w:` lyrics. `app/abc.py` puts them back after parsing.
- Verovio writes MIDI track 0 for tempo and track *n* for staff *n*. `app/engrave.py` + `app/expressive.py` share a canonical `(staff_n, qstamp_ticks, midi_pitch, chord_ord)` performance plan and tick-exact `TempoMap` so warped rubato/fermatas stay `<1 ms` locked between `midi_bytes()` and `engrave()` `timemap`s even though Verovio assigns fresh `note-...` XML ids on every load.
- Clef changes go through Verovio's MEI (`getMEI` → edit opening `staffDef` → reload). Toggling Expressive/Straight maps the current playhead via `qstamp` so playback continues from the exact musical beat.
- Tempo uses `playbackRate` with pitch preserved. Highlighting stays in sync because `currentTime` is in media time.

## API

| Endpoint | Notes |
|---|---|
| `GET /api/scores` | Saved scores, newest first: uploads, scans (also ones that couldn't be read), own tunes and edited samples |
| `POST /api/scores/{id}/read` | Read a kept scan again, without uploading it |
| `PATCH /api/scores/{id}` `{name}` | Rename a saved score |
| `DELETE /api/scores/{id}` | Delete a score, its uploaded file and its cached audio, for good |
| `GET /api/scores/{id}/render?transpose=&width=&scale=&clefs=2:alto,3:tenor&expressive=true&layout=tall` | SVG pages (`layout` is `tall`, `page` for A4 or `wide` for one line), warped/straight `timemap`, pitches, staves, note→staff map, the notes that ties hold on, and the grace notes |
| `GET /api/scores/{id}/audio.wav?transpose=&mute=5,6&levels=1:40,3:75&expressive=true` | FluidSynth mix (`levels` is staff:percent), cached per transpose + mute + levels + expressive mode; the last four mixes with levels are kept |
| `GET /api/scores/{id}/stems.wav?transpose=&expressive=true` | Every staff rendered alone, in one WAV of 2 channels a staff: the whole score first, then staves 2..N. The page mixes them with Web Audio while it plays (up to 16 staves; `STEM_JOBS` FluidSynth runs at once, default 3) |
| `GET /api/scores/{id}/score.mid?transpose=&mute=&levels=&expressive=true` | Expressive or straight MIDI |
| `GET /api/scores/{id}/info` | Title, composer, key, time, BPM, range, detected `annotations`, and for scans `checkBars`: bars that don't add up |
| `GET /api/scores/{id}/print`, `…/print/{page}.jpg` | Where every bar of a scan stands on its pages, and the pages as pictures |
| `POST /api/scores/{id}/edit` | Get a MusicXML score or a scan ready for corrections: every note gets an id, and the reading is kept |
| `POST /api/scores/{id}/edit/note` `{note, op, value}` | Correct a note: `step`, `midi`, `alter`, `type`, `dot`, `rest`, `delete`, `insert`, `tie`, `tie-all`, `chord`, `voice`, `beam`, `stem`, `tuplet` (3 or 2), `slur` (the id of its last note, or null to take it off), `grace`, `slash`, `clef` or `key` |
| `POST /api/scores/{id}/edit/place` `{bar, staff, onset, position, type, dots, voice, tuplet, grace}` | Put a note on a staff; `GET …/edit/bar/{index}` has the times of a bar's notes and its slurs |
| `POST /api/scores/{id}/edit/bar/{index}/reset` | A bar back to how it was read |
| `POST /api/scores/{id}/edit/undo`, `…/redo` | Step back or forward through the corrections |
| `PATCH /api/scores/{id}/staves` `{names: {1: "Soprano"}}` | Name staves; an empty name gives the old one back |
| `GET /api/scores/{id}/thumb.svg` | The first page, for the list of projects |
| `GET /api/ai/status` | Live health, GPU name, loaded models, and latency of `ROG_AI_URL` |
| `GET /api/note/{21..108}.wav` | one Salamander note, cached |

## Frontend development

The UI lives in `web/` (Vite + TypeScript + Tailwind). With the API running (`docker compose up -d`):

```bash
cd web && npm ci && npm run dev
```

| Folder in `web/src` | What is in it | May use |
|---|---|---|
| `core` | Observable values, router, commands and shortcuts, layout, menus, dialogs, shared state | nothing else |
| `services` | The API, the library of saved scores, opening files, scans, health | `core` |
| `score` | Engraving, player, keyboard, editor, loop, tuner | `core`, `services` |
| `views` | Rail, home, projects, what surrounds the sheet | all of them |

`main.ts` puts them together, and `layers.test.ts` keeps the imports pointing this way. Styles are in `styles/`, built on `tokens.css`. `npm test` runs the unit tests (Vitest); the Docker build runs them too.

Open http://localhost:5173; `/api` is proxied to :8000 (set `API_URL` to change it). `npm run build` type-checks and writes `web/dist`, which FastAPI serves at `/`. Hashed files under `/assets/` are cached for a year; `index.html` revalidates. The Docker image builds the UI in a Node stage, so `docker compose up --build` needs no local Node.

## Settings

`ROG_AI_URL` (e.g. `http://rog-ai:8090`), `ROG_AI_TOKEN` (optional bearer token), `WITH_OMR` (default `0` on Mac; `1` bakes CPU `homr` into the Mac image), `ANNOTATE_SCANS` (default `1`), `OLLAMA_URL` / `OLLAMA_MODEL` (optional local VLM annotation grounding), `SYNTH_GAIN` (default `1.2`), `WARM_NOTES` (default `1`: prepare the sound of every key after starting), `SOUNDFONT` (any `.sf2` in `./soundfonts`), `PORT` (default `8000`).

## Batch CLI

```bash
docker compose run --rm app python -m app.cli /work/my_sheet.png --transpose -2
```

Put inputs in `./work`. SVG pages, MIDI and the grand piano WAV are written to `./work/output`.

## Tests

The full 696-test suite — including FluidSynth + Salamander WAV audio tests, built `web/dist` UI tests, open-source `RapidOCR`/OpenCV/VLM annotation enrichment, expressive piano rendition & sub-ms warped `timemap` sync, and ROG GPU client/worker contracts — runs in the test image:

```bash
docker compose --profile test run --rm --build test
```

Without Docker, `uv run pytest` runs locally and skips only the three FluidSynth audio tests when FluidSynth or the SoundFont is missing on the host (plus the two built-UI tests when `web/dist` is unbuilt). `tests/test_bench_measure.py` needs homr's scoring from a homr checkout beside this repo, so it skips in the test image (695 passed, 1 skipped) and runs with `../homr/.venv/bin/python -m pytest tests/test_bench_measure.py`.
