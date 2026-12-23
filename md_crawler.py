#!/usr/bin/env python3
"""Audit MangaDex chapters and download cover + pages with pt-br -> en fallback."""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlparse
import requests
from tqdm import tqdm

API_BASE = "https://api.mangadex.org"
DEFAULT_HEADERS = {
    "User-Agent": "mangadex-crawler-cli/0.4 (personal/educational use)",
}
UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def sanitize_filename(name: str) -> str:
    """Remove characters that are invalid in folder/file names across OSes."""
    cleaned = re.sub(r'[<>:"/\\|?*]+', "", name).strip()
    return cleaned or "untitled"


def extract_manga_id_from_url(url: str) -> str:
    """Extract the MangaDex manga UUID from a title URL."""
    parsed = urlparse(url.strip())
    match = UUID_RE.search(parsed.path) or UUID_RE.search(url)
    if not match:
        raise ValueError(f"Could not extract a valid MangaDex manga ID from URL: {url}")
    return match.group(0).lower()


def format_chapter_prefix(ch: str) -> str:
    """Normalize chapter numbers for clean sorting inside a volume folder."""
    try:
        num = float(ch)
        if num.is_integer():
            return f"ch{int(num):03d}"
        return f"ch{num:06.2f}".replace(".", "_")
    except ValueError:
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", ch).strip("_") or "misc"
        return f"ch_{safe}"


def get_json(url: str, params: list[tuple[str, str | int]] | dict | None = None) -> dict:
    resp = requests.get(url, params=params, headers=DEFAULT_HEADERS, timeout=30)
    resp.raise_for_status()
    return resp.json()


def search_manga_by_title(title: str, limit: int = 10) -> list[dict]:
    """Search MangaDex titles matching the given query string."""
    params: list[tuple[str, str | int]] = [
        ("title", title),
        ("limit", limit),
        ("includes[]", "cover_art"),
        ("order[relevance]", "desc"),
    ]
    payload = get_json(f"{API_BASE}/manga", params=params)
    return payload.get("data", [])


def resolve_manga_id_from_title(title: str) -> str:
    """Prompt the user to select a manga UUID from search results."""
    results = search_manga_by_title(title)
    if not results:
        raise ValueError(f"No MangaDex titles found for: {title!r}")

    print(f"Search results for {title!r}:")
    for idx, item in enumerate(results, start=1):
        attrs = item.get("attributes", {})
        titles = attrs.get("title", {})
        name = (
            titles.get("en")
            or titles.get("ja-ro")
            or next(iter(titles.values()), "Untitled")
        )
        year = attrs.get("year") or "?"
        print(f"  [{idx}] {name} ({year}) - {item['id']}")

    raw = input("Select a result number (or Enter for 1): ").strip()
    if not raw:
        return results[0]["id"]
    try:
        choice = int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid selection: {raw!r}") from exc
    if not (1 <= choice <= len(results)):
        raise ValueError(f"Selection out of range: {choice}")
    return results[choice - 1]["id"]


def fetch_manga_metadata(manga_id: str) -> tuple[str, str | None]:
    """Return (manga_title, cover_url_512)."""
    payload = get_json(f"{API_BASE}/manga/{manga_id}", params={"includes[]": "cover_art"})
    data = payload.get("data", {})
    attrs = data.get("attributes", {})
    titles = attrs.get("title", {})

    title = (
        titles.get("en")
        or titles.get("ja-ro")
        or titles.get("ja")
        or next(iter(titles.values()), None)
        or manga_id
    )

    cover_filename: str | None = None
    for rel in data.get("relationships", []):
        if rel.get("type") == "cover_art":
            cover_filename = rel.get("attributes", {}).get("fileName")
            break

    cover_url = (
        f"https://uploads.mangadex.org/covers/{manga_id}/{cover_filename}.512.jpg"
        if cover_filename
        else None
    )
    return title, cover_url


