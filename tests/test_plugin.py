"""Tests for the BankList plugin, run against a stand-in for the game. Skipped without Lua 5.4."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin" / "bank-list"
LUA = shutil.which("lua5.4") or shutil.which("lua")

pytestmark = pytest.mark.skipif(not LUA, reason="needs Lua 5.4")


def play(script, longest=4000):
    done = subprocess.run([LUA, str(ROOT / "tests" / "fake_client.lua"), str(PLUGIN), str(longest), script],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return [line for line in done.stdout.splitlines() if not line.startswith("BankList: ")]


def test_nothing_is_shown_until_the_bank_opens():
    out = play("""
        fire("ServerLogic"); print(made.window.hidden)
        bank = {slot(385, 7, "Shark")}
        fire("InventoryAdded", "BANK"); fire("ServerLogic"); print(made.window.hidden)
        print(made.box.content); print(made.texts[2].content)
    """)
    assert out == ["true", "false", "bank-ids: 385 end", "Shark x 7"]


def test_empty_slots_and_placeholders_are_left_out():
    out = play("""
        bank = {[1] = slot(385, 7), [3] = slot(995, 1000), [4] = slot(20, 0), [9] = slot(4, 1), [10] = {count = 0}}
        fire("ServerLogic"); print(made.box.content); print(made.texts[1].content)
    """)
    assert out == ["bank-ids: 385 995 4 end", "3 items, 1 placeholders left out"]


def test_the_bank_is_read_once_per_tick_and_only_when_it_changes():
    out = play("""
        bank = {slot(385, 7)}
        fire("ServerLogic"); fire("ServerLogic"); fire("InventoryUpdated", "INV"); fire("ServerLogic"); print(reads)
        bank = {slot(385, 7), slot(995, 1)}
        fire("InventoryUpdated", "BANK"); fire("InventoryUpdated", "BANK"); fire("ServerLogic"); print(reads)
        print(made.box.content)
        bank = nil
        fire("InventoryUpdated", "BANK"); fire("ServerLogic"); print(made.box.content)
    """)
    assert out == ["1", "2", "bank-ids: 385 995 end", "bank-ids: 385 995 end"]


@pytest.mark.parametrize("longest", [4000, 1000, 200])
def test_a_long_bank_is_copied_whole_in_pieces(longest):
    out = play("""
        bank = {}
        for i = 1, 1500 do bank[i] = slot(50000 + i, i) end
        fire("ServerLogic")
        local first = made.box.content
        repeat print(made.box.content); press("Next list") until made.box.content == first
        press("To console")
    """, longest)
    pieces = out[:len(out) // 2]
    assert pieces == out[len(out) // 2:]
    assert all(p.startswith("bank-ids: ") and p.endswith(" end") and len(p) <= longest for p in pieces)
    assert [int(n) for p in pieces for n in re.findall(r"\d+", p)] == list(range(50001, 51501))


def test_names_are_shown_in_pages():
    out = play("""
        bank = {}
        for i = 1, 14 do bank[i] = slot(i, 1) end
        fire("ServerLogic"); press("Next")
        print(made.texts[2].content, made.texts[3].content, made.texts[4].content == "", made.texts[14].content)
        press("Next"); print(made.texts[2].content)
        press("Back"); print(made.texts[2].content)
        press("Bank List"); print(made.window.hidden)
    """)
    assert out == ["Item 13 x 1\tItem 14 x 1\ttrue\tPage 2 of 2", "Item 1 x 1", "Item 13 x 1", "true"]


def test_the_manifest_asks_for_no_permissions():
    manifest = json.loads((PLUGIN / "plugin.json").read_text())
    assert " " not in manifest["name"]
    assert manifest["requiredPermissions"] == manifest["optionalPermissions"] == []
