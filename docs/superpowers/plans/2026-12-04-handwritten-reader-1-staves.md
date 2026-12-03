# Handwritten reader, plan 1: measuring set and hand-drawn staves

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure handwritten pages (H1), and read them end to end for the first time by finding hand-drawn staves and handing them to homr's existing staff reader.

**Architecture:** In sheet-piano, `bench/h1/` holds the private measuring set and `bench/r1/measure.py` learns to measure any set. In the homr fork, a new package `homr/handwritten/` finds wavy, sloped five-line staves on a picture, groups them into blocks and systems, and returns homr's own `MultiStaff` objects; `read_handwritten()` then runs homr's existing dewarping and transformer on them (as homr's `read_staff_positions` path already does for staves given from outside). No training yet: this plan gives the baseline that plan 2 improves on.

**Tech Stack:** Python 3.12, OpenCV, NumPy, homr fork (`feature/duplets` at `97d0b9c`), music21 for answer checks.

**Spec:** `docs/superpowers/specs/2026-12-04-handwritten-reader-design.md` (approved 2026-12-04). This plan covers the spec's order of work steps 1 and 2. Later plans, each written after the previous measure: plan 2, synthetic handwriting, a fine-tuned reader and per-symbol confidence; plan 3, the worker endpoint, the app's "Handwritten" route and the flags in the editor; plan 4, training pairs from corrections and the night training job.

## Global Constraints

- H1 pages, answers and runs stay out of git: `bench/h1/pages/` and `bench/h1/runs/` go in `.gitignore`, like R1 (the repository is public). `MANIFEST.sha256` is in git.
- H1 answers are what Bajun meant (corrected); each page also records the mistakes it contains as written.
- H1 is frozen before the first trained reader is measured (end of plan 2); until then pages may be added with `add`.
- homr fork: tests are `unittest.TestCase` (ruff S101 forbids `assert`); pre-commit runs ruff, black, isort and mypy. Work on a new branch `feature/handwritten-staves` from `feature/duplets`.
- Python for bench scripts: `../homr/.venv/bin/python`; the app's own `.venv` only for `app.*` imports, as in R1.
- No AI attribution in commits, docs or notes. Commit steps run only after Bajun says to commit; push and deploy only with Bajun's say-so.

## Review Focus

- A phone photo with paper texture or a shadow breaks each staff line into many short pieces: they must join back into five lines, not vanish (Task 3, `test_broken_lines_are_joined`).
- A staff whose top line drifts away from the others, as in Bajun's first sketch: still found as one staff of five lines (Task 3, `test_a_drifting_top_line_stays_in_its_staff`).
- Beams, ledger lines and the line of a long tie are horizontal strokes but not staff lines: they must not be taken as a sixth line or a second staff (Task 3, `test_beams_and_ledger_lines_are_not_staff_lines`).
- A Freeform board with two blocks of music side by side: the left block is read before the right one, each as its own part of the score (Task 4, `test_blocks_side_by_side_read_left_to_right`).
- A picture with no staff at all (text or a drawing): a clear "no staff found" error, not a crash or an empty score (Task 5, `test_no_staff_is_a_clear_error`).

---

### Task 1: The H1 set (sheet-piano)

**Files:**
- Create: `bench/h1/h1.py`, `bench/h1/README.md`
- Modify: `.gitignore` (add `bench/h1/pages/`, `bench/h1/runs/`)
- Test: `tests/test_bench_h1.py`

**Interfaces:**
- Consumes: `bench/r1/build.py`: `_bars_add_up(path) -> list[str]` and its manifest helpers.
- Produces: page folders `bench/h1/pages/h1-NN-<slug>/` with `page.png|jpg`, `answer.musicxml`, `source.json` (`{"kind": "freeform" | "freeform-board" | "photo", "staves": int, "blocks": int, "mistakes": [str], "drawn": "YYYY-MM-DD"}`); `h1.py add <image> <answer> --kind K --staves N [--blocks B] [--mistake TEXT ...]`, `h1.py check`, `h1.py freeze`.

- [ ] **Step 1: Write the failing tests** in `tests/test_bench_h1.py`, using a temporary pages folder (`H1_PAGES` environment variable overrides the folder):
  - `test_add_numbers_pages_and_writes_source`: two `add` calls give `h1-01-…` and `h1-02-…`; `source.json` holds kind, staves, blocks (default 1) and the mistakes given.
  - `test_check_refuses_an_answer_whose_bars_do_not_add_up`: an answer with a 3-beat bar in 4/4 makes `check` exit non-zero and name the page and bar.
  - `test_freeze_writes_the_manifest_and_add_then_refuses`: after `freeze`, `MANIFEST.sha256` lists every file, `check` passes, and `add` exits non-zero saying the set is frozen.
- [ ] **Step 2: Run them to see them fail:** `.venv/bin/python -m pytest tests/test_bench_h1.py -v`, expected: import or file errors.
- [ ] **Step 3: Implement `bench/h1/h1.py`** with `add`, `check` and `freeze` as above. `check` runs `_bars_add_up` on each answer (the answers are corrected, so their bars must add up) and compares files with the manifest once frozen. Write the README: what H1 is, the page kinds, how to add a page (the answer is made in the app's editor, then downloaded as MusicXML), why it stays out of git.
- [ ] **Step 4: Run the tests:** same command, expected: 3 passed.
- [ ] **Step 5: Add the two sample sketches** with Bajun: their answers are made in the editor and Bajun confirms them. Run `h1.py add` for each (`--kind freeform --staves 1 --mistake "notes without stems"` for the first). Expected: `h1.py check` prints 2 `ok` lines.
- [ ] **Step 6: Commit** (after Bajun says to): `.gitignore`, `bench/h1/h1.py`, `bench/h1/README.md`, `tests/test_bench_h1.py`. Message: "Add H1, a set of handwritten pages for measuring".

### Task 2: Measure any set, and count staves found (sheet-piano)

**Files:**
- Modify: `bench/r1/measure.py`
- Test: `tests/test_bench_measure.py`

**Interfaces:**
- Consumes: H1 page folders from Task 1; `read_handwritten` CLI from Task 5 (`python -m homr.handwritten <image> [--staves-only]`, see Task 5).
- Produces: `measure.py run --set r1|h1 [--reader rog|handwritten]` and `measure.py score <run> --set r1|h1`; runs go to `bench/<set>/runs/`. For `--reader handwritten` each page row gains `staves_found` (from the CLI's `<image>.staves.json`) next to `staves` from `source.json`.

- [ ] **Step 1: Write the failing tests:**
  - `test_score_uses_the_pages_of_the_chosen_set`: with a fake `h1` pages folder of one page and a reading equal to its answer, `score` reports `notes` > 0, `wrong_or_missed` 0.
  - `test_staves_found_is_reported_beside_staves_drawn`: a run folder holding `h1-01-x.staves.json` with `{"staves": 1}` and a page whose source says 2 gives a row with `staves: 2, staves_found: 1`, and the summary line "staves found: 1 of 2".
  - `test_r1_runs_still_score_as_before`: scoring a small R1-style run written by the test (pages, `timings.json`, one reading) gives the same summary keys as today.
- [ ] **Step 2: Run them to see them fail:** `.venv/bin/python -m pytest tests/test_bench_measure.py -v`.
- [ ] **Step 3: Implement.** Pages and runs folders come from `--set` (default `r1`, so existing commands keep working). `--reader handwritten` runs `../homr/.venv/bin/python -m homr.handwritten` on each page locally (CPU is fine for 20 pages), copies each `.musicxml` and `.staves.json` into the run, and records seconds. Groups for H1 are the page kinds (`freeform`, `freeform-board`, `photo`) instead of R1's numbered groups. Update the R1 README's "Running it" for `--set`.
- [ ] **Step 4: Run the tests:** expected 3 passed; then `../homr/.venv/bin/python bench/r1/measure.py score bench/r1/runs/2026-12-03-1642-homr-7150c70+c-clef-lines-2` prints the same summary as before (96.9 %).
- [ ] **Step 5: Commit** (after Bajun says to): "Measure any set, and the staves found on handwritten pages".

### Task 3: Find hand-drawn staves (homr fork)

**Files:**
- Create: `homr/handwritten/__init__.py`, `homr/handwritten/staves.py`
- Test: `tests/test_handwritten_staves.py`, with a helper `draw_hand_staff(image, top, left, right, unit, wobble, slope, rng)` in the test module that draws five lines as polylines with a sine wobble, a slope and line spacing varying by up to ±20 %.

**Interfaces:**
- Produces: `find_staves(gray: NDArray) -> list[Staff]`, `homr.model.Staff` objects whose grid has one `StaffPoint` every `round(unit)` pixels along x, each with five `y` values on the drawn lines, top to bottom, sorted by the staff's top. Raises nothing; returns `[]` when no staff is found.

- [ ] **Step 1: Write the failing tests** (unittest style):
  - `test_one_wavy_sloped_staff_is_found`: one staff, wobble 3 px, slope 4°, unit 20 → one `Staff`; at every grid point the five `y` values are within `0.25 * unit` of the drawn lines.
  - `test_three_staves_are_found_top_to_bottom`: three staves 8 units apart → three staves, ordered by `min_y`.
  - `test_broken_lines_are_joined`: the lines drawn with random gaps (20 % of the length, pieces of 15–60 px) and salt noise → one staff spanning at least 90 % of the drawn width.
  - `test_a_drifting_top_line_stays_in_its_staff`: the top line's spacing grows from 1.0 to 2.0 units across the staff (as in Bajun's first sketch) → one staff of five lines, not a staff of four or a stray line.
  - `test_beams_and_ledger_lines_are_not_staff_lines`: a staff with three thick beams above it (4 units long, 0.5 units thick), short ledger lines below, and one long thin tie arc → still exactly one staff with the drawn five lines.
- [ ] **Step 2: Run them to see them fail:** `.venv/bin/python -m pytest tests/test_handwritten_staves.py -v`.
- [ ] **Step 3: Implement `find_staves` in `homr/handwritten/staves.py`.** The approach, where the tests leave a choice:
  1. Ink mask by adaptive threshold (block size about 1/40 of the image width); estimate pen width from the mode of vertical ink runs.
  2. Line pieces: dilate 2 px vertically to bridge wobble, open with a horizontal kernel about 1/25 of the width, keep components at least 8× longer than tall and no thicker than 2.5× the pen width (drops beams and noteheads).
  3. Trace each piece's centre line every 4 px; join pieces end to end when the gap is under 6 % of the width and the extrapolated y differs by under one pen-width-scaled spacing.
  4. Unit estimate: median distance between vertically neighbouring traced lines over many columns.
  5. Group lines into staves of five: walk lines top to bottom at their common x range; a group is five lines whose neighbouring gaps are each within 0.5× to 2.2× the group's median gap, overlapping horizontally by at least 60 %; a sixth line is joined to the group only if it fits better than the group's worst line (handles the drifting top line by preferring the five most even lines). Ledger lines, being short, never span 60 %.
  6. Build the grid by sampling the five traced lines every `round(unit)` px over their common x range; the angle at each point is the local slope of the middle line.
- [ ] **Step 4: Run the tests:** expected 5 passed; then `.venv/bin/ruff check homr/handwritten tests/test_handwritten_staves.py` and `.venv/bin/mypy homr/handwritten` pass.
- [ ] **Step 5: Commit** on `feature/handwritten-staves` (after Bajun says to): "Find hand-drawn staves, wavy and sloped, on a picture".

### Task 4: Blocks and systems (homr fork)

**Files:**
- Create: `homr/handwritten/layout.py`
- Test: `tests/test_handwritten_layout.py`

**Interfaces:**
- Consumes: `find_staves(gray) -> list[Staff]` (Task 3).
- Produces: `arrange(staves: list[Staff], gray: NDArray) -> list[list[MultiStaff]]`: blocks in reading order, each a list of systems top to bottom. Two staves form one `MultiStaff` (a grand staff, `is_grandstaff` set on both) when a vertical stroke at their left ends joins the bottom line of the upper staff to the top line of the lower one; otherwise each staff is its own `MultiStaff`.

- [ ] **Step 1: Write the failing tests:**
  - `test_staves_joined_at_the_left_are_one_system`: two staves with a drawn left bar line spanning both → one block, one system with two staves.
  - `test_separate_staves_are_separate_systems`: two staves with no joining line → one block, two systems.
  - `test_blocks_side_by_side_read_left_to_right`: two columns of two staves each, 10 units apart horizontally → two blocks, the left one first.
  - `test_blocks_one_above_another_read_top_to_bottom`: two blocks stacked with a gap larger than 6 units and different left edges → upper block first.
- [ ] **Step 2: Run them to see them fail:** `.venv/bin/python -m pytest tests/test_handwritten_layout.py -v`.
- [ ] **Step 3: Implement `arrange`.** Blocks are clusters of staves that overlap horizontally by at least 50 % and are less than 6 units apart vertically; order blocks by row (tops within 3 units are one row) then by left edge. The joining-stroke check looks for a vertical ink run covering at least 80 % of the gap between the two staves, within one unit of their left ends.
- [ ] **Step 4: Run the tests:** expected 4 passed; ruff and mypy as in Task 3.
- [ ] **Step 5: Commit** (after Bajun says to): "Group hand-drawn staves into blocks and systems in reading order".

### Task 5: Read a handwritten page end to end (homr fork)

**Files:**
- Create: `homr/handwritten/read.py`, `homr/handwritten/__main__.py`
- Test: `tests/test_handwritten_read.py`

**Interfaces:**
- Consumes: `find_staves` (Task 3), `arrange` (Task 4); homr's `resize_image`, `color_adjust.apply_clahe`, `Debug`, `read_systems`, `parts_of_page`, `write_page`, `PageReading` (as used by `read_page` in `homr/main.py`).
- Produces: `read_handwritten(image_path: str, config: ProcessingConfig) -> PageReading`, raising `NoStaffFound(ValueError)` with the message "No staff found on this picture." when `find_staves` returns nothing. CLI `python -m homr.handwritten <image> [--staves-only]` writes `<image>.musicxml` (skipped with `--staves-only`) and `<image>.staves.json` (`{"staves": int, "blocks": int, "systems": [[int, ...], ...]}`). The blocks are read in order and their parts are appended one after another, so the score's sections follow the board's reading order.

- [ ] **Step 1: Write the failing tests:**
  - `test_no_staff_is_a_clear_error`: a picture of handwritten-looking text strokes only → `NoStaffFound` with that message; the CLI exits 2 and prints it.
  - `test_staves_only_writes_the_count`: a synthetic page with two staves and `--staves-only` → `.staves.json` with `"staves": 2` and no `.musicxml`.
  - `test_a_drawn_scale_becomes_musicxml` (skipped unless the transformer weights are present, as homr's other model tests do): a staff drawn with eight filled noteheads and stems → a `.musicxml` that music21 parses with one part and at least six notes.
- [ ] **Step 2: Run them to see them fail:** `.venv/bin/python -m pytest tests/test_handwritten_read.py -v`.
- [ ] **Step 3: Implement** following `read_page`'s `read_staff_positions` branch: read and resize the image, apply CLAHE, find and arrange staves, flatten blocks into one list of `MultiStaff` in reading order, `read_systems`, then `write_page` with `parts_of_page`. Title is empty.
- [ ] **Step 4: Run the tests:** expected 2 passed and 1 passed or skipped; then the whole fork suite `.venv/bin/python -m pytest -q --deselect tests/test_convert_photos.py` (as before: `test_convert_photos` already fails without these changes).
- [ ] **Step 5: Commit** (after Bajun says to): "Read a handwritten page end to end with the existing staff reader".

### Task 6: Baseline on H1, and record it

**Files:**
- Modify (vault): `01-Projects/Sheet Piano/Own learning model - Plan.md`, today's day note, `sprint-log.md`

- [ ] **Step 1:** `../homr/.venv/bin/python bench/r1/measure.py run --set h1 --reader handwritten`. Expected: every H1 page gives a `.staves.json`; staves found is reported against staves drawn. The two sample sketches must each give 1 staff found; if not, go back to Task 3 with the sketch as a new case (its geometry copied into a synthetic test, the sketch itself staying out of git).
- [ ] **Step 2:** Record the baseline (staves found, wrong or missed notes a page, NED) in the vault plan note as the "H1 baseline, untrained reader" table, with the homr commit. These numbers are what plan 2's fine-tuned reader must beat.
- [ ] **Step 3:** Report to Bajun and write plan 2 from what the baseline shows.
