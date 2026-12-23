"""Build web/groups.json, the data behind the item grouping page (web/index.html).

    python association.py        # writes data/item_graph.json, if you don't have it
    python web/build_data.py     # or: --graph path/to/item_graph.json

The page scores a pasted list with the same signals as association.py, so the
file holds the tags of every item instead of finished scores: the best matches
in the full graph are often items that are not on the list.

Format. Lists of numbers that only rise are stored as steps from the one before.
  names[i], ids[i]     the items
  main[i]              1 if the item's wiki page has the item's own name
  signals[s].of[i]     which row of signals[s].rows item i uses
  signals[s].rows[r]   [tags on this item alone, then steps through its tags]
  links.of, links.rows the items that each item's wiki page links to
  labels[t]            readable name of category tag t, or 0 when it says little
  natural[g]           {name, items}: the natural groups of all items
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

import networkx as nx
from networkx.algorithms.community import louvain_communities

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


def _signal(tag_sets, config):
    """The tags that association._tag_matrix would keep, and the tags by number."""
    holders = defaultdict(int)
    for tags in tag_sets:
        for tag in tags:
            holders[tag] += 1
    limit = max(config.max_tag_share * len(tag_sets), config.min_common_items)
    # Common tags first, so that steps are small. Ties go by name to keep the file stable.
    shared = sorted((t for t, c in holders.items() if 1 < c <= limit), key=lambda t: (-holders[t], str(t)))
    number = {t: i for i, t in enumerate(shared)}
    rows = _shared_rows(
        [sum(holders[t] == 1 for t in tags), *_steps(number[t] for t in tags if t in number)]
        for tags in tag_sets
    )
    return {**rows, "count": [holders[t] for t in shared]}, shared


def natural_groups(graph, min_size=bank_tabs.MIN_SIZE, seed=42):
    """[(name, [nodes])], largest first: Louvain groups before any merging into tabs."""
    groups = louvain_communities(graph, weight="weight", seed=seed)
    order = {n: i for i, n in enumerate(sorted(graph, key=lambda n: bank_tabs._sort_key(graph, n)))}
    groups = sorted((sorted(g, key=order.get) for g in groups if len(g) >= min_size),
                    key=lambda g: (-len(g), order[g[0]]))
    names = bank_tabs._tab_names(graph, [(g, False) for g in groups])
    return list(zip(names, groups))


def build(wiki, item_list, graph, config):
    items = assoc._Items(wiki, item_list)
    tags = assoc._tags_by_signal(items)
    position = {node: i for i, node in enumerate(items.nodes)}
    total = sum(config.weights.values())
    signals, category_tags = {}, []
    for name, tag_sets in tags.items():
        if config.weights[name]:
            signals[name], shared = _signal(tag_sets, config)
            signals[name]["share"] = config.weights[name] / total
            if name == "category":
                category_tags = shared
    written = {assoc._tag(c): c for page in items.data for c in page.get("categories") or ()}
    by_page = {}  # items on one page link to the same things
    links = []
    for page in items.data:
        if id(page) not in by_page:
            by_page[id(page)] = _steps({j for l in page.get("links") or () for j in items.linked(l)})
        links.append(by_page[id(page)])

    def near_the_middle(group):
        """Up to 8 different names, starting with the items most tied to the rest."""
        inside = graph.subgraph(group)
        ranked = sorted(group, key=lambda n: -inside.degree(n, weight="weight"))
        return list(dict.fromkeys(graph.nodes[n]["name"] for n in ranked[::max(1, len(ranked) // 24)]))[:8]

    return {
        "names": items.names,
        "ids": items.nodes,
        "main": [int(assoc._key(n) == assoc._key(p)) for n, p in zip(items.names, items.page_keys)],
        "damping": config.damping,
        "minWeight": config.min_weight,
        "signals": signals,
        "links": {**_shared_rows(links), "share": config.weights["direct_link"] / total},
        "labels": [bank_tabs._tag_label(re.sub("^Category:", "", written.get(t, t))) or 0 for t in category_tags],
        "natural": [{"name": name, "examples": near_the_middle(group), "items": [position[n] for n in group]}
                    for name, group in natural_groups(graph)],
    }


def main():
    p = argparse.ArgumentParser(description="Build the data behind the item grouping page.")
    p.add_argument("--wiki", type=Path, default=ROOT / "data" / "wiki.json")
    p.add_argument("--items", type=Path, default=ROOT / "data" / "items.json")
    p.add_argument("--graph", type=Path, default=ROOT / "data" / "item_graph.json")
    p.add_argument("--out", type=Path, default=ROOT / "web" / "groups.json")
    args = p.parse_args()
    if not args.graph.exists():
        p.error(f"{args.graph} does not exist; run python association.py first")
    with open(args.graph, encoding="utf-8") as f:
        graph = nx.node_link_graph(json.load(f), edges="links")
    data = build(assoc.load_wiki(args.wiki), assoc.load_items(args.items), graph, assoc.load_config())
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(data['names'])} items in {len(data['natural'])} natural groups -> {args.out}")


if __name__ == "__main__":
    main()
