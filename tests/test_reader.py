"""Tests for reading items from pictures of the bank. All icons here are made up, so no
download is needed. The JavaScript runs in Node; skipped without it."""
import base64
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "web")]
import build_icons  # noqa: E402
import build_page  # noqa: E402
import item_icons  # noqa: E402

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
BACKGROUND = (51, 46, 41)  # the bank window's own colour
YELLOW = (255, 255, 0)
CALL = """
const reader = await import(process.argv[1]);
let input = '';
for await (const part of process.stdin) input += part;
const { atlas, places, usual, pictures, compressed } = JSON.parse(input);
const open = ({ width, height, data }) => ({ width, height, data: new Uint8ClampedArray(Buffer.from(data, 'base64')) });
const list = reader.bankList(reader.openIcons(open(atlas), places), usual);
const seen = pictures.map((p) => {
  const { grid, spots } = list.add(open(p), compressed);
  return { pitch: grid?.pitch, rows: grid?.rows.length ?? 0, spots: spots.map((s) => s.look.id) };
});
while (list.next());
console.log(JSON.stringify({ seen, looks: list.looks.map(({ seen, best }) =>
  ({ seen, icon: best?.matches[0]?.icon, sure: best?.sure, faded: best?.faded })) }));
"""


def make_icons(count=40, seed=3):
    """Outlined blobs of different shapes and colours, like the game's icons."""
    rng = np.random.default_rng(seed)
    icons = []
    for _ in range(count):
        h, w = rng.integers(18, 32), rng.integers(18, 34)
        y, x = np.mgrid[:h, :w]
        power = rng.uniform(1, 4)
        inside = np.abs(2 * x / (w - 1) - 1) ** power + np.abs(2 * y / (h - 1) - 1) ** power <= 1.02
        a = np.zeros((h, w, 4), np.uint8)
        colours = rng.integers(60, 230, (4, 3))
        a[..., :3] = colours[(x > w / 2) * 2 + (y > h * rng.uniform(.3, .7))]
        a[..., 3] = inside * 255
        core = inside.copy()
        core[1:-1, 1:-1] &= inside[:-2, 1:-1] & inside[2:, 1:-1] & inside[1:-1, :-2] & inside[1:-1, 2:]
        core[[0, -1]] = core[:, [0, -1]] = False
        a[inside & ~core, :3] = 0
        icons.append(build_icons.trim(Image.fromarray(a)))
    return icons


ICONS = make_icons()


