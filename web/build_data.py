"""Build web/groups.json, the data behind the item grouping page (web/index.html).

    python web/build_data.py     # needs Node.js to sort the whole game

The page scores items with the same signals as association.py and lets the weights
be changed, so the file holds the tags of every item instead of finished scores.
The settings come from association_weights.toml.

Format. Lists of numbers that only rise are stored as steps from the one before.
  names[i], ids[i]     the items
  main[i]              1 if the item's wiki page has the item's own name
  settings             {weights, tuning} from association_weights.toml
  signals[s].of[i]     which row of signals[s].rows item i uses
  signals[s].rows[r]   [tags on this item alone, then steps through its tags]
  signals[s].count[t]  how many items have tag t
  links.of, links.rows the items that each item's wiki page links to
  labels[t]            readable name of category tag t, or 0 when it says little
  game                 the whole game in groups with these settings, added by
                       build_whole_game.mjs (see packGroups in whole_game.js)
"""
import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import association as assoc  # noqa: E402
import bank_tabs  # noqa: E402


def _steps(numbers):
    numbers = sorted(numbers)
    return numbers[:1] + [b - a for a, b in pairwise(numbers)]


def _shared_rows(rows):
    """Store equal rows once. Returns {"of": row number per item, "rows": [...]}."""
    index, of = {}, []
    for row in rows:
        of.append(index.setdefault(tuple(row), len(index)))
    return {"of": of, "rows": [list(r) for r in index]}


def _signal(tag_sets):
    """The tags that more than one item has, and the tags by number."""
    holders = defaultdict(int)
    for tags in tag_sets:
        for tag in tags:
            holders[tag] += 1
    # Common tags first, so that steps are small. Ties go by name to keep the file stable.
    shared = sorted((t for t, c in holders.items() if c > 1), key=lambda t: (-holders[t], str(t)))
    number = {t: i for i, t in enumerate(shared)}
    rows = _shared_rows(
        [sum(holders[t] == 1 for t in tags), *_steps(number[t] for t in tags if t in number)]
        for tags in tag_sets
    )
    return {**rows, "count": [holders[t] for t in shared]}, shared


def build(wiki, item_list, config):
    """Everything in groups.json but "game"."""
    items = assoc._Items(wiki, item_list)
    signals, category_tags = {}, []
    for name, tag_sets in assoc._tags_by_signal(items).items():
        signals[name], shared = _signal(tag_sets)
        if name == "category":
            category_tags = shared
    written = {assoc._tag(c): c for page in items.data for c in page.get("categories") or ()}
    by_page = {}  # items on one page link to the same things
    links = []
    for page in items.data:
        if id(page) not in by_page:
            by_page[id(page)] = _steps({j for l in page.get("links") or () for j in items.linked(l)})
        links.append(by_page[id(page)])
    settings = asdict(config)
    return {
        "names": items.names,
        "ids": items.nodes,
        "main": [int(assoc._key(n) == assoc._key(p)) for n, p in zip(items.names, items.page_keys)],
        "settings": {"weights": settings.pop("weights"), "tuning": settings},
        "signals": signals,
        "links": _shared_rows(links),
        "labels": [bank_tabs._tag_label(re.sub("^Category:", "", written.get(t, t))) or 0 for t in category_tags],
    }


def main():
    p = argparse.ArgumentParser(description="Build the data behind the item grouping page.")
    p.add_argument("--wiki", type=Path, default=ROOT / "data" / "wiki.json")
    p.add_argument("--items", type=Path, default=ROOT / "data" / "items.json")
    p.add_argument("--out", type=Path, default=ROOT / "web" / "groups.json")
    args = p.parse_args()
    data = build(assoc.load_wiki(args.wiki), assoc.load_items(args.items), assoc.load_config())
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    subprocess.run(["node", ROOT / "web" / "build_whole_game.mjs", args.out], check=True)


if __name__ == "__main__":
    main()
