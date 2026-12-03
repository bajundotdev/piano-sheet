# Handwritten reader: design

Date: 2026-12-04. Status: draft, waiting for Bajun's approval. Bajun's answers to the review are in "What the pages look like" below.

## Intent

Bajun writes music by hand: sketches in iPad Freeform shared as images, and handwritten manuscripts photographed with a phone. Piano Sheet should turn such a picture into a score that plays, on the ROG's own GPU, and get better at reading Bajun's hand each time a reading is corrected in the editor.

Today both test sketches fail at the first step. homr reports "Found 0 staffs" because it looks for straight, evenly spaced printed staff lines; hand-drawn lines are wavy, sloped and unevenly spaced. Printed pages, even cropped ones, keep working.

## What the pages look like (Bajun, 2026-12-04)

- Paper manuscripts have hand-drawn staff lines, not printed staff paper.
- Freeform exports are sometimes one fragment of music, sometimes a board with several fragments.
- There is no backlog of handwritten pages yet: the two sketches were samples to try the camera scan.
- A notehead without a stem is a slip, not shorthand. The reader flags it for correction and checks it against the time signature.
- When the written music has a mistake, it is corrected first: the reader reads what is written, flags what doesn't fit, and the corrected score is what counts as right (in H1 and in training).

## Goals

- A picture of handwritten music (Freeform export, PNG/JPG/PDF, or a camera photo) becomes a playable, editable score in the app.
- It runs on the ROG (RTX 2070, 8 GB); no cloud service.
- It learns from corrections: a handwritten page corrected in the editor becomes training data, and the reader is retrained while the ROG is idle.
- Every version of the reader is measured on a fixed set of Bajun's handwritten pages, so learning is visible as numbers, not a feeling.
- Mistakes on the page are flagged, not hidden: a notehead without a stem, a bar whose notes don't add up to the time signature, and low-confidence symbols are shown in the editor for correction, with a suggested fix where the time signature allows one.

## Non-goals (for now)

- Drawing directly in the app (pen strokes). Parked by Bajun on 2026-12-04.
- Reading other people's handwriting well. Bajun's hand first; others benefit only as far as the public data helps.
- Lyrics, chord symbols and dynamics in handwriting. Notes, rests, clefs, key and time signatures, accidentals, bar lines, ties and dots first.

## Anti-goals

- A reading that looks complete but is quietly wrong. Guesses (for example rhythm from a notehead without a stem) are marked so the editor can show them.
- A retrained reader that gets worse. A new model is only used if it beats the current one on the measuring set.
- Training on anything that isn't Bajun's own work or openly licensed data. Purchased scores and guests' uploads are never used.

## Constraints

- GPU: RTX 2070, 8 GB, shared with homr, RapidOCR and Qwen2.5-VL 3B. Training runs only when no scan has run for 30 minutes (the R2 night slot in the own-model plan).
- The repository is public. The handwritten measuring set, the training pairs and the trained weights stay out of git (as the R1 pages do), on the ROG and the Mac only.
- The public datasets CVC-MUSCIMA and MUSCIMA++ are licensed CC BY-NC-SA: fine for a personal, non-commercial app, and any weights trained on them carry the same terms.
- What exists to build on: homr's staff dewarping and its staff transformer (it reads one straightened staff into tokens); the R1/R2 measure (`bench/r1/measure.py`); the app keeps each scanned score's image, its first reading (`edits/original.musicxml`) and the corrected score; the printed-bar view already maps bars to regions of the scan.

## Approaches considered

- **A. Clean the page, then let homr read it.** Find the hand-drawn staves, straighten them, and hand them to homr. Quick, but homr's models have only seen printed shapes, so scribbled noteheads, missing stems and loose spacing still fail.
- **B. A separate handwriting reader on the ROG that learns from corrections.** Chosen by Bajun on 2026-12-04.
- **C. A local vision model writes ABC.** Quick to wire up, but such models misplace pitches, the 8 GB GPU limits the model size, and learning from corrections is slow and unpredictable.

**How B is built (my call, open to correction):** B reuses A's staff step as its first stage, then a staff reader that learns, instead of a detector that needs a box drawn around every symbol. The app's corrections give a whole corrected staff, not boxes, so a reader that maps a straightened staff image to a sequence of symbols can learn from every correction directly. That is the shape of homr's own staff transformer, so it starts from those weights and is fine-tuned on handwriting.

## Design

```mermaid
flowchart LR
    I["Picture<br/>Freeform export or photo"] --> P["Clean up<br/>crop, contrast, deskew"]
    P --> S["Find hand-drawn staves<br/>wavy lines grouped in fives"]
    S --> D["Straighten each staff<br/>into an even strip"]
    D --> R["Handwriting staff reader<br/>homr transformer, fine-tuned"]
    R --> X["MusicXML<br/>guesses marked"]
    X --> E["App: play, edit, correct"]
    E --> T["Training pair<br/>staff strips + corrected staff"]
    T --> N["Night training on the ROG"]
    N --> M{"Beats the current reader<br/>on the H1 set?"}
    M -- yes --> R
    M -- no --> K["Keep the current reader<br/>log the result"]
```

