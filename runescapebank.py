# pip install requests pandas networkx python-louvain tqdm
import requests, itertools, math
import pandas as pd
import networkx as nx
from tqdm import tqdm
import association
from networkx.algorithms.community import louvain_communities  # NetworkX ≥3.0

# 1) Enumerate tradeable items from GE
def ge_items():
    cats = range(0, 42)  # try 0..41; expand if needed
    base = "https://secure.runescape.com/m=itemdb_rs/api/catalogue/items.json"
    out = []
    for c in cats:
        for alpha in list("#abcdefghijklmnopqrstuvwxyz"):
            page = 1
            while True:
                r = requests.get(base, params={"category": c, "alpha": alpha, "page": page})
                data = r.json()
                items = data.get("items") or []
                if not items: break
                out.extend(items)
                page += 1
    return pd.DataFrame(out).drop_duplicates(subset=["id"])

tradeable = ge_items()

# 2) Pull wiki metadata helpers (MediaWiki Action API)
WIKI_API = "https://runescape.fandom.com/api.php"  # swap to RS wiki if you have access
def page_meta(title):
    r = requests.get(WIKI_API, params={
        "action":"query","prop":"categories|links|templates",
        "titles": title, "cllimit":"max","pllimit":"max","tllimit":"max","format":"json"
    }).json()
    page = next(iter(r["query"]["pages"].values()))
    cats = {c['title'] for c in page.get('categories', []) if not c['title'].startswith('Category:Pages')}
    links = {l['title'] for l in page.get('links', [])}
    temps = {t['title'] for t in page.get('templates', [])}
    return {"cats":cats, "links":links, "temps":temps}

# 3-4) Score every item against every other (weights: association_weights.toml)
def build_graph(items):
    return association.build_item_graph(association.load_wiki("data/wiki.json"), items.to_dict("records"))

# 5) Tune resolution to 15 communities
def louvain_k(G, target=15, lo=0.2, hi=3.0, iters=12):
    best = None
    for _ in range(iters):
        mid = (lo+hi)/2
        comms = louvain_communities(G, weight="weight", resolution=mid)
        k = len(comms)
        best = (mid, comms)
        if k == target: break
        if k > target: lo = mid  # higher resolution → more communities; adjust if opposite on your graph
        else:          hi = mid
    return best

# 6) Export
# resolution, communities = louvain_k(G, target=15)
# Produce mapping {item_id: tab_id} and write CSV/JSON
