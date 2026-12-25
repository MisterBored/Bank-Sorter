// Works out weights from corrections: "this item belongs with those items".
// No page code in here, so the tests can run it in Node.
import { louvain, scoreList, splitInto, strongest, tune } from './grouping.js';

export const FEWEST = 5;          // corrections needed before a fit means anything
export const MOST_TO_FIT = 2000;  // items; every pair is kept once for each signal
const CLOSEST = 4;      // an item is as close to a group as to its nearest few members
const SHARPNESS = 25;   // how fast a lead in score turns into certainty
const STEPS = 120;
const FLOOR = 0.004;    // keeps a weight of 0 able to grow
// How strongly the weights are held to the current ones, from firmly to loosely.
const HOLDS = [3, 1, 0.3, 0.1, 0.03, 0.01];
const FOLDS = 5;
// Items that were left alone are weak evidence that their groups are right. These
// numbers were picked on made-up banks with known weights: without them, a fit to 25
// corrections often put more items in the wrong place than it put right.
const MOST_CALM = 80;  // of them looked at
const CALM = 0.4;      // how much they count together, when the corrections count for 1
const COST = 0.2;      // corrections lost for each of them that changes group

/** The group that holds most of these items, or -1. */
export function homeOf(owner, items) {
  const count = new Map();
  for (const i of items) if (owner[i] !== undefined) count.set(owner[i], (count.get(owner[i]) ?? 0) + 1);
  let best = -1, most = 0;
  for (const [g, c] of count) if (c > most) { best = g; most = c; }
  return best;
}

/**
 * True if the item is with the items it belongs with. An item that was moved must
 * also be apart from the items it was moved away from, or one big group would do.
 */
export function isMet(owner, { item, belongs, away }) {
  const home = homeOf(owner, belongs);
  return owner[item] === home && !(away.length && homeOf(owner, away) === home);
}

/** Turn shares of 1 into slider values with the same total as before, in steps of a half. */
export function toWeights(names, shares, total) {
  const size = Math.min(total, 10 / Math.max(...shares));
  const weights = shares.map((s) => Math.round(s * size * 2) / 2);
  if (!weights.some((w) => w > 0)) weights[shares.indexOf(Math.max(...shares))] = 0.5;
  return Object.fromEntries(names.map((name, k) => [name, weights[k]]));
}

/**
 * A generator that yields how much is done, from 0 to 1. `items` is the list, and
 * `corrections` holds { item, belongs, away } as places in that list. `count` is the
 * number of tabs, or 0 for natural groups.
 *
 * Returns { weights, now, fitted, hidden, better, moved, unmet }:
 *   now, fitted   how many corrections the current and the new weights meet
 *   hidden        how many are met when the fit did not see them
 *   better        whether that is worth the other items that change group
 *   moved         how many other items change group
 *   unmet         [[number of the correction, whether any weights tried can meet it]]
 */
