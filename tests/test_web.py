"""Tests for the item grouping page. The JavaScript runs in Node; skipped without it."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import networkx as nx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "web")]
import association  # noqa: E402
import build_data  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")

THEMES = {
    "Potions": ["Attack potion (3)", "Prayer potion (4)", "Super restore (4)", "Overload (4)", "Antifire (4)"],
    "Fish": ["Raw shark", "Shark", "Lobster", "Swordfish", "Tuna"],
    "Ores": ["Iron ore", "Coal", "Mithril ore", "Runite ore", "Tin ore"],
    "Bows": ["Yew longbow", "Magic shortbow", "Oak longbow", "Bowstring", "Maple longbow (unstrung)"],
}
WIKI = {
    name: {"categories": [f"Category:{theme}", "Category:Items"], "templates": [f"{theme} table"],
           "links": [names[i - 1], "Bank"]}
    for theme, names in THEMES.items() for i, name in enumerate(names)
}
# Two items called Shark: the one on the page of that name is meant.
ITEMS = [{"id": 1, "name": "Shark", "wiki_page": "Shark (museum)"}] + [
    {"id": 100 + i, "name": n, "wiki_page": n} for i, n in enumerate(WIKI)]
CALL = """
const { openData, ...tools } = await import(process.argv[1]);
let input = '';
for await (const part of process.stdin) input += part;
const { data, code } = JSON.parse(input);
const db = openData(data);
const out = new Function('db', 'tools', `return ${code}`)(db, tools);
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def scorer():
    return association.ItemScorer(WIKI, ITEMS)


@pytest.fixture(scope="module")
def js(scorer):
    data = build_data.build(WIKI, ITEMS, scorer.item_graph(), association.load_config())

    def call(code):
        done = subprocess.run(
            ["node", "--input-type=module", "-e", CALL, (ROOT / "web" / "grouping.js").as_uri()],
            input=json.dumps({"data": data, "code": code}), capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)
    return call


def read(js, text):
    return js(f"(r => ({{...r, items: r.items.map(i => db.ids[i])}}))(tools.readList(db, {json.dumps(text)}))")


def item_id(name):
    return next(i["id"] for i in ITEMS if i["wiki_page"] == name)


def test_scores_match_python(js, scorer):
    n = len(ITEMS)
    ours = js(f"tools.scoreList(db, [...Array({n}).keys()]).map(r => [...r])")
    theirs = scorer._scores(list(range(n)))
    for i in range(n):
        theirs[i][i] = 0
        assert ours[i] == pytest.approx(theirs[i].tolist(), abs=1e-5)


@pytest.mark.parametrize("line, name", [
    ("Shark", "Shark"), ("shark x 1,200", "Shark"), ("250 x Shark", "Shark"), ("Shark (12)", "Shark"),
    ("- Coal: 30k", "Coal"), ("bow string", "Bowstring"), ("prayer potion(4)", "Prayer potion (4)"),
    ("Maple longbow (u)", "Maple longbow (unstrung)"), ("Prayer potion (4) x 7", "Prayer potion (4)"),
    ("1,Fishy things,385,Shark", "Shark"),
])
def test_reads_one_line(js, line, name):
    assert read(js, line) == {"items": [item_id(name)], "unknown": [], "repeats": 0}


def test_reads_ids_repeats_and_unknown_names(js):
    found = read(js, f"{item_id('Coal')}\nShark, coal; Tuna\n\nSharq\nIron ore, Nonsense")
    assert found["items"] == [item_id(n) for n in ("Coal", "Shark", "Tuna", "Iron ore")]
    assert found["unknown"] == ["Sharq", "Nonsense"]
    assert found["repeats"] == 1


def test_suggests_a_name_for_a_typo(js):
    assert js("tools.suggest(db, 'Lobstr').map(i => db.names[i])") == ["Lobster"]


def test_natural_groups_follow_the_themes(js):
    text = "\n".join(WIKI)
    result = js(f"tools.groupList(db, tools.readList(db, {json.dumps(text)}).items)")
    names = [i["name"] for i in ITEMS]
    assert {g["name"]: {names[i] for i in g["items"]} for g in result["natural"]} == {
        theme: set(members) for theme, members in THEMES.items()}


