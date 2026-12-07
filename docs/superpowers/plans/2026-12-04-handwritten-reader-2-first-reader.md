# Handwritten reader, plan 2: the first fine-tuned reader

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fine-tune homr's staff transformer on synthetic handwriting made to look like Bajun's hand, run it on the ROG, and keep it only if it beats the untrained baseline on H1.

**Architecture:** Public-domain scores from the music21 corpus are rendered staff by staff in Verovio's handwritten-style Petaluma font. Each rendered staff is then redrawn to look hand-drawn: wavy, sloped, unevenly spaced lines in Bajun's measured style, with some noteheads, rests and clefs swapped for real handwritten ones from MUSCIMA++. Each redrawn staff goes through the plan-1 staff finder and homr's own dewarping, so the model trains on exactly the strips it reads at run time. Checkpoint 617 is fine-tuned on the ROG's RTX 2070 in a separate training venv for at most 3 hours, exported to ONNX as a named reader, and measured on H1 against the baseline.

**Tech Stack:** homr fork (Python 3.12, PyTorch and transformers for training, onnxruntime for reading), Verovio 6.4, music21 10.5, OpenCV, MUSCIMA++ v2.0 with the `mung` package, the ROG (Ubuntu, RTX 2070 8 GB, user-space uv).

**Spec:** `docs/superpowers/specs/2026-12-04-handwritten-reader-design.md` (approved 2026-12-04), section 3 "The staff reader" and the "Calls made" on GPU time and one reader or two. Plan 1 (`2026-12-04-handwritten-reader-1-staves.md`) is done, and its baseline is in the vault: 2 of 2 staves found, 0 of 13 notes right, NED 75.7 %.

## Where the work goes

- homr fork `bajundotdev/homr`: branch `feature/handwritten-reader-2`, from `feature/duplets` at `ed573bc`. It holds tasks 2 to 7. Training code goes in `training/handwritten/`. Reading code stays in `homr/handwritten/`.
- sheet-piano: branch `feature/handwritten-2`, from `main` at `97af556`. It holds task 1's ROG script, task 8, and task 9's records.
- On the ROG everything lives under `~/handwritten/`:
  - `homr/`: a homr checkout;
  - `.venv/`: the training venv;
  - `checkpoints/`: `pytorch_model_617-….pth`;
  - `muscima/`;
  - `data/<set>/`: synthetic strips with `index.txt` and `style.json`;
  - `readers/<name>/`: `encoder.onnx`, `decoder.onnx`, `reader.json`;
  - `runs/`: training logs.

## Global Constraints

- **Worker untouched:** the live worker's venv `~/sheet-piano-rog/.venv` and its service stay as they are. Training gets its own venv, because torch pulls in CUDA 12 libraries that break onnxruntime's CUDA 13 ones (see `tests/test_rog.py`).
- **GPU time:** in this plan, training runs only when Bajun or the executor starts it by hand. It refuses to start with less than 6 GB of free GPU memory, and a run is capped at 3 hours. Yielding to scans and the night job come in plan 4.
- **Precision:** the RTX 2070 (Turing) has no bf16. Training on it uses fp16 (or fp32), never bf16.
- **H1 is never trained on:** H1 pages are never training input. Bajun's sketches only set the style numbers in `style.json` (line wobble, spacing, pen width, notehead size).
- **Outside git:** synthetic data, MUSCIMA++, checkpoints, trained readers and H1 stay out of git, on the ROG (and on the Mac only when needed). Readers trained with MUSCIMA++ symbols are CC BY-NC-SA, and `reader.json` says so.
- **Source scores:** only the music21 corpus, which holds public-domain works. Purchased scores and guests' uploads are never used.
- **One reader or two:** the handwriting reader is a separate reader, gated on H1 only. The printed reader (model 617) and the worker's `/v1/omr` don't change.
- **"Better" means** fewer wrong-or-missed notes a page on H1, with OMR-NED no worse. Otherwise the stock reader stays and the result is logged.
- **Style:** homr tests use `unittest` style; sheet-piano tests use pytest. Each repo's lint (ruff, black, mypy in homr) must pass.
- **Commits and attribution:** commits only after Bajun says so, and no AI attribution anywhere.

