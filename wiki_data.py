"""Save runescape.wiki categories, templates and links for every item.

    python wiki_data.py                      # reads data/items.json
    python wiki_data.py --items my_list.csv  # any .json, .csv or .txt list
    python wiki_data.py --items ge           # the item list in runescapebank.py

Finished batches go to data/wiki_cache.jsonl as they arrive, so running the
command again after an interruption only requests what is left. Delete that file
to fetch everything afresh.

Outputs:
    data/wiki.json          {item name: {page, categories, templates, links}}
    data/wiki_summary.json  counts, and the names that have no wiki page
"""
import argparse
import csv
import json
import os
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

import requests

WIKI_API = "https://runescape.wiki/api.php"
# The wiki may block default library user agents. Set WIKI_USER_AGENT to add contact details.
USER_AGENT = os.environ.get("WIKI_USER_AGENT", "rs3-item-data-collector/1.0")
BATCH_SIZE = 50  # MediaWiki's limit on titles per request for ordinary clients
DATA_DIR = Path(__file__).parent / "data"
RETRY_CODES = {"maxlag", "ratelimited", "readonly"}
FIELDS = ("categories", "templates", "links")


class WikiError(RuntimeError):
    pass


def request_json(session, params, api=WIKI_API, tries=6, backoff=2.0, sleep=time.sleep):
    """GET one API response, retrying network errors, rate limits and server errors."""
    for attempt in range(tries):
        retry_after = None
        try:
            r = session.get(api, params=params, timeout=60)
            retry_after = r.headers.get("Retry-After")
            if r.status_code == 429 or r.status_code >= 500:
                problem = f"HTTP {r.status_code}"
            elif r.status_code != 200:
                raise WikiError(f"{api} answered HTTP {r.status_code}")
            else:
                data = r.json()
                error = data.get("error")
                if not error:
                    return data
                problem = f"{error.get('code')}: {error.get('info')}"
                if error.get("code") not in RETRY_CODES:
                    raise WikiError(problem)
        except requests.exceptions.ProxyError as e:
            raise WikiError(f"The network proxy refused {api}: {e}") from e
        except (requests.RequestException, ValueError) as e:  # ValueError: not JSON
            problem = str(e)
        if attempt < tries - 1:
            wait = backoff * 2 ** attempt
            if retry_after and retry_after.isdigit():
                wait = max(wait, int(retry_after))
            sleep(wait)
    raise WikiError(f"Gave up after {tries} tries: {problem}")


def fetch_batch(names, get, pause=lambda: None):
    """Return {name: record} for up to 50 names. `get` maps params to a response."""
    params = {
        "action": "query", "format": "json", "formatversion": 2, "maxlag": 5,
        "redirects": 1, "titles": "|".join(names),
        "prop": "categories|links|templates",
        "cllimit": "max", "pllimit": "max", "tllimit": "max",
        "clshow": "!hidden",  # maintenance categories say nothing about the item
        "plnamespace": 0,     # article links only
        "tlnamespace": 10,
    }
    moved, pages, cont = {}, {}, {}
    while True:
        data = get({**params, **cont})
        query = data.get("query", {})
        for kind in ("normalized", "redirects"):
            for m in query.get(kind, []):
                moved[m["from"]] = m["to"]
        for p in query.get("pages", []):
            page = pages.setdefault(p["title"], {"found": True, **{f: set() for f in FIELDS}})
            if p.get("missing") or p.get("invalid"):
                page["found"] = False
            for f in FIELDS:
                page[f].update(x["title"] for x in p.get(f, []))
        # One response holds a limited number of entries across the whole batch.
        cont = data.get("continue")
        if not cont:
            break
        pause()

    out = {}
    for name in names:
        title, seen = name, set()
        while title in moved and title not in seen:
            seen.add(title)
            title = moved[title]
        page = pages.get(title)
        if page is None:  # never report an unanswered title as "no page"
            raise WikiError(f"The wiki's answer left out {name!r}")
        out[name] = {"page": title if page["found"] else None,
                     **{f: sorted(page[f]) for f in FIELDS}}
    return out


def has_legal_title(name):
    return not any(c in "#<>[]|{}" for c in name)


