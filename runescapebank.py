# pip install requests pandas networkx python-louvain tqdm
import requests, itertools, math
import pandas as pd
import networkx as nx
from tqdm import tqdm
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

# 3) Feature extraction per item (example uses name; map IDs→titles if needed)
def features_for(name):
    m = page_meta(name)
    tags = set()
    # crude tag rules; extend with Cargo fields if available
    tags |= {t for t in m["cats"] if any(k in t.lower() for k in ["armour","weapon","herblore","runes","food","quest items","materials","skilling"])}
    tags |= {t for t in m["temps"] if "Infobox" in t}
    return {"name": name, "tags": tags}

# 4) Build weighted graph
def jaccard(a,b):
    if not a or not b: return 0.0
    inter = len(a & b); uni = len(a | b)
    return inter/uni if uni else 0.0

def build_graph(items):
    G = nx.Graph()
    for _, row in items.iterrows():
        G.add_node(row["id"], name=row["name"], tags=set())  # fill tags later
    # example: fill tags for a small sample to start
    sample = items.head(500).copy()
    tagmap = {r["id"]: features_for(r["name"])["tags"] for _, r in tqdm(sample.iterrows(), total=len(sample))}
    for u, v in itertools.combinations(tagmap.keys(), 2):
        w = jaccard(tagmap[u], tagmap[v])
        if w >= 0.1:
            G.add_edge(u, v, weight=w)
    return G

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
