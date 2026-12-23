"""All graphs here are made up; none hold real RuneScape data."""
import csv
import json
import pathlib
import random
import sys

import networkx as nx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "examples")]

from bank_tabs import MISC, export_tabs, louvain_k, main, make_tabs  # noqa: E402
from made_up_graph import made_up_graph  # noqa: E402


def with_isolates(G, n):
    G = nx.convert_node_labels_to_integers(G)
    G.add_nodes_from(range(10_000, 10_000 + n))
    return G


GRAPHS = {
    "themed": made_up_graph(),
    "fewer themes than tabs": made_up_graph(themes=6),
    "one theme": made_up_graph(themes=1),
    "mostly unconnected": made_up_graph(per_theme=10, name_only=1500, unrelated=1500),
    "no unconnected": made_up_graph(name_only=0, unrelated=0),
    "all unconnected": nx.empty_graph(500),
    "exactly 15 unconnected": nx.empty_graph(15),
    "one clique": nx.complete_graph(60),
    "clique and unconnected": with_isolates(nx.complete_graph(5), 300),
    "60 separate cliques": nx.disjoint_union_all([nx.complete_graph(5)] * 60),
    "200 separate pairs": nx.disjoint_union_all([nx.path_graph(2)] * 200),
    "ring of cliques": with_isolates(nx.connected_caveman_graph(60, 8), 200),
    "star": nx.star_graph(100),
    "path": nx.path_graph(300),
    "random sparse": nx.gnm_random_graph(400, 300, seed=3),
}


def check(G, tabs, target=15):
    assert len(tabs) == target
    assert all(tabs.values())
    assert sorted(map(str, (n for t in tabs.values() for n in t))) == sorted(map(str, G))


@pytest.mark.parametrize("G", GRAPHS.values(), ids=GRAPHS.keys())
def test_exactly_15_tabs_with_every_item_once(G):
    check(G, make_tabs(G))


@pytest.mark.parametrize("target", [1, 2, 7, 15, 40])
def test_other_targets(target):
    G = GRAPHS["themed"]
    check(G, make_tabs(G, target), target)


def test_natural_groups_are_merged_not_lumped_into_one_tab():
    """200 linked groups: a resolution low enough to give 15 would put most in one."""
    G = nx.connected_caveman_graph(200, 8)
    groups = louvain_k(G)
    assert len(groups) == 15
    assert max(map(len, groups)) < len(G) / 5


def test_names_skip_administrative_tags():
    G = made_up_graph(themes=15, name_only=0, unrelated=0)
    for n in G:
        G.nodes[n]["tags"] = ["Items", "Members' items", "Items that can be disassembled", *G.nodes[n]["tags"]]
    assert all(name.startswith("Made-up") for name in make_tabs(G))


def test_clear_clusters_are_kept_whole():
    G = made_up_graph(themes=15, name_only=0, unrelated=0)
    for members in make_tabs(G).values():
        assert len({n.split()[1] for n in members}) == 1


def test_few_tight_groups_do_not_give_one_item_tabs():
    G = nx.disjoint_union_all([nx.complete_graph(100)] * 4)
    tabs = make_tabs(G)
    check(G, tabs)
    assert min(map(len, tabs.values())) >= 12
    for members in tabs.values():
        assert len({n // 100 for n in members}) == 1


def test_unconnected_items_go_by_name_or_to_misc():
    G = made_up_graph(themes=14, name_only=80, unrelated=50)
    tabs = make_tabs(G)
    assert len(tabs[MISC]) == 50 and all(n.startswith("Oddity") for n in tabs[MISC])
    for name, members in tabs.items():
        if name != MISC:
            assert len({n.split()[1] for n in members}) == 1


def test_result_does_not_depend_on_input_order():
    G = GRAPHS["themed"]
    nodes, edges = list(G.nodes(data=True)), list(G.edges(data=True))
    random.Random(5).shuffle(nodes)
    random.Random(6).shuffle(edges)
    H = nx.Graph()
    H.add_nodes_from(nodes)
    H.add_edges_from((v, u, d) for u, v, d in edges)
    assert make_tabs(G) == make_tabs(H)


@pytest.mark.parametrize("weight", [0, -1, float("nan"), float("inf")])
def test_bad_weights_are_refused(weight):
    G = nx.path_graph(20)
    G.add_edge(0, 5, weight=weight)
    with pytest.raises(ValueError, match="weight"):
        make_tabs(G)


def test_fewer_items_than_tabs_is_refused():
    with pytest.raises(ValueError):
        make_tabs(nx.path_graph(14))


def test_command_line_export(tmp_path, monkeypatch):
    G = GRAPHS["themed"]
    source, out = tmp_path / "graph.json", tmp_path / "tabs"
    source.write_text(json.dumps(nx.node_link_data(G, edges="links")))
    monkeypatch.setattr(sys, "argv", ["bank_tabs.py", str(source), "--out", str(out)])
    main()
    with open(f"{out}.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    assert sorted(r["item_name"] for r in rows) == sorted(G)
    assert len({r["tab_name"] for r in rows}) == len({r["tab"] for r in rows}) == 15
    data = json.loads(pathlib.Path(f"{out}.json").read_text())
    assert {t["name"]: [i["id"] for i in t["items"]] for t in data} == make_tabs(G)


def test_ids_with_name_attribute_are_exported(tmp_path):
    G = nx.relabel_nodes(nx.complete_graph(20), lambda i: 1000 + i)
    nx.set_node_attributes(G, {n: f"Item {n}" for n in G}, "name")
    export_tabs(G, make_tabs(G), tmp_path / "tabs")
    with open(tmp_path / "tabs.csv", newline="") as f:
        assert all(r["item_name"] == f"Item {r['item_id']}" for r in csv.DictReader(f))
