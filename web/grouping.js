// Groups a list of items. No page code in here, so the tests can run it in Node.
// Scores match association.py; the groups come from Louvain, as in bank_tabs.py.

/** Scoring every pair takes memory, so a phone needs a limit. A full bank is well below it. */
export const MOST_ITEMS = 4000;

/** Undo the packing of web/build_data.py, index the item names and apply the saved settings. */
export function openData(data) {
  const n = data.names.length;
  const unpack = (row, from) => {
    let at = 0;
    return row.slice(from).map((step) => (at += step));
  };
  const rarity = (count) => Math.log(n / Math.max(count, 1)) / Math.log(n);

  // `alone` is how many tags no other item has. They can't match, but make an item more distinct.
  const raw = Object.entries(data.signals).map(([name, { of, rows, count }]) => ({
    name, of, count, value: count.map(rarity), alone: rows.map((r) => r[0]), tags: rows.map((r) => unpack(r, 1)),
  }));

  const linkRows = data.links.rows.map((r) => unpack(r, 0));
  const linkedBy = new Uint32Array(n);
  data.links.of.forEach((r, i) => linkRows[r].forEach((j) => { if (j !== i) linkedBy[j]++; }));

  const byName = new Map(), byId = new Map(), bySpelling = new Map(), words = new Map();
  data.names.forEach((name, i) => {
    const key = nameKey(name);
    byId.set(String(data.ids[i]), i);
    const now = byName.get(key);
    // Many items can share a name. Take the one whose page has that name, then the first.
    if (now === undefined || (data.main[i] && !data.main[now])) byName.set(key, i);
  });
  for (const [key, i] of byName) {
    if (!bySpelling.has(spelling(key))) bySpelling.set(spelling(key), i);
    for (const w of new Set(key.split(' '))) words.has(w) ? words.get(w).push(i) : words.set(w, [i]);
  }
  const labels = raw.find((s) => s.name === 'category');
  return tune({
    n, names: data.names, ids: data.ids, byName, byId, bySpelling, words, raw,
    settings: data.settings, game: data.game,
    links: { of: data.links.of, rows: linkRows, value: Array.from(linkedBy, rarity) },
    labelsOf: (i) => (labels ? labels.tags[labels.of[i]].map((t) => data.labels[t]).filter(Boolean) : []),
  }, data.settings);
}

/** The same data with other settings: { weights, tuning }, as in association_weights.toml. */
export function tune(db, { weights, tuning }) {
  const total = Object.values(weights).reduce((a, b) => a + b, 0);
  if (!total) throw new RangeError('at least one weight must be above 0');
  const limit = Math.max(tuning.max_tag_share * db.n, tuning.min_common_items);
  const signals = db.raw.filter(({ name }) => weights[name]).map(({ name, of, count, value, alone, tags }) => {
    const kept = tags.map((row) => row.filter((t) => count[t] <= limit));
    const norm = kept.map((row, r) =>
      Math.sqrt(row.reduce((sum, t) => sum + value[t] ** 2, alone[r]) + tuning.damping) || 1);
    return { name, of, tags: kept, value, norm, share: weights[name] / total };
  });
  return {
    ...db, signals, minWeight: tuning.min_weight, mostMatches: tuning.max_neighbours,
    links: { ...db.links, share: weights.direct_link / total },
  };
}