def fetch_all_feed(
    manga_id: str,
    translated_languages: list[str] | None = None,
    limit: int = 500,
    delay_seconds: float = 0.25,
) -> list[dict]:
    """Fetch all feed entries for a manga using offset pagination."""
    url = f"{API_BASE}/manga/{manga_id}/feed"
    items: list[dict] = []
    offset = 0

    while True:
        params: list[tuple[str, str | int]] = [
            ("limit", limit),
            ("offset", offset),
            ("order[volume]", "asc"),
            ("order[chapter]", "asc"),
            ("order[createdAt]", "asc"),
        ]
        if translated_languages:
            for lang in translated_languages:
                params.append(("translatedLanguage[]", lang))

        payload = get_json(url, params=params)
        batch = payload.get("data", [])
        if not batch:
            break

        items.extend(batch)
        offset += len(batch)
        if offset >= payload.get("total", 0):
            break

        time.sleep(delay_seconds)

    return items


def parse_chapter_num(ch: str | None) -> float | None:
    if not ch:
        return None
    try:
        return float(ch)
    except ValueError:
        return None


def chapter_sort_key(ch: str) -> tuple[int, float, str]:
    num = parse_chapter_num(ch)
    if num is None:
        return (1, 0.0, ch)
    return (0, num, ch)


def volume_sort_key(vol: str) -> tuple[int, float, str]:
    if vol == "None":
        return (2, 0.0, vol)
    try:
        return (0, float(vol), vol)
    except ValueError:
        return (1, 0.0, vol)


def select_chapters_with_fallback(
    items: list[dict],
    primary_lang: str = "pt-br",
    fallback_lang: str = "en",
) -> dict[tuple[str, str], dict]:
    """Pick 1st available scanlation per (volume, chapter), preferring primary_lang."""
    grouped: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)

    for item in items:
        attr = item.get("attributes", {})
        lang = attr.get("translatedLanguage")
        if lang not in {primary_lang, fallback_lang}:
            continue
        vol = attr.get("volume") or "None"
        ch = attr.get("chapter") or "oneshot"
        key = (vol, ch)
        grouped[key].setdefault(lang, item)

    selected: dict[tuple[str, str], dict] = {}
    for key, by_lang in grouped.items():
        if primary_lang in by_lang:
            selected[key] = by_lang[primary_lang]
        elif fallback_lang in by_lang:
            selected[key] = by_lang[fallback_lang]

    return selected