### 1. Measuring set H1 (first, before any model work)

- 10 to 20 of Bajun's own pages, drawn for the purpose since no backlog exists: about half Freeform exports (single fragments and boards with several), half phone photos of paper with hand-drawn lines, with a mix of single staves and two-staff piano. It may start with fewer pages and grow, but it is frozen before the first trained reader is measured.
- The right answer for each is what Bajun meant, made once in the editor and frozen with a manifest, as R1 was. Each page also records the mistakes it contains as written (for example a missing stem), so the flags can be measured too.
- `measure.py` takes a set name (`r1` or `h1`) and reports wrong or missed notes a page, OMR-NED and bars that don't add up, kept per reader version.

### 2. Finding and straightening hand-drawn staves

- On a Freeform board, first find each block of music (a group of staves, apart from text and drawings) and read the blocks top to bottom, left to right; each block becomes a section of the score, in order.

- Find long, roughly horizontal strokes that may wave and slope, and group them into staves of five by their spacing, allowing it to vary along the line.
- Fit a smooth curve to each line, then straighten the staff into an even strip so each line lies at a fixed height. Reuse homr's dewarping where it fits.
- Measured alone first: the share of H1 staves found and straightened, before any reading.

### 3. The staff reader

- Starts from homr's staff transformer weights.
- First fine-tuned on synthetic handwriting: existing public-domain scores rendered with the handwritten-style Petaluma font, plus MUSCIMA++ symbols composited onto staves, with wavy lines, uneven spacing, pen-width changes and photo-like degradations (reusing homr's degradations).
- Then fine-tuned on Bajun's corrected pages as they come in. With no backlog, the synthetic data carries most of the learning at first, so it is made to look like Bajun's hand: Bajun's two sample sketches set the line wobble, spacing and pen width to imitate.
- A notehead without a stem is flagged as a mistake. The suggested rhythm is the one that makes its bar add up to the time signature; if none does, a quarter, flagged.

### 4. Learning from corrections

- A reading with flags is not used for training until it has been corrected and saved. When a score read by the handwriting reader is corrected and saved, its staff strips and corrected staff tokens become a training pair, kept on the ROG. Only the admin's own scores are used; there is a per-score switch to leave one out.
- Night job on the ROG: if there are new pairs and no scan in 30 minutes, fine-tune, measure on H1, and switch to the new weights only if H1 improves. Every run is logged with its numbers.
- H1 pages are never used for training.

### 5. In the app

- Upload offers "Handwritten"; when homr finds no staff, the app offers to read the page as handwriting instead of failing.
- The worker gets a second endpoint next to `/v1/omr`; the app's scan flow, progress strip and editor stay the same.
- The reading report says which reader and which version read the page.

## Order of work

1. H1 set and `measure.py --set h1` (baseline: homr fails on everything).
2. Staff finding and straightening, measured on its own.
3. Synthetic data and the first fine-tuned reader; measure.
4. App route ("Handwritten", fallback) and marked guesses in the editor.
5. Training pairs from corrections and the night training job.

## Calls made in the design (Bajun to check)

- **The two failing sketches** (Freeform exports, 2026-12-04) are the first H1 candidates. They show hand-drawn staff lines, one staff per image, and filled noteheads without stems. They are kept outside git with the H1 set.
- **GPU time at night:** the training job runs only while the worker is idle. It may unload Qwen2.5-VL and homr from the GPU to make room, and it stops and gives the GPU back the moment a scan arrives; the scan then loads its models again (a slower first scan). A run is capped at 3 hours a night. Training speed on the 2070 is measured in step 3 before the loop is built.
- **One reader or two:** the handwriting reader stays a separate model, gated on H1 only. Merging it with the printed-reader work (R3 to R5) is a later decision; it would then also have to hold its R1 numbers.
- **Guesses:** a note is marked as a guess when the reader's own confidence for that token is low, so the reader reports a confidence per token; the stemless-quarter default is one such case.

## Left to the builder

- Exact thresholds for grouping lines into staves, and the curve fitting.
- Training settings that fit 8 GB (batch size, mixed precision, which layers to unfreeze).
- How synthetic pages are mixed with Bajun's pages in training.
- Where on the ROG the pairs, weights and run logs are kept, as long as it's outside git.

## Open for Bajun

- What counts as good enough to call it working (for example a number of wrong notes a page on Freeform sketches).
- Drawing the H1 pages; the answers are made together in the editor.
