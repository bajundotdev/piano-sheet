# Handwritten reader, plan 3: the app route and marked guesses

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn a picture of handwritten music into an editable score in the app, with the reader's guesses and the page's slips marked for correction, so a wrong rhythm is something you can see and fix instead of a quiet mistake.

**Architecture:**
- **homr:** the handwriting reader writes two things into its MusicXML, as XML comments like the `<!-- imgpos -->` ones the app already keeps:
  - how sure it was of each note and time signature;
  - whether a note has a stem.
- **ROG worker:** a second job endpoint, `/v1/handwritten/jobs`, runs `python -m homr.handwritten` with the current trained reader.
- **App:**
  - sends a picture to that endpoint when it's opened as handwritten music, or when a printed reading finds no staff;
  - turns the comments into guesses in the editor, with a suggested fix where the time signature allows one;
  - lets a time signature be corrected, because `h-1` misreads them.

**Tech Stack:** homr fork (Python 3.12, onnxruntime, OpenCV), sheet-piano (FastAPI, ElementTree, TypeScript with vitest), the ROG worker (`rog/server.py`, systemd --user service).

**Spec:** `docs/superpowers/specs/2026-12-04-handwritten-reader-design.md`, sections 3 (the stemless-notehead rule), 5 "In the app", the Goals line on flags, the "Guesses" call, and the anti-goal "a reading that looks complete but is quietly wrong".

**What plan 2 showed:** `h-1` beat the stock reader on H1. Wrong or missed notes went from 6.5 to 5.0 a page, and NED from 75.7 % to 36.9 %. What's left is rhythm:
- durations come out about double;
- 4/4 was read as 17/8 and as 5/4;
- the scale page's notes have no stems.

This plan makes those mistakes visible and quick to fix. Fixing them at the source, in a second reader, is not part of this plan (see the end).

## Where the work goes

- **homr fork:** branch `feature/handwritten-reader-3` from `feature/handwritten-reader-2` at `190ae07`. Tasks 1 and 2.
- **sheet-piano:** branch `feature/handwritten-reader-3` from `feature/handwritten-reader-2` at `bb53af6`. Tasks 3 to 9.
- **On the ROG:** the worker reads with `~/handwritten/readers/current`, which points at `h-1` today.

## Global Constraints

- **Printed reading unchanged:** `/v1/omr`, the local homr path and their MusicXML stay byte for byte as they are. The new comments are written only on the handwriting path (`XmlGeneratorArguments.confidence`, default off). Task 9 proves it on R1 before anything is deployed.
- **Live worker untouched until task 9:**
  - the service `sheet-piano-rog` and its venv `~/sheet-piano-rog/.venv`;
  - homr's pin `97d0b9c` in `rog/pyproject.toml` and `pyproject.toml`;
  - the Cloudflare tunnel;
  - the scores volume.

  Task 9 changes them only after Bajun says go.
- **No training in this plan:** the GPU is used only to read.
- **H1 stays out of git and is never trained on.** Readers stay on the ROG.
- **Admin only:** reading handwriting is offered where scans are offered today (`data-admin`). Guests see nothing new.
- **Guesses never change the music by themselves:** a suggestion is applied only when Bajun clicks it.
- **Copy:** sentence case, plain words, every string as written in this plan. Errors say what happened and what to do.
- **Style:**
  - homr tests use `unittest`; sheet-piano tests use pytest; web tests use vitest.
  - Lint must pass: homr's pre-commit (ruff 0.4.3, black, isort, mypy) and sheet-piano's ruff.
  - In homr, ruff 0.4.3 reports S603 on a `subprocess.run` call's first argument line, so put the `noqa` there.
- **Commits and attribution:** commit only after Bajun says so, and no AI attribution anywhere.

## Review Focus

- **A picture with no staff, sent as handwriting:** the scan card says "No staff found on this picture." and offers no retry loop. Task 3, `test_handwritten_without_staff_is_a_clear_422`; task 5, `test_no_staff_offers_nothing_more`.
- **A note next to another note's stem**, such as dense eighths: a stem counts only if it is within 1.2 staff spaces of the head, so a neighbour's stem 3 spaces away doesn't count. Task 2, `test_a_neighbours_stem_is_not_this_notes`.
- **A whole note** is rightly drawn without a stem: a hollow head read as a whole note is never flagged. Task 2, `test_hollow_whole_note_is_not_a_slip`.
- **Correcting a guessed note** clears its guess, and resetting the bar brings the guess back. Task 6, `test_correcting_a_note_clears_its_guess` and `test_reset_bar_restores_the_guess`.
- **`readers/current` missing on the ROG:** the worker reads with the stock reader and the reading says "stock-617". When the folder is there but incomplete, the worker returns a 503 that names it. It never reads silently with something else. Task 3, `test_missing_current_reader_falls_back_to_stock_and_says_so` and `test_incomplete_reader_is_a_503`.