export function nameKey(text) {
  return text.toLowerCase().replace(/[\u2018\u2019`]/g, "'").replace(/[\s_\u00a0]+/g, ' ').trim();
}

/** Letters, digits and "+" only, so that "bow string" and "Bowstring" are the same. */
function spelling(key) {
  return key.replace(/\(u\)/g, '(unstrung)').replace(/[^\p{L}\d+]/gu, '');
}

/** The item a piece of text names, or undefined. Tries the text as it is before removing amounts. */
function findItem(db, text) {
  const amount = '\\d[\\d,.]*\\s*[kmb]?';
  const key = nameKey(text).replace(/^[-*\u2022]\s+/, '').replace(/^"(.*)"$/, '$1');
  const bare = key.replace(new RegExp(`^${amount}\\s*[x\u00d7]?\\s+`), '');
  const tries = [
    key, bare,
    key.replace(new RegExp(`\\s*[x\u00d7:]\\s*${amount}$`), ''),
    key.replace(new RegExp(`\\s*\\(\\s*[x\u00d7]?\\s*${amount}\\)$`), ''),
    key.replace(new RegExp(`\\s+${amount}$`), ''),
  ];
  for (const t of tries) {
    for (const form of [t, t.replace(/\s*\((\d+)\)$/, ' ($1)'), t.replace(/s$/, ''), t.replace(/\s+noted$/, '')]) {
      const found = db.byName.get(form);
      if (found !== undefined) return found;
    }
  }
  for (const t of tries) {
    const found = db.bySpelling.get(spelling(t));
    if (found !== undefined) return found;
  }
  return undefined;
}

const CUT_SHORT = 'the rest of a list that was cut short';

/**
 * Read a pasted list: one item per line, or several split by commas, semicolons
 * or tabs. Amounts are ignored. A line of digits only is an item id, and a line
 * from the BankList plugin holds many.
 */
export function readList(db, text) {
  const items = new Set(), unknown = [];
  let repeats = 0;
  const add = (i) => (items.has(i) ? repeats++ : items.add(i));
  for (const line of text.split(/\r?\n/)) {
    const whole = line.trim();
    if (!whole) continue;
    if (whole.startsWith('bank-ids:')) {
      // From the BankList plugin: "bank-ids: 385 995 end", in one or more pieces.
      for (const piece of whole.split('bank-ids:').slice(1)) {
        const ids = piece.match(/\d+/g) ?? [];
        if (!/\bend\s*$/.test(piece)) {
          ids.pop();  // cut short, so the last number may be incomplete
          unknown.push(CUT_SHORT);
        }
        for (const id of ids) {
          const item = db.byId.get(id);
          if (item === undefined) unknown.push(`item number ${id}`);
          else add(item);
        }
      }
      continue;
    }
    const direct = /^\d+$/.test(whole) ? db.byId.get(whole) : findItem(db, whole);
    if (direct !== undefined) { add(direct); continue; }
    // Digits in a split line are amounts or tab numbers, not ids.
    const cells = whole.split(/[,;\t]/).map((p) => p.trim());
    const parts = cells.filter((p) => /[a-z]/i.test(p));
    const found = parts.map((p) => findItem(db, p));
    found.forEach((i) => { if (i !== undefined) add(i); });
    // A row of a table, such as "1,Food,385,Shark", also holds text that is no item.
    const isRow = cells.some((c) => /^\d+$/.test(c)) && found.some((i) => i !== undefined);
    if (!isRow) unknown.push(...parts.filter((_, k) => found[k] === undefined));
  }
  return { items: [...items], unknown: [...new Set(unknown)], repeats };
}

/** Items whose names best fit what was typed: whole words, word starts, then small typos. */
export function suggest(db, text, count = 6) {
  if (text === CUT_SHORT || /^item number \d+$/.test(text)) return [];
  const typed = nameKey(text).split(' ').filter(Boolean);
  if (!typed.length) return [];
  const score = new Map();
  for (const w of typed) {
    const best = new Map();
    for (const [word, items] of db.words) {
      const fit = word === w ? 1 : word.startsWith(w) ? 0.8 : near(w, word) ? 0.6 : 0;
      if (fit) {
        const value = fit * (1 + 1 / items.length);
        for (const i of items) if (!(best.get(i) >= value)) best.set(i, value);
      }
    }
    for (const [i, v] of best) score.set(i, (score.get(i) ?? 0) + v);
  }
  const rank = [...score].map(([i, v]) => [i, v / Math.max(typed.length, 1) - db.names[i].length / 500]);
  rank.sort((a, b) => b[1] - a[1] || a[0] - b[0]);
  return rank.filter(([i]) => score.get(i) >= 0.6 * typed.length).slice(0, count).map(([i]) => i);
}

/** True when two words differ by one letter added, dropped, changed or swapped. */
function near(a, b) {
  if (a.length < 4 || Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && a[i] === b[i]) i++;
  const rest = (x, y) => a.slice(i + x) === b.slice(i + y);
  return rest(1, 1) || rest(1, 0) || rest(0, 1)
    || (a[i] === b[i + 1] && a[i + 1] === b[i] && rest(2, 2));
}

/** Score every pair on the list. Returns one row of scores per item. */
export function scoreList(db, items) {
  const rows = items.map(() => new Float32Array(items.length));
  const place = new Map(items.map((item, x) => [item, x]));
  for (const { of, tags, value, norm, share } of db.signals) {
    const holders = new Map();
    items.forEach((item, x) => tags[of[item]].forEach((t) => {
      holders.has(t) ? holders.get(t).push(x) : holders.set(t, [x]);
    }));
    const scale = items.map((item) => 1 / norm[of[item]]);
    for (const [t, held] of holders) {
      const v = share * value[t] ** 2;
      for (const x of held) for (const y of held) rows[x][y] += v * scale[x] * scale[y];
    }
  }
  items.forEach((item, x) => db.links.rows[db.links.of[item]].forEach((other) => {
    const y = place.get(other);
    if (y === undefined || y === x) return;
    const v = db.links.share * db.links.value[other] / 2;
    rows[x][y] += v;
    rows[y][x] += v;
  }));
  rows.forEach((row, x) => { row[x] = 0; });
  return rows;
}

/** What the score of two items is made of: { signal: part of the score }, for the signals they share. */
export function explain(db, a, b) {
  const parts = {};
  for (const { name, of, tags, value, norm, share } of db.signals) {
    const other = new Set(tags[of[b]]);
    const sum = tags[of[a]].reduce((s, t) => s + (other.has(t) ? value[t] ** 2 : 0), 0);
    if (sum) parts[name] = share * sum / (norm[of[a]] * norm[of[b]]);
  }
  const links = (x, y) => (db.links.rows[db.links.of[x]].includes(y) ? db.links.value[y] / 2 : 0);
  const linked = db.links.share * (links(a, b) + links(b, a));
  if (linked) parts.direct_link = linked;
  return parts;
}

/**
 * Keep each item's best matches. The full graph keeps 25, but on a list of a few
 * hundred items that links nearly everything and only a handful of broad groups
 * come out. Fewer matches, with strong ones counting for more, bring out the
 * groups a player would recognise. Both numbers were picked by eye on sample banks.
 */
export function strongest(scores, minWeight, keep = 8, power = 3) {
  const links = scores.map(() => new Map());
  scores.forEach((row, x) => {
    const near = [];
    row.forEach((v, y) => { if (v > 0 && v >= minWeight) near.push(y); });
    near.sort((a, b) => row[b] - row[a] || a - b);
    for (const y of near.slice(0, keep)) { links[x].set(y, row[y] ** power); links[y].set(x, row[y] ** power); }
  });
  return links;
}

/** Louvain: returns a group number per node. Nodes are visited in order, so results repeat. */
export function louvain(links, resolution = 1) {
  let owner = links.map((_, i) => i);
  let graph = links;
  for (;;) {
    const degree = graph.map((m, i) => [...m].reduce((s, [j, w]) => s + (j === i ? 2 * w : w), 0));
    const total = degree.reduce((a, b) => a + b, 0);
    if (!total) return owner;
    const group = graph.map((_, i) => i), sum = [...degree];
    let moved = false, again = true;
    while (again) {
      again = false;
      for (let i = 0; i < graph.length; i++) {
        const to = new Map([[group[i], 0]]);
        for (const [j, w] of graph[i]) if (j !== i) to.set(group[j], (to.get(group[j]) ?? 0) + w);
        sum[group[i]] -= degree[i];
        const gain = (g) => to.get(g) - resolution * sum[g] * degree[i] / total;
        let best = group[i];
        for (const g of to.keys()) if (gain(g) > gain(best) + 1e-12) best = g;
        sum[best] += degree[i];
        if (best !== group[i]) { group[i] = best; moved = again = true; }
      }
    }
    if (!moved) return owner;
    const number = new Map();
    group.forEach((g) => { if (!number.has(g)) number.set(g, number.size); });
    const next = Array.from(number, () => new Map());
    graph.forEach((m, i) => m.forEach((w, j) => {
      const a = number.get(group[i]), b = number.get(group[j]);
      // Links inside a group are seen from both ends, so half each time.
      next[a].set(b, (next[a].get(b) ?? 0) + (a === b && i !== j ? w / 2 : w));
    }));
    owner = owner.map((o) => number.get(group[o]));
    graph = next;
  }
}

/** Join the two most alike groups until at most `most` remain. Groups are lists of places in `scores`. */
export function joinDown(scores, groups, most) {
  const parts = groups.map((g) => [...g]);
  const between = (a, b) => {
    let sum = 0;
    for (const x of a) for (const y of b) sum += scores[x][y];
    return sum;
  };
  const sums = parts.map((a) => parts.map((b) => (a === b ? 0 : between(a, b))));
  while (parts.length > most) {
    let best = [-1, 0, 1];
    for (let a = 0; a < parts.length; a++) {
      for (let b = a + 1; b < parts.length; b++) {
        const p = parts[a].length, q = parts[b].length;
        // Average score, held down for big pairs so that no tab swallows the rest.
        const value = sums[a][b] / (p * q) * (1 / p + 1 / q);
        if (value > best[0]) best = [value, a, b];
      }
    }
    const [, a, b] = best;
    parts[a].push(...parts[b]);
    sums.forEach((row, i) => { if (i !== a) { row[a] += row[b]; sums[a][i] = row[a]; } });
    sums[a][a] = 0;
    parts.splice(b, 1);
    sums.splice(b, 1);
    sums.forEach((row) => row.splice(b, 1));
  }
  return parts;
}

// From fine to broad: how many matches each item keeps, and how much strong ones count for.
// Broad settings bring out big themes, which is what a small number of tabs needs.
const VIEWS = [[8, 3], [8, 2], [8, 1], [15, 1], [25, 1], [50, 1]];

/**
 * Sort the items into exactly `count` groups (one per item when there are fewer items).
 * Every count is sorted from scratch: take the view of the items that falls apart
 * into about that many groups, fix the number, then let each item move to the
 * group it fits best.
 */
export function splitInto(scores, minWeight, count) {
  const wanted = Math.min(count, scores.length);
  const size = (owner) => new Set(owner).size;
  let best = null;
  const consider = (links, resolution) => {
    const owner = louvain(links, resolution);
    const found = size(owner);
    const off = Math.abs(Math.log(found / wanted));
    if (!best || off < best.off) best = { links, resolution, owner, found, off };
    return found;
  };
  for (const [keep, power] of VIEWS) consider(strongest(scores, minWeight, keep, power), 1);
  if (best.found < wanted) {
    // Too few even in the closest view: ask for smaller groups. In the end each item is alone.
    const links = strongest(scores, minWeight);
    best = null;
    for (let resolution = 1; ; resolution *= 1.25) {
      const found = consider(links, resolution);
      if (found >= wanted) { best = { links, resolution, owner: louvain(links, resolution) }; break; }
    }
  }
  const groups = new Map();
  best.owner.forEach((g, x) => (groups.has(g) ? groups.get(g).push(x) : groups.set(g, [x])));
  const owner = [];
  joinDown(scores, [...groups.values()], wanted).forEach((members, g) => members.forEach((x) => { owner[x] = g; }));
  settle(best.links, owner, best.resolution);
  const result = Array.from({ length: wanted }, () => []);
  owner.forEach((g, x) => result[g].push(x));
  return result;
}

/** Move items between groups, in place, while that raises modularity. No group is emptied. */
export function settle(links, owner, resolution) {
  const degree = links.map((m) => [...m.values()].reduce((a, b) => a + b, 0));
  const total = degree.reduce((a, b) => a + b, 0);
  if (!total) return;
  const sum = [], members = [];
  owner.forEach((g, x) => { sum[g] = (sum[g] ?? 0) + degree[x]; members[g] = (members[g] ?? 0) + 1; });
  for (let again = true; again;) {
    again = false;
    for (let x = 0; x < owner.length; x++) {
      if (members[owner[x]] === 1) continue;
      const from = owner[x], to = new Map([[from, 0]]);
      for (const [y, w] of links[x]) to.set(owner[y], (to.get(owner[y]) ?? 0) + w);
      sum[from] -= degree[x];
      const gain = (g) => to.get(g) - resolution * sum[g] * degree[x] / total;
      let into = from;
      for (const g of to.keys()) if (gain(g) > gain(into) + 1e-12) into = g;
      sum[into] += degree[x];
      if (into !== from) { owner[x] = into; members[from]--; members[into]++; again = true; }
    }
  }
}

export function wordsOf(db, i) {
  return new Set((db.names[i].toLowerCase().match(/[a-z]{3,}/g) ?? [])
    .filter((w) => !['the', 'and', 'for', 'from', 'with'].includes(w)).map((w) => w[0].toUpperCase() + w.slice(1)));
}

/** Name groups after wiki categories that are common inside and rare outside, else a shared word. */
export function nameGroups(db, groups) {
  const kinds = [(i) => new Set(db.labelsOf(i)), (i) => wordsOf(db, i)];
  const count = (items, kind) => {
    const c = new Map();
    for (const i of items) for (const l of kind(i)) c.set(l, (c.get(l) ?? 0) + 1);
    return c;
  };
  const totals = kinds.map((k) => count(groups.flat(), k));
  const used = new Set();
  const pick = (items, k, share) => {
    let best = null, top = 0;
    for (const [label, c] of count(items, kinds[k])) {
      const value = 2 * c / (items.length + totals[k].get(label));
      if (c >= share * items.length && !used.has(label) && (value > top || (value === top && label < best))) {
        best = label; top = value;
      }
    }
    if (best) used.add(best);
    return best;
  };
  return groups.map((items) => {
    if (items.length === 1) return db.names[items[0]];
    const first = pick(items, 0, 0.3);
    if (first) {
      const rest = items.filter((i) => !db.labelsOf(i).includes(first));
      const second = rest.length * 2 > items.length ? pick(rest, 0, 0.3) : null;
      return second ? `${first} & ${second}` : first;
    }
    const word = pick(items, 1, 0.5);
    if (word) return word;
    const loose = [pick(items, 0, 0.12), pick(items, 0, 0.12)].filter(Boolean);
    return loose.join(' & ') || `${db.names[items[0]]} and similar`;
  });
}

/**
 * Group a list of items (numbers from readList).
 * Returns { natural, tabs }, each a list of {name, items}, largest first: the groups
 * the items fall into by themselves, and a separate sort into `count` tabs.
 */
export function groupList(db, items, count = 15) {
  if (!items.length) return { natural: [], tabs: [] };
  if (items.length > MOST_ITEMS) throw new RangeError(`cannot group more than ${MOST_ITEMS} items`);
  const scores = scoreList(db, items);
  const owner = louvain(strongest(scores, db.minWeight));
  const found = new Map();
  owner.forEach((g, x) => (found.has(g) ? found.get(g).push(x) : found.set(g, [x])));
  const finish = (groups) => {
    const sorted = groups.map((g) => g.sort((a, b) => a - b).map((x) => items[x]))
      .sort((a, b) => b.length - a.length || items.indexOf(a[0]) - items.indexOf(b[0]));
    const names = nameGroups(db, sorted);
    return sorted.map((g, i) => ({ name: names[i], items: g }));
  };
  return { natural: finish([...found.values()]), tabs: finish(splitInto(scores, db.minWeight, count)) };
}
