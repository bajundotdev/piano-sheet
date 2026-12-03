# R1 test set

20 pages with their right answers, frozen, to measure how well scans are read. It's the first stage of the plan for an own reading model: R2 runs the scanner on these pages and counts wrong notes, rhythms and bars per page. Nothing here is used to train.

## The pages

Each folder in `pages/` holds `page.png` or `page.jpg` (the image), `answer.musicxml` (the right answer) and `source.json` (where it comes from, its licence, how it was made).

| Pages | What | Image |
|---|---|---|
| 01-06 | Bach chorales, SATB, the first six with four voices in Riemenschneider order that fit on one page | Verovio, Leipzig, Bravura and Petaluma fonts; one by MuseScore 4 |
| 07-10 | This app's samples: Ave verum and Jesu joy with their piano reduction, Greensleeves and Ode to joy with voices only | Verovio |
| 11-14 | Copies of 01, 03, 07 and 09 | Yellowed paper, an old print photographed, a phone photo on a desk, a dim phone photo on a music stand (homr fork, `validation/degradations.py`) |
| 15-20 | Real pages of 1921 and 1928 songs (voice and piano) from [sheet-music-photos](https://github.com/liebharc/sheet-music-photos), the ones with answers checked by hand | Three scans at 200 dpi, three phone photos |

Engraved pages are A4 at 200 dpi.

Pages homr was trained on (Lieder, PDMX, GrandStaff) are left out, so it isn't flattered.

### Corrections and choices

- **Gallagher page 2 is left out.** Its bar 5 is printed with 2¼ quarters in 2/4, a mistake in the 1921 print; any reading would fail the bar check there. 'Taint So page 3 takes its place.
- **Gallagher page 1, bars 4 and 5 joined.** The answer had a barline that isn't printed, before the D leading into the vamp.
- **Not drawn, and not in the answer:** metronome marks (the image converter can't draw their note, it showed a box) and the chorales' copyright line. Neither is scored.

## Licences

- **Bach chorales (01-06, 11, 12):** the music is public domain. The encodings are Margaret Greentree's (jsbchorales.net), shipped with music21 "used by permission". Keep the set private.
- **Samples (07-10, 13, 14):** public-domain music, this repository's own arrangements.
- **sheet-music-photos (15-20):** the scans are public domain; the photos and answers are CC0.
- **Never add purchased scores to this set.**

Because of the chorales, `pages/` and R2's `runs/` are kept out of git (this repository is public). They live only on the machine that built them; `MANIFEST.sha256` is in git, so a rebuilt set can be checked to be the same one.

## Running it

R2's measure: `../homr/.venv/bin/python bench/r1/measure.py run` scans every page through the ROG the way the app does (`scan_pages.py`) and writes `runs/<date>-homr-<version>/report.md`; `measure.py score <run>` scores an earlier run again. `--set h1 --reader handwritten` measures the handwritten pages in `bench/h1` with the handwriting reader instead (see `bench/h1/README.md`); runs go to `bench/<set>/runs/`.

Run it with the Python of the homr fork, next to this repository at `../homr` (it has music21 10.5, Verovio 6.4, the degradations and the OMR-NED scoring). The samples are converted with this app's own `.venv`. MuseScore 4 must be in `/Applications`.

```bash
../homr/.venv/bin/python bench/r1/build.py check
```

`check` does three things:
- compares every file with `MANIFEST.sha256`;
- checks that every bar of every answer adds up (a short first and last bar, and bars split by a repeat sign, are allowed);
- scores each answer against itself with homr's OMR-NED, which must give 0 (so the scoring adds no errors of its own).

It ends with 20 `ok` lines.

`build` makes the set again and refuses if it is frozen; `build --force` replaces it. Don't, unless R2's results are thrown away with it: once R2 has reported on this set, a change makes those reports incomparable.