---

### Task 1: How sure the reader is of each note (homr)

**Files:**
- Modify: `homr/transformer/decoder_inference.py`, `homr/transformer/vocabulary.py` (`EncodedSymbol`), `homr/music_xml/model.py` (`Note`, `Time`), `homr/music_xml/builder.py`, `homr/music_xml/writer.py`, `homr/music_xml_generator.py` (`XmlGeneratorArguments`)
- Test: `tests/test_confidence.py`

**Interfaces:**
- Produces:
  - `pick(scores: NDArray) -> tuple[int, float]` in `decoder_inference.py`: the index of the best class over the last axis of `scores[:, -1, :]`, and its probability after a softmax.
  - `EncodedSymbol.confidence: float | None`, which defaults to `None`:
    - for a note, the lower of the rhythm and pitch probabilities;
    - for anything else, the rhythm probability.
  - `Note.confidence: float | None` and `Time.confidence: float | None`, copied in `PartBuilder.note` and `on_time`.
  - The top number of a time signature comes from homr's separate number reading (`nominators` in `on_time`), not from the token. So `Time.confidence` covers only the token, and task 6's plausibility rule is what catches a misread top number.
  - `XmlGeneratorArguments.confidence: bool = False`. When it's on, the writer adds `<!-- confidence: 0.41 -->` (two decimals) inside each `<note>` and each `<time>` whose confidence is known, after the `imgpos` comment.

- [ ] **Step 1: Write the failing tests:**
  - `test_pick_returns_the_best_class_and_its_probability`: for scores `[[[0.0, 2.0, 0.0]]]`, it returns `(1, ≈0.787)` (`assertAlmostEqual`, places 3).
  - `test_symbols_carry_confidence`: a `ScoreDecoder` with its ONNX session replaced by a stub that returns fixed scores. The first symbol's `confidence` equals the lower of its two probabilities.
  - `test_writer_adds_confidence_only_when_asked`: one note with `confidence=0.41` gets `<!-- confidence: 0.41 -->` with `confidence=True`, and the same output as today with the default.
  - `test_time_signature_confidence_is_written`: a `Time` with `confidence=0.3` gives `<!-- confidence: 0.30 -->` inside `<time>`.
- [ ] **Step 2: Run them to see them fail.** Run: `.venv/bin/python -m pytest tests/test_confidence.py -v`. Expected: 4 failed.
- [ ] **Step 3: Implement.**
  - First check on one real strip whether the decoder's outputs are logits or probabilities, i.e. whether each sums to 1 over the last axis. `pick` takes logits. If they turn out to be probabilities, `pick` skips the softmax. Ledger which it was.
  - `generate` uses `pick` for every branch where it now calls `argmax`, so the tokens it picks stay the same.
- [ ] **Step 4: Run them, and homr's whole suite.** Expected: 4 passed, and the suite as green as at `190ae07`.
- [ ] **Step 5: Commit** (after Bajun says to): "Report how sure the staff reader is of each note".

### Task 2: Notes without stems, found on the picture (homr)

**Files:**
- Create: `homr/handwritten/stems.py`
- Modify: `homr/handwritten/read.py`, `homr/handwritten/__main__.py`, `homr/transformer/vocabulary.py` (`EncodedSymbol.stem`), `homr/music_xml/model.py`, `homr/music_xml/builder.py`, `homr/music_xml/writer.py`
- Test: `tests/test_handwritten_stems.py`; extend `tests/test_handwritten_read.py`

