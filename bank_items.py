"""Build the list of bankable RuneScape 3 items, tradeable and untradeable.

Usage:  pip install requests
        python bank_items.py            # resumes from data/cache if a run was cut short
        python bank_items.py --refresh  # ignores the saved responses and downloads again

Writes data/items.json (the list) and data/items_summary.json (counts and gaps).
Source: the "infobox_item" bucket on runescape.wiki. The wiki marks an item
bankable = no when it cannot be banked and otherwise treats it as bankable, so an
unbankable item that no editor has marked will be in the list.
"""
import argparse
import hashlib
import html
import json
import os
import time
from collections import Counter
from pathlib import Path

import requests

WIKI_API = "https://runescape.wiki/api.php"
WIKI_GE_IDS = "https://runescape.wiki/w/Module:GEIDs/data.json"
GE_CATEGORY = "https://secure.runescape.com/m=itemdb_rs/api/catalogue/category.json"
GE_CATEGORIES = range(0, 51)  # the API answers 404 from 51
# The wiki blocks the default python-requests agent.
HEADERS = {"User-Agent": "BankSorter/1.0 (bankable item list builder)"}

FIELDS = ["page_name", "page_name_sub", "version_anchor", "item_name", "item_id",
          "tradeable", "bankable", "is_members_only", "stacks_in_bank",
          "json", "Category:Removed content", "Category:Discontinued content",
          "Category:Unobtainable items"]
PAGE_SIZE = 5000  # the wiki's maximum
# Consecutive pages overlap, so rows that tie in the sort order are not lost
# if the wiki returns them in a different order on each request.
OVERLAP = 100
# Wiki "restriction" values for items that cannot be in a bank today, although
# the wiki leaves them as bankable by default.
EXCLUDED_RESTRICTIONS = {"removed": "removed from the game",
                         "dungeoneering": "exists only inside Daemonheim"}
# Wiki categories with the same meaning. They cover a whole page, so an item the
# Grand Exchange still trades is kept. Discontinued items (partyhats, holiday
# rewards) stay: players can still own them.
EXCLUDED_CATEGORIES = {"Category:Removed content": "removed from the game",
                       "Category:Unobtainable items": "never obtainable by players"}
RETRY_STATUSES = {429, 500, 502, 503, 504}


class FetchError(RuntimeError):
    pass


