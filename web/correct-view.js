// Corrections on "Your list": move an item to the group it belongs in, then work out
// weights that would have put it there.
//
// Groups change whenever the weights do, so a correction does not name a group. It
// keeps some of the items that the item belongs with, and some it was moved away from.
import { nameKey, scoreList } from './grouping.js';
import { FEWEST, homeOf, isMet, MOST_TO_FIT } from './fit.js';

const ANCHORS = 12;  // items kept to stand for a group

/**
 * `now()` gives { db, items, natural, tabs, view, count, settings }, or null.
 * `redraw()` draws the list again, `useWeights(weights)` sets the sliders.
 */
export function setUpCorrections({ $, el, base, state, save, now, redraw, useWeights, weightNames, startWorker }) {
  const box = $('corrections'), move = $('move');
  let found = null, busy = null, worker, asked = 0;
  const name = (i) => base.names[i], number = (id) => base.byId.get(String(id));

  /** The corrections whose items are on the list, with places in the database. */
  const usable = (items) => {
    const here = new Set(items);
    return state.corrections.map((c, at) => {
      const pick = (ids) => ids.map(number).filter((i) => here.has(i));
      return { at, item: number(c.item), belongs: pick(c.belongs), away: pick(c.away) };
    }).filter((c) => here.has(c.item) && c.belongs.length);
  };
  const ownerOf = (groups) => { const owner = []; groups.forEach((g, x) => g.items.forEach((i) => { owner[i] = x; })); return owner; };

  /** The groups with every corrected item where it was put, and which items had to be moved for that. */
  function apply(groups, items) {
    const first = ownerOf(groups), owner = [...first], corrections = usable(items);
    // More than once, as an item can belong with one that is itself moved.
    for (let round = 0; round < 3; round++) for (const { item, belongs } of corrections) owner[item] = homeOf(owner, belongs);
    const held = new Set(corrections.map((c) => c.item).filter((i) => owner[i] !== first[i]));
    if (!held.size) return { groups, held };
    return { held, groups: groups.map((g, x) => ({ ...g, items: [...g.items.filter((i) => owner[i] === x), ...[...held].filter((i) => owner[i] === x)] })).filter((g) => g.items.length) };
  }

  /** The items most tied to the rest of a group. */
  function anchors(db, items) {
    if (items.length <= ANCHORS) return items;
    const some = items.slice(0, 400), sums = scoreList(db, some).map((row) => row.reduce((a, b) => a + b, 0));
    return some.map((i, x) => [i, sums[x]]).sort((a, b) => b[1] - a[1]).slice(0, ANCHORS).map(([i]) => i);
  }

  function correct(item, belongs, away) {
    const ids = (list) => list.map((i) => base.ids[i]);
    state.corrections = state.corrections.filter((c) => number(c.item) !== item);
    if (belongs) state.corrections.push({ item: base.ids[item], belongs: ids(belongs), away: ids(away) });
    found = null;
    stop();
    save();
    redraw();
  }

  /** Ask where an item belongs. */
  function ask(item) {
    const { db, items, ...sorted } = now(), groups = apply(sorted[sorted.view], items).groups;
    const from = groups.find((g) => g.items.includes(item)), old = state.corrections.find((c) => number(c.item) === item);
    // What it was first moved away from still holds if it is moved again.
    const raw = sorted[sorted.view].find((g) => g.items.includes(item));
    const awayFrom = (to) => (raw === undefined || raw.items.some((i) => to.includes(i)) ? [] : anchors(db, raw.items.filter((i) => i !== item)));
    const put = (members) => { const to = anchors(db, members.filter((i) => i !== item)); move.close(); correct(item, to, awayFrom(to)); };
    const place = new Map(items.map((i, x) => [i, x])), row = scoreList(db, items)[place.get(item)];
    const near = (g) => g.items.map((i) => row[place.get(i)]).sort((a, b) => b - a).slice(0, 4).reduce((a, b) => a + b, 0) / Math.min(4, g.items.length);
    const list = el('div', undefined, { className: 'row' });
    groups.filter((g) => g !== from).map((g) => [g, near(g)]).sort((a, b) => b[1] - a[1])
      .forEach(([g]) => list.append(el('button', g.name.replace(/^\d+\. /, ''), { onclick: () => put(g.items) })));
    const find = el('input', undefined, { id: 'move-find', autocomplete: 'off', placeholder: 'name of an item on your list' }), hits = el('div', undefined, { className: 'row' });
    find.oninput = () => {
      const typed = nameKey(find.value);
      hits.replaceChildren(...(typed ? items.filter((i) => i !== item && nameKey(name(i)).includes(typed)).slice(0, 6) : [])
        .map((i) => el('button', name(i), { onclick: () => put([i]) })));
    };
    const end = el('div', undefined, { className: 'row' });
    if (from.items.length > 1) end.append(el('button', 'It is right where it is', { onclick: () => put(from.items) }));
    if (old) end.append(el('button', 'Remove my correction', { onclick: () => { move.close(); correct(item, null); } }));
    end.append(el('button', 'Cancel', { onclick: () => move.close() }));
    move.replaceChildren(el('h3', name(item), { id: 'move-title' }), el('p', `Now in ${from.name.replace(/^\d+\. /, '')}. Which group does it belong in? The closest come first.`), list,
      el('label', 'Or put it with another item', { htmlFor: 'move-find' }), find, hits, end);
    move.showModal();
    move.scrollTop = 0;
  }

  function stop() { worker?.terminate(); worker = null; busy = null; asked++; }

  function fit() {
    const { items, view, count, settings } = now(), chosen = usable(items), place = new Map(items.map((i, x) => [i, x]));
    const at = (list) => list.map((i) => place.get(i));
    const corrections = chosen.map((c) => ({ item: place.get(c.item), belongs: at(c.belongs), away: at(c.away) }));
    stop();
    found = null;
    const id = asked;
    busy = 0;
    const failed = (error) => { console.error(error); stop(); found = { error: true }; draw(); };
    try { worker = startWorker(); } catch (error) { failed(error); return; }
    worker.onerror = (e) => failed(e.message);
    worker.onmessage = ({ data }) => {
      if (id !== asked) return;
      if (data.error) { failed(data.error); return; }
      if (data.fitted) { stop(); found = { ...data.fitted, before: settings.weights, items: chosen.map((c) => c.item), size: items.length }; } else busy = data.done;
      draw();
    };
    worker.postMessage({ id, fit: { settings, items, corrections, count: view === 'tabs' ? count : 0 } });
    draw();
  }

  /** The corrections made so far, and the weights that suit them. */
  function draw() {
    const sorted = now();
    box.hidden = !sorted?.items.length;
    if (box.hidden) return;
    const { items, settings } = sorted, all = state.corrections.length, here = usable(items);
    const owner = ownerOf(sorted[sorted.view]), met = here.filter((c) => isMet(owner, c));
    const parts = [el('h3', all ? `Your corrections (${all})` : 'Something in the wrong group?')];
    if (!all) parts.push(el('p', 'Open a group and tap an item to move it where it belongs. After a few, the page can work out weights to match.'));
    else {
      const list = el('details'), rows = el('ul');
      list.append(el('summary', `${met.length} of ${here.length} come out right with the current weights`), rows);
      for (const c of here) {
        const row = el('li'), right = met.includes(c);
        row.append(el('span', right ? '✓' : '✗', { className: right ? 'yes' : 'no', ariaLabel: right ? 'Right' : 'Not right' }),
          el('span', `${name(c.item)}, with ${name(c.belongs[0])}${c.belongs.length > 1 ? ' and others' : ''}`),
          el('button', 'Change', { onclick: () => ask(c.item), ariaLabel: `Change ${name(c.item)}` }));
        rows.append(row);
      }
      parts.push(list);
      if (all > here.length) parts.push(el('p', `${all - here.length} more are for items that are not on this list now.`, { className: 'soft' }));
      const bar = el('div', undefined, { className: 'row' });
      if (busy !== null) bar.append(el('b', `Working out weights… ${Math.floor(busy * 100)}%`), el('button', 'Stop', { onclick: () => { stop(); draw(); } }));
      else if (items.length > MOST_TO_FIT) parts.push(el('p', `Weights can be worked out for lists of up to ${MOST_TO_FIT.toLocaleString('en')} items.`));
      else if (here.length < FEWEST) parts.push(el('p', `Make ${FEWEST - here.length} more to work out weights. Twenty or more give a better answer.`));
      else bar.append(el('button', 'Work out weights', { className: 'main', onclick: fit }));
      bar.append(el('button', 'Remove all', { onclick: (e) => {
        // Ask once more, on the button itself.
        if (e.target.dataset.sure) { state.corrections = []; found = null; stop(); save(); redraw(); } else { e.target.dataset.sure = 1; e.target.textContent = 'Tap again to remove all'; }
      } }));
      parts.push(bar);
    }
    if (found) parts.push(answer(found, settings));
    else if (state.undo) parts.push(undo());
    box.replaceChildren(...parts);
  }

  const undo = () => el('button', 'Undo: back to the weights from before', { onclick: () => {
    const { undo: back } = state;
    delete state.undo;
    useWeights(back);
  } });

  function answer(f, settings) {
    const card = el('div', undefined, { className: 'answer' });
    if (f.error) { card.append(el('p', 'The weights could not be worked out. Try again.')); return card; }
    const total = f.items.length, used = Object.entries(f.weights).every(([k, w]) => settings.weights[k] === w);
    const table = el('table'), head = el('tr');
    head.append(el('th', 'Weight'), el('th', 'Before'), el('th', 'Suggested'));
    table.append(head);
    for (const [key, w] of Object.entries(f.weights)) {
      const row = el('tr', undefined, { className: w === f.before[key] ? 'soft' : '' });
      row.append(el('td', weightNames[key]), el('td', f.before[key]), el('td', w));
      table.append(row);
    }
    const facts = el('ul');
    facts.append(el('li', `${f.fitted} of your ${total} corrections come out right, up from ${f.now}.`),
      el('li', `${f.hidden} of ${total} came out right when they were hidden while the weights were worked out, against ${f.now} with the weights from before. This is the fairer test.`),
      el('li', `${f.moved} of the ${f.size - total} items you did not correct change group.`));
    card.append(el('h3', f.better ? 'Suggested weights' : 'Weights found, but they may not help'));
    if (!f.better) card.append(el('p', 'They suit your corrections, but not clearly the rest of your list. More corrections should give a better answer.'));
    card.append(facts, table);
    const names = (tried) => f.unmet.filter(([, can]) => can === tried).map(([c]) => name(f.items[c])).join(', ');
    const never = names(false), clash = names(true);
    if (never) card.append(el('p', `No weights that were tried put these right: ${never}. The wiki data may not link them to where you want them.`));
    if (clash) card.append(el('p', `Other weights can put these right, but at the cost of the rest: ${clash}.`));
    if (f.unmet.length) card.append(el('p', 'Corrected items stay where you put them either way.', { className: 'soft' }));
    const bar = el('div', undefined, { className: 'row' });
    if (used) { if (state.undo) bar.append(undo()); else bar.append(el('p', 'These are the weights in use.')); }
    else bar.append(el('button', 'Use these weights', { className: f.better ? 'main' : '', onclick: () => { state.undo = { ...settings.weights }; useWeights(f.weights); } }));
    card.append(bar);
    return card;
  }

  return { apply, ask, draw };
}