## Review Focus

- **Free GPU memory below 6 GB** (a scan running, Qwen loaded): training exits with a clear message before it touches the GPU, and starts nothing. Task 6, `test_refuses_without_enough_free_gpu_memory`.
- **Swapped symbol changes the meaning:** a swapped handwritten symbol must not change what the label says. A half notehead is only replaced by a MUSCIMA++ half notehead, never by a full one. Task 4, `test_swaps_keep_the_symbol_class`.
- **Staff not found in a synthetic page:** if the staff finder finds no staff, or two, the sample is skipped and counted, never written with a wrong strip. Task 5, `test_unfound_staves_are_skipped_and_counted`.
- **Run stopped at the 3-hour cap:** the best checkpoint so far is kept and exported, so a capped run still gives a reader. Task 6, `test_time_cap_stops_and_keeps_the_best`.
- **Missing or half-written reader folder:** `--reader` with a missing folder, or one without both ONNX files, exits 2 with "No reader at <dir>". It never falls back silently to the stock reader. Task 7, `test_missing_reader_is_a_clear_error`.

---

### Task 1: Training environment on the ROG, and how fast the 2070 trains

**Files:**
- Create (sheet-piano): `rog/handwritten-env.sh`
- Create (homr): `training/handwritten/__init__.py`, `training/handwritten/precision.py`, `training/handwritten/probe.py`
- Test (homr): `tests/test_handwritten_training.py`

**Interfaces:**
- Produces:
  - `precision_flags(bf16_supported: bool) -> dict[str, bool]`, returning `{"bf16": ..., "fp16": ...}` for transformers' `TrainingArguments`;
  - `python -m training.handwritten.probe --batch N --steps 50`, which prints `seconds_per_step` and `peak_memory_gb` as one JSON line;
  - on the ROG: `~/handwritten/.venv` and `~/handwritten/checkpoints/pytorch_model_617-b37c78a93962ecd3b4d64c17c1e4e9452e695497.pth`.

- [ ] **Step 1: Write the failing tests:**
  - `test_fp16_without_bf16`: `precision_flags(False) == {"bf16": False, "fp16": True}`.
  - `test_bf16_when_supported`: `precision_flags(True) == {"bf16": True, "fp16": False}`.
- [ ] **Step 2: Run them to see them fail:** `.venv/bin/python -m pytest tests/test_handwritten_training.py -v`. Expected: ImportError.
- [ ] **Step 3: Implement `precision_flags`** in `training/handwritten/precision.py`.
- [ ] **Step 4: Implement the probe.**
  - It loads checkpoint 617 the way `train_transformer(fine_tune=True)` does (`load_model(Config())`), with the encoder unfrozen.
  - It runs `--steps` optimizer steps on random strips of the canvas size from `get_tr_omr_canvas_size`, with random token sequences, at `--batch` and `precision_flags(torch.cuda.is_bf16_supported())`.
  - It prints the JSON line.
- [ ] **Step 5: Write `rog/handwritten-env.sh`.** Run from the Mac, it does this on `rog-ai`, in user space:
  - clone or fetch the homr fork into `~/handwritten/homr` at the commit given as `$1`;
  - create `~/handwritten/.venv` with uv and Python 3.12, and install homr with its `dev` group (torch comes with `transformers[torch]`);
  - check that `torch.cuda.get_arch_list()` includes `sm_75`, and stop with a message if it doesn't;
  - download `pytorch_model_617-b37c78a93962ecd3b4d64c17c1e4e9452e695497.zip` (279 MB) from the `checkpoints` release of `liebharc/homr` into `~/handwritten/checkpoints/`, unzip it, and link it to where `Config().filepaths.checkpoint` expects it in the checkout;
  - link the worker's installed ONNX models (`~/sheet-piano-rog/.venv/lib/python3.12/site-packages/homr/**/*.onnx`) into the checkout at the same paths, as plan 1 did for `~/homr-h1`, so the stock reader runs from the checkout without a download.

  Safe to run again: it skips what is there.
