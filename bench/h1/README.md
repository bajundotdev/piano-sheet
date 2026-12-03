# H1: handwritten pages

Bajun's own handwritten music with the right answers, to measure the handwriting reader, as R1 measures printed pages. Nothing here is used to train: a trained reader is only kept if it does better on H1, so H1 must stay unseen.

## The pages

Each folder in `pages/` holds `page.png` or `page.jpg` (the picture as shared), `answer.musicxml` and `source.json`:

| Field | Meaning |
|---|---|
| `kind` | `freeform` (one fragment drawn in iPad Freeform), `freeform-board` (a Freeform board with several fragments), `photo` (a phone photo of paper with hand-drawn staff lines) |
| `staves` | staves drawn on the page |
| `blocks` | separate blocks of music on the page (1 unless it's a board) |
| `mistakes` | what the page gets wrong as written, for example "notes without stems" |

The answer is what was meant: the page corrected. The mistakes are listed so the reader's flags can be measured too.

## Adding a page

1. Scan the picture in the app and correct it in the editor (or write the answer there), then download it as MusicXML.
2. `../homr/.venv/bin/python bench/h1/h1.py add <picture> <answer.musicxml> --kind freeform --staves 1 [--blocks 2] [--mistake "…"]`
3. `../homr/.venv/bin/python bench/h1/h1.py check` checks that every bar of every answer adds up.

`freeze` writes `MANIFEST.sha256` once the set is complete, before the first trained reader is measured; `add` refuses after that, and `check` also compares every file with the manifest.

## Kept out of git

`pages/` and `runs/` are Bajun's own drawings and stay on this Mac (the repository is public). `MANIFEST.sha256` goes in git once frozen.

## Measuring

`../homr/.venv/bin/python bench/r1/measure.py run --set h1 --reader handwritten` reads every page with the handwriting reader and reports staves found, wrong or missed notes and OMR-NED per page; see `bench/r1/README.md`.