def download_file(url: str, dest_path: Path) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, headers=DEFAULT_HEADERS, stream=True, timeout=60) as resp:
        resp.raise_for_status()
        with dest_path.open("wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)


def download_chapter_pages_into_volume(
    chapter_id: str,
    chapter_prefix: str,
    vol_dir: Path,
    progress: tqdm,
    delay_seconds: float = 0.15,
) -> int:
    """Download all pages for a chapter directly into the volume folder."""
    server_info = get_json(f"{API_BASE}/at-home/server/{chapter_id}")
    base_url = server_info["baseUrl"]
    chapter_data = server_info["chapter"]
    chapter_hash = chapter_data["hash"]
    filenames = chapter_data.get("data", [])

    vol_dir.mkdir(parents=True, exist_ok=True)
    for idx, filename in enumerate(filenames, start=1):
        ext = Path(filename).suffix or ".jpg"
        page_url = f"{base_url}/data/{chapter_hash}/{filename}"
        out_file = vol_dir / f"{chapter_prefix}_{idx:03d}{ext}"
        if not out_file.exists():
            download_file(page_url, out_file)
            time.sleep(delay_seconds)
        progress.update(1)

    return len(filenames)


def run_cli(manga_id: str, volumes_filter: list[str] | None = None) -> int:
    manga_title, cover_url = fetch_manga_metadata(manga_id)
    all_items = fetch_all_feed(manga_id)
    candidate_items = fetch_all_feed(manga_id, translated_languages=["pt-br", "en"])

    all_chapters: set[str] = set()
    all_volumes: set[str] = set()
    for item in all_items:
        attr = item.get("attributes", {})
        if attr.get("volume"):
            all_volumes.add(attr["volume"])
        if attr.get("chapter"):
            all_chapters.add(attr["chapter"])

    selected_chapters = select_chapters_with_fallback(
        candidate_items,
        primary_lang="pt-br",
        fallback_lang="en",
    )

    ptbr_chapters = {
        ch
        for item in candidate_items
        if item.get("attributes", {}).get("translatedLanguage") == "pt-br"
        and (ch := item.get("attributes", {}).get("chapter"))
    }
    missing_ptbr = sorted(all_chapters - ptbr_chapters, key=chapter_sort_key)

    print(f"Manga: {manga_title}")
    print(f"Manga ID: {manga_id}")
    print(f"Distinct volumes (all languages): {len(all_volumes)}")
    print(f"Distinct chapters (all languages): {len(all_chapters)}")
    print(f"Chapters available in pt-br: {len(ptbr_chapters)}")
    if missing_ptbr:
        print("Missing pt-br chapters (fallback to en where available): " + ", ".join(missing_ptbr))
    else:
        print("No pt-br chapters missing relative to other languages.")

    by_volume: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for (vol, ch), item in selected_chapters.items():
        by_volume[vol].append((ch, item))

    requested_vols = set(volumes_filter) if volumes_filter else set(by_volume.keys())
    target_volumes = sorted(
        [v for v in requested_vols if v in by_volume],
        key=volume_sort_key,
    )

    if not target_volumes:
        print("No matching chapters found for the requested volume(s).")
        return 0

    vol_label = ", ".join(target_volumes)
    answer = input(f"\nProceed to download cover and volume(s) [{vol_label}]? [y/N]: ").strip().lower()
    if answer not in {"y", "yes"}:
        print("Aborted.")
        return 0

    manga_dir = Path("Mangas") / sanitize_filename(manga_title)
    manga_dir.mkdir(parents=True, exist_ok=True)

    if cover_url:
        cover_ext = Path(cover_url.split("?")[0]).suffix or ".jpg"
        cover_path = manga_dir / f"cover{cover_ext}"
        if not cover_path.exists():
            download_file(cover_url, cover_path)

    chapter_manifests: list[tuple[str, str, dict, int]] = []
    total_pages = 0
    for vol in target_volumes:
        chapters = sorted(by_volume[vol], key=lambda pair: chapter_sort_key(pair[0]))
        for ch, item in chapters:
            page_count = int(item.get("attributes", {}).get("pages") or 0)
            chapter_manifests.append((vol, ch, item, page_count))
            total_pages += page_count

    with tqdm(total=total_pages or None, desc="Downloading pages", unit="page") as progress:
        for vol, ch, item, declared_pages in chapter_manifests:
            vol_dir = manga_dir / vol
            ch_prefix = format_chapter_prefix(ch)
            lang = item.get("attributes", {}).get("translatedLanguage", "?")
            progress.set_postfix_str(f"Vol {vol} Ch {ch} ({lang})")
            actual_pages = download_chapter_pages_into_volume(
                chapter_id=item["id"],
                chapter_prefix=ch_prefix,
                vol_dir=vol_dir,
                progress=progress,
            )
            if total_pages and actual_pages != declared_pages:
                progress.total = (progress.total or 0) + (actual_pages - declared_pages)
                progress.refresh()

    print("Done.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="md-crawler",
        description="Audit MangaDex chapters and download cover + volume pages.",
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument(
        "--url",
        help="MangaDex title URL (e.g. https://mangadex.org/title/<uuid>/...)",
    )
    source_group.add_argument(
        "--title",
        help="Manga title to search on MangaDex before auditing",
    )
    parser.add_argument(
        "--volume",
        nargs="+",
        metavar="VOL",
        help="Optional volume number(s) to download (default: all available volumes)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.url:
            manga_id = extract_manga_id_from_url(args.url)
        else:
            manga_id = resolve_manga_id_from_title(args.title)
        return run_cli(manga_id, volumes_filter=args.volume)
    except ValueError as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 1
    except requests.HTTPError as exc:
        print(f"HTTP error: {exc}", file=sys.stderr)
        return 1
    except requests.RequestException as exc:
        print(f"Network error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