- [ ] **Step 6: Run the tests.** Expected: 2 passed. Then run the env script, and the probe on the ROG at batches 4, 8 and 12. Expected: one JSON line each, or a CUDA out-of-memory error for a batch too large. Record seconds a step and peak memory for each in the ledger. The largest batch under 7 GB peak is the training batch in task 6.
- [ ] **Step 7: Commit** (after Bajun says to). homr: "Train in fp16 on GPUs without bf16, and probe the training speed". sheet-piano: "Set up a separate training venv for the handwriting reader on the ROG".

### Task 2: Render with a chosen font, and give the symbol boxes

**Files:**
- Modify (homr): `training/omr_datasets/verovio_staffs.py`
- Test (homr): `tests/test_verovio_font.py`

**Interfaces:**
- Produces:
  - `render(musicxml_file: str, name: str, font: str | None = None) -> VerovioScore` and `split_into_staffs(..., font: str | None = None)`. `None` keeps today's random font.
  - `VerovioStaff.symbols: list[tuple[str, tuple[float, float, float, float]]]`: (class, box) in page pixels for each notehead, rest and clef on the staff. Classes are Verovio's SVG classes: `notehead` with the note's duration kept as `notehead-full`, `notehead-half` or `notehead-whole`; `rest-<dur>` for `1`, `2`, `4`, `8` and `16`; `clef-G`, `clef-F` and `clef-C`.
  - `_write_crop` keeps these boxes in the crop-info JSON as `"symbols"`, shifted to crop coordinates.

- [ ] **Step 1: Write the failing tests**, on a two-bar MusicXML written in the test (treble clef; C4 half, D4 quarter, quarter rest | E4 whole):
  - `test_font_is_used`: rendering with `font="Petaluma"` and with `font="Leipzig"` gives different SVG.
  - `test_staff_symbols_have_classes_and_boxes`: the one staff's `symbols` holds exactly `notehead-half`, `notehead-full`, `rest-4`, `notehead-whole` and `clef-G`, each box with positive width and height inside the staff's left and right.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement.** Read the duration from each note's `@dur` in the MEI that Verovio keeps (`toolkit.getMEI()`), matching by element id, and the boxes from the SVG with `svgBoundingBoxes` (`_boxes`).
- [ ] **Step 4: Run them**, then the existing homr suite (`--deselect tests/test_convert_photos.py`). Expected: all pass.
- [ ] **Step 5: Commit** (after Bajun says to): "Render dataset staves in a chosen font and keep each symbol's box".

### Task 3: Redraw a printed staff in Bajun's hand

**Files:**
- Create (homr): `training/handwritten/hand.py`
- Test (homr): `tests/test_handwritten_hand.py`

