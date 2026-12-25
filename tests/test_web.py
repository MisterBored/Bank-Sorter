"""Tests for the item grouping page. The JavaScript runs in Node; skipped without it."""
import dataclasses
import json
import shutil
import subprocess
import sys
from pathlib import Path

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
const { openData, ...rest } = await import(process.argv[1]);
const tools = { ...rest, ...await import(process.argv[1].replace('grouping', 'whole_game')) };
let input = '';
for await (const part of process.stdin) input += part;
const { data, code } = JSON.parse(input);
const db = openData(data);
const out = await new Function('db', 'tools', `return ${code}`)(db, tools);
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def scorer():
    return association.ItemScorer(WIKI, ITEMS)


@pytest.fixture(scope="module")
def js(scorer):
    data = build_data.build(WIKI, ITEMS, association.load_config())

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


GAME = """(settings => {
  const run = tools.sortGame(tools.tune(db, settings));
  for (;;) { const next = run.next(); if (next.done) return next.value; }
})(%s)"""


def with_settings(weights=None, **tuning):
    config = dataclasses.asdict(association.load_config())
    saved = config.pop("weights")
    return {"weights": {**saved, **(weights or {})}, "tuning": {**config, **tuning}}


@pytest.mark.parametrize("neighbours", [0, 3])
def test_the_whole_game_is_sorted_into_each_number_of_tabs(js, neighbours):
    game = js(GAME % json.dumps(with_settings(max_neighbours=neighbours)))
    assert len(game["tabs"]) == 15
    names = [i["name"] for i in ITEMS]
    for count, split in enumerate(game["tabs"], 1):
        # The made-up items have about four themes, so high counts give fewer tabs.
        assert len(split) == count if count <= len(THEMES) else len(split) <= count
        assert sorted(i for t in split for i in t["items"]) == list(range(len(ITEMS)))
        assert all(t["name"] and set(t["examples"]) <= set(t["items"]) for t in split)
    for split in (game["tabs"][3], game["natural"]):
        assert all(any(set(theme) <= {names[i] for i in t["items"]} for t in split) for theme in THEMES.values())


def test_the_whole_game_uses_the_same_links_as_python(js):
    for neighbours in (0, 3):
        config = dataclasses.replace(association.load_config(), max_neighbours=neighbours)
        graph = association.build_item_graph(WIKI, ITEMS, config)
        assert js(GAME % json.dumps(with_settings(max_neighbours=neighbours)))["links"] == graph.number_of_edges()


def test_changed_settings_match_python(js):
    changed = with_settings({"skill": 0.0, "category": 9.0}, damping=0.6, min_common_items=2, max_tag_share=0.2)
    config = association.Config(weights=changed["weights"], **changed["tuning"])
    theirs = association.ItemScorer(WIKI, ITEMS, config)._scores(list(range(len(ITEMS))))
    ours = js(f"tools.scoreList(tools.tune(db, {json.dumps(changed)}), [...Array({len(ITEMS)}).keys()]).map(r => [...r])")
    for i, row in enumerate(theirs):
        row[i] = 0
        assert ours[i] == pytest.approx(row.tolist(), abs=1e-5)


def test_groups_survive_packing(js):
    groups = [{"name": "A", "examples": [2], "ties": [4], "items": [0, 2]},
              {"name": "B", "examples": [3], "ties": [0.5, 1], "items": [3]}]
    assert js(f"tools.unpackGroups(tools.packGroups(5, {json.dumps(groups)}))") == groups


def test_blocks_are_arranged_with_their_closest():
    script = "import(process.argv[1]).then(t => console.log(JSON.stringify(t.arrange([0,5,0,1, 5,0,0,0, 0,0,0,5, 1,0,5,0], 4, 2))))"
    done = subprocess.run(["node", "-e", script, (ROOT / "web" / "whole_game.js").as_uri()],
                          capture_output=True, text=True, timeout=30, check=True)
    a, b, c, d = json.loads(done.stdout)
    assert a == b != c == d


