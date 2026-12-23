"""Build web/icons.webp and web/icons.json, the icons behind the bank reader.

    python item_icons.py         # downloads the icons, about 25 minutes the first time
    python web/build_icons.py

icons.webp is one lossless picture with every different icon in it. icons.json has a
record for each: {"at": [x, y, width, height], "ids": [items that use it, likeliest first]}, and
"usual": 1 when one of those can be traded.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError

ROOT = Path(__file__).resolve().parent.parent
WIDTH = 4096
LARGEST = (36, 32)  # the game's own icon size


def trim(picture):
    """The icon without its empty edges as an RGBA array, or None if it is no inventory icon."""
    a = np.array(picture.convert("RGBA"))
    solid = a[..., 3] > 127
    if not solid.any():
        return None
    ys, xs = np.nonzero(solid)
    a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    if a.shape[1] > LARGEST[0] or a.shape[0] > LARGEST[1]:
        return None
    a[..., 3] = np.where(a[..., 3] > 127, 255, 0)
    a[a[..., 3] == 0] = 0
    return a


def likeliest_first(ids, items):
    """Many items share one icon. Put the ones that players most often own first."""
    def rank(i):
        item = items[i]
        return (bool(item["discontinued"]), bool(item["restriction"]), item["name"] != item["wiki_page"],
                item["tradeable"] is not True, i)
    return sorted(ids, key=rank)


def unique_icons(users, folder, items, path_of):
    """[(array, ids)], with files that hold the same picture joined. Also counts the skipped."""
    found, skipped = {}, []
    for name, ids in users.items():
        path = path_of(folder, name)
        try:
            icon = trim(Image.open(path))
        except (FileNotFoundError, UnidentifiedImageError):
            icon = None
        if icon is None:
            skipped.append(name)
            continue
        found.setdefault((icon.shape, icon.tobytes()), (icon, set()))[1].update(ids)
    return [(icon, likeliest_first(ids, items)) for icon, ids in found.values()], skipped


def pack(icons, width=WIDTH):
    """Lay icons out in rows, tallest first. Returns (picture array, [[x, y, w, h]] in order)."""
    places, x, y, row = [None] * len(icons), 0, 0, 0
    for k in sorted(range(len(icons)), key=lambda k: (-icons[k].shape[0], -icons[k].shape[1])):
        h, w = icons[k].shape[:2]
        if x + w > width:
            x, y, row = 0, y + row, 0
        places[k] = [x, y, w, h]
        x, row = x + w, max(row, h)
    sheet = np.zeros((y + row, width, 4), np.uint8)
    for icon, (x, y, w, h) in zip(icons, places):
        sheet[y:y + h, x:x + w] = icon
    return sheet, places


def main():
    import sys
    sys.path.insert(0, str(ROOT))
    import item_icons

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data-dir", type=Path, default=ROOT / "data")
    p.add_argument("--out", type=Path, default=ROOT / "web")
    args = p.parse_args()
    items = {i["id"]: i for i in json.loads((args.data_dir / "items.json").read_text(encoding="utf-8"))}
    cache = args.data_dir / "cache"
    if not (cache / "icons.json").exists():
        p.error("there are no icons yet; run python item_icons.py first")
    users = json.loads((cache / "icons.json").read_text(encoding="utf-8"))
    icons, skipped = unique_icons(users, cache / "icons", items, item_icons.icon_path)
    sheet, places = pack([icon for icon, _ in icons])
    Image.fromarray(sheet).save(args.out / "icons.webp", lossless=True, quality=60, method=4)
    lines = ",\n".join(json.dumps(
        {"at": at, "ids": ids, **({"usual": 1} if any(items[i]["tradeable"] for i in ids) else {})},
        separators=(",", ":")) for at, (_, ids) in zip(places, icons))
    (args.out / "icons.json").write_text(f"[\n{lines}\n]\n", encoding="utf-8")
    covered = {i for _, ids in icons for i in ids}
    print(f"{len(icons)} different icons for {len(covered)} of {len(items)} items; "
          f"{len(skipped)} files skipped: {skipped[:10]}")


if __name__ == "__main__":
    main()