def _write_text(path, text):
    """Write through a temporary file so an interrupted run leaves no half file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json(path, value, **kwargs):
    _write_text(path, json.dumps(value, ensure_ascii=False, **kwargs) + "\n")


def write_items(path, items):
    """A JSON list with one item per line, so changes between runs are readable."""
    lines = ",\n".join(json.dumps(i, ensure_ascii=False) for i in items)
    _write_text(path, f"[\n{lines}\n]\n")


class Fetcher:
    """GET JSON with a pause between requests, retries, and saved responses."""

    def __init__(self, cache_dir, session=None, pause=1.0, attempts=6,
                 refresh=False, sleep=time.sleep):
        self.cache_dir = Path(cache_dir)
        self.session = session or requests.Session()
        self.pause = pause
        self.attempts = attempts
        self.refresh = refresh
        self.sleep = sleep

    def get(self, url, params=None, check=None):
        key = json.dumps([url, params], sort_keys=True)
        path = self.cache_dir / (hashlib.sha256(key.encode()).hexdigest()[:20] + ".json")
        if path.exists() and not self.refresh:
            return json.loads(path.read_text(encoding="utf-8"))
        data = self._download(url, params, check)
        write_json(path, data)
        self.sleep(self.pause)
        return data

    def _download(self, url, params, check):
        problem = None
        for attempt in range(self.attempts):
            wait = min(60, 2 ** (attempt + 1))
            try:
                r = self.session.get(url, params=params, headers=HEADERS, timeout=60)
            except (requests.ConnectionError, requests.Timeout) as e:
                problem = str(e)
            else:
                if r.status_code in RETRY_STATUSES:
                    problem = f"HTTP {r.status_code}"
                    retry_after = r.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        wait = max(wait, int(retry_after))
                elif r.status_code != 200:
                    raise FetchError(f"{url}: HTTP {r.status_code}")
                else:
                    try:
                        data = r.json()
                    except ValueError:
                        # The Grand Exchange sends an empty 200 when it throttles.
                        problem = "response was not JSON"
                    else:
                        problem = check(data) if check else None
                        if problem is None:
                            return data
            if attempt + 1 < self.attempts:
                self.sleep(wait)
        raise FetchError(f"{url}: gave up after {self.attempts} attempts ({problem})")


def _check_bucket(data):
    if data.get("error"):
        return f"wiki query error: {data['error']}"
    if not isinstance(data.get("bucket"), list):
        return "no 'bucket' list in the response"
    return None


def fetch_wiki_rows(fetcher, page_size=PAGE_SIZE, overlap=OVERLAP):
    select = ",".join(f"'{f}'" for f in FIELDS)
    rows, seen, offset = [], set(), 0
    while True:
        query = (f"bucket('infobox_item').select({select})"
                 f".orderBy('page_name_sub','asc').limit({page_size}).offset({offset}).run()")
        page = fetcher.get(WIKI_API, {"action": "bucket", "format": "json",
                                      "formatversion": "2", "query": query},
                           check=_check_bucket)["bucket"]
        for row in page:
            key = json.dumps(row, sort_keys=True)
            if key not in seen:
                seen.add(key)
                rows.append(row)
        print(f"wiki: {len(rows)} item rows", flush=True)
        if len(page) < page_size:
            return rows
        offset += page_size - overlap


def as_bool(value):
    """True, False, or None when the wiki has no value."""
    if isinstance(value, str):
        return {"true": True, "yes": True, "1": True,
                "false": False, "no": False, "0": False}.get(value.strip().lower())
    return None if value is None else bool(value)


def as_ids(value):
    values = value if isinstance(value, list) else [value]
    ids = []
    for v in values:
        for part in str(v if v is not None else "").split(","):
            if part.strip().isdigit():
                ids.append(int(part))
    return ids


def row_details(row):
    """The row's 'json' field: raw infobox values, some with no column of their own."""
    raw = row.get("json")
    if not raw:
        return {}
    for text in (raw, html.unescape(raw)):
        try:
            value = json.loads(text)
        except ValueError:
            continue
        return value if isinstance(value, dict) else {}
    return {}


