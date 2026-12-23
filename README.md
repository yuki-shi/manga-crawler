# MangaDex CLI Crawler

A Python CLI tool that audits chapter availability on MangaDex, checks for missing `pt-br` chapters (with automatic fallback to `en`), and downloads the cover image and chapter pages organized by volume.

## Installation

```bash
pip install -r requirements.txt
```

## Usage

Provide either a MangaDex title URL via `--url` or a search query via `--title`:

```bash
# Using a MangaDex title URL (single volume test)
python md_crawler.py --url "https://mangadex.org/title/1044287a-73df-48d0-b0b2-5327f32dd651/jojo-no-kimyou-na-bouken-part-7-steel-ball-run-color-ban" --volume 1

# Searching by manga title (interactive selection)
python md_crawler.py --title "Steel Ball Run" --volume 1

# Download multiple volumes
python md_crawler.py --url "https://mangadex.org/title/1044287a-73df-48d0-b0b2-5327f32dd651/jojo-no-kimyou-na-bouken-part-7-steel-ball-run-color-ban" --volume 1 2 3

# Download all available volumes
python md_crawler.py --title "Steel Ball Run"
```

### CLI Arguments

- `--url`: MangaDex title URL from which the manga UUID is extracted (mutually exclusive with `--title`).
- `--title`: Manga title query searched against the MangaDex API with an interactive selection prompt (mutually exclusive with `--url`).
- `--volume`: Optional space-separated list of volume numbers to download. Defaults to all available volumes.

## Behavior & Rules

- **Audit & confirmation:** Prints total distinct volumes, total distinct chapters, `pt-br` chapter count, and chapters missing `pt-br` relative to other languages, then prompts for confirmation before downloading.
- **Language fallback:** Prefers `pt-br` and falls back to `en` when a chapter lacks a `pt-br` release.
- **Scanlation selection:** When multiple scanlation groups exist for the same chapter/language, selects the first available release in API feed order.
- **Flat volume aggregation:** Chapters are not split into per-chapter subfolders; pages are saved directly inside each volume folder with chapter prefixes (`ch001_001.jpg`, etc.).
- **Progress tracking:** Displays a `tqdm` progress bar across all pages being downloaded.
- **Existing folders:** Reuses existing `Mangas/<Manga Title>/` and volume folders in place, skipping cover/page files that already exist.

## Output Folder Layout

```text
Mangas/
└── <Sanitized Manga Title>/
    ├── cover.jpg
    ├── 1/
    │   ├── ch001_001.jpg
    │   └── ...
    └── 2/
        └── ...
```
