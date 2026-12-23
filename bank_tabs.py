"""Split an item graph into an exact number of named bank tabs.

Input: a networkx Graph with one node per item and a positive "weight" on each
edge. Items without edges are allowed. Optional node attributes are "name" (the
node itself is used otherwise) and "tags" (used to name the tabs).

    python bank_tabs.py item_graph.json --out bank_tabs

reads a graph saved with nx.node_link_data(G, edges="links") and writes
bank_tabs.csv and bank_tabs.json.
"""
import argparse
import csv
import json
import math
import re
from collections import Counter, defaultdict

import networkx as nx
from networkx.algorithms.community import louvain_communities

TARGET_TABS = 15
MIN_SIZE = 3  # smaller groups are not worth a tab of their own
MISC = "Miscellaneous"
STOPWORDS = {"a", "an", "and", "for", "from", "in", "of", "on", "or", "the", "to", "with"}


def item_name(G, node):
    return str(G.nodes[node].get("name") or node)


def _words(text):
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 1 and w not in STOPWORDS}


def _sort_key(G, node):
    return item_name(G, node).lower(), str(node)


def louvain_k(G, target=TARGET_TABS, iters=12, min_size=MIN_SIZE, seed=42):
    """Search for the Louvain resolution that gives `target` communities.

    A higher resolution gives more communities. Those smaller than `min_size`
    are not counted, or the search would reach the target by peeling off single
    items. Louvain can skip a count, so the result is the closest one found and
    the caller merges or splits to the exact number.
    Returns (resolution, communities).
    """
    best = None

    def run(resolution):
        nonlocal best
        groups = louvain_communities(G, weight="weight", resolution=resolution, seed=seed)
        miss = abs(sum(len(g) >= min_size for g in groups) - target)
        if best is None or miss < best[0]:
            best = miss, resolution, groups
        return len(groups)

    lo, hi = 0.0, 1.0
    if run(lo) < target:  # otherwise there is a group per connected component already
        while run(hi) < min(target, len(G)):
            lo, hi = hi, hi * 2
        for _ in range(iters):
            if best[0] == 0:
                break
            mid = (lo + hi) / 2
            if run(mid) < target:
                lo = mid
            else:
                hi = mid
    return best[1:]


class _NameMatcher:
    """Scores how well item names match a group, favouring rarer words."""

    def __init__(self, G, nodes):
        self.words = {n: _words(item_name(G, n)) for n in G}
        self.total = Counter(w for n in nodes for w in self.words[n])
        self.size = len(nodes)

    def counts(self, group):
        return Counter(w for n in group for w in self.words[n])

    def score(self, group, other_counts):
        """Sum over shared words of rarity times the share of the word's uses in the other group."""
        return sum(
            uses * math.log(1 + self.size / self.total[w]) * other_counts[w] / self.total[w]
            for w, uses in self.counts(group).items()
            if self.total[w]
        )


def _merge_down(G, groups, target, min_size):
    """Merge the smallest group into its closest group.

    Stops when at most `target` groups remain, all of at least `min_size` items.

    Closest means the strongest average edge weight, then the best name match,
    then the smallest group.
    """
    groups = {i: set(g) for i, g in enumerate(groups)}
    names = _NameMatcher(G, [n for g in groups.values() for n in g])
    counts = {i: names.counts(g) for i, g in groups.items()}
    owner = {n: i for i, g in groups.items() for n in g}
    links = defaultdict(Counter)
    for u, v, weight in G.edges(data="weight", default=1):
        if u in owner and v in owner and owner[u] != owner[v]:
            links[owner[u]][owner[v]] += weight
            links[owner[v]][owner[u]] += weight

    while len(groups) > 1:
        small = min(groups, key=lambda i: (len(groups[i]), i))
        if len(groups) <= target and len(groups[small]) >= min_size:
            break
        if links[small]:
            into = max(links[small], key=lambda i: (links[small][i] / len(groups[i]), -i))
        else:
            into = max(
                (i for i in groups if i != small),
                key=lambda i: (names.score(groups[small], counts[i]), -len(groups[i]), -i),
            )
        groups[into] |= groups.pop(small)
        counts[into] += counts.pop(small)
        for other, weight in links.pop(small).items():
            del links[other][small]
            if other != into:
                links[into][other] += weight
                links[other][into] += weight
    return list(groups.values())


