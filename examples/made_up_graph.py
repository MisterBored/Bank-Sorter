"""MADE-UP DATA. Not real RuneScape wiki data or real association scores.

Builds an invented item graph to exercise bank_tabs.py until the real one
exists. Run it to write made_up_graph.json, which bank_tabs.py can read.
"""
import json
import pathlib
import random

import networkx as nx

THEMES = [
    "Potion", "Rune", "Arrow", "Ore", "Bar", "Log", "Fish", "Seed", "Herb", "Gem",
    "Helmet", "Shield", "Sword", "Staff", "Cape", "Ring", "Hide", "Bone", "Scroll", "Teleport",
]


def made_up_graph(themes=20, per_theme=30, name_only=100, unrelated=100, seed=1):
    """Themed, linked items, plus unconnected ones with and without a theme in their name."""
    rng = random.Random(seed)
    G = nx.Graph()
    for theme in THEMES[:themes]:
        members = [f"Fake {theme.lower()} {i}" for i in range(per_theme)]
        G.add_nodes_from(members, tags=[f"Made-up {theme.lower()}s"])
        for i, u in enumerate(members):
            for v in members[i + 1:]:
                if rng.random() < 0.4:
                    G.add_edge(u, v, weight=round(rng.uniform(0.4, 1), 2))
    linked = list(G)
    for _ in range(len(linked) // 2 if themes > 1 else 0):  # weak links between themes
        u, v = rng.sample(linked, 2)
        if not G.has_edge(u, v):
            G.add_edge(u, v, weight=0.1)
    for i in range(name_only):
        G.add_node(f"Unlinked {rng.choice(THEMES[:themes]).lower()} {i}")
    for i in range(unrelated):
        G.add_node(f"Oddity {i}")
    return G


if __name__ == "__main__":
    path = pathlib.Path(__file__).with_name("made_up_graph.json")
    path.write_text(json.dumps(nx.node_link_data(made_up_graph(), edges="links")))
    print(path)