export function* fitWeights(base, { settings, items, corrections, count }) {
  const names = Object.keys(settings.weights), n = items.length;
  const { min_weight: minWeight } = settings.tuning;
  const steps = names.length + HOLDS.length * (FOLDS + 1) + names.length + corrections.length;
  let step = 0;

  // Scores are a weighted sum over the signals, so score each signal once by itself.
  const alone = [];
  for (const name of names) {
    const weights = Object.fromEntries(names.map((k) => [k, k === name ? 1 : 0]));
    alone.push(scoreList(tune(base, { weights, tuning: settings.tuning }), items));
    yield ++step / steps;
  }
  const sorts = new Map();
  const sort = (weights) => {
    const key = JSON.stringify(weights);
    if (!sorts.has(key)) {
      const total = names.reduce((s, k) => s + weights[k], 0);
      const scores = items.map((_, x) => {
        const row = new Float32Array(n);
        names.forEach((name, k) => {
          const share = weights[name] / total, from = alone[k][x];
          if (share) for (let y = 0; y < n; y++) row[y] += share * from[y];
        });
        return row;
      });
      let owner;
      if (count) { owner = []; splitInto(scores, minWeight, count).forEach((g, t) => g.forEach((x) => { owner[x] = t; })); }
      else owner = louvain(strongest(scores, minWeight));
      sorts.set(key, owner);
    }
    return sorts.get(key);
  };

  const total = names.reduce((s, k) => s + settings.weights[k], 0);
  const start = names.map((k) => settings.weights[k] / total);
  const before = sort(settings.weights);

  // For each correction, the groups that the item could be in: first the right one.
  const groups = [];
  before.forEach((g, x) => (groups[g] ??= []).push(x));
  const choices = corrections.map(({ item, belongs }) => {
    const right = new Set(belongs);
    return [belongs.filter((x) => x !== item), ...groups.map((g) => g.filter((x) => x !== item && !right.has(x)))]
      .filter((g, i) => i === 0 || g.length);
  });

  const touched = new Set(corrections.map((c) => c.item));
  const calm = items.map((_, x) => x).filter((x) => !touched.has(x) && groups[before[x]].length > 1);
  const every = Math.max(1, calm.length / MOST_CALM);
  const examples = corrections.map(({ item }, c) => ({ item, near: choices[c] }));
  const quiet = Array.from({ length: Math.min(calm.length, MOST_CALM) }, (_, i) => calm[Math.floor(i * every)])
    .map((item) => ({ item, near: [before[item], ...groups.keys()].filter((g, i) => i === 0 || g !== before[item]).map((g) => groups[g].filter((x) => x !== item)).filter((g) => g.length) }));

  /** For each group an item could be in: how alike it is, by signal, to the closest few members. */
  const closest = ({ item, near }, p) => {
    const row = new Float32Array(n);
    alone.forEach((s, k) => { const from = s[item], share = p[k]; for (let y = 0; y < n; y++) row[y] += share * from[y]; });
    return near.map((members) => {
      const top = [];
      for (const x of members) {
        if (top.length < CLOSEST) { top.push(x); continue; }
        let low = 0;
        for (let i = 1; i < CLOSEST; i++) if (row[top[i]] < row[top[low]]) low = i;
        if (row[x] > row[top[low]]) top[low] = x;
      }
      return alone.map((s) => top.reduce((sum, x) => sum + s[item][x], 0) / (top.length || 1));
    });
  };

  /** Weights that make each item closest to its right group, but not far from the start. */
  const learn = (which, hold) => {
    const cases = [...which.map((c) => ({ ...examples[c], part: 1 / which.length })), ...quiet.map((q) => ({ ...q, part: CALM / quiet.length }))];
    const from = start.map((s) => Math.log(s + FLOOR)), at = [...from];
    const speed = at.map(() => 0), size = at.map(() => 0);
    const shares = () => { const e = at.map(Math.exp), sum = e.reduce((a, b) => a + b, 0); return e.map((v) => v / sum); };
    for (let t = 1; t <= STEPS; t++) {
      const p = shares(), slope = p.map(() => 0);
      // Which members are closest changes slowly, so look only now and then.
      if (t % 10 === 1) cases.forEach((c) => { c.close = closest(c, p); });
      for (const { close, part } of cases) {
        const near = close.map((parts) => ({ parts, score: parts.reduce((sum, v, k) => sum + v * p[k], 0) }));
        const high = Math.max(...near.map((g) => g.score)), e = near.map((g) => Math.exp(SHARPNESS * (g.score - high)));
        const sum = e.reduce((a, b) => a + b, 0);
        near.forEach((g, i) => { const pull = SHARPNESS * (e[i] / sum - (i === 0 ? 1 : 0)) * part; g.parts.forEach((v, k) => { slope[k] += pull * v; }); });
      }
      const mean = p.reduce((s, v, k) => s + v * slope[k], 0);
      at.forEach((_, k) => {
        const g = p[k] * (slope[k] - mean) + 2 * hold * (at[k] - from[k]) / p.length;
        speed[k] = 0.9 * speed[k] + 0.1 * g;
        size[k] = 0.99 * size[k] + 0.01 * g * g;
        at[k] -= 0.1 * (speed[k] / (1 - 0.9 ** t)) / (Math.sqrt(size[k] / (1 - 0.99 ** t)) + 1e-6);
      });
    }
    return toWeights(names, shares(), total);
  };

  // Choose how loosely to hold by hiding a fifth of the corrections at a time and
  // counting how many of the hidden ones come out right, less what changes for the
  // items left alone. Ties go to the firmer hold.
  const all = corrections.map((_, c) => c), metBy = (weights, which) => which.filter((c) => isMet(sort(weights), corrections[c])).length;
  const now = metBy(settings.weights, all);
  let best = { hidden: now, hold: null, value: now };
  for (const hold of HOLDS) {
    let hidden = 0, cost = 0;
    for (let f = 0; f < FOLDS; f++) {
      const held = all.filter((c) => c % FOLDS === f);
      if (held.length) {
        const tried = learn(all.filter((c) => c % FOLDS !== f), hold);
        hidden += metBy(tried, held);
        cost += COST * changed(before, sort(tried), touched) / FOLDS;
      }
      yield ++step / steps;
    }
    if (hidden - cost > best.value) best = { hidden, hold, value: hidden - cost };
  }
  // No setting did better on hidden corrections: show the best fit, and let the numbers say so.
  let weights = null, fitted = -1;
  for (const hold of best.hold === null ? HOLDS : [best.hold]) {
    const tried = learn(all, hold), met = metBy(tried, all);
    if (met > fitted) { weights = tried; fitted = met; }
    yield ++step / steps;
  }

  // Can the ones that are left be met at all? Try each by itself, and each signal by itself.
  const owner = sort(weights), left = all.filter((c) => !isMet(owner, corrections[c]));
  if (left.length) {
    for (const name of names) { sort(Object.fromEntries(names.map((k) => [k, k === name ? 1 : 0]))); yield ++step / steps; }
    for (const c of left) { if (![...sorts.values()].some((o) => isMet(o, corrections[c]))) sort(learn([c], 0)); yield Math.min(1, ++step / steps); }
  }
  const unmet = left.map((c) => [c, [...sorts.values()].some((o) => isMet(o, corrections[c]))]);
  return { weights, now, fitted, hidden: best.hidden, better: best.hold !== null, moved: changed(before, owner, new Set(corrections.map((c) => c.item))), unmet };
}

/** How many items, other than `but`, are no longer with most of their old group. */
export function changed(before, after, but = new Set()) {
  const groups = new Map();
  before.forEach((g, x) => (groups.has(g) ? groups.get(g).push(x) : groups.set(g, [x])));
  let moved = 0;
  for (const members of groups.values()) {
    const home = homeOf(after, members);
    moved += members.filter((x) => after[x] !== home && !but.has(x)).length;
  }
  return moved;
}