@pytest.mark.parametrize("count", [1, 2, 3, 4, 7, 15, 50])
def test_sorts_into_the_number_of_tabs_asked_for(js, count):
    n = len(ITEMS)
    result = js(f"tools.groupList(db, [...Array({n}).keys()], {count})")
    assert len(result["tabs"]) == min(count, n)
    assert all(t["items"] for t in result["tabs"])
    for groups in (result["natural"], result["tabs"]):
        assert sorted(i for g in groups for i in g["items"]) == list(range(n))


def test_tabs_are_not_limited_to_whole_natural_groups(js):
    """a and b are close, c and d are close, and e sits between: its place can depend on the count."""
    scores = [[0, .9, 0, 0, .3], [.9, 0, 0, 0, .3], [0, 0, 0, .9, .31], [0, 0, .9, 0, .31], [.3, .3, .31, .31, 0]]
    split = {c: sorted(sorted(g) for g in js(f"tools.splitInto({scores}, 0.01, {c})")) for c in (2, 3, 5)}
    assert split[2] == [[0, 1], [2, 3, 4]]
    assert split[3] == [[0, 1], [2, 3], [4]]
    assert split[5] == [[0], [1], [2], [3], [4]]


def test_settling_moves_a_misplaced_item_and_empties_no_group(js):
    links = "[[1,1],[0,1]],[[0,1],[2,1]],[[0,1],[1,1]],[[4,1]],[[3,1]]"
    code = f"(owner => {{ tools.settle([{links}].map(l => new Map(l)), owner, 1); return owner; }})"
    assert js(code.replace("[[1,1],[0,1]]", "[[1,1],[2,1]]") + "([0, 0, 1, 1, 1])") == [0, 0, 0, 1, 1]
    assert len(set(js(code.replace("[[1,1],[0,1]]", "[[1,1],[2,1]]") + "([0, 0, 1, 2, 3])"))) == 4


def test_empty_and_single_lists(js):
    assert js("tools.groupList(db, [])") == {"natural": [], "tabs": []}
    assert [t["items"] for t in js("tools.groupList(db, [3])")["tabs"]] == [[3]]
    assert js("tools.louvain([new Map(), new Map()])") == [0, 1]


def test_reads_the_list_from_the_plugin(js):
    ids = {i["name"]: i["id"] for i in ITEMS}
    text = f"bank-ids: {ids['Lobster']} {ids['Coal']} endbank-ids: {ids['Tuna']} 999999 end\nCoal"
    out = js(f"(r => ({{...r, names: r.items.map(i => db.names[i])}}))(tools.readList(db, {json.dumps(text)}))")
    assert out["names"] == ["Lobster", "Coal", "Tuna"]
    assert out["unknown"] == ["item number 999999"] and out["repeats"] == 1
    assert js("tools.suggest(db, 'item number 999999')") == []


def test_a_cut_plugin_list_does_not_add_a_wrong_item(js):
    ids = {i["name"]: i["id"] for i in ITEMS}
    out = js(f"tools.readList(db, 'bank-ids: {ids['Lobster']} 1')")
    assert len(out["items"]) == 1 and out["unknown"] == ["the rest of a list that was cut short"]


def test_the_whole_game_is_sorted_into_each_number_of_tabs(js):
    tabs = js("db.tabs")
    assert len(tabs) == 15
    for count, split in enumerate(tabs, 1):
        # The made-up items have about four themes, so high counts give fewer tabs.
        assert len(split) == count if count <= len(THEMES) else len(split) <= count
        assert sorted(i for t in split for i in t["items"]) == list(range(len(ITEMS)))
        assert all(t["name"] and t["examples"] for t in split)
    names = [i["name"] for i in ITEMS]
    four = [{names[i] for i in t["items"]} for t in tabs[3]]
    assert all(any(set(theme) <= t for t in four) for theme in THEMES.values())


def test_items_settle_in_the_group_they_are_tied_to():
    graph = nx.Graph()
    graph.add_weighted_edges_from([*((a, b, 1) for g in ("abc", "xyz") for a in g for b in g if a < b), ("c", "x", 0.1)])
    settled = build_data._settle(graph, [{"a", "b"}, {"c", "x", "y", "z"}])
    assert settled == [set("abc"), set("xyz")]
