"""Download the inventory icon of every bankable item from runescape.wiki.

Usage:  pip install requests
        python item_icons.py            # picks up where a run was cut short

Writes data/cache/icons/*.png and data/cache/icons.json, which maps each icon file
to the IDs of the items that use it. web/build_icons.py turns both into the data
that the bank reader page needs.
"""
import argparse
import hashlib
import html
import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests

import bank_items

IMAGES = "https://runescape.wiki/images/"
# Finds a renamed file under its old name too, but is slower because the wiki does not cache it.
RENAMED = "https://runescape.wiki/w/Special:Redirect/file/"
FIELDS = ("page_name_sub", "item_id", "image")
PNG = b"\x89PNG"


def fetch_rows(fetcher, page_size=bank_items.PAGE_SIZE, overlap=bank_items.OVERLAP):
    select = ",".join(f"'{f}'" for f in FIELDS)
    rows, offset = [], 0
    while True:
        query = (f"bucket('infobox_item').select({select})"
                 f".orderBy('page_name_sub','asc').limit({page_size}).offset({offset}).run()")
        page = fetcher.get(bank_items.WIKI_API,
                           {"action": "bucket", "format": "json", "formatversion": "2", "query": query},
                           check=bank_items._check_bucket)["bucket"]
        rows += page
        if len(page) < page_size:
            return rows
        offset += page_size - overlap


def icons_of(rows, item_ids):
    """{icon file name: sorted item IDs}, for the given items only."""
    users = defaultdict(set)
    for row in rows:
        for item_id in bank_items.as_ids(row.get("item_id")):
            if item_id in item_ids:
                for image in row.get("image") or ():
                    users[html.unescape(image).removeprefix("File:")].add(item_id)
    return {name: sorted(ids) for name, ids in sorted(users.items())}


def icon_path(folder, name):
    """File names on the wiki differ by capital letters alone, which some disks ignore."""
    return Path(folder) / (hashlib.sha256(name.encode()).hexdigest()[:20] + ".png")


def download(name, path, session, attempts=6, sleep=time.sleep):
    """Save one icon. Returns None, or what went wrong."""
    url = IMAGES + quote(name.replace(" ", "_"), safe="")
    problem = None
    for attempt in range(attempts):
        try:
            r = session.get(url, headers=bank_items.HEADERS, timeout=60)
        except (requests.ConnectionError, requests.Timeout) as e:
            problem = str(e)
        else:
            if r.status_code == 200 and r.content.startswith(PNG):
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(r.content)
                tmp.replace(path)
                return None
            problem = f"HTTP {r.status_code}"
            if r.status_code == 404 and url.startswith(IMAGES):
                url = RENAMED + url.removeprefix(IMAGES)
                continue
            if r.status_code not in bank_items.RETRY_STATUSES:
                return problem
        if attempt + 1 < attempts:
            sleep(min(60, 2 ** (attempt + 1)))
    return problem


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data-dir", type=Path, default=Path(__file__).parent / "data")
    p.add_argument("--workers", type=int, default=6, help="downloads at the same time")
    args = p.parse_args()

    cache = args.data_dir / "cache"
    items = json.loads((args.data_dir / "items.json").read_text(encoding="utf-8"))
    icons = icons_of(fetch_rows(bank_items.Fetcher(cache)), {i["id"] for i in items})
    folder = cache / "icons"
    folder.mkdir(parents=True, exist_ok=True)
    todo = [n for n in icons if not icon_path(folder, n).exists()]
    print(f"{len(icons)} icons, {len(todo)} to download", flush=True)
    missing = {}
    with requests.Session() as session, ThreadPoolExecutor(args.workers) as pool:
        results = pool.map(lambda n: (n, download(n, icon_path(folder, n), session)), todo)
        for done, (name, problem) in enumerate(results, 1):
            if problem:
                missing[name] = problem
            if done % 1000 == 0:
                print(f"{done} of {len(todo)}", flush=True)
    bank_items.write_json(cache / "icons.json", icons)
    print(f"Saved {len(icons) - len(missing)} icons, {len(missing)} missing: {dict(list(missing.items())[:10])}")


if __name__ == "__main__":
    main()