**Interfaces:**
- Consumes: task 1's `XmlGeneratorArguments.confidence`, and `EncodedSymbol.image_coordinates` in input-image pixels.
- Produces:
  - `has_stem(gray: NDArray, x: float, y: float, unit: float) -> bool | None`. It answers whether a vertical ink run at least 2.5 units long starts within 0.6 units above or below the head's centre `y`, in a column within 1.2 units of `x`. It returns `None` when the head lies outside the picture.
  - `head_filled(gray: NDArray, x: float, y: float, unit: float) -> bool`: at least 60 % of the pixels within 0.35 units of the centre are ink.
  - `is_slip(stem: bool | None, filled: bool, kind: str) -> bool`: true when there's no stem and the head is filled, or there's no stem and `kind` isn't `"whole"`.
  - `EncodedSymbol.stem: bool | None` and `Note.stem_missing: bool`. The writer adds `<!-- stem: none -->` inside a note when `stem_missing` is set and `confidence` is on.
  - `read_handwritten` sets `stem` for every note symbol. It uses the staff's `average_unit_size`, scaled from the resized picture to the input picture, and checks the input picture in greyscale with ink from `_ink`.
  - `python -m homr.handwritten` writes with `XmlGeneratorArguments(confidence=True)`.

- [ ] **Step 1: Write the failing tests.** Each draws on a white page with `UNIT = 20`, like `test_a_drawn_scale_becomes_musicxml`:
  - `test_a_stemmed_head_has_a_stem`: a filled ellipse with a 3-unit stem gives `True`.
  - `test_a_bare_head_has_no_stem`: a filled ellipse alone gives `False`.
  - `test_a_neighbours_stem_is_not_this_notes`: a bare head, with another head and its stem 3 units to the right, gives `False`.
  - `test_staff_lines_are_not_stems`: a bare head on five drawn staff lines (`draw_hand_staff`) gives `False`.
  - `test_hollow_whole_note_is_not_a_slip`: a hollow ellipse with no stem has `head_filled` `False`, and `is_slip(False, False, "whole")` is `False`.
  - `test_filled_stemless_head_is_a_slip`: `is_slip(False, True, "whole")` and `is_slip(False, True, "half")` are both `True`.
  - `test_outside_the_picture_is_unknown`: `has_stem` at `x = -50` gives `None`, and `is_slip(None, True, "quarter")` is `False`.
  - In `test_handwritten_read.py`, `test_stemless_scale_is_marked` (skipped without weights): the drawn scale without its stem lines gives MusicXML with at least 6 `<!-- stem: none -->` comments and at least 6 `confidence` comments.
- [ ] **Step 2: Run them to see them fail.** Expected: 8 failed, or 7 failed and 1 skipped without weights.
- [ ] **Step 3: Implement** as in the Interfaces. Only symbols whose rhythm starts with `note` are checked. Chords take the stem of their first note.
- [ ] **Step 4: Run them, and homr's suite.** Expected: all pass, and the suite is green.
- [ ] **Step 5: Commit** (after Bajun says to): "Mark handwritten notes drawn without a stem".

### Task 3: The worker reads handwriting (sheet-piano, `rog/server.py`)

**Files:**
- Modify: `rog/server.py`
- Test: `tests/test_rog.py`

**Interfaces:**
- Consumes: `python -m homr.handwritten IMAGE [--reader DIR]`:
  - exit 0 writes `IMAGE.musicxml` and `IMAGE.staves.json`, which holds `reader`;
  - exit 2 prints "No staff found on this picture." or "No reader at DIR" on stderr.
- Produces:
  - `POST /v1/handwritten/jobs` (202). It shares the job store, the GPU lock, the polling route `GET /v1/omr/jobs/{id}` and the result shape with `/v1/omr/jobs`. The result's `summary` adds `"reader": "<name>"` and leaves out the annotation fields.
  - `_handwritten_reader() -> Path | None`. It reads `HANDWRITTEN_READER`, which defaults to `~/handwritten/readers/current`, and returns `None` when that path doesn't exist; the worker then reads with the stock reader.
  - `_run_handwritten(scan_path: Path, progress) -> tuple[Path, str]`, which returns the MusicXML and the reader's name. A PDF's single page is rendered first with homr's `pdf_utils.render_pdf_to_image(path, dpi=300)`.
  - Errors:
    - 422 "No staff found on this picture."
    - 422 "Handwritten PDFs are read one page at a time. This one has {n} pages."
    - 503 "The handwriting reader on the ROG is incomplete ({dir})."
    - The timeout is the same as for one page of `/v1/omr`.