def test_a_score_is_explained_by_the_same_signals_as_python(js, scorer):
    pairs = [(a, b) for a in range(len(ITEMS)) for b in range(a)]
    ours = js(f"{json.dumps(pairs)}.map(([a, b]) => tools.explain(db, a, b))")
    for (a, b), parts in zip(pairs, ours):
        theirs = scorer.explain(scorer.items.nodes[a], scorer.items.nodes[b])
        assert parts == pytest.approx(theirs, abs=1e-5)


def test_matches_in_the_whole_game_are_the_highest_scores(js, scorer):
    row = scorer._scores([5])[0].tolist()
    row[5] = 0
    ours = js("tools.matchesOf(db, 5, 3)")
    assert [v for _, v in ours] == pytest.approx(sorted(row, reverse=True)[:3], abs=1e-5)
    assert all(row[j] == pytest.approx(v, abs=1e-5) for j, v in ours)


def test_ties_between_groups_add_up_to_all_links(js):
    settings = with_settings(max_neighbours=0)
    game = js(GAME % json.dumps(settings))
    scores = js(f"tools.scoreList(db, [...Array({len(ITEMS)}).keys()]).map(r => [...r])")
    total = sum(v for row in scores for v in row if v >= settings["tuning"]["min_weight"])
    for split in game["tabs"][:4]:
        ties = [g["ties"] for g in split]
        assert [len(t) for t in ties] == list(range(1, len(ties) + 1))
        assert sum(t[-1] + 2 * sum(t[:-1]) for t in ties) == pytest.approx(total, rel=0.02)


FIT = """(async () => {
  const fit = await import(process.argv[1].replace('grouping', 'fit'));
  const run = fit.fitWeights(db, %s);
  for (;;) { const next = run.next(); if (next.done) return next.value; }
})()"""


def fit(js, corrections, settings):
    return js(FIT % json.dumps({"settings": settings, "items": list(range(len(ITEMS))), "corrections": corrections, "count": 0}))


def test_weights_are_worked_out_from_corrections(js):
    # Only the shared category and template tie the themes, and both start at 0.
    start = with_settings({"category": 0.0, "template": 0.0, "direct_link": 5.0})
    themes = [[i for i, item in enumerate(ITEMS) if item["name"] in names and i] for names in THEMES.values()]
    corrections = [{"item": i, "belongs": [j for j in theme if j != i], "away": []} for theme in themes for i in theme[:3]]
    found = fit(js, corrections, start)
    assert found["fitted"] >= found["now"] and found["fitted"] == len(corrections) - len(found["unmet"])
    assert all(0 <= w <= 10 for w in found["weights"].values()) and any(found["weights"].values())


def test_a_correction_no_weights_can_meet_is_named(js):
    names = [i["name"] for i in ITEMS]
    wrong = {"item": names.index("Tuna"), "belongs": [names.index("Coal")], "away": [names.index("Lobster"), names.index("Swordfish")]}
    right = [{"item": names.index(a), "belongs": [names.index(b)], "away": []} for a, b in
             [("Lobster", "Swordfish"), ("Iron ore", "Coal"), ("Tin ore", "Coal"), ("Bowstring", "Yew longbow")]]
    found = fit(js, [*right, wrong], with_settings())
    assert [4, False] in found["unmet"]


def test_a_moved_item_must_leave_its_old_group(js):
    call = "(async () => { const f = await import(process.argv[1].replace('grouping', 'fit')); return %s; })()"
    move = json.dumps({"item": 0, "belongs": [1, 2], "away": [3, 4]})
    assert js(call % f"[[0,0,0,1,1], [0,0,0,0,0], [1,0,0,1,1]].map((o) => f.isMet(o, {move}))") == [True, False, False]
    assert js(call % "f.changed([0,0,0,1,1], [5,5,6,6,6])") == 1