def make_tabs(G, target=TARGET_TABS, min_size=MIN_SIZE, seed=42):
    """Return {tab name: [nodes]} with exactly `target` non-empty tabs.

    Every item is in exactly one tab. Louvain clusters the connected items.
    Unconnected items, and connected sets smaller than `min_size`, join the
    tab whose item names match best, or "Miscellaneous" when no name matches.
    """
    if G.is_directed() or G.is_multigraph():
        raise ValueError("the item graph must be undirected, with one edge per pair")
    if not 1 <= target <= len(G):
        raise ValueError(f"cannot split {len(G)} items into {target} tabs")

    # Fixed order, so that the same graph always gives the same tabs.
    order = sorted(G, key=lambda n: _sort_key(G, n))
    ordered = nx.Graph()
    ordered.add_nodes_from((n, G.nodes[n]) for n in order)
    rank = {n: i for i, n in enumerate(order)}
    edges = []
    for u, v, weight in G.edges(data="weight", default=1):
        if not (weight > 0 and math.isfinite(weight)):
            raise ValueError(f"edge {u!r} - {v!r} has weight {weight}; weights must be positive")
        if u != v:
            edges.append((*sorted((u, v), key=rank.get), weight))
    ordered.add_weighted_edges_from(sorted(edges, key=lambda e: (rank[e[0]], rank[e[1]])))
    G = ordered

    core, loose = [], []
    for component in nx.connected_components(G):
        if len(component) >= min_size:
            core.extend(component)
        else:
            loose.append(component)
    names = _NameMatcher(G, core)
    unmatched = [n for part in loose if not names.score(part, names.total) for n in part]

    groups = []
    core_target = min(target - bool(unmatched), len(core))
    if core_target:
        members = set(core)
        core_graph = nx.Graph()
        core_graph.add_nodes_from((n, G.nodes[n]) for n in order if n in members)
        core_graph.add_edges_from((u, v, d) for u, v, d in G.edges(data=True) if u in members)
        _, found = louvain_k(core_graph, core_target, min_size=min_size, seed=seed)
        groups = _merge_down(core_graph, found, core_target, min_size)
    elif core:  # one tab in total, so there is no separate room for the unmatched
        groups, unmatched = [set(core) | set(unmatched)], []

    placed = set(unmatched)
    counts = [names.counts(g) for g in groups]
    for part in loose:
        if part <= placed or not groups:
            continue
        best = max(range(len(groups)), key=lambda i: names.score(part, counts[i]))
        groups[best] |= part

    tabs = [(sorted(g, key=rank.get), False) for g in groups]
    if unmatched:
        tabs.append((sorted(unmatched, key=rank.get), True))
    # Too few natural groups to fill the tabs: halve the largest by name.
    while len(tabs) < target:
        largest = max(range(len(tabs)), key=lambda i: len(tabs[i][0]))
        members, is_misc = tabs.pop(largest)
        half = len(members) // 2
        tabs += [(members[:half], is_misc), (members[half:], is_misc)]

    tabs.sort(key=lambda t: (t[1], -len(t[0]), rank[t[0][0]]))
    return dict(zip(_tab_names(G, tabs), (members for members, _ in tabs)))


def _tab_names(G, tabs):
    """Name each tab after the tag, or else the name word, most typical of it."""
    def labels(node):
        tags = {re.sub(r"^(Category|Template):", "", str(t)) for t in G.nodes[node].get("tags") or ()}
        return tags, {w.capitalize() for w in _words(item_name(G, node))}

    features = {n: labels(n) for n in G}
    totals = [Counter(x for n in G for x in features[n][kind]) for kind in (0, 1)]
    used, result = set(), []
    for members, is_misc in tabs:
        name = MISC if is_misc else None
        for kind in (0, 1):
            if name:
                break
            counts = Counter(x for n in members for x in features[n][kind])
            # F1 score: common inside the tab and rare outside it.
            ranked = sorted(counts, key=lambda x: (-counts[x] / (len(members) + totals[kind][x]), x))
            ranked = [x for x in ranked if x != MISC and counts[x] * 4 >= len(members)]
            # Halves of one group share their best label, and get numbered below.
            name = next(
                (x for x in ranked if x not in used and counts[x] * 2 >= counts[ranked[0]]),
                ranked[0] if ranked else None,
            )
        name = name or f"{item_name(G, members[0])} and similar"
        base, number = name, 2
        while name in used:
            name, number = f"{base} {number}", number + 1
        used.add(name)
        result.append(name)
    return result


def export_tabs(G, tabs, out):
    """Write `out`.csv (one row per item) and `out`.json (one entry per tab)."""
    data = [
        {"tab": i, "name": name, "items": [{"id": n, "name": item_name(G, n)} for n in members]}
        for i, (name, members) in enumerate(tabs.items(), 1)
    ]
    with open(f"{out}.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["tab", "tab_name", "item_id", "item_name"])
        for tab in data:
            writer.writerows([tab["tab"], tab["name"], x["id"], x["name"]] for x in tab["items"])
    with open(f"{out}.json", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def main():
    parser = argparse.ArgumentParser(description="Split an item graph into named bank tabs.")
    parser.add_argument("graph", help='JSON file from nx.node_link_data(G, edges="links")')
    parser.add_argument("--out", default="bank_tabs", help="output path without extension")
    args = parser.parse_args()
    with open(args.graph, encoding="utf-8") as f:
        G = nx.node_link_graph(json.load(f), edges="links")
    tabs = make_tabs(G)
    export_tabs(G, tabs, args.out)
    for name, members in tabs.items():
        print(f"{len(members):6}  {name}")


if __name__ == "__main__":
    main()
