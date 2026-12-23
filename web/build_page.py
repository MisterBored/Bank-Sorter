"""Build bank-sorter.html: the whole page in one file that opens with a double click.

    python web/build_page.py      # after build_data.py and build_icons.py

Pages shown inside Claude are not allowed to see the screen. A copy opened straight
from disk in Chrome or Edge is, so this is the copy that reads the bank live.
"""
import argparse
import base64
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent
MODULES = ["grouping.js", "read-view.js"]
DATA = ["groups.json", "icons.json", "icons.webp"]


def b64(data):
    return base64.b64encode(data).decode("ascii")


def one_file(folder=WEB):
    text = {name: (folder / name).read_text(encoding="utf-8")
            for name in ["index.html", "reader.js", "reader-worker.js", *MODULES]}
    page = text["index.html"]
    # Modules can't be loaded from disk, so the page imports them from data: addresses.
    for name in MODULES:
        address = f"data:text/javascript;base64,{b64(text[name].encode('utf-8'))}"
        page, count = re.subn(rf"from '\./{re.escape(name)}'", lambda _: f"from '{address}'", page)
        if count != 1:
            raise ValueError(f"index.html should import {name} once, found {count}")
    # The worker becomes a plain script with reader.js written into it.
    reader = re.sub(r"^export ", "", text["reader.js"], flags=re.M)
    worker, count = re.subn(r"^import .* from '\./reader\.js';$", "", text["reader-worker.js"], flags=re.M)
    if count != 1 or "</script" in (reader + worker).lower():
        raise ValueError("reader-worker.js can't be put in the page")
    parts = [f'<script type="text/plain" id="file-reader-worker.js">{reader}\n{worker}</script>']
    parts += [f'<script type="text/plain" id="file-{name}">{b64((folder / name).read_bytes())}</script>' for name in DATA]
    # Ahead of the page's own script, so that they are there when it runs.
    before, script, after = page.partition('<script type="module">')
    if not script:
        raise ValueError("index.html has no module script")
    return before + "\n".join(parts) + "\n" + script + after


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=WEB.parent / "bank-sorter.html")
    args = p.parse_args()
    args.out.write_text(one_file(), encoding="utf-8")
    print(f"{args.out}: {args.out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
