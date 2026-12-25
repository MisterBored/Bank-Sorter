import dataclasses
import json
import sys
from pathlib import Path

import networkx as nx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import association as a

SAMPLE = ROOT / "sample_data" / "wiki_sample.json"


@pytest.fixture(scope="module")
def sample():
    return a.load_wiki(SAMPLE)


def only(signal, **tuning):
    config = a.load_config()
    return dataclasses.replace(config, weights={signal: 1.0}, **tuning)


def weight(graph, x, y):
    return graph[x][y]["weight"] if graph.has_edge(x, y) else 0


def filler(n):
    return {f"Filler {i}": {} for i in range(n)}


def test_every_item_is_a_node_even_without_data(sample):
    names = [k for k in sample if not k.startswith("_")]
    items = [{"id": i, "name": n} for i, n in enumerate([*names, "Not on the wiki"])]
    g = a.build_item_graph(sample, items)
    assert set(g) == {i["id"] for i in items}
    assert g.nodes[0]["name"] == names[0] and g.nodes[0]["tags"]
    assert g.degree(len(names)) == 0
    assert all(0 < w <= 1 for _, _, w in g.edges(data="weight"))
    assert nx.number_of_selfloops(g) == 0


def test_items_past_the_old_500_limit_are_scored():
    wiki = {f"Item {i}": {"categories": [f"Pair {i // 2}"]} for i in range(1200)}
    g = a.build_item_graph(wiki)
    assert g.number_of_edges() == 600
    assert g.has_edge("Item 1198", "Item 1199")


@pytest.mark.parametrize("item, expected", [
    ("Rune platebody", {"Rune platelegs", "Rune full helm", "Rune kiteshield"}),
    ("Bandos tassets", {"Bandos chestplate", "Bandos boots"}),
    ("Super restore (3)", {"Snapdragon potion (unf)", "Red spiders' eggs"}),
    ("Raw shark", {"Shark"}),
])
def test_closest_matches_make_sense(sample, item, expected):
    # Weights that favour what items are made from, whatever association_weights.toml says now.
    weights = dict(same_page=5, equipment_set=5, recipe=4, direct_link=2, category=2, template=1, shared_links=1, skill=1)
    g = a.build_item_graph(sample, config=dataclasses.replace(a.load_config(), weights=weights))
    assert {n for n, _ in a.closest(g, item, len(expected))} == expected


def test_common_tags_count_for_less():
    wiki = filler(100)
    wiki |= {f"Common {i}": {"categories": ["Common"]} for i in range(30)}
    wiki |= {f"Rare {i}": {"categories": ["Rare"]} for i in range(2)}
    g = a.build_item_graph(wiki, config=only("category", max_neighbours=200))
    assert weight(g, "Rare 0", "Rare 1") > 1.5 * weight(g, "Common 0", "Common 1") > 0


def test_near_universal_tags_are_ignored():
    wiki = {f"Item {i}": {"categories": ["Items"]} for i in range(100)}
    assert a.build_item_graph(wiki, config=only("category")).number_of_edges() == 0


def test_recipe_ties_materials_product_and_shared_materials():
    wiki = filler(50) | {
        "Herb": {}, "Egg": {},
        "Potion": {"recipes": [{"product": "Potion", "materials": ["Herb", "Egg"]}]},
        "Mix": {"recipes": [{"product": "Mix", "materials": ["herb"]}]},
    }
    g = a.build_item_graph(wiki, config=only("recipe"))
    for x, y in [("Herb", "Potion"), ("Herb", "Egg"), ("Herb", "Mix"), ("Potion", "Mix")]:
        assert g.has_edge(x, y)
    assert not g.has_edge("Egg", "Mix")


def test_items_sharing_a_name_use_their_own_page():
    wiki = filler(50) | {"Stones": {"categories": ["Rocks"]},
                         "Stones (quest)": {"categories": ["Quest"]},
                         "Pebble": {"categories": ["Rocks"]}, "Letter": {"categories": ["Quest"]}}
    items = [{"id": 1, "name": "Stones", "wiki_page": "Stones"},
             {"id": 2, "name": "Stones", "wiki_page": "Stones (quest)"},
             {"id": 3, "name": "Pebble"}, {"id": 4, "name": "Letter"}]
    g = a.build_item_graph(wiki, items, only("category"))
    assert set(map(frozenset, g.edges)) == {frozenset({1, 3}), frozenset({2, 4})}