**Interfaces:**
- Consumes: `find_staves` (plan 1); `draw_hand_staff` from `tests/test_handwritten_staves.py`, for test pages only.
- Produces:
  - `HandStyle` (dataclass): `unit` (px), `pen` (px), `wobble` (px), `spacing_jitter` (share of a unit), `slope` (degrees), `top_drift` (units, as plan 1's helper), `notehead_scale` (notehead width over unit). It is saved as JSON with `HandStyle.save(path)` and `HandStyle.load(path)`.
  - `measure_style(gray: NDArray) -> HandStyle`, measured from a picture with one hand-drawn staff.
  - `vary(style: HandStyle, rng: np.random.Generator) -> HandStyle`: each value drawn within ±25 % of Bajun's, and the slope within ±3 degrees.
  - `handwrite(crop: NDArray, info: dict, style: HandStyle, rng) -> tuple[NDArray, list[tuple[str, box]]]`, given a printed crop and its crop info from task 2. It returns the hand-drawn picture on white, scaled to `style.unit`, and the symbol boxes moved with the drawing.

- [ ] **Step 1: Write the failing tests:**
  - `test_measure_style_reads_a_drawn_staff`: on a page drawn with plan 1's `draw_hand_staff` (unit 70, pen 5, wobble 3), `measure_style` gives unit within 10 %, pen within 1 px and wobble within 1.5 px.
  - `test_handwritten_staff_is_found_and_follows_the_wobble`: `handwrite` on a crop rendered by task 2 gives a picture where `find_staves` finds exactly one staff, and its line spacing differs from `style.unit` by under 25 %.
  - `test_noteheads_stay_on_their_line`: for each `notehead-*` box, the step (line or space, counted from the bottom line) is the same before and after `handwrite`.
  - `test_same_seed_same_picture`: two calls with `np.random.default_rng(3)` give identical pictures.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement.**
  - `measure_style` reads `find_staves`' grid: unit from the line spacing, wobble as the standard deviation of the middle line around its straight fit, slope from that fit, and pen as `_pen_width`. Spacing jitter is the spread of the gaps over the median, and top drift is the top gap's change from left to right. Notehead size is the median width of filled blobs over a unit high, divided by unit.
  - `handwrite`, in this order:
    1. Scale the crop so its line spacing becomes `style.unit`.
    2. Erase the printed staff lines: a horizontal opening finds them, and they are subtracted where no symbol overlaps.
    3. Draw five hand lines in the style, at the printed lines' places (the line drawing from plan 1's helper moves into `hand.py`, and the test helper imports it).
    4. Move the symbol layer with a vertical displacement field equal to the drawn lines' offset from straight (`cv2.remap`), so every symbol keeps its place on its line.
    5. Grow or shrink the strokes to `style.pen` with dilation or erosion.
    6. Scale noteheads to `notehead_scale` around their centres.
- [ ] **Step 4: Run them.** Expected: 4 passed, and ruff, black and mypy clean.
- [ ] **Step 5: Commit** (after Bajun says to): "Redraw printed staves as hand-drawn ones in a measured hand".

### Task 4: Real handwritten symbols from MUSCIMA++

**Files:**
- Create (homr): `training/handwritten/muscima.py`
- Test (homr): `tests/test_handwritten_muscima.py`

**Interfaces:**
- Produces:
  - `SymbolBank.load(folder: str) -> SymbolBank` and `SymbolBank.build(muscima_dir: str, folder: str) -> None`, writing crops as `<class>/<writer>-<n>.png`;
  - `swap_symbols(page: NDArray, symbols: list[tuple[str, box]], bank: SymbolBank, rng, share: float) -> NDArray`, which replaces about `share` of the symbols with a bank crop of the same class.
  - The classes follow task 2's names. The MUSCIMA++ names map onto them:

    | MUSCIMA++ | Task 2 class |
    |---|---|
    | `noteheadFull` | `notehead-full` |
    | `noteheadHalf` | `notehead-half` |
    | `noteheadWhole` | `notehead-whole` |
    | `restQuarter` | `rest-4` |
    | `restHalf` | `rest-2` |
    | `restWhole` | `rest-1` |
    | `rest8th` | `rest-8` |
    | `rest16th` | `rest-16` |
    | `gClef` | `clef-G` |
    | `fClef` | `clef-F` |
    | `cClef` | `clef-C` |

    Any other class is never swapped.

- [ ] **Step 1: Write the failing tests**, with a bank of one drawn crop per class made in the test:
  - `test_swaps_keep_the_symbol_class`: with `share=1.0`, every pasted crop comes from the box's own class folder (record the source by giving each class a unique crop size).
  - `test_unknown_classes_are_left_alone`: a box of class `dynamics` leaves the page unchanged inside the box.
  - `test_crop_is_scaled_to_the_box`: the pasted ink's height is within 15 % of the box height, centred within 2 px.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement.**
  - `build` reads MUSCIMA++ v2.0 node files with `mung` (`read_nodes_from_file`). The data comes from the `v2.0` release of `github.com/OMR-Research/muscima-pp`, with the CVC-MUSCIMA staff-removed images it annotates.
  - It cuts each node's mask from its image and saves it under its mapped class.
  - `swap_symbols` erases the box (white) and pastes the crop scaled to the box height.
