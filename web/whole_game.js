// Groups every item in the game, on the same scores and settings as a pasted list.
// The page runs this in a worker when the sliders move, and Node runs it when the
// page data is built.
//
// With "most matches per item" switched off there are tens of millions of links, too
// many to keep. So the scores of one item at a time are worked out, used and dropped,
// and that is repeated for each step. Every link counts; none is left out.
import { louvain, nameGroups, wordsOf } from './grouping.js';

export const MOST_TABS = 15;
const NEAREST = 25;          // matches per item used to find the blocks
const BLOCK_RESOLUTION = 8;  // well above 1, so that blocks are much smaller than groups
const STARTS = 60;           // random sorts of the blocks to try for each number of tabs
const SMALLEST = 3;          // natural groups below this are not listed

/** Returns row(i): the scores of item i with every item. The array is reused by the next call. */
function scorer(db) {
  const { n } = db;
  const signals = db.signals.filter((s) => s.share > 0).map(({ of, tags, value, norm, share }) => {
    const count = new Uint32Array(value.length + 1);
    for (let i = 0; i < n; i++) for (const t of tags[of[i]]) count[t + 1]++;
    for (let t = 0; t < value.length; t++) count[t + 1] += count[t];
    const at = count.slice(), holder = new Uint32Array(count[value.length]), scale = new Float32Array(holder.length);
    for (let i = 0; i < n; i++) {
      for (const t of tags[of[i]]) { holder[at[t]] = i; scale[at[t]++] = 1 / norm[of[i]]; }
    }
    return { of, tags, value, norm, share, start: count, holder, scale };
  });
  const linkedFrom = Array.from({ length: n }, () => []);
  for (let i = 0; i < n; i++) for (const j of db.links.rows[db.links.of[i]]) if (j !== i) linkedFrom[j].push(i);
  const row = new Float32Array(n);
  return (i) => {
    row.fill(0);
    for (const { of, tags, value, norm, share, start, holder, scale } of signals) {
      for (const t of tags[of[i]]) {
        const v = share * value[t] ** 2 / norm[of[i]];
        if (!v) continue;
        for (let at = start[t], end = start[t + 1]; at < end; at++) row[holder[at]] += v * scale[at];
      }
    }
    if (db.links.share) {
      for (const j of db.links.rows[db.links.of[i]]) row[j] += db.links.share * db.links.value[j] / 2;
      for (const j of linkedFrom[i]) row[j] += db.links.share * db.links.value[i] / 2;
    }
    row[i] = 0;
    return row;
  };
}

/** An item's best matches in the whole game: [[item, score]], best first. */
export function matchesOf(db, item, count = 8) {
  if (!rows.has(db)) rows.set(db, scorer(db));
  const row = rows.get(db)(item);
  return highest(row, count, db.minWeight).map((j) => [j, row[j]]).sort((a, b) => b[1] - a[1] || a[0] - b[0]);
}
const rows = new WeakMap();  // setting up takes a moment, so once for each change of settings

/** Lists the scores of at least `least` in `others` (places) and `w` (scores). Returns how many. */
function linksOf(row, least, others, w) {
  let found = 0;
  for (let j = 0; j < row.length; j++) {
    const v = row[j];
    if (v >= least && v > 0) { others[found] = j; w[found++] = v; }
  }
  return found;
}

/** The places of the `keep` highest scores of at least `least`. */
function highest(row, keep, least) {
  // A heap with the lowest kept score on top.
  const heap = [];
  const below = (a, b) => row[a] < row[b] || (row[a] === row[b] && a > b);
  const sink = (i) => {
    for (;;) {
      let low = i;
      for (const c of [2 * i + 1, 2 * i + 2]) if (c < heap.length && below(heap[c], heap[low])) low = c;
      if (low === i) return;
      [heap[i], heap[low]] = [heap[low], heap[i]];
      i = low;
    }
  };
  for (let j = 0; j < row.length; j++) {
    const v = row[j];
    if (!(v > 0 && v >= least)) continue;
    if (heap.length < keep) {
      heap.push(j);
      if (heap.length === keep) for (let i = keep >> 1; i >= 0; i--) sink(i);
    } else if (v > row[heap[0]]) { heap[0] = j; sink(0); }
  }
  return heap;
}

/** Numbers from 0 to 1 that are the same on every run (mulberry32). */
function randomFrom(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 2 ** 32;
  };
}

/**
 * Put blocks into `count` tabs: start from random tabs, move one block at a time
 * while that raises modularity, and keep the best of many tries. `weights` holds
 * the links between blocks, row by row, each seen from both ends.
 */