def test_pages_that_differ_only_by_case_stay_apart():
    wiki = filler(50) | {"Disk of returning": {"categories": ["Toys"]},
                         "Disk of Returning": {"categories": ["Quest"]},
                         "Ball": {"categories": ["Toys"]}, "Letter": {"categories": ["Quest"]}}
    items = [{"id": 1, "name": "Disk of returning"}, {"id": 2, "name": "Disk of Returning"},
             {"id": 3, "name": "Ball"}, {"id": 4, "name": "Letter"}]
    g = a.build_item_graph(wiki, items, only("category"))
    assert set(map(frozenset, g.edges)) == {frozenset({1, 3}), frozenset({2, 4})}
    assert not a.build_item_graph(wiki, items, only("same_page")).edges


def test_doses_share_a_page_but_only_the_product_gets_the_recipe():
    wiki = filler(50) | {
        "Brew": {"recipes": [{"product": "Brew (3)", "materials": ["Herb"], "skills": ["Herblore"]}]},
        "Herb": {}}
    items = [{"id": 3, "name": "Brew (3)", "wiki_page": "Brew"},
             {"id": 4, "name": "Brew (4)", "wiki_page": "Brew"}, {"id": 9, "name": "Herb"}]
    assert set(map(frozenset, a.build_item_graph(wiki, items, only("recipe")).edges)) == {frozenset({3, 9})}
    assert a.build_item_graph(wiki, items, only("same_page")).has_edge(3, 4)


def test_direct_links_count_more_both_ways():
    wiki = filler(50) | {"A": {"links": ["B"]}, "B": {"links": ["a"]},
                         "C": {"links": ["D"]}, "D": {}}
    g = a.build_item_graph(wiki, config=only("direct_link"))
    assert weight(g, "A", "B") == pytest.approx(2 * weight(g, "C", "D"))


@pytest.mark.parametrize("name, expected", [
    ("Bandos tassets", "bandos"), ("Rune full helm", "rune"),
    ("Rune platebody (g)", "rune (g)"), ("Dharok's helm 75", "dharok's"), ("Lobster", None), ("Cape", None),
])
def test_set_from_name(name, expected):
    assert a.derive_set(name) == expected


def test_skill_from_links_or_stated():
    wiki = filler(20) | {"A": {"links": ["Herblore"]}, "B": {"categories": ["Category:Recipes using Herblore"]},
                         "C": {"skills": ["Herblore"]}}
    g = a.build_item_graph(wiki, config=only("skill"))
    assert g.has_edge("A", "B") and g.has_edge("B", "C")


def test_explain_adds_up_to_the_edge_weight(sample):
    s = a.ItemScorer(sample)
    g = s.item_graph()
    parts = s.explain("Rune platebody", "Rune platelegs")
    assert sum(parts.values()) == pytest.approx(weight(g, "Rune platebody", "Rune platelegs"))
    assert next(iter(parts)) == "equipment_set"


@pytest.mark.parametrize("wiki", [{}, {"Only item": {"categories": ["X"]}}])
def test_tiny_inputs(wiki):
    assert set(a.build_item_graph(wiki)) == set(wiki)


def test_weights_file_rejects_typos(tmp_path):
    bad = tmp_path / "w.toml"
    bad.write_text(a.WEIGHTS_FILE.read_text().replace("recipe ", "recipes "))
    with pytest.raises(ValueError, match="recipes"):
        a.load_config(bad)


def test_command_line_output_loads_back(tmp_path, capsys):
    out = tmp_path / "graph.json"
    a.main(["--wiki", str(SAMPLE), "--out", str(out), "--show", "rune platebody"])
    g = nx.node_link_graph(json.loads(out.read_text()), edges="links")
    assert g.number_of_nodes() == len(a.load_wiki(SAMPLE)) - 1
    assert "tags" in g.nodes["Rune platebody"]
    printed = capsys.readouterr().out
    assert "MADE-UP SAMPLE" in printed and "Rune platelegs" in printed


def test_too_many_matches_for_the_graph_are_refused(monkeypatch):
    monkeypatch.setattr(a, "MOST_EDGES", 10)
    wiki = {f"Item {i}": {"categories": ["Same"]} for i in range(20)} | filler(20)
    config = dataclasses.replace(a.load_config(), max_neighbours=0)
    with pytest.raises(ValueError, match="max_neighbours"):
        a.build_item_graph(wiki, config=config)
