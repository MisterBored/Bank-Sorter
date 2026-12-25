"""Score how strongly bank items relate and output a weighted item graph.

Input is data/wiki.json, an object keyed by item name or wiki page title:

    {"Rune platebody": {"categories": [...], "templates": [...], "links": [...],
                        "recipes": [{"product": "...", "materials": [...],
                                     "skills": [...]}],      # optional
                        "skills": [...],                      # optional
                        "equipment_set": "..."}}              # optional

and data/items.json, a list of {"id", "name", "wiki_page"}. Each item becomes a
node, keyed by id because different items can share a name, even when nothing
matches it. Without an item list, the names in the wiki data are the items.

Each signal gives a pair of items a similarity from 0 to 1, in which rare shared
tags count for more than common ones. An edge weight is the average of those
similarities, weighted by association_weights.toml.

    pip install numpy scipy networkx

    python association.py                              # writes data/item_graph.json
    python association.py --show "Rune platebody"      # also prints closest matches
"""
import argparse
import json
import re
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import networkx as nx
import numpy as np
from scipy import sparse

HERE = Path(__file__).resolve().parent
WEIGHTS_FILE = HERE / "association_weights.toml"
SIGNALS = ("same_page", "equipment_set", "recipe", "direct_link", "category", "template",
           "shared_links", "skill")
TUNING = ("damping", "max_tag_share", "min_common_items", "min_weight", "max_neighbours")
ROWS_PER_CHUNK = 512  # affects memory use only
MOST_EDGES = 5_000_000  # a networkx graph with more needs over 2 GB of memory

SKILLS = frozenset("""agility archaeology attack constitution construction cooking
crafting defence divination dungeoneering farming firemaking fishing fletching
herblore hunter invention magic mining necromancy prayer ranged runecrafting
slayer smithing strength summoning thieving woodcutting""".split())

# Used to work out a set from a name ("Bandos tassets" -> "bandos") when the
# wiki data does not state one.
SLOT_WORDS = frozenset("""platebody chainbody chestplate body top robe hauberk
platelegs plateskirt legs tassets chaps skirt bottom bottoms cuisse
helm helmet hood coif mask hat full-helm boots gloves gauntlets vambraces
shield kiteshield defender cape""".split())


@dataclass(frozen=True)
class Config:
    weights: dict
    damping: float
    max_tag_share: float
    min_common_items: int
    min_weight: float
    max_neighbours: int


def load_config(path=WEIGHTS_FILE):
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    weights, tuning = raw.get("weights", {}), raw.get("tuning", {})
    for section, found, expected in (("weights", weights, SIGNALS), ("tuning", tuning, TUNING)):
        if set(found) != set(expected):
            raise ValueError(f"{path} [{section}]: missing {sorted(set(expected) - set(found))}, "
                             f"unknown {sorted(set(found) - set(expected))}")
    if any(w < 0 for w in weights.values()) or not any(weights.values()):
        raise ValueError(f"{path}: weights must be 0 or more, with at least one above 0")
    if tuning["damping"] < 0 or tuning["max_neighbours"] < 0:
        raise ValueError(f"{path}: damping and max_neighbours must be 0 or more")
    return Config(weights=weights, **tuning)


def _title(title):
    """One spelling per wiki page. Case matters after the first letter: "Disk of
    returning" and "Disk of Returning" are different pages."""
    title = re.sub(r"[\s_]+", " ", title).strip()
    return title[:1].upper() + title[1:]


def _key(title):
    """For loose comparison: ignores case and underscores."""
    return re.sub(r"[\s_]+", " ", title).strip().casefold()


def _tag(title):
    """A category or template name without its namespace prefix."""
    return re.sub(r"^(category|template):", "", _key(title)).strip()


def derive_set(name):
    """The set an equipment piece's name suggests, or None."""
    name = re.sub(r"\s+\d+$", "", _key(name))  # degraded gear: "dharok's helm 75"
    base, variant = re.fullmatch(r"(.*?)\s*(\([^)]*\))?", name).groups()
    words = base.split()
    if len(words) < 2 or words[-1] not in SLOT_WORDS:
        return None
    words.pop()
    if len(words) > 1 and words[-1] == "full":  # "rune full helm"
        words.pop()
    return " ".join(words + ([variant] if variant else []))