- [ ] **Step 4: Run them.** Expected: 3 passed. Add `mung` to the `dev` group.
- [ ] **Step 5: Commit** (after Bajun says to): "Swap rendered symbols for real handwritten ones from MUSCIMA++".

### Task 5: Build the synthetic handwritten set

**Files:**
- Create (homr): `training/handwritten/build_set.py`
- Test (homr): `tests/test_handwritten_build_set.py`

**Interfaces:**
- Consumes:
  - task 2's `split_into_staffs(..., font="Petaluma")` and crop info with `symbols`;
  - task 3's `HandStyle.load`, `vary` and `handwrite`;
  - task 4's `SymbolBank` and `swap_symbols`;
  - plan 1's `find_staves`;
  - homr's `prepare_staff_image` (`homr/staff_parsing.py`).
- Produces: `python -m training.handwritten.build_set --style STYLE.json --out DIR [--muscima BANK] [--works N] [--seed S]`. It writes:
  - `DIR/strips/<work>-<staff>-<k>.png`: the dewarped strip, with no crop info, so the loader doesn't crop again;
  - `DIR/strips/<…>.tokens`, in the same token format as `split_into_staffs`;
  - `DIR/index.txt`, one `image,tokens` line a sample, in the form `load_training_index` reads;
  - `DIR/summary.json`: `{"works", "staves", "samples", "skipped": {"not_found": n, "two_found": n, "render": n}}`.
  - Sources are the music21 corpus works (`corpus.search` over the local corpus), written to MusicXML first. Each staff is drawn twice with different `vary` draws. A share of 0.5 of each picture's symbols is swapped when a bank is given.

- [ ] **Step 1: Write the failing tests:**
  - `test_builds_index_of_strips_and_tokens`: `--works 2 --seed 1` on a fixed style gives `index.txt` lines whose two files exist, and `summary.json` samples equal to the number of lines.
  - `test_tokens_match_the_rendered_staff`: a sample's tokens equal the tokens `split_into_staffs` gave for that staff.
  - `test_unfound_staves_are_skipped_and_counted`: with `find_staves` patched to return `[]` for one picture, that sample is missing from `index.txt` and `skipped.not_found` is 1.
  - `test_strip_is_what_the_reader_sees`: a written strip equals `prepare_staff_image` applied to the found staff of the same picture.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement.** Work out the strip step from how `read_systems` calls `prepare_staff_image` (same arguments, `page_to_input_image` the identity).
- [ ] **Step 4: Run them.** Expected: 4 passed. Then on the ROG:
  1. `measure_style` on each of Bajun's two sketches. Take their mean, and save it to `~/handwritten/data/style.json` (numbers only).
  2. Build `~/handwritten/muscima/bank`.
  3. Build `~/handwritten/data/h-1` from all usable corpus works.
  4. Record `summary.json` in the ledger. If fewer than 80 % of staves give a sample, open `skipped` and fix the cause before task 6.
- [ ] **Step 5: Commit** (after Bajun says to): "Build a synthetic handwritten set from public-domain scores".

### Task 6: Fine-tune and export a named reader

**Files:**
- Create (homr): `training/handwritten/train.py`, `training/handwritten/export.py`
- Test (homr): `tests/test_handwritten_train.py`

**Interfaces:**
- Consumes: task 1's `precision_flags` and the probe's batch; task 5's `index.txt`; homr's `load_model`, `load_dataset`, `HomrTrainer`, `collate_trimmed` and `tromr_to_onnx` steps (`training/onnx/main.py`).
- Produces: `python -m training.handwritten.train --index INDEX --name NAME [--hours 3] [--batch B] [--epochs 15]`. It writes `~/handwritten/readers/NAME/`:
  - `encoder.onnx` and `decoder.onnx` (fp32, as the CPU and CUDA paths load);
  - `reader.json`: `{"name", "base": "617-b37c78a…", "homr": <git short hash>, "index": <sha256 of index.txt>, "samples": n, "hours": h, "eval_accuracy": a, "license": "CC BY-NC-SA 4.0 (MUSCIMA++)" or "public domain sources", "date"}`.
  - Training logs go to `~/handwritten/runs/NAME/`.