def bank(cells, columns=8, scroll=0, height=None, scale=1.0):
    """A bank window. `cells` holds (icon number, amount or None, faded) per item."""
    rows = -(-len(cells) // columns)
    inner = np.full((rows * 44 + 16, columns * 44 + 20, 3), BACKGROUND, np.uint8)
    for k, (icon, amount, faded) in enumerate(cells):
        a = ICONS[icon].astype(float)
        h, w = a.shape[:2]
        y, x = k // columns * 44 + 9 + (32 - h) // 2, k % columns * 44 + 8 + (36 - w) // 2
        solid, part = a[..., 3] > 0, inner[y:y + h, x:x + w]
        colour = a[..., :3] * .5 + np.array(BACKGROUND) * .5 if faded else a[..., :3]
        part[solid] = colour[solid]
        if amount is not None:
            left, top = k % columns * 44 + 8, k // columns * 44 + 9
            for n in range(len(str(amount))):  # a box with a hole stands in for each figure
                inner[top:top + 8, left + n * 6:left + n * 6 + 5] = YELLOW
                inner[top + 2:top + 6, left + n * 6 + 2:left + n * 6 + 3] = 0
    if height:
        inner = inner[scroll:scroll + height]
    frame = np.full((inner.shape[0] + 90, inner.shape[1] + 60, 3), (90, 60, 30), np.uint8)
    frame[60:60 + inner.shape[0], 20:20 + inner.shape[1]] = inner
    picture = Image.fromarray(frame)
    if scale != 1:
        picture = picture.resize([round(v * scale) for v in picture.size], Image.BILINEAR)
    return picture


def packed(picture):
    data = np.array(picture.convert("RGBA"))
    return {"width": data.shape[1], "height": data.shape[0], "data": base64.b64encode(data.tobytes()).decode()}


def read(pictures, usual=None, compressed=False):
    sheet, places = build_icons.pack(ICONS, width=512)
    done = subprocess.run(
        ["node", "--input-type=module", "-e", CALL, (ROOT / "web" / "reader.js").as_uri()],
        input=json.dumps({"atlas": packed(Image.fromarray(sheet)), "places": places, "compressed": compressed,
                          "usual": usual or [True] * len(ICONS), "pictures": [packed(p) for p in pictures]}),
        capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def names(result, picture=0):
    return [result["looks"][i]["icon"] for i in result["seen"][picture]["spots"]]


PLAIN = [(k, None, False) for k in range(32)]


@needs_node
@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
def test_names_every_item_at_any_interface_size(scale):
    result = read([bank(PLAIN, scale=scale)])
    assert result["seen"][0]["pitch"] == pytest.approx(44 * scale, abs=0.15)
    assert names(result) == list(range(32))
    assert all(look["sure"] for look in result["looks"])


@needs_node
def test_amounts_and_empty_placeholders():
    cells = [(k, 0 if k % 4 == 0 else [7, 480, 64485][k % 3], k % 4 == 0) for k in range(32)]
    result = read([bank(cells)])
    assert names(result) == list(range(32))
    assert [look["faded"] for look in result["looks"]] == [k % 4 == 0 for k in range(32)]


@needs_node
def test_scrolling_finds_each_item_once_and_skips_half_hidden_rows():
    cells = [(k, None, False) for k in range(40)]
    result = read([bank(cells, columns=5, scroll=s, height=190) for s in [*range(0, 178, 15), 178]])
    assert sorted(look["icon"] for look in result["looks"]) == list(range(40))


@needs_node
def test_a_recording_leaves_out_what_only_flashes_by():
    still, flash = bank([(0, None, False), (1, None, False), (2, None, False), (3, None, False)] * 4), bank(PLAIN[8:24])
    looks = read([still, still, still, flash], compressed=True)["looks"]
    assert {look["icon"] for look in looks if look["seen"] > 2} == {0, 1, 2, 3}
    assert all("icon" not in look for look in looks if look["seen"] <= 2)


@needs_node
def test_a_picture_without_a_bank():
    noise = np.random.default_rng(1).integers(0, 255, (300, 400, 3), np.uint8)
    assert read([Image.fromarray(noise)]) == {"seen": [{"rows": 0, "spots": []}], "looks": []}


@needs_node
def test_a_tradeable_item_wins_a_near_tie():
    code = """
    const { choose } = await import(process.argv[1]);
    const a = { icon: 0, error: 8, faded: false }, near = { icon: 1, error: 8.5, faded: false }, off = { ...near, error: 14 };
    console.log(JSON.stringify([choose([a, near], [false, true]), choose([a, near], [true, true]), choose([a, off], [false, true])]
      .map((c) => c.matches[0].icon)));"""
    done = subprocess.run(["node", "--input-type=module", "-e", code, (ROOT / "web" / "reader.js").as_uri()],
                          capture_output=True, text=True, timeout=60)
    assert json.loads(done.stdout) == [1, 0, 0]


def test_icons_are_trimmed_joined_and_ranked(tmp_path):
    big = Image.new("RGBA", (60, 60), (9, 9, 9, 255))
    padded = Image.new("RGBA", (36, 32))
    padded.paste((200, 10, 10, 255), (5, 6, 15, 18))
    same = padded.crop((5, 6, 15, 18))
    path_of = lambda folder, name: Path(folder) / name  # noqa: E731
    for name, picture in {"a": padded, "b": same, "big": big}.items():
        picture.save(tmp_path / name, "PNG")
    (tmp_path / "bad").write_bytes(b"\x89PNG not really")
    item = {"discontinued": False, "restriction": None, "name": "Bones", "wiki_page": "Bones", "tradeable": True}
    items = {1: {**item, "restriction": "quest"}, 2: item, 3: {**item, "tradeable": False}}
    icons, skipped = build_icons.unique_icons({"a": [1, 3], "b": [2], "big": [1], "bad": [1], "gone": [1]}, tmp_path, items, path_of)
    assert [(i.shape, ids) for i, ids in icons] == [((12, 10, 4), [2, 3, 1])]
    assert skipped == ["big", "bad", "gone"]


def test_packing_keeps_every_icon_whole():
    sheet, places = build_icons.pack(ICONS, width=100)
    for icon, (x, y, w, h) in zip(ICONS, places):
        assert np.array_equal(sheet[y:y + h, x:x + w], icon)


def test_icon_names_and_renamed_files(tmp_path):
    rows = [{"item_id": [5, 6], "image": ["File:Clockmaker&#39;s bench 1.png"]}, {"item_id": [7], "image": ["File:No.png"]}]
    assert item_icons.icons_of(rows, {5, 7}) == {"Clockmaker's bench 1.png": [5], "No.png": [7]}

    class Session:
        def __init__(self):
            self.urls = []

        def get(self, url, **_):
            self.urls.append(url)
            ok = "Special:Redirect" in url
            return type("Response", (), {"status_code": 200 if ok else 404, "content": b"\x89PNG" if ok else b""})

    session = Session()
    assert item_icons.download("Old name.png", tmp_path / "x.png", session, sleep=lambda s: None) is None
    assert [u.rsplit("/", 1)[1] for u in session.urls] == ["Old_name.png"] * 2


def test_one_file_page_holds_everything(tmp_path):
    for name in ["index.html", "grouping.js", "read-view.js", "reader.js", "reader-worker.js"]:
        shutil.copy(ROOT / "web" / name, tmp_path)
    for name in build_page.DATA:
        (tmp_path / name).write_bytes(b"data of " + name.encode())
    page = build_page.one_file(tmp_path)
    assert not re.search(r"from '\./", page)
    worker = re.search(r'id="file-reader-worker.js">(.*?)</script>', page, re.S)[1]
    assert "bankList(" in worker and not re.search(r"^(import|export) ", worker, re.M)
    held = re.search(r'id="file-icons.webp">(.*?)</script>', page)[1]
    assert base64.b64decode(held) == b"data of icons.webp"