export function arrange(weights, size, count, starts = STARTS) {
  const random = randomFrom(count);
  const shuffled = () => {
    const list = Array.from({ length: size }, (_, i) => i);
    for (let i = size - 1; i > 0; i--) {
      const j = Math.floor(random() * (i + 1));
      [list[i], list[j]] = [list[j], list[i]];
    }
    return list;
  };
  const strength = Array.from({ length: size }, (_, b) => {
    let sum = 0;
    for (let c = 0; c < size; c++) sum += weights[b * size + c];
    return sum;
  });
  const total = strength.reduce((a, b) => a + b, 0) || 1;
  let best = null, bestScore = -Infinity;
  for (let start = 0; start < starts; start++) {
    const tab = [], load = new Float64Array(count), members = new Uint32Array(count);
    shuffled().forEach((b, i) => { tab[b] = i % count; load[tab[b]] += strength[b]; members[tab[b]]++; });
    const links = new Float64Array(size * count);
    for (let b = 0; b < size; b++) {
      for (let c = 0; c < size; c++) if (b !== c) links[b * count + tab[c]] += weights[b * size + c];
    }
    for (let moved = true; moved;) {
      moved = false;
      for (const b of shuffled()) {
        const old = tab[b];
        if (members[old] === 1) continue;
        load[old] -= strength[b];
        const gain = (t) => links[b * count + t] - load[t] * strength[b] / total;
        let to = old, most = gain(old) + 1e-9 * total;
        for (let t = 0; t < count; t++) if (gain(t) > most) { most = gain(t); to = t; }
        load[to] += strength[b];
        if (to === old) continue;
        tab[b] = to;
        members[old]--;
        members[to]++;
        for (let c = 0; c < size; c++) {
          if (c === b) continue;
          links[c * count + old] -= weights[c * size + b];
          links[c * count + to] += weights[c * size + b];
        }
        moved = true;
      }
    }
    let score = 0;
    for (let b = 0; b < size; b++) score += (links[b * count + tab[b]] + weights[b * size + b]) / total;
    for (const l of load) score -= (l / total) ** 2;
    if (score > bestScore) { bestScore = score; best = tab; }
  }
  return best;
}

/** Groups without any link to others go where their names fit best. */
function placeByName(db, blocks, loose, tab, count) {
  const uses = Array.from({ length: count }, () => new Map()), all = new Map();
  tab.forEach((t, b) => blocks[b].forEach((i) => wordsOf(db, i).forEach((w) => {
    uses[t].set(w, (uses[t].get(w) ?? 0) + 1);
    all.set(w, (all.get(w) ?? 0) + 1);
  })));
  for (const b of loose) {
    const fit = uses.map((words) => blocks[b].reduce((sum, i) =>
      sum + [...wordsOf(db, i)].reduce((s, w) => s + (words.get(w) ?? 0) / (all.get(w) ?? 1), 0), 0));
    tab[b] = fit.indexOf(Math.max(...fit));
  }
}

/**
 * Sorts all items of a tuned db (see `tune`). A generator, so that it can be run in
 * slices: it yields how much is done, from 0 to 1, and returns
 * { natural, tabs, links }: the natural groups, the tabs for each number from 1 to 15
 * (each a list of {name, examples, ties, items}), and the number of links used. `ties`
 * holds the total score of the links to each group before it in the list, then to itself.
 */