class _Items:
    """The items to score, and how names and page titles in the data lead to them."""

    def __init__(self, wiki, items=None):
        if items is None:
            items = [{"name": n} for n in wiki if not n.startswith("_")]  # "_": file notes
        exact = {_title(k): v for k, v in wiki.items() if not k.startswith("_")}
        loose = {_key(k): v for k, v in exact.items()}
        self.nodes, self.names, self.page_keys, self.data = [], [], [], []
        self.by_name, self.by_page = defaultdict(list), defaultdict(list)
        self.by_loose_page = defaultdict(list)
        for i, item in enumerate(items):
            name = item["name"]
            title = item.get("wiki_page") or name
            self.nodes.append(item.get("id", name))
            self.names.append(name)
            data = (exact.get(_title(title)) or exact.get(_title(name))
                    or loose.get(_key(title)) or loose.get(_key(name)) or {})
            page = _title(item.get("wiki_page") or data.get("page") or name)
            self.page_keys.append(page)
            self.data.append(data)
            self.by_name[_key(name)].append(i)
            self.by_page[page].append(i)
            self.by_loose_page[_key(page)].append(i)
        if len(set(self.nodes)) != len(self.nodes):
            raise ValueError("two items have the same id (or the same name and no id)")

    def linked(self, title):
        """Items a wiki link leads to: those on that page, or else of that name."""
        return (self.by_page.get(_title(title)) or self.by_loose_page.get(_key(title))
                or self.by_name.get(_key(title)) or [])

    def named(self, name):
        """Items a recipe means: of that name, preferring the page titled the same."""
        same = self.by_name.get(name, [])
        return ([i for i in same if _key(self.page_keys[i]) == name] or same
                or self.by_loose_page.get(name, []))


def _tags_by_signal(items):
    """signal -> one set of tags per item."""
    n = len(items.nodes)
    tags = {s: [set() for _ in range(n)] for s in SIGNALS if s != "direct_link"}
    for page, on_page in items.by_page.items():
        for i in on_page:
            tags["same_page"][i].add(page)
        # Items on one page (doses, variants) share its recipes, so read them once
        # and hand each to the item it makes.
        for recipe in items.data[on_page[0]].get("recipes") or ():
            product = _key(recipe.get("product") or items.names[on_page[0]])
            materials = {_key(m) for m in recipe.get("materials") or ()}
            made = ([i for i in on_page if _key(items.names[i]) == product]
                    or items.named(product))
            for i in {*made, *(i for m in materials for i in items.named(m))}:
                tags["recipe"][i].add(("make", product))
            for i in made:
                # Products also match on the materials they have in common.
                tags["recipe"][i] |= {("use", m) for m in materials}
                tags["skill"][i] |= {_key(s) for s in recipe.get("skills") or ()} & SKILLS

    for i, (name, page) in enumerate(zip(items.names, items.data)):
        categories = {_tag(c) for c in page.get("categories") or ()}
        links = {_key(l) for l in page.get("links") or ()}
        tags["category"][i] |= categories
        tags["template"][i] |= {_tag(t) for t in page.get("templates") or ()}
        tags["shared_links"][i] |= links
        if page.get("skills"):
            tags["skill"][i] |= {_key(s) for s in page["skills"]}
        else:
            tags["skill"][i] |= {c.removeprefix("recipes using ") for c in categories} & SKILLS
            # A page mentions many skills in passing, so links are the last resort.
            tags["skill"][i] |= set() if tags["skill"][i] else links & SKILLS
        set_name = page.get("equipment_set") or derive_set(name)
        if set_name:
            tags["equipment_set"][i].add(_key(set_name))
    return tags


def _rarity(counts, n):
    """1 for a tag on a single item, falling to 0 for a tag on every item."""
    return np.log(n / np.maximum(counts, 1)) / np.log(n)


def _tag_matrix(tag_sets, config):
    """Item x tag matrix whose row products are the damped similarities."""
    n = len(tag_sets)
    holders = defaultdict(list)
    for i, tag_set in enumerate(tag_sets):
        for tag in tag_set:
            holders[tag].append(i)
    limit = max(config.max_tag_share * n, config.min_common_items)
    kept = [h for h in holders.values() if len(h) <= limit]
    if not kept:
        return None
    counts = np.array([len(h) for h in kept])
    rows = np.concatenate([np.asarray(h) for h in kept])
    cols = np.repeat(np.arange(len(kept)), counts)
    values = np.repeat(_rarity(counts, n), counts)
    m = sparse.csr_matrix((values, (rows, cols)), shape=(n, len(kept)), dtype=np.float32)
    norms = np.sqrt(np.asarray(m.multiply(m).sum(axis=1)).ravel() + config.damping)
    scale = np.divide(1, norms, out=np.zeros_like(norms), where=norms > 0)
    m = sparse.diags(scale.astype(np.float32)) @ m
    # Tags on one item can't match anything. They count in the norms, then go.
    return m[:, np.flatnonzero(counts > 1)].tocsr()


def _link_matrix(items):
    """0.5 for a link one way, 1 for both ways, less when the target is linked by many."""
    n = len(items.nodes)
    pairs = [(i, j) for i, page in enumerate(items.data)
             for j in {j for l in page.get("links") or () for j in items.linked(l)}
             if j != i]
    if not pairs:
        return None
    rows, cols = np.array(pairs).T
    rarity = _rarity(np.bincount(cols, minlength=n), n)
    m = sparse.csr_matrix((rarity[cols] / 2, (rows, cols)), shape=(n, n), dtype=np.float32)
    return (m + m.T).tocsr()