def build_items(rows, ge_ids=None):
    """Turn wiki rows into (items, gaps). One item per game ID.

    ge_ids maps names to IDs on the Grand Exchange. Everything there is tradeable
    and bankable, so it corrects the wiki rows and adds items that have no row.
    """
    ge_ids = ge_ids or {}
    on_ge = set(ge_ids.values())
    items, excluded = {}, Counter()
    no_id, unknown_trade, conflicts, corrected = [], [], [], []
    all_ids = set()
    for row in rows:
        details = row_details(row)
        page = row.get("page_name") or ""
        label = row.get("page_name_sub") or page
        restriction = details.get("restriction") or None
        ids = as_ids(row.get("item_id"))
        all_ids.update(ids)
        if as_bool(row.get("bankable")) is False:
            excluded["marked not bankable"] += 1
            continue
        if details.get("removal_date"):
            excluded["removed from the game"] += 1
            continue
        if restriction in EXCLUDED_RESTRICTIONS:
            excluded[EXCLUDED_RESTRICTIONS[restriction]] += 1
            continue
        category = next((c for c in EXCLUDED_CATEGORIES if as_bool(row.get(c))), None)
        if category and not on_ge.intersection(ids):
            excluded[EXCLUDED_CATEGORIES[category]] += 1
            continue
        if not ids:
            no_id.append(label)
            continue
        # The value is a wiki link: [[restricted trade items|restricted]]
        restricted = "restricted" in str(details.get("tradeable", "")).lower()
        tradeable = False if restricted else as_bool(row.get("tradeable"))
        if tradeable is not True and on_ge.intersection(ids):
            tradeable, restricted = True, False
            corrected.append(label)
        if tradeable is None:
            unknown_trade.append(label)
        for item_id in ids:
            item = {
                "id": item_id,
                "name": html.unescape(row.get("item_name") or page),
                "tradeable": tradeable,
                "restricted_trade": restricted,
                "restriction": restriction,
                "discontinued": as_bool(row.get("Category:Discontinued content")) is True,
                "members": as_bool(row.get("is_members_only")),
                "stacks_in_bank": as_bool(row.get("stacks_in_bank")) is not False,
                "wiki_page": page,
                "wiki_version": row.get("version_anchor") or None,
            }
            first = items.setdefault(item_id, item)
            if first is not item and first["tradeable"] != tradeable:
                conflicts.append(item_id)
    added = {n: i for n, i in sorted(ge_ids.items()) if i not in all_ids}
    for name, item_id in added.items():
        items[item_id] = {"id": item_id, "name": name, "tradeable": True,
                          "restricted_trade": False, "restriction": None, "discontinued": None,
                          "members": None,
                          "stacks_in_bank": None, "wiki_page": None, "wiki_version": None}
    gaps = {
        "excluded_rows": dict(excluded),
        "bankable_rows_without_id": sorted(set(no_id)),
        "tradeable_unknown": sorted(set(unknown_trade)),
        "ids_with_conflicting_tradeable": sorted(set(conflicts)),
        "added_from_grand_exchange_without_wiki_row": added,
        "set_tradeable_because_on_grand_exchange": sorted(set(corrected)),
        "grand_exchange_ids_excluded": {
            n: i for n, i in sorted(ge_ids.items()) if i not in items},
    }
    return [items[i] for i in sorted(items)], gaps


def ge_ids_from_wiki(fetcher):
    data = fetcher.get(WIKI_GE_IDS, {"action": "raw"})
    return {name: int(i) for name, i in data.items()
            if not name.startswith("%") and str(i).isdigit()}


def official_ge_total(fetcher):
    """Number of items the official Grand Exchange catalogue reports."""
    total = 0
    for c in GE_CATEGORIES:
        data = fetcher.get(GE_CATEGORY, {"category": c})
        total += sum(a["items"] for a in data.get("alpha", []))
    return total


def summarise(items, gaps, ge_ids=None, ge_total=None):
    return {
        "total": len(items),
        "tradeable": sum(i["tradeable"] is True for i in items),
        "untradeable": sum(i["tradeable"] is False for i in items),
        "untradeable_with_restricted_trade": sum(i["restricted_trade"] for i in items),
        "tradeable_unknown": sum(i["tradeable"] is None for i in items),
        "official_grand_exchange_total": ge_total,
        "wiki_grand_exchange_total": None if ge_ids is None else len(set(ge_ids.values())),
        "gaps": gaps,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data-dir", type=Path, default=Path(__file__).parent / "data")
    p.add_argument("--pause", type=float, default=1.0, help="seconds between requests")
    p.add_argument("--refresh", action="store_true", help="ignore saved responses")
    args = p.parse_args()

    fetcher = Fetcher(args.data_dir / "cache", pause=args.pause, refresh=args.refresh)
    rows = fetch_wiki_rows(fetcher)
    ge_ids = ge_ids_from_wiki(fetcher)
    try:
        ge_total = official_ge_total(fetcher)
    except FetchError as e:
        ge_total = None
        print(f"Skipped the official Grand Exchange count: {e}")
    items, gaps = build_items(rows, ge_ids)
    summary = summarise(items, gaps, ge_ids, ge_total)
    write_items(args.data_dir / "items.json", items)
    write_json(args.data_dir / "items_summary.json", summary, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "gaps"}, indent=1))


if __name__ == "__main__":
    main()