def clean_name(name):
    return " ".join(unicodedata.normalize("NFC", str(name)).split())


def load_cache(path):
    cache = {}
    if path.exists():
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            try:
                rec = json.loads(line)
                cache[rec.pop("name")] = rec
            except (json.JSONDecodeError, KeyError):
                continue  # a line cut short by an interrupted run
        if text and not text.endswith("\n"):
            with path.open("a", encoding="utf-8") as f:
                f.write("\n")
    return cache


def collect(names, cache_path, api=WIKI_API, delay=1.0, sleep=time.sleep, log=print):
    """Return {name: record} for every name, fetching only what the cache lacks."""
    names = list(dict.fromkeys(names))
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache = load_cache(cache_path)
    todo = [n for n in names if n not in cache and has_legal_title(n)]
    log(f"{len(names)} items: {len(names) - len(todo)} already done, {len(todo)} to fetch")

    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    get = lambda params: request_json(session, params, api=api, sleep=sleep)
    pause = lambda: sleep(delay)
    with cache_path.open("a", encoding="utf-8") as f:
        for i in range(0, len(todo), BATCH_SIZE):
            if i:
                pause()
            batch = fetch_batch(todo[i:i + BATCH_SIZE], get, pause)
            for name, rec in batch.items():
                f.write(json.dumps({"name": name, **rec}, ensure_ascii=False) + "\n")
            f.flush()
            cache.update(batch)
            log(f"  {min(i + BATCH_SIZE, len(todo))}/{len(todo)}")
    no_page = {"page": None, **{f: [] for f in FIELDS}}
    return {n: cache.get(n, no_page) for n in names}


def load_items(source):
    """Return item names from .json (objects or strings), .csv (name column), .txt or 'ge'."""
    if str(source) == "ge":
        from runescapebank import tradeable  # downloads the Grand Exchange list on import
        names = tradeable["name"].tolist()
    else:
        path = Path(source)
        if not path.exists():
            raise SystemExit(f"No item list at {path}. Pass --items FILE, or --items ge.")
        if path.suffix == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as f:
                names = [row["name"] for row in csv.DictReader(f)]
        elif path.suffix == ".txt":
            names = path.read_text(encoding="utf-8").splitlines()
        else:
            rows = json.loads(path.read_text(encoding="utf-8"))
            names = [r["name"] if isinstance(r, dict) else r for r in rows]
    return [n for n in map(clean_name, names) if n]


def summarise(wiki, api):
    missing = sorted(n for n, r in wiki.items() if r["page"] is None)
    # Usually a disambiguation page, or an item sharing a name with something else.
    no_infobox = sorted(n for n, r in wiki.items() if r["page"] is not None
                        and not any(t.startswith("Template:Infobox") for t in r["templates"]))
    return {"source": api, "items": len(wiki), "with_page": len(wiki) - len(missing),
            "no_page": len(missing), "page_without_infobox": len(no_infobox),
            "no_page_names": missing, "page_without_infobox_names": no_infobox}


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


@lru_cache(maxsize=None)
def load_wiki(path=DATA_DIR / "wiki.json"):
    if not Path(path).exists():
        raise SystemExit(f"No wiki data at {path}. Run: python wiki_data.py")
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Save runescape.wiki data for every item.")
    ap.add_argument("--items", default=DATA_DIR / "items.json",
                    help="item list: .json, .csv, .txt, or 'ge' (default data/items.json)")
    ap.add_argument("--out", type=Path, default=DATA_DIR, help="output folder")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    ap.add_argument("--api", default=WIKI_API)
    args = ap.parse_args(argv)

    names = load_items(args.items)
    try:
        wiki = collect(names, args.out / "wiki_cache.jsonl", api=args.api, delay=args.delay)
    except WikiError as e:
        raise SystemExit(f"Stopped: {e}\nFinished batches are saved. Run again to resume.")
    summary = summarise(wiki, args.api)
    write_json(args.out / "wiki.json", wiki)
    write_json(args.out / "wiki_summary.json", summary)
    print(f"Saved {summary['items']} items: {summary['with_page']} with a wiki page, "
          f"{summary['no_page']} without, "
          f"{summary['page_without_infobox']} whose page has no infobox.")


if __name__ == "__main__":
    main()