class ItemScorer:
    """Scores any pair of items; item_graph() keeps the best matches of each."""

    def __init__(self, wiki, items=None, config=None):
        self.config = config or load_config()
        self.items = _Items(wiki, items)
        self.position = {node: i for i, node in enumerate(self.items.nodes)}
        total = sum(self.config.weights.values())
        self.shares = {s: w / total for s, w in self.config.weights.items() if w}
        self.matrices = {}
        if len(self.items.nodes) > 1:
            tags = _tags_by_signal(self.items)
            for signal in self.shares:
                self.matrices[signal] = (
                    _link_matrix(self.items) if signal == "direct_link"
                    else _tag_matrix(tags[signal], self.config))

    def _signal_scores(self, signal, rows):
        """Similarity of the given items to every item, from one signal."""
        m = self.matrices.get(signal)
        if m is None:
            return np.zeros((len(rows), len(self.items.nodes)), dtype=np.float32)
        return (m[rows] if signal == "direct_link" else m[rows] @ m.T).toarray()

    def _scores(self, rows):
        return sum(share * self._signal_scores(s, rows) for s, share in self.shares.items())

    def item_graph(self):
        """networkx Graph: a node per item, "weight" (0 to 1) on each edge."""
        graph = nx.Graph()
        nodes = self.items.nodes
        for node, name, page in zip(nodes, self.items.names, self.items.data):
            graph.add_node(node, name=name, tags=[
                re.sub(r"^Category:", "", c) for c in page.get("categories") or ()])
        n = len(nodes)
        k = min(self.config.max_neighbours or n, n - 1)
        for start in range(0, n if n > 1 else 0, ROWS_PER_CHUNK):
            rows = np.arange(start, min(start + ROWS_PER_CHUNK, n))
            scores = self._scores(rows)
            scores[np.arange(len(rows)), rows] = 0
            best = np.argpartition(scores, n - k, axis=1)[:, n - k:]
            for row, neighbours, values in zip(rows, best, np.take_along_axis(scores, best, 1)):
                for j, value in zip(neighbours, values):
                    if value > 0 and value >= self.config.min_weight:
                        graph.add_edge(nodes[row], nodes[j], weight=float(value))
            if graph.number_of_edges() > MOST_EDGES:
                raise ValueError(
                    f"more than {MOST_EDGES:,} matches, too many for this graph. Set max_neighbours to a number "
                    "such as 25 for it. The bank sorter page (web/build_data.py) has no such limit.")
        return graph

    def explain(self, a, b):
        """How much each signal adds to the score of two items, largest first."""
        i, j = self.position[a], self.position[b]
        parts = {s: float(share * self._signal_scores(s, [i])[0, j])
                 for s, share in self.shares.items()}
        return dict(sorted(((s, v) for s, v in parts.items() if v > 0), key=lambda p: -p[1]))


def build_item_graph(wiki, items=None, config=None):
    return ItemScorer(wiki, items, config).item_graph()


def closest(graph, node, count=5):
    near = ((other, data["weight"]) for other, data in graph[node].items())
    return sorted(near, key=lambda p: (-p[1], str(p[0])))[:count]


def load_wiki(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_items(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv=None):
    p = argparse.ArgumentParser(description="Score how bank items relate and save the graph.")
    p.add_argument("--wiki", type=Path, default=HERE / "data" / "wiki.json")
    p.add_argument("--items", type=Path, help="item list (default: data/items.json if it exists)")
    p.add_argument("--weights", type=Path, default=WEIGHTS_FILE)
    p.add_argument("--out", type=Path, default=HERE / "data" / "item_graph.json")
    p.add_argument("--show", action="append", default=[], metavar="ITEM",
                   help="print this item's closest matches (repeatable)")
    args = p.parse_args(argv)
    if not args.wiki.exists():
        p.error(f"{args.wiki} does not exist; collect the wiki data first, or pass "
                f"--wiki {Path('sample_data') / 'wiki_sample.json'} to try the made-up sample")
    default_items = HERE / "data" / "items.json"
    wiki = load_wiki(args.wiki)
    # The sample is a complete item list of its own.
    use_default = default_items.exists() and "_sample" not in wiki
    items_path = args.items or (default_items if use_default else None)
    if "_sample" in wiki:
        print(f"NOTE: {wiki['_sample']}")
    scorer = ItemScorer(wiki, load_items(items_path) if items_path else None,
                        load_config(args.weights))
    graph = scorer.item_graph()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(nx.node_link_data(graph, edges="links"), f, ensure_ascii=False)
    print(f"{graph.number_of_nodes()} items, {graph.number_of_edges()} edges, "
          f"{nx.number_of_isolates(graph)} items with no match -> {args.out}")

    for wanted in args.show:
        found = scorer.items.named(_key(wanted))
        if not found:
            print(f"\n{wanted}: not in the data")
            continue
        node = scorer.items.nodes[found[0]]
        print(f"\n{graph.nodes[node]['name']}")
        for other, weight in closest(graph, node):
            why = ", ".join(f"{s} {v:.2f}" for s, v in scorer.explain(node, other).items())
            print(f"  {weight:.2f}  {graph.nodes[other]['name']}  ({why})")


if __name__ == "__main__":
    main()
