"""Save runescape.wiki categories, templates, links and recipes for every item.

    pip install requests mwparserfromhell
    python wiki_data.py                      # reads data/items.json
    python wiki_data.py --items my_list.csv  # any .json, .csv or .txt list
    python wiki_data.py --items ge           # the item list in runescapebank.py

Finished batches go to data/wiki_cache.jsonl as they arrive, so running the
command again after an interruption only requests what is left. Delete that file
to fetch everything afresh.

Outputs:
    data/wiki.json          {item name: {page, categories, templates, links, recipes}}
    data/wiki_summary.json  counts, and the names that have no wiki page

Different items can share a name. The name then holds the page titled exactly
that, or else the first item's page, and each other page is saved under its own
title. To find an item, look up its wiki_page first and then its name.

"links" are the ones written in the article itself. Links that templates add
(navigation boxes, drop tables) are left out; "templates" shows which are used.
"""
import argparse
import csv
import json
import os
import re
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

import mwparserfromhell
import requests

WIKI_API = "https://runescape.wiki/api.php"
# The wiki may block default library user agents. Set WIKI_USER_AGENT to add contact details.
USER_AGENT = os.environ.get("WIKI_USER_AGENT", "rs3-item-data-collector/1.0")
BATCH_SIZE = 50  # MediaWiki's limit on titles per request for ordinary clients
DATA_DIR = Path(__file__).parent / "data"
RETRY_CODES = {"maxlag", "ratelimited", "readonly"}
API_FIELDS = ("categories", "templates")
FIELDS = (*API_FIELDS, "links")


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


def parse_links(code):
    """Return the article titles linked from parsed wikitext, including {{plink|Item}}."""
    targets = [str(l.title) for l in code.filter_wikilinks()]
    targets += [str(t.get(1).value) for t in code.filter_templates()
                if str(t.name).strip().lower() in ("plink", "plinkp", "ilink") and t.has(1)]
    links = set()
    for target in targets:
        title = clean_name(target.split("#")[0].replace("_", " "))
        # A colon followed by no space marks a namespace or language, e.g. File:Coal.png
        if title and has_legal_title(title) and not re.match(r":|[^:]*:\S", title):
            links.add(title[0].upper() + title[1:])
    return links


def parse_recipes(code):
    """Return [{product, materials, skills}] from parsed Infobox Recipe templates."""
    recipes = []
    for t in code.filter_templates():
        if str(t.name).strip().lower().replace("_", " ") != "infobox recipe":
            continue
        values = {str(p.name).strip().lower(): clean_name(p.value.strip_code()) for p in t.params}

        def numbered(prefix):  # mat1, mat2, ... but not mat1qty or mat1type
            keys = [k for k in values if k.startswith(prefix) and k[len(prefix):].isdecimal()]
            keys.sort(key=lambda k: int(k[len(prefix):]))
            return list(dict.fromkeys(values[k] for k in keys if values[k]))

        products, materials = numbered("output"), numbered("mat")
        if products and materials:
            recipe = {"product": products[0], "materials": materials, "skills": numbered("skill")}
            if recipe not in recipes:
                recipes.append(recipe)
    return recipes


def fetch_batch(names, get, pause=lambda: None):
    """Return {name: record} for up to 50 names. `get` maps params to a response."""
    params = {
        "action": "query", "format": "json", "formatversion": 2, "maxlag": 5,
        "redirects": 1, "titles": "|".join(names),
        "prop": "categories|templates|revisions",
        "rvprop": "content", "rvslots": "main",
        "cllimit": "max", "tllimit": "max",
        "clshow": "!hidden",  # maintenance categories say nothing about the item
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
            page = pages.setdefault(p["title"], {"found": True, "recipes": [], **{f: set() for f in FIELDS}})
            if p.get("missing") or p.get("invalid"):
                page["found"] = False
            for rev in p.get("revisions", []):
                code = mwparserfromhell.parse(rev["slots"]["main"]["content"])
                page["recipes"] = parse_recipes(code)
                page["links"] = parse_links(code)
            for f in API_FIELDS:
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
                     **{f: sorted(page[f]) for f in FIELDS},
                     "recipes": page["recipes"]}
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


def key_items(items):
    """Map each output key to the wiki title to read, given (name, title) pairs."""
    titles = {title for _, title in items}
    keys = {}
    for name, title in items:
        keys.setdefault(name, clean_name(name) if clean_name(name) in titles else title)
    covered = set(keys.values())
    for _, title in items:
        if title not in covered:
            keys[title] = title
    return keys


def collect(names, cache_path, api=WIKI_API, delay=1.0, sleep=time.sleep, log=print):
    """Return {name: record} for every name, fetching only what the cache lacks."""
    names = list(dict.fromkeys(names))
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache = load_cache(cache_path)
    todo = [n for n in names if n not in cache and has_legal_title(n)]
    log(f"{len(names)} pages: {len(names) - len(todo)} already done, {len(todo)} to fetch")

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
    no_page = {"page": None, **{f: [] for f in FIELDS}, "recipes": []}
    return {n: cache.get(n, no_page) for n in names}


def load_items(source):
    """Return (name, wiki title) pairs from .json, .csv, .txt or 'ge'.

    Rows may carry a wiki_page; otherwise the name is taken as the title.
    """
    if str(source) == "ge":
        from runescapebank import tradeable  # downloads the Grand Exchange list on import
        rows = tradeable.to_dict("records")
    else:
        path = Path(source)
        if not path.exists():
            raise SystemExit(f"No item list at {path}. Pass --items FILE, or --items ge.")
        if path.suffix == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
        elif path.suffix == ".txt":
            rows = path.read_text(encoding="utf-8").splitlines()
        else:
            rows = json.loads(path.read_text(encoding="utf-8"))
    rows = [r if isinstance(r, dict) else {"name": r} for r in rows]
    return [(r["name"], clean_name(r.get("wiki_page") or r["name"]))
            for r in rows if r["name"].strip()]


def summarise(items, wiki, api):
    missing = sorted(n for n, r in wiki.items() if r["page"] is None)
    # Usually a disambiguation page, or an item sharing a name with something else.
    no_infobox = sorted(n for n, r in wiki.items() if r["page"] is not None
                        and not any(t.startswith("Template:Infobox") for t in r["templates"]))
    return {"source": api, "items": len(items), "entries": len(wiki),
            "with_page": len(wiki) - len(missing), "no_page": len(missing),
            "page_without_infobox": len(no_infobox),
            "no_page_names": missing, "page_without_infobox_names": no_infobox}


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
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

    items = load_items(args.items)
    keys = key_items(items)
    try:
        pages = collect(keys.values(), args.out / "wiki_cache.jsonl", api=args.api, delay=args.delay)
    except WikiError as e:
        raise SystemExit(f"Stopped: {e}\nFinished batches are saved. Run again to resume.")
    wiki = {key: pages[title] for key, title in keys.items()}
    summary = summarise(items, wiki, args.api)
    write_json(args.out / "wiki.json", wiki)
    write_json(args.out / "wiki_summary.json", summary)
    print(f"Saved {summary['entries']} entries for {summary['items']} items: {summary['with_page']} with a wiki page, "
          f"{summary['no_page']} without, "
          f"{summary['page_without_infobox']} whose page has no infobox.")


if __name__ == "__main__":
    main()
