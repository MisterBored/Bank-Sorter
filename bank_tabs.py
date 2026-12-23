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
from networkx.algorithms.community import louvain_communities, modularity

TARGET_TABS = 15
MIN_SIZE = 3  # smaller groups are not worth a tab of their own
RESOLUTIONS = (0.3, 0.5, 0.7, 1.0, 1.5)
MISC = "Miscellaneous"
# Wiki categories that say how the game or the wiki handles an item, not what it is.
GENERIC_TAG = re.compile(
    r"^(items?|equipment|recipes|(un)?tradeable items|members' items|free-to-play items|(non-ge|grand exchange) items"
    r"|(stackable|lendable|interface) items|tierless equipment|typeless armour|degrading equipment"
    r"|group ironman storage|default|.* slot items|tier \d+ equipment"
    r"|(items|recipes) (that|which|with|sold|dropped|on|from|by|reclaimable|requiring|needed|creatable)\b.*|reclaimable from .*"
    r"|pages using .*|announced items|adventurer's log items|(free-to-play|grand exchange) items that .*)$",
    re.IGNORECASE,
)
STOPWORDS = {"a", "an", "and", "for", "from", "in", "of", "on", "or", "the", "to", "with"}


def item_name(G, node):
    return str(G.nodes[node].get("name") or node)


def _words(text):
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 1 and w not in STOPWORDS}


def _sort_key(G, node):
    return item_name(G, node).lower(), str(node)


def louvain_k(G, target=TARGET_TABS, min_size=MIN_SIZE, seed=42):
    """Split G into at most `target` groups of at least `min_size` items.

    A low enough resolution gives any small number of communities directly, but
    on real items it lumps nearly everything into one of them. So each resolution
    in RESOLUTIONS finds natural groups, those are merged down to the target,
    and the split with the highest modularity wins. There are fewer than
    `target` groups when G has fewer natural ones.
    """
    if not G.number_of_edges():
        return _merge_down(G, [{n} for n in G], target, min_size)
    splits = (
        _merge_down(G, louvain_communities(G, weight="weight", resolution=r, seed=seed), target, min_size)
        for r in RESOLUTIONS
    )
    return max(splits, key=lambda groups: modularity(G, groups, weight="weight"))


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

    Closest means the linked group that gives the highest modularity. Without
    links it is the best name match, then the smallest group.
    """
    groups = {i: set(g) for i, g in enumerate(groups)}
    names = _NameMatcher(G, [n for g in groups.values() for n in g])
    counts = {i: names.counts(g) for i, g in groups.items()}
    owner = {n: i for i, g in groups.items() for n in g}
    degree = dict(G.degree(weight="weight"))
    strength = {i: sum(degree[n] for n in g) for i, g in groups.items()}
    total = sum(strength.values())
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
            into = max(links[small], key=lambda i: (links[small][i] - strength[small] * strength[i] / total, -i))
        else:
            into = max(
                (i for i in groups if i != small),
                key=lambda i: (names.score(groups[small], counts[i]), -len(groups[i]), -i),
            )
        groups[into] |= groups.pop(small)
        counts[into] += counts.pop(small)
        strength[into] += strength.pop(small)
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
        groups = louvain_k(core_graph, core_target, min_size, seed)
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


def _tag_label(tag):
    """The readable part of a tag, or None when it does not describe the item."""
    label = re.sub(r"^((Category|Template):|Disassemble category/|Recipes using )", "", str(tag)).strip()
    if not label or label == MISC or GENERIC_TAG.match(label):
        return None
    return label[0].upper() + label[1:]


def _tab_names(G, tabs):
    """Name each tab after its most typical tags, or else a word from its item names.

    A second tag is added when the first describes less than half of the tab.
    """
    features = {}
    for n in G:
        tags = {_tag_label(t) for t in G.nodes[n].get("tags") or ()} - {None}
        features[n] = tags, {w.capitalize() for w in _words(item_name(G, n))}
    totals = [Counter(x for n in G for x in features[n][kind]) for kind in (0, 1)]

    def best_label(members, kind, used, min_share):
        """The label with the best F1 score: common in the tab and rare outside it."""
        counts = Counter(x for n in members for x in features[n][kind])
        ranked = sorted(
            (x for x in counts if counts[x] >= min_share * len(members)),
            key=lambda x: (-counts[x] / (len(members) + totals[kind][x]), x),
        )
        # Halves of one group share their best label, and get numbered below.
        return next(
            (x for x in ranked if x not in used and counts[x] * 2 >= counts[ranked[0]]),
            ranked[0] if ranked else None,
        )

    used, result = set(), []
    for members, is_misc in tabs:
        name = MISC if is_misc else None
        if not name and (first := best_label(members, 0, used, 0.1)):
            name = first
            rest = [n for n in members if first not in features[n][0]]
            if len(rest) * 2 > len(members) and (second := best_label(rest, 0, used, 0.1)):
                name = f"{first} & {second}"
                used.add(second)
            used.add(first)
        name = name or best_label(members, 1, used, 0.25) or f"{item_name(G, members[0])} and similar"
        base, number = name, 2
        while name in result:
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
