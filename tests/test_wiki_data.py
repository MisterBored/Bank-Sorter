"""Runs the collector against a local stand-in for the wiki API, using SAMPLE data."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import wiki_data

SAMPLE = json.loads((Path(__file__).parent / "sample_wiki.json").read_text())
PROPS = ("categories", "templates")


def answer(q):
    """Answer like MediaWiki, returning one property per response to force continuation."""
    out = {"normalized": [], "redirects": [], "pages": []}
    step = int(q.get("sample_step", 0))
    titles = []
    for t in q["titles"].split("|"):
        if t[0].islower():
            out["normalized"].append({"from": t, "to": t[0].upper() + t[1:]})
            t = t[0].upper() + t[1:]
        if t in SAMPLE["redirects"]:
            out["redirects"].append({"from": t, "to": SAMPLE["redirects"][t]})
            t = SAMPLE["redirects"][t]
        if t not in titles:
            titles.append(t)
    for t in titles:
        page = SAMPLE["pages"].get(t)
        if page is None:
            out["pages"].append({"title": t, "missing": True})
        else:
            prop = PROPS[step]
            entry = {"title": t, prop: [{"title": x} for x in page[prop]]}
            if step == 0:
                entry["revisions"] = [{"slots": {"main": {"content": page.get("wikitext", "")}}}]
            out["pages"].append(entry)
    data = {"query": out}
    if step < 1:
        data["continue"] = {"sample_step": step + 1, "continue": "||"}
    return data


@pytest.fixture
def wiki():
    class Handler(BaseHTTPRequestHandler):
        requests, planned = [], []  # planned: (status, headers, body) to send first

        def do_GET(self):
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            self.requests.append(q)
            status, headers, body = self.planned.pop(0) if self.planned else (200, {}, answer(q))
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{server.server_port}/api.php"
    yield Handler
    server.shutdown()
    server.server_close()


def run(wiki, names, tmp_path, sleeps=None):
    return wiki_data.collect(names, tmp_path / "cache.jsonl", api=wiki.url, log=lambda *_: None,
                             sleep=(sleeps if sleeps is not None else []).append)


def test_merges_continuation_redirects_and_missing(wiki, tmp_path):
    got = run(wiki, ["Sample sword", "sample old sword", "Sample old sword", "Sample nothing"], tmp_path)
    sword = SAMPLE["pages"]["Sample sword"]
    assert got["Sample sword"]["links"] == ["Sample bar", "Sample hilt", "Sample shield"]
    for name in ("Sample sword", "sample old sword", "Sample old sword"):
        assert got[name]["page"] == "Sample sword"
        for f in PROPS:
            assert got[name][f] == sorted(sword[f])
    assert got["Sample nothing"] == {"page": None, "categories": [], "templates": [], "links": [], "recipes": []}


def test_recipes(wiki, tmp_path):
    assert run(wiki, ["Sample sword"], tmp_path)["Sample sword"]["recipes"] == [
        {"product": "Sample sword", "materials": ["Sample bar", "Sample hilt"], "skills": ["Smithing"]},
        {"product": "Sample sword", "materials": ["Sample bar"], "skills": ["Smithing", "Magic"]}]


def test_shared_names_keep_every_page():
    items = [("Vial", "Vial (quest)"), ("Vial", "Vial"), ("Dose (3)", "Dose"), ("Dose (4)", "Dose"),
             ("Key", "Key (a)"), ("Key", "Key (b)"),
             ("Poison (3)", "Poison (old)"), ("Poison (4)", "Poison"), ("Poison (3)", "Poison")]
    keys = wiki_data.key_items(items)
    assert all(keys.get(title, keys[name]) == title for name, title in items)
    assert keys == {
        "Vial": "Vial", "Vial (quest)": "Vial (quest)", "Dose (3)": "Dose", "Dose (4)": "Dose",
        "Key": "Key (a)", "Key (b)": "Key (b)",
        "Poison (3)": "Poison (old)", "Poison (4)": "Poison", "Poison": "Poison"}


def test_batches_and_pauses(wiki, tmp_path):
    sleeps = []
    run(wiki, [f"Sample {i}" for i in range(120)], tmp_path, sleeps)
    sizes = [len(q["titles"].split("|")) for q in wiki.requests if "sample_step" not in q]
    assert sizes == [50, 50, 20]
    assert len(sleeps) == len(wiki.requests) - 1


def test_retries_then_succeeds(wiki, tmp_path):
    wiki.planned += [(429, {"Retry-After": "30"}, {}), (503, {}, {}),
                     (200, {}, {"error": {"code": "maxlag", "info": "lagged"}})]
    sleeps = []
    assert run(wiki, ["Sample bar"], tmp_path, sleeps)["Sample bar"]["page"] == "Sample bar"
    assert sleeps[:3] == [30, 4, 8]


def test_permanent_error_is_not_retried(wiki, tmp_path):
    wiki.planned.append((403, {}, {}))
    with pytest.raises(wiki_data.WikiError):
        run(wiki, ["Sample bar"], tmp_path)
    assert len(wiki.requests) == 1


def test_resumes_after_interruption(wiki, tmp_path):
    names = [f"Sample {i}" for i in range(60)]
    run(wiki, names[:50], tmp_path)
    with (tmp_path / "cache.jsonl").open("a") as f:
        f.write('{"name": "Sample 50", "pa')  # killed while writing
    wiki.requests.clear()
    assert len(run(wiki, names, tmp_path)) == 60
    assert wiki.requests[0]["titles"].split("|") == names[50:]
    wiki.requests.clear()
    run(wiki, names, tmp_path)
    assert wiki.requests == []


def test_unanswered_title_is_an_error_not_a_missing_page(wiki, tmp_path):
    wiki.planned.append((200, {}, {"query": {"pages": []}}))
    with pytest.raises(wiki_data.WikiError, match="left out"):
        run(wiki, ["Sample bar"], tmp_path)
    assert (tmp_path / "cache.jsonl").read_text() == ""


def test_illegal_title_is_not_requested(wiki, tmp_path):
    assert run(wiki, ["Sample | bar"], tmp_path)["Sample | bar"]["page"] is None
    assert wiki.requests == []


@pytest.mark.parametrize("name,text", [
    ("items.json", '[{"id": 1, "name": "Sample bar", "wiki_page": "Sample  bar"}, {"id": 2, "name": "Sample ambiguous"}]'),
    ("items.csv", "id,name\n1,Sample bar\n2,Sample ambiguous\n"),
    ("items.txt", "Sample bar\n\nSample ambiguous\n"),
])
def test_command_writes_data_and_counts(wiki, tmp_path, name, text):
    (tmp_path / name).write_text(text)
    wiki_data.main(["--items", str(tmp_path / name), "--out", str(tmp_path), "--api", wiki.url, "--delay", "0"])
    assert set(json.loads((tmp_path / "wiki.json").read_text())) == {"Sample bar", "Sample ambiguous"}
    summary = json.loads((tmp_path / "wiki_summary.json").read_text())
    assert (summary["items"], summary["no_page"], summary["page_without_infobox"]) == (2, 0, 1)
