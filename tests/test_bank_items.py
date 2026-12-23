"""Tests for bank_items.py. All rows here are MADE-UP SAMPLE DATA, not real game data."""
import json
import re
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parents[1]))
import bank_items as b


def row(name, item_id, **kw):
    return {"page_name": name, "page_name_sub": name, "item_name": name,
            "item_id": item_id, "tradeable": True, **kw}


SAMPLE = [
    row("Sample sword", [1]),
    row("Sample cape", ["2", "3"], tradeable=False),
    row("Sample quest prop", [4], bankable=False),
    row("Sample removed hat", [5], json='{"removal_date": "[[1 May]] [[2010]]"}'),
    row("Sample without id", None),
    row("Sample token", [6], json="{&quot;tradeable&quot;: &quot;[[restricted trade items|restricted]]&quot;}"),
    row("Sample mystery", [7], tradeable=None),
    row("Sample dungeon axe", [8], json='{"restriction": "dungeoneering"}'),
    row("Sample gone boots", [10], json='{"restriction": "removed"}'),
    row("Sample table", [11], tradeable=False),
    row("Sample old aura", [12], **{"Category:Removed content": True}),
    row("Sample unused prop", [13], **{"Category:Unobtainable items": True}),
    row("Sample salvage", [14], **{"Category:Unobtainable items": True}),
    row("Sample &#39;party&#39; hat", [15], **{"Category:Discontinued content": True}),
]


class Reply:
    def __init__(self, body=None, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        if self.body is None:
            raise ValueError("empty")
        return self.body


class FakeSession:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0

    def get(self, *a, **k):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeWiki:
    """Serves rows by the limit and offset in the query."""

    def __init__(self, rows, fail_at=None):
        self.rows, self.fail_at, self.calls = rows, fail_at, 0

    def get(self, url, params=None, **k):
        self.calls += 1
        if self.calls == self.fail_at:
            return Reply(status=403)
        limit, offset = map(int, re.search(r"limit\((\d+)\)\.offset\((\d+)\)", params["query"]).groups())
        return Reply({"bucket": self.rows[offset:offset + limit]})


def fetcher(tmp_path, session, **kw):
    waits = []
    f = b.Fetcher(tmp_path, session=session, sleep=waits.append, **kw)
    return f, waits


def test_build_items_and_summary():
    ge = {"Sample sword": 1, "Sample removed hat": 5, "Sample lost": 9, "Sample table": 11,
          "Sample salvage": 14}
    items, gaps = b.build_items(SAMPLE, ge)
    assert {i["id"]: i["tradeable"] for i in items} == {
        1: True, 2: False, 3: False, 6: False, 7: None, 9: True, 11: True,
        14: True, 15: True}
    assert [i["id"] for i in items if i["restricted_trade"]] == [6]
    assert gaps["excluded_rows"] == {"marked not bankable": 1, "removed from the game": 3,
                                     "never obtainable by players": 1,
                                     "exists only inside Daemonheim": 1}
    assert gaps["bankable_rows_without_id"] == ["Sample without id"]
    assert gaps["added_from_grand_exchange_without_wiki_row"] == {"Sample lost": 9}
    assert gaps["set_tradeable_because_on_grand_exchange"] == ["Sample table"]
    assert gaps["grand_exchange_ids_excluded"] == {"Sample removed hat": 5}
    s = b.summarise(items, gaps, ge)
    assert (s["total"], s["tradeable"], s["untradeable"], s["tradeable_unknown"]) == (9, 5, 3, 1)
    assert items[-1]["name"] == "Sample 'party' hat" and items[-1]["discontinued"]


def test_shared_id_kept_once_and_conflict_reported():
    items, gaps = b.build_items([row("Sample a", [1]), row("Sample b", [1], tradeable=False)])
    assert len(items) == 1
    assert gaps["ids_with_conflicting_tradeable"] == [1]


def test_retries_then_succeeds(tmp_path):
    s = FakeSession([requests.ConnectionError("x"), Reply(status=429, headers={"Retry-After": "30"}),
                     Reply(None), Reply({"ok": 1})])
    f, waits = fetcher(tmp_path, s)
    assert f.get("u") == {"ok": 1}
    assert waits == [2, 30, 8, 1.0]


def test_gives_up_and_saves_nothing(tmp_path):
    f, _ = fetcher(tmp_path, FakeSession([Reply(status=503)] * 3), attempts=3)
    with pytest.raises(b.FetchError):
        f.get("u")
    assert not list(tmp_path.iterdir())


def test_wiki_query_error_is_not_saved(tmp_path):
    f, _ = fetcher(tmp_path, FakeSession([Reply({"error": "bad", "bucket": []})]), attempts=1)
    with pytest.raises(b.FetchError, match="bad"):
        b.fetch_wiki_rows(f)
    assert not list(tmp_path.iterdir())


def test_interrupted_run_resumes(tmp_path):
    rows = [row(f"Sample {i:02}", [i]) for i in range(25)]
    f, _ = fetcher(tmp_path, FakeWiki(rows, fail_at=3))
    with pytest.raises(b.FetchError):
        b.fetch_wiki_rows(f, page_size=10, overlap=2)
    wiki = FakeWiki(rows)
    f, _ = fetcher(tmp_path, wiki)
    assert b.fetch_wiki_rows(f, page_size=10, overlap=2) == rows
    assert wiki.calls == 1  # pages 1 and 2 came from the saved copies