- [ ] **Step 1: Write the failing tests:**
  - `test_refuses_without_enough_free_gpu_memory`: with the free-memory reader patched to 5.0 GB, `main()` exits 2 with "Not enough free GPU memory: 5.0 GB, needs 6 GB", and the model is never loaded.
  - `test_refuses_an_existing_reader`: an existing `readers/NAME/` makes `main()` exit 2 with "Reader NAME exists", and nothing is overwritten.
  - `test_time_cap_stops_and_keeps_the_best`: `TimeCapCallback(hours=0)` sets `control.should_training_stop` and `control.should_save` at the next step end, and `load_best_model_at_end` stays on.
  - `test_reader_json_is_complete`: `write_reader_json` writes every field listed above.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement**, starting from `train_transformer(fine_tune=True)`, with these changes:
  - Load checkpoint 617. Unfreeze the encoder (`unfreeze_backbone` and the encoder's parameters), keep the decoder frozen except `unfreeze_lift_decoder`. Handwriting changes what the strips look like, not the music's grammar.
  - Learning rate 1e-5, the probe's batch with `gradient_accumulation_steps` making an effective batch of 32, and `precision_flags`.
  - `dataloader_num_workers=4`, validation split 0.1, early stopping patience 3, and `TimeCapCallback(hours)`.
  - Free GPU memory is read from `torch.cuda.mem_get_info()` before anything is loaded.
  - `export.py` turns the best `.pth` into the two ONNX files with homr's `convert_encoder`/`convert_decoder` and `simplify` steps, writing to the reader folder instead of `Config` paths.
- [ ] **Step 4: Run them.** Expected: 4 passed, and the fork suite green.
- [ ] **Step 5: Commit** (after Bajun says to): "Fine-tune the staff reader on handwriting and export it as a named reader".

### Task 7: Read with a chosen reader

**Files:**
- Modify (homr): `homr/handwritten/__main__.py`, `homr/handwritten/read.py`
- Test (homr): `tests/test_handwritten_read.py`

**Interfaces:**
- Produces:
  - `python -m homr.handwritten <image> [--staves-only] [--reader DIR]`. Without `--reader` it uses the stock 617 models as today.
  - `<stem>.staves.json` gains `"reader": <reader.json name, or "stock-617">`.
  - `read_handwritten(image_path, config, reader_dir: str | None = None)` sets the transformer `Config`'s encoder and decoder paths from `reader_dir`.

- [ ] **Step 1: Write the failing tests:**
  - `test_missing_reader_is_a_clear_error`: `--reader /nonexistent`, and a folder holding only `encoder.onnx`, each exit 2 with "No reader at <dir>".
  - `test_reader_name_is_reported`: `--staves-only --reader DIR` (a folder with two empty ONNX files and a `reader.json` named `h-test`) writes `"reader": "h-test"`.
  - `test_stock_reader_is_reported`: `--staves-only` alone writes `"reader": "stock-617"`.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement.** The CLI checks the folder before anything else and does not download weights when `--reader` is given.
- [ ] **Step 4: Run them.** Expected: 6 tests in `test_handwritten_read.py`, 5 passed and the drawn-scale test passed or skipped (it is skipped when the weights are not on the machine).
- [ ] **Step 5: Commit** (after Bajun says to): "Read handwriting with a chosen trained reader".

### Task 8: Measure H1 on the ROG in one command

**Files:**
- Create (sheet-piano): `bench/h1/rog_run.py`
- Modify (sheet-piano): `bench/r1/measure.py` (the report title, and date, homr and reader in the report)
- Test (sheet-piano): `tests/test_bench_h1_rog.py`

**Interfaces:**
- Consumes: task 7's CLI; `measure.score(run: Path, pages: Path) -> dict`.
- Produces: `python bench/h1/rog_run.py [--reader NAME] [--host rog-ai]`. It:
  - copies `bench/h1/pages/*/page.*` to `~/h1-run/` on the host;
  - runs `python -m homr.handwritten` there, with the worker venv's Python and `LD_LIBRARY_PATH`, `PYTHONPATH=~/handwritten/homr`, and `--reader ~/handwritten/readers/NAME` when one is given;
  - copies the outputs back to `bench/h1/runs/<stamp>-handwritten-homr-<hash>-<reader>/` with `timings.json`;
  - scores the run.
  - `score` writes `report.json` and `report.md` with `date`, `homr` and `reader` filled in. The title is "H1 measure" for H1 and "R2 measure" for R1.
  - The remote calls go through `run_remote(host: str, command: str) -> subprocess.CompletedProcess` and `copy(src: str, dst: str) -> None`, so tests can replace them.

- [ ] **Step 1: Write the failing tests:**
  - `test_runs_every_page_and_scores`: with `run_remote` and `copy` faked (the fake writes a `.musicxml` and a `.staves.json` for each page), a two-page H1 gives a run folder named `…-handwritten-homr-ed573bc-h-1`, and a report whose `reader` is `h-1`.
  - `test_report_header_names_set_date_homr_reader`: the first line of `report.md` is `# H1 measure, <date>, homr <hash>, reader <name>`.
  - `test_a_failed_page_is_reported_not_fatal`: a page whose remote run exits 1 gets `"error"` in `timings.json`, and the other page is still scored.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them**, then `uv run pytest -q` and `../homr/.venv/bin/python -m pytest tests/test_bench_measure.py tests/test_bench_h1_rog.py`. Expected: all pass. Then rerun the baseline with `rog_run.py` (stock reader). It must match plan 1's numbers: 2 of 2 staves, 6.5 wrong or missed a page, NED 75.7 %.
- [ ] **Step 5: Commit** (after Bajun says to): "Measure H1 on the ROG in one command, with the reader named in the report".

### Task 9: Freeze H1, train the first reader, and decide

**Files:**
- Modify (vault): `01-Projects/Sheet Piano/Own learning model - Plan.md`, `sprint-log.md`, today's day note
- Ledger only otherwise (the data and readers stay on the ROG)

- [ ] **Step 1: Gate, and stop to ask Bajun if it isn't met.**
  - Bajun has confirmed the two sketch answers and added the H1 pages planned in the design: 10 to 20, about half Freeform (single fragments and boards) and half phone photos of paper with hand-drawn lines.
  - `h1.py check` passes, then `h1.py freeze`.
  - Rerun the stock baseline on the frozen H1 with `rog_run.py`. This is the number to beat.
- [ ] **Step 2: Build the set and train on the ROG**, with `nvidia-smi` showing the worker idle:
  - `build_set` to `~/handwritten/data/h-1`;
  - `train --index …/h-1/index.txt --name h-1 --hours 3` with the batch from task 1.
  - Record `reader.json` in the ledger.
- [ ] **Step 3: Measure** with `rog_run.py --reader h-1`. Compare with the frozen baseline using the Global Constraints' "better" rule.
- [ ] **Step 4: Record the result in the vault** as a table under "H1 baseline, untrained reader": reader, homr, samples, hours, staves found, wrong or missed a page, NED. Add a line on whether `h-1` is kept as the current handwriting reader (written to `~/handwritten/readers/current` as a symlink only if it's better), and on what the mistakes look like (pitch, rhythm or missing notes), which steers plan 3.
- [ ] **Step 5: Report to Bajun.** Plan 3 (the app's "Handwritten" route, marked guesses, stemless noteheads flagged and checked against the time signature) is written from what the numbers show.

## Where the rest of the design's step 3 goes

- **Photo-like wear** (the design's "reusing homr's degradations"): the training data loader already applies `distort_image` to every sample, so the strips from task 5 get it during training without extra work.
- **Confidence per token, and flagging stemless noteheads** against the time signature: plan 3. Both show up in the editor, and the app route comes with them.
- **Learning from corrections and the night job:** plan 4.

## Left to the builder

- Which homr dewarping arguments give the closest strips (task 5 pins them by test, against `read_systems`).
- The exact erase and redraw details in `handwrite`, as long as task 3's tests hold.
- How many corpus works are usable: some will fail Verovio's bar or staff count checks, as with PDMX.