- [ ] **Step 1: Write the failing tests** in `tests/test_rog.py`'s style, with the homr subprocess replaced by a fake that writes the two files or exits 2:
  - `test_handwritten_job_returns_musicxml_and_reader`: the job ends `done`, `summary.reader == "h-1"`, and the MusicXML is what the fake wrote.
  - `test_handwritten_without_staff_is_a_clear_422`.
  - `test_missing_current_reader_falls_back_to_stock_and_says_so`: with no reader folder, the subprocess gets no `--reader`, and `summary.reader == "stock-617"`.
  - `test_incomplete_reader_is_a_503`: the fake exits 2 with "No reader at …".
  - `test_multi_page_pdf_is_refused`: a 2-page PDF gives a 422 with the text above.
  - `test_printed_endpoint_is_unchanged`: the existing `/v1/omr` tests still pass untouched.
- [ ] **Step 2: Run them to see them fail.** Run: `uv run pytest tests/test_rog.py -v`. Expected: the 5 new tests fail.
- [ ] **Step 3: Implement.** The subprocess uses the worker's own Python (`sys.executable -m homr.handwritten`), so it runs the homr the worker has installed. Task 9 moves that install to a homr with tasks 1 and 2.
- [ ] **Step 4: Run them.** Expected: `tests/test_rog.py` all pass.
- [ ] **Step 5: Commit** (after Bajun says to): "Read handwritten music on the ROG worker".

### Task 4: The app sends handwriting to the worker (sheet-piano, Python)

**Files:**
- Modify: `app/rog_client.py`, `app/omr.py`, `app/main.py`
- Test: `tests/test_rog.py` (client), `tests/test_api.py` (routes)

**Interfaces:**
- Consumes: task 3's endpoint.
- Produces:
  - `rog_client.omr_and_annotate(scan, progress=None, route: Literal["omr", "handwritten"] = "omr")`, which posts to `/v1/{route}/jobs`. The fallback to the old `/v1/omr` applies only to `"omr"`.
  - `omr.scan_to_musicxml(scan, progress=None, handwritten: bool = False) -> tuple[Path, str | None]`. It returns the MusicXML and the reader's name: `None` for printed readings.
    - Handwriting has no local fallback. When the ROG can't be reached it raises `OmrError("Handwritten music is read on the ROG, which couldn't be reached. Try again when it's on.")`.
  - `OmrError.no_staff: bool`, true when a printed reading failed with homr's "No staffs found" or "Found 0 staffs".
  - `POST /api/scans` takes an optional form field `kind=handwritten`, which sets `meta["handwritten"] = True`.
  - `POST /api/scores/{id}/read` takes an optional JSON body `{"handwritten": true}`, which sets it before reading again.
  - After a handwritten reading, `meta["reader"] = "<name>"`.
  - A failed scan job carries `"noStaff": true` when `OmrError.no_staff` is set.
  - The score's info (the `GET` that returns `checkBars`) adds `"reader"` when the meta has it.

- [ ] **Step 1: Write the failing tests:**
  - `test_rog_client_posts_handwriting_to_its_route`: the mock server sees `POST /v1/handwritten/jobs`.
  - `test_handwritten_scan_has_no_local_fallback`: with the ROG unavailable and a local homr, the error is the text above, and the local homr is never run.
  - `test_printed_scan_without_staff_says_no_staff`: a printed reading failing with "No staffs found" gives a job error with `noStaff: true`.
  - `test_upload_as_handwriting_reads_with_the_handwriting_route` and `test_read_again_as_handwriting`, through `/api/scans` and `/api/scores/{id}/read` with the reader faked. Each checks the route used and `meta["reader"]`.
  - `test_score_info_names_the_reader`.
- [ ] **Step 2: Run them to see them fail.** Run: `uv run pytest tests/test_rog.py tests/test_api.py -v`. Expected: the 6 new tests fail.
- [ ] **Step 3: Implement.** `_read_scan` passes `meta.get("handwritten", False)` and stores the reader name. Callers of `scan_to_musicxml` take the new pair.
- [ ] **Step 4: Run the whole sheet-piano suite.** Expected: all pass.
- [ ] **Step 5: Commit** (after Bajun says to): "Open a picture as handwritten music".

### Task 5: Handwritten music in the web app

**Files:**
- Modify: `web/index.html`, `web/src/services/scans.ts`, `web/src/services/open.ts`, and where the Parts tab shows score details
- Test: `web/src/services/scans.test.ts` (new)