export function* sortGame(db) {
  const { n, minWeight, mostMatches } = db;
  const row = scorer(db);
  const steps = (mostMatches ? 1 : 3) * n;
  let step = 0;
  const every = 64;

  // 1. Each item's best matches, seen from both ends.
  const near = Array.from({ length: n }, () => new Map());
  for (let i = 0; i < n; i++) {
    const scores = row(i);
    for (const j of highest(scores, mostMatches || NEAREST, minWeight)) { near[i].set(j, scores[j]); near[j].set(i, scores[j]); }
    if (++step % every === 0) yield step / steps;
  }

  // 2. Blocks of closely tied items, and the links between blocks.
  const inBlock = louvain(near, BLOCK_RESOLUTION);
  const size = inBlock.reduce((a, b) => Math.max(a, b), -1) + 1;
  const blocks = Array.from({ length: size }, () => []);
  inBlock.forEach((b, i) => blocks[b].push(i));
  const weights = new Float64Array(size * size), degree = new Float64Array(n);
  let links = 0;
  const add = (i, others, w, found) => {
    const from = inBlock[i] * size;
    let sum = 0;
    for (let k = 0; k < found; k++) { weights[from + inBlock[others[k]]] += w[k]; sum += w[k]; }
    degree[i] = sum;
    links += found / 2;
  };
  const others = new Uint32Array(n), w = new Float32Array(n);
  const kept = mostMatches ? near.map((m) => [Uint32Array.from(m.keys()), Float32Array.from(m.values())]) : null;
  kept?.forEach(([o, v], i) => add(i, o, v, o.length));
  for (let i = 0; !kept && i < n; i++) {
    add(i, others, w, linksOf(row(i), minWeight, others, w));
    if (++step % every === 0) yield step / steps;
  }

  // 3. Blocks into natural groups, and afresh into each number of tabs.
  const tied = [], loose = [];
  for (let b = 0; b < size; b++) {
    let outside = 0;
    for (let c = 0; c < size; c++) if (c !== b) outside += weights[b * size + c];
    (outside > 0 ? tied : loose).push(b);
  }
  if (!tied.length) tied.push(...loose.splice(0));
  const between = new Float64Array(tied.length ** 2);
  tied.forEach((b, x) => tied.forEach((c, y) => { between[x * tied.length + y] = weights[b * size + c]; }));
  const sorts = [louvain(blocks.map((_, b) => new Map(blocks.map((_, c) => [c, weights[b * size + c] / (b === c ? 2 : 1)]).filter(([, w]) => w))))];
  for (let t = 1; t <= MOST_TABS; t++) {
    const wanted = Math.min(t, tied.length), tab = [];
    arrange(between, tied.length, wanted).forEach((g, x) => { tab[tied[x]] = g; });
    placeByName(db, blocks, loose, tab, wanted);
    sorts.push(tab);
    yield step / steps;
  }

  // 4. Every item may move to the group it fits best, in all sorts at the same time.
  const total = degree.reduce((a, b) => a + b, 0) || 1;
  const parts = sorts.map((tab) => {
    const groups = Math.max(...tab) + 1;
    const owner = Uint32Array.from(inBlock, (b) => tab[b]);
    const load = new Float64Array(groups), members = new Uint32Array(groups);
    owner.forEach((g, i) => { load[g] += degree[i]; members[g]++; });
    return { owner, load, members, to: new Float64Array(groups), own: new Float64Array(n), between: new Float64Array(groups ** 2), moves: 0 };
  });
  const settle = (i, others, w, found) => {
    for (const p of parts) {
      const { owner, load, members, to } = p, old = owner[i];
      to.fill(0);
      for (let k = 0; k < found; k++) to[owner[others[k]]] += w[k];
      let best = old;
      if (members[old] > 1) {
        load[old] -= degree[i];
        let most = to[old] - load[old] * degree[i] / total + 1e-9;
        for (let g = 0; g < to.length; g++) {
          const gain = to[g] - load[g] * degree[i] / total;
          if (to[g] > 0 && gain > most) { most = gain; best = g; }
        }
        load[best] += degree[i];
        if (best !== old) { owner[i] = best; members[old]--; members[best]++; p.moves++; }
      }
      p.own[i] = to[best];
      for (let g = 0; g < to.length; g++) p.between[best * to.length + g] += to[g];
    }
  };
  if (kept) {
    for (let sweep = 0; sweep < 20; sweep++) {
      parts.forEach((p) => { p.moves = 0; p.between.fill(0); });
      kept.forEach(([o, v], i) => settle(i, o, v, o.length));
      if (parts.every((p) => !p.moves)) break;
      yield 1;
    }
  } else {
    // Once is nearly all of the gain, and working out every score again is slow.
    for (let i = 0; i < n; i++) {
      settle(i, others, w, linksOf(row(i), minWeight, others, w));
      if (++step % every === 0) yield step / steps;
    }
  }

  const finish = ({ owner, own, members, between }, smallest) => {
    const groups = Array.from(members, () => []), size = members.length;
    owner.forEach((g, i) => groups[g].push(i));
    const sorted = groups.filter((g) => g.length >= smallest).sort((a, b) => b.length - a.length || a[0] - b[0]);
    const names = nameGroups(db, sorted), place = sorted.map((g) => groups.indexOf(g));
    return sorted.map((items, g) => {
      // Up to 8 different names, starting with the items most tied to the rest.
      const ranked = [...items].sort((a, b) => own[b] - own[a] || a - b), examples = new Map();
      for (let i = 0; i < ranked.length && examples.size < 8; i += Math.max(1, Math.floor(ranked.length / 24))) {
        if (!examples.has(db.names[ranked[i]])) examples.set(db.names[ranked[i]], ranked[i]);
      }
      const ties = place.slice(0, g + 1).map((h) =>
        Number(((between[place[g] * size + h] + between[h * size + place[g]]) / 2).toPrecision(3)));
      return { name: names[g], examples: [...examples.values()], ties, items };
    });
  };
  const [natural, ...tabs] = parts.map((p, i) => finish(p, i ? 1 : SMALLEST));
  return { natural, tabs, links };
}

/** A letter per item says which group it is in, to keep the file small. A "-" is in none. */
export function packGroups(n, groups) {
  const of = Array(n).fill('-');
  groups.forEach((g, x) => g.items.forEach((i) => { of[i] = String.fromCharCode(LETTER + x); }));
  return { names: groups.map((g) => g.name), examples: groups.map((g) => g.examples), ties: groups.map((g) => g.ties), of: of.join('') };
}
const LETTER = 0x100;  // from here on no letter needs escaping in JSON

export function unpackGroups({ names, examples, ties, of }) {
  const groups = names.map((name, g) => ({ name, examples: examples[g], ties: ties[g], items: [] }));
  for (let i = 0; i < of.length; i++) if (of[i] !== '-') groups[of.charCodeAt(i) - LETTER].items.push(i);
  return groups;
}
