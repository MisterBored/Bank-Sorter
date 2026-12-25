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
  natural[g]           {name, examples, items}: the natural groups of all items
  tabs[c - 1]          all items sorted into c tabs: {names, examples} per tab, and
                       "of", a string with the tab of each item as a letter ("a" is the first)
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

import networkx as nx
import numpy as np
from networkx.algorithms.community import louvain_communities

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import association as assoc  # noqa: E402
import bank_tabs  # noqa: E402


MOST_TABS = 15
BLOCK_RESOLUTION = 3.0  # above 1, so that the blocks are finer than the natural groups
STARTS = 60  # random sorts of the blocks to try for each number of tabs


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


def _settle(graph, groups):
    """Move items between groups while that raises modularity. No group is emptied."""
    owner = {n: i for i, g in enumerate(groups) for n in g}
    size = [len(g) for g in groups]
    degree = dict(graph.degree(weight="weight"))
    strength = [sum(degree[n] for n in g) for g in groups]
    total = sum(strength)
    moved = total > 0
    while moved:
        moved = False
        for n in graph:
            old = owner[n]
            if size[old] == 1:
                continue
            to = {old: 0}
            for other, edge in graph[n].items():
                if other != n:
                    to[owner[other]] = to.get(owner[other], 0) + edge["weight"]
            strength[old] -= degree[n]
            gain = {g: w - strength[g] * degree[n] / total for g, w in to.items()}
            new = max(gain, key=gain.get)
            if gain[new] <= gain[old] + 1e-9:
                new = old
            strength[new] += degree[n]
            if new != old:
                owner[n] = new
                size[old] -= 1
                size[new] += 1
                moved = True
    settled = [set() for _ in groups]
    for n, g in owner.items():
        settled[g].add(n)
    return settled


def _arrange(weights, count, rng):
    """Put blocks into `count` tabs. Returns the tab of each block.

    Starts from random tabs and moves one block at a time while that raises
    modularity. The best of STARTS tries wins.
    """
    strength, total, size = weights.sum(axis=1), weights.sum(), len(weights)
    between = weights - np.diag(np.diag(weights))
    best, best_score = None, -np.inf
    for _ in range(STARTS):
        tab = rng.permutation(np.arange(size) % count)
        inside = np.eye(count)[tab]
        links, load, members = between @ inside, strength @ inside, inside.sum(axis=0)
        moved = True
        while moved:
            moved = False
            for b in rng.permutation(size):
                old = tab[b]
                if members[old] == 1:
                    continue
                load[old] -= strength[b]
                gain = links[b] - load * strength[b] / total
                new = gain.argmax()
                if gain[new] <= gain[old] + 1e-9 * total:
                    new = old
                load[new] += strength[b]
                if new != old:
                    tab[b] = new
                    members[old] -= 1
                    members[new] += 1
                    links[:, old] -= between[:, b]
                    links[:, new] += between[:, b]
                    moved = True
        score = weights[tab[:, None] == tab].sum() / total - ((load / total) ** 2).sum()
        if score > best_score:
            best, best_score = tab, score
    return best


def whole_game_tabs(graph, most=MOST_TABS, seed=42):
    """All items sorted into 1, 2, ... `most` tabs: a list of [(name, [nodes])], largest first.

    Every number is sorted afresh, not by joining the tabs of a larger number: small
    blocks of closely tied items are arranged into that many tabs, then every item
    moves to the tab it fits best. Blocks without links to others join the tab whose
    item names match best. A graph with few blocks gives fewer tabs.
    """
    order = {n: i for i, n in enumerate(sorted(graph, key=lambda n: bank_tabs._sort_key(graph, n)))}
    blocks = louvain_communities(graph, weight="weight", resolution=BLOCK_RESOLUTION, seed=seed)
    block_of = {n: i for i, block in enumerate(blocks) for n in block}
    weights = np.zeros((len(blocks), len(blocks)))
    for u, v, weight in graph.edges(data="weight"):
        weights[block_of[u], block_of[v]] += weight
        weights[block_of[v], block_of[u]] += weight
    tied = weights.sum(axis=1) > np.diag(weights)
    if not tied.any():
        tied[:] = weights.sum(axis=1) > 0
    linked = [b for b, t in zip(blocks, tied) if t]
    loose = [b for b, t in zip(blocks, tied) if not t]
    weights = weights[np.ix_(tied, tied)]
    names = bank_tabs._NameMatcher(graph, list(graph))

    result = []
    for count in range(1, most + 1):
        tab = _arrange(weights, min(count, len(linked)), np.random.default_rng(seed))
        groups = [set().union(*(linked[b] for b in np.flatnonzero(tab == t))) for t in range(tab.max() + 1)]
        counts = [names.counts(g) for g in groups]
        for block in loose:
            groups[max(range(len(groups)), key=lambda t: names.score(block, counts[t]))] |= block
        groups = sorted((sorted(g, key=order.get) for g in _settle(graph, groups)), key=lambda g: (-len(g), order[g[0]]))
        result.append(list(zip(bank_tabs._tab_names(graph, [(g, False) for g in groups]), groups)))
    return result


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

    def packed(tabs):
        letter = {n: chr(ord("a") + t) for t, (_, group) in enumerate(tabs) for n in group}
        return {"names": [name for name, _ in tabs], "examples": [near_the_middle(group) for _, group in tabs],
                "of": "".join(letter[n] for n in items.nodes)}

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
        "tabs": [packed(tabs) for tabs in whole_game_tabs(graph)],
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