**Interfaces:**
- Consumes: task 4's form field, read-again body, `noStaff` and `reader`.
- Produces:
  - `addScan(file: File, handwritten = false)` and `readAgain(scoreId: string, handwritten = false)`.
  - `errorAction(job: Job): "retry" | "handwriting" | null`:
    - `"handwriting"` when `job.noStaff` is set and the scan wasn't already read as handwriting;
    - `null` when a handwritten reading found no staff;
    - `"retry"` for other errors, as today.

- [ ] **Step 1: Write the failing tests:**
  - `test errorAction offers handwriting when a printed reading finds no staff`.
  - `test errorAction offers nothing more when handwriting finds no staff` (this is `test_no_staff_offers_nothing_more`).
  - `test errorAction retries other errors`.
- [ ] **Step 2: Run them to see them fail.** Run: `npm test --prefix web`. Expected: 3 failed.
- [ ] **Step 3: Implement.**
  - **Home screen:** a third admin "way" after "Take a photo":
    - name "Handwritten music";
    - text "A Freeform sketch or a photo of your manuscript";
    - icon `#i-pencil`;
    - input `id="handwritten"`, `accept="image/png,image/jpeg,application/pdf"`, which calls `addScan(file, true)`.
  - **A failed card** whose action is `"handwriting"` shows the button "Read as handwriting", which calls `readAgain(id, true)`. It says "No staff found on this picture. If it's handwritten, read it as handwriting."
  - **The Parts tab** shows "Read by {reader}" under the score's name when `reader` is set.
- [ ] **Step 4: Run the web tests and build.** Run: `npm test --prefix web && npm run build --prefix web`. Expected: pass, and a clean build.
- [ ] **Step 5: Check it in the browser**, through the app's dev server and the run skill, with the worker faked or the ROG reached. A sketch opened as handwritten music reaches the score, and a printed scan with no staff shows "Read as handwriting". Take a screenshot of each.
- [ ] **Step 6: Commit** (after Bajun says to): "Offer handwritten music on the home screen and when no staff is found".

### Task 6: Guesses from a handwritten reading (sheet-piano, Python)

**Files:**
- Create: `app/guesses.py`
- Modify: `app/edit.py` (`apply` clears a corrected note's marks), `app/main.py` (score info)
- Test: `tests/test_guesses.py`

**Interfaces:**
- Consumes:
  - task 1's `<!-- confidence: x -->` in notes and in `<time>`;
  - task 2's `<!-- stem: none -->`;
  - `edit.meter_at`, `edit.bar_length`, `edit.divisions_at`, and the note ids from `edit.add_ids`.
- Produces:
  - `UNSURE = 0.6`: a note or time signature below this confidence is a guess. This is my call; task 9 checks it on H1.
  - `find(root: ET.Element) -> list[dict]`, with entries `{"id", "bar", "index", "part", "reason", "suggest"}`:
    - `reason` is `"meter"`, `"stem"` or `"unsure"`, and the list is sorted in that order, then by bar;
    - `id` is the note's id; for `"meter"` it is `None`.
  - **When a time signature is a guess:** its confidence is below `UNSURE`; or its beat type isn't 1, 2, 4, 8, 16 or 32; or it has more than 12 beats. 17/8 is always caught by the beat count. Whether H1's 5/4 falls below `UNSURE` is measured in task 9.
  - **The suggestion for `"stem"`:** all the stemless notes in a bar get the same value, `{"type", "dots": 0}`. The first of quarter, eighth, half and 16th that makes the bar's length equal its meter is suggested (`edit.bar_length` measures it). When none fits, the suggestion is a quarter with `"fits": false`. For `"unsure"` and `"meter"`, `suggest` is `None`.
  - Score info adds `"guesses": find(...)` for scores with `meta["handwritten"]`.
  - `edit.apply` removes the `confidence` and `stem` comments from the note it changed.

- [ ] **Step 1: Write the failing tests**, on small hand-written MusicXML strings in 4/4:
  - `test_stemless_notes_get_the_value_that_fills_the_bar`: four stemless halves give suggestions of `quarter` each.
  - `test_no_value_fits_suggests_a_quarter_and_says_so`: `fits` is `False`.
  - `test_unsure_note_is_a_guess_and_a_sure_one_is_not`: confidence 0.41 is a guess; 0.9 is not.
  - `test_implausible_meter_is_a_guess`: 17/8 at confidence 0.9 is still a guess (more than 12 beats); 4/4 at 0.9 is not.
  - `test_meter_guesses_come_first`.
  - `test_correcting_a_note_clears_its_guess`: `edit.apply(root, id, "type", "quarter")`, then `find` no longer lists that id.
  - `test_reset_bar_restores_the_guess`: after `edit.reset_bar` from the original, the guess is back.
  - `test_printed_scores_have_no_guesses`: score info for a non-handwritten score has no `guesses`.
- [ ] **Step 2: Run them to see them fail.** Run: `uv run pytest tests/test_guesses.py -v`. Expected: 8 failed.
- [ ] **Step 3: Implement** as in the Interfaces.
- [ ] **Step 4: Run the whole suite.** Expected: all pass.
- [ ] **Step 5: Commit** (after Bajun says to): "List the guesses in a handwritten reading, with the value that fills the bar".

### Task 7: Correcting a time signature (sheet-piano)

**Files:**
- Modify: `app/edit.py`, `app/main.py`
- Test: `tests/test_edit.py`, `tests/test_api.py`

**Interfaces:**
- Produces:
  - `edit.set_meter(root: ET.Element, index: int, beats: int, beat_type: int) -> None`. It sets the time signature in every part at bar `index`: it replaces the `<time>` there or adds one to the bar's `<attributes>`. The meter lasts until the next bar that has its own `<time>`. It removes the old `<time>`'s confidence comment.
  - Raises `EditError("A time signature has 1 to 32 beats of a whole, half, quarter, eighth, 16th or 32nd note.")` unless beats is 1 to 32 and beat type is 1, 2, 4, 8, 16 or 32.
  - `POST /api/scores/{id}/edit/meter` with body `{"bar": int, "beats": int, "beatType": int}`. Like the other edits, it saves the change with undo history and returns the same edit state.
- Notes don't move: changing the meter changes which bars add up, not the notes themselves.

- [ ] **Step 1: Write the failing tests:**
  - `test_set_meter_changes_every_part_from_that_bar`.
  - `test_set_meter_stops_at_the_next_time_signature`.
  - `test_set_meter_refuses_an_impossible_meter` (17/7).
  - `test_set_meter_clears_the_meter_guess`: after it, `guesses.find` lists no `"meter"` guess.
  - `test_meter_edit_can_be_undone`, through the API.
- [ ] **Step 2: Run them to see them fail.** Expected: 5 failed.
- [ ] **Step 3: Implement** as in the Interfaces.
- [ ] **Step 4: Run the whole suite.** Expected: all pass.
- [ ] **Step 5: Commit** (after Bajun says to): "Correct a time signature in the editor".

### Task 8: Guesses in the editor (web)

**Files:**
- Create: `web/src/score/guesses.ts`, `web/src/score/guesses.test.ts`
- Modify: `web/index.html` (a "Check guesses" box beside the bar checks), `web/src/score/colours.ts`, `web/src/core/state.ts` (the `info.guesses` and `info.reader` types)
- Consumes: task 6's `guesses` and task 7's meter route. Notes are selected and corrected as the editor does today, by id.

**Interfaces:**
- Produces: `describeGuess(g: Guess): string`. Its exact copy is:
  - meter: "The time signature may be misread. Check it."
  - stem, fits: "Bar {bar}: no stem. A {type} fills the bar."
  - stem, doesn't fit: "Bar {bar}: no stem. Nothing fills the bar, so it's a quarter for now."
  - unsure: "Bar {bar}: the reader wasn't sure of this note."

- [ ] **Step 1: Write the failing tests** for `describeGuess`, one for each of the four cases, plus `test guesses sort meter first` for the chip order.
- [ ] **Step 2: Run them to see them fail.** Expected: 5 failed.
- [ ] **Step 3: Implement:**
  - **The box** is built like `check.ts`, with the label "Check 1 guess" or "Check {n} guesses". It stays hidden when there are none.
  - **Each chip** scrolls to its note, selects it and shows its description.
  - **On the sheet,** guessed notes are drawn in a guess colour: a new colour in `colours.ts`, distinct from the bar-check outline and readable in light and dark.
  - **A stem guess** has the button "Make it a {type}", which applies the editor's existing `type` correction.
  - **The meter guess** opens a small dialog with "Beats" (1–32) and "Beat" (whole … 32nd), and the button "Set time signature". It calls `/edit/meter` on the bar of the guess.
  - The list refreshes after every edit, as the bar checks do.
- [ ] **Step 4: Run the web tests and build, then check it in the browser** on a score read from a handwritten sketch:
  - the box shows;
  - a stem suggestion applies, and its guess goes away;
  - the meter dialog sets 4/4, and the bar checks update.

  Take a screenshot.
- [ ] **Step 5: Commit** (after Bajun says to): "Show a handwritten reading's guesses in the editor, with one-click fixes".

### Task 9: Measure the flags, deploy, and read H1 through the app

**Files:**
- Modify: `bench/r1/measure.py` (stem flags on H1), `bench/h1/rog_run.py` if needed, `tests/test_bench_measure.py`
- Modify, at deploy: `rog/pyproject.toml`, `pyproject.toml` and `uv.lock` (homr pin)
- Vault: `01-Projects/Sheet Piano/Own learning model - Plan.md`, `sprint-log.md`, today's day note

**Interfaces:**
- Produces: in H1 reports, one line, "Stem flags: {k} of {n} pages with stemless notes flagged, {m} pages flagged without any." A page counts as having stemless notes when its `source.json` mistakes include "notes without stems".

- [ ] **Step 1: Write the failing test** `test_h1_report_counts_stem_flags` on two fake readings, one with `<!-- stem: none -->` and one without. Run it, then implement and run it again. Expected: fails, then passes.
- [ ] **Step 2: Measure H1 on the ROG** with the homr checkout `~/handwritten/homr` moved to `feature/handwritten-reader-3`. This doesn't touch the worker. Run `rog_run.py --reader h-1`. Expected:
  - the notes are as in plan 2 (5.0 a page, NED 36.9 %), since tasks 1 and 2 add marks but don't change the notes;
  - the scale page is flagged;
  - the melody page is not.

  Ledger the numbers, and how many of the H1 notes fall below `UNSURE`.
- [ ] **Step 3: Stop and ask Bajun before deploying.** Deploying means:
  - merging homr `feature/handwritten-reader-3` into `feature/duplets` and pushing it;
  - moving the pin in `rog/pyproject.toml` and `pyproject.toml` from `97d0b9c` to that commit;
  - redeploying the worker with `rog/deploy.sh --user-service`, which restarts `sheet-piano-rog`.

  Before asking, show that printed reading is unchanged:
  - read R1 with the new homr in a scratch venv on the ROG, not the worker's;
  - check that every page's MusicXML matches the worker's current readings byte for byte, apart from comments;
  - say what moving from `97d0b9c` brings into the printed path. Plan 1 and plan 2 commits should touch only `homr/handwritten/` and `training/`; list any other files.
- [ ] **Step 4: Deploy, after Bajun's go,** and check:
  - `/health` is up;
  - a printed scan still reads;
  - the two H1 sketches opened as "Handwritten music" in the live app show the guesses (the scale's stem guesses, and both meter guesses).
- [ ] **Step 5: Record it in the vault** under "First trained reader":
  - the stem-flag line;
  - the share of notes marked unsure;
  - that handwriting can now be read in the app.

  Add a session log to the day note.
- [ ] **Step 6: Report to Bajun.** Name what's next:
  - more H1 pages;
  - a second reader aimed at rhythm (below);
  - plan 4's training pairs from corrections.

## Not in this plan

- **A second reader aimed at rhythm (`h-2`).** `h-1` reads quarters as halves and eighths as quarters, which points at the training data. The synthetic noteheads and flags are drawn with the printed font's bold shapes, while Bajun's are thin strokes (a deferred minor from plan 2). That needs more H1 pages first to judge it. It goes in its own plan, after this one.
- **Training pairs from corrections, and the night job:** plan 4, as the spec orders them.
- **Lyrics, dynamics and chord symbols in handwriting:** non-goals in the spec.
- **Changing the meter by itself, outside a handwritten reading's guess:** the route from task 7 allows it, but this plan adds no editor control for printed scores. It's on the "Correcting, next bricks" list.

## Calls made in this plan (Bajun to check)

- **Guesses are XML comments in the reading,** like homr's note positions. The app already keeps them through edits. Correcting a note drops its marks, and resetting a bar brings them back.
- **`UNSURE = 0.6`** as the line below which a note is a guess. Task 9 counts how many H1 notes fall below it, to tune it.
- **A handwritten PDF is read one page at a time.** A PDF with more pages is refused with a clear message: Freeform exports are single images or single pages.
- **No local fallback for handwriting:** it needs the ROG and the trained reader.
- **A meter with more than 12 beats, or an odd beat type, is always a guess,** however sure the reader was.
