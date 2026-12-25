// The Graph tab: items as dots joined to their best matches, or the whole game as
// one circle for each group. Picking something shows which signals its links come from.
import { explain, nameKey, scoreList, strongest, suggest } from './grouping.js';
import { matchesOf } from './whole_game.js';

// In a fixed order, so that a signal always has the same colour. Checked for colour blindness.
const SIGNALS = [
  ['skill', 'Skill', '#338ced'], ['category', 'Category', '#e76624'], ['recipe', 'Recipe', '#00a888'],
  ['same_page', 'Same wiki page', '#d28e05'], ['equipment_set', 'Equipment set', '#e24d8b'],
  ['direct_link', 'Direct link', '#0aac23'], ['template', 'Template', '#9887ef'], ['shared_links', 'Shared links', '#eb6263'],
];
const MOST_SHOWN = 300;  // items of one group in the whole game
const TICKS = 260;

/** Move nodes {x, y, r, group} apart, and linked ones ([a, b, strength from 0 to 1]) together. */
function* layout(nodes, edges, clustered) {
  const reach = clustered ? 90 : 260, speed = nodes.map(() => [0, 0]);
  for (let tick = 0; tick < TICKS; tick++) {
    const heat = (1 - tick / TICKS) ** 1.5;
    const push = (a, x, y) => { speed[a][0] += x; speed[a][1] += y; };
    for (const [a, b, w] of edges) {
      const p = nodes[a], q = nodes[b], dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy) || 1;
      const f = heat * (0.02 + 0.1 * w) * (d - p.r - q.r - 14) / d;
      push(a, dx * f, dy * f);
      push(b, -dx * f, -dy * f);
    }
    const cells = new Map(), key = (x, y) => `${x},${y}`;
    nodes.forEach((p, a) => {
      const k = key(Math.floor(p.x / reach), Math.floor(p.y / reach));
      cells.has(k) ? cells.get(k).push(a) : cells.set(k, [a]);
    });
    nodes.forEach((p, a) => {
      const cx = Math.floor(p.x / reach), cy = Math.floor(p.y / reach);
      for (let x = cx - 1; x <= cx + 1; x++) for (let y = cy - 1; y <= cy + 1; y++) {
        for (const b of cells.get(key(x, y)) ?? []) {
          if (b <= a) continue;
          const q = nodes[b], dx = q.x - p.x || (a - b) * 0.01, dy = q.y - p.y || 0.01, d = Math.hypot(dx, dy);
          if (d > reach) continue;
          const near = p.r + q.r + 5;
          let f = heat * (p.r + q.r) * (p.group === q.group ? 1.2 : 3) * (1 / d - 1 / reach);
          if (d < near) f += (near - d) * 0.25;
          push(a, -dx / d * f, -dy / d * f);
          push(b, dx / d * f, dy / d * f);
        }
      }
    });
    const middle = new Map();
    if (clustered) nodes.forEach((p) => {
      const m = middle.get(p.group) ?? [0, 0, 0];
      middle.set(p.group, [m[0] + p.x, m[1] + p.y, m[2] + 1]);
    });
    nodes.forEach((p, a) => {
      const v = speed[a], m = middle.get(p.group);
      if (m) push(a, (m[0] / m[2] - p.x) * 0.06 * heat, (m[1] / m[2] - p.y) * 0.06 * heat);
      push(a, -p.x * 0.006 * heat, -p.y * 0.006 * heat);
      v[0] *= 0.6; v[1] *= 0.6;
      p.x += v[0]; p.y += v[1];
    });
    yield;
  }
}

/**
 * `source()` gives what is on show elsewhere on the page: { db, groups, items } for the
 * list, or { db, groups } for the whole game, or null when there is nothing to draw.
 * `move(item)` asks where an item of the list belongs. Returns { update }, to be called when that changes or the tab opens.
 */
export function setUpGraph({ $, el, state, save, source, move }) {
  const canvas = $('canvas'), ink = canvas.getContext('2d'), side = $('why');
  let db, groups, nodes = [], edges = [], at = new Map(), picked = null, inside = null, map = false;
  let view = { x: 0, y: 0, zoom: 1 }, moved = false, running = 0;
  const places = { list: new Map(), game: new Map(), group: new Map() };  // where things were, so that they move rather than jump
  const colours = new Map();  // item -> colour number

  /** Give each group the colour that most of its items had before. */
  function paint() {
    const used = new Set(), found = groups.map(({ items }) => {
      const count = new Map();
      for (const i of items) if (colours.has(i)) count.set(colours.get(i), (count.get(colours.get(i)) ?? 0) + 1);
      return [...count].sort((a, b) => b[1] - a[1]).map(([c]) => c);
    });
    return groups.map(({ items }, g) => {
      let c = found[g].find((x) => !used.has(x)), next = 0;
      if (c === undefined) { while (used.has(next)) next++; c = next; }
      used.add(c);
      items.forEach((i) => colours.set(i, c));
      return `hsl(${(c * 137.5 + 45) % 360} 62% ${c % 2 ? 72 : 60}%)`;
    });
  }

  function update() {
    for (const v of ['list', 'game']) $(`graph-${v}`).setAttribute('aria-pressed', state.graph === v);
    const now = source();
    $('graph-back').hidden = true;
    if (!now) { nodes = []; edges = []; at = new Map(); picked = null; side.replaceChildren(); $('graph-about').textContent = 'There is nothing to draw. Add some items, or raise a weight.'; draw(); return; }
    ({ db, groups } = now);
    const game = state.graph === 'game', paints = paint();
    if (!game) inside = null;
    const open = game && inside !== null ? groups.findIndex((g) => g.items.includes(inside)) : -1;
    map = game && open < 0;
    const kind = map ? 'game' : game ? 'group' : 'list', old = places[kind];
    let items;
    if (map) {
      const strength = groups.map((_, a) => groups.reduce((s, _, b) => s + tie(a, b), 0));
      nodes = groups.map((g, a) => ({ group: a, name: g.name, r: 5 + Math.sqrt(g.items.length) * 0.62, colour: paints[a], key: g.examples[0], size: g.items.length }));
      const best = new Map();
      groups.forEach((_, a) => groups.map((_, b) => [b, tie(a, b) / Math.sqrt(strength[a] * strength[b] || 1)])
        .filter(([b, w]) => b !== a && w > 0).sort((x, y) => y[1] - x[1]).slice(0, 3)
        .forEach(([b, w]) => best.set(`${Math.min(a, b)},${Math.max(a, b)}`, [Math.min(a, b), Math.max(a, b), w])));
      edges = [...best.values()];
      $('graph-about').textContent = `All ${db.n.toLocaleString('en')} items are too many to draw, so each circle is a group. Lines join each group to the 3 it is most tied to for its size. Tap a group to look inside.`;
    } else {
      const group = groups[open];
      items = game ? sample(group, picked) : now.items;
      const of = new Map();
      groups.forEach((g, x) => g.items.forEach((i) => of.set(i, x)));
      nodes = items.map((i) => ({ item: i, key: i, group: of.get(i) ?? -1, name: db.names[i], r: 5, colour: paints[of.get(i)] ?? '#999' }));
      const links = strongest(scoreList(db, items), db.minWeight, 8, 1);
      edges = links.flatMap((m, a) => [...m].filter(([b]) => b > a).map(([b, w]) => [a, b, w]));
      $('graph-about').textContent = game
        ? `${group.name}: ${items.length < group.items.length ? `${items.length} of its ` : ''}${group.items.length.toLocaleString('en')} items. Lines join each item to its best matches here.`
        : `${items.length.toLocaleString('en')} items. Lines join each item to its 8 best matches, and a colour is a group.`;
      $('graph-back').hidden = !game;
    }
    const top = edges.reduce((m, e) => Math.max(m, e[2]), 0) || 1;
    edges = edges.map(([a, b, w]) => [a, b, w / top]);
    at = new Map(nodes.map((p, x) => [p.key, x]));
    if (picked !== null && !at.has(picked)) picked = null;
    const spread = 14 * Math.sqrt(nodes.length) + 60;
    nodes.forEach((p, x) => {
      const angle = p.group / groups.length * 2 * Math.PI, was = old.get(p.key);
      [p.x, p.y] = was ?? [Math.cos(angle) * spread + (x * 7.3) % 23, Math.sin(angle) * spread + (x * 5.1) % 19];
    });
    const id = ++running, steps = layout(nodes, edges, !map);
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const go = () => {
      if (id !== running) return;
      const start = performance.now();
      let done;
      do done = steps.next().done; while (!done && (still || performance.now() - start < 12));
      nodes.forEach((p) => old.set(p.key, [p.x, p.y]));
      if (!moved) fit();
      draw();
      if (!done && !$('graph').hidden) requestAnimationFrame(go);
    };
    go();
    tell();
  }

  /** The total score of the links between two groups. */
  const tie = (a, b) => groups[Math.max(a, b)].ties[Math.min(a, b)];

  /** The items of a group to draw: all, or its typical ones and others evenly from the rest. */
  function sample({ items, examples }, wanted) {
    if (items.length <= MOST_SHOWN) return items;
    const chosen = new Set(examples);
    if (items.includes(wanted)) chosen.add(wanted);
    for (let i = 0; chosen.size < MOST_SHOWN; i++) chosen.add(items[Math.floor(i * items.length / MOST_SHOWN)]);
    return [...chosen];
  }

  function fit() {
    if (!nodes.length) return;
    let l = Infinity, r = -Infinity, t = Infinity, b = -Infinity;
    for (const p of nodes) { l = Math.min(l, p.x - p.r); r = Math.max(r, p.x + p.r); t = Math.min(t, p.y - p.r); b = Math.max(b, p.y + p.r); }
    const zoom = Math.min(3, (canvas.clientWidth - 60) / (r - l), (canvas.clientHeight - 60) / (b - t));
    view = { zoom, x: canvas.clientWidth / 2 - (l + r) / 2 * zoom, y: canvas.clientHeight / 2 - (t + b) / 2 * zoom };
  }

  const mainSignal = (a, b) => Object.entries(explain(db, a, b)).sort((x, y) => y[1] - x[1])[0]?.[0];
  const colourOf = (signal) => SIGNALS.find(([k]) => k === signal)?.[2] ?? '#999';

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight, sharp = devicePixelRatio || 1;
    if (canvas.width !== Math.round(w * sharp) || canvas.height !== Math.round(h * sharp)) { canvas.width = Math.round(w * sharp); canvas.height = Math.round(h * sharp); }
    ink.setTransform(sharp, 0, 0, sharp, 0, 0);
    ink.clearRect(0, 0, w, h);
    const X = (p) => p.x * view.zoom + view.x, Y = (p) => p.y * view.zoom + view.y;
    const grow = map ? view.zoom : Math.max(0.6, Math.min(2, view.zoom));
    const centre = at.get(picked), beside = new Set();
    const mine = [];
    ink.lineCap = 'round';
    for (const e of edges) {
      const [a, b, s] = e;
      if (a === centre || b === centre) { mine.push(e); beside.add(a).add(b); continue; }
      ink.globalAlpha = (centre === undefined ? 0.12 + 0.5 * s : 0.07);
      ink.strokeStyle = '#cdbfa5';
      ink.lineWidth = (map ? 1 + 5 * s : 0.6 + 1.4 * s);
      ink.beginPath(); ink.moveTo(X(nodes[a]), Y(nodes[a])); ink.lineTo(X(nodes[b]), Y(nodes[b])); ink.stroke();
    }
    ink.globalAlpha = 1;
    for (const [a, b, s] of mine) {
      ink.strokeStyle = map ? '#ffe14a' : colourOf(mainSignal(nodes[a].item, nodes[b].item));
      ink.lineWidth = 2 + 3 * s;
      ink.beginPath(); ink.moveTo(X(nodes[a]), Y(nodes[a])); ink.lineTo(X(nodes[b]), Y(nodes[b])); ink.stroke();
    }
    nodes.forEach((p, x) => {
      ink.globalAlpha = centre === undefined || x === centre || beside.has(x) ? 1 : 0.3;
      ink.fillStyle = p.colour;
      ink.beginPath(); ink.arc(X(p), Y(p), Math.max(2, p.r * grow), 0, 7); ink.fill();
      ink.lineWidth = x === centre ? 3 : 1.5;
      ink.strokeStyle = x === centre ? '#fff' : '#2e261c';
      ink.stroke();
    });
    ink.globalAlpha = 1;

    // Names, the most useful first. One that would cover another is left out.
    const taken = [], font = getComputedStyle(document.body).fontFamily;
    const label = (text, x, y, size, colour) => {
      ink.font = `700 ${size}px ${font}`;
      const wide = ink.measureText(text).width / 2 + 3, box = [x - wide, y - size / 2 - 2, x + wide, y + size / 2 + 2];
      if (x < 0 || x > w || y < 0 || y > h) return;
      if (taken.some((t) => box[0] < t[2] && box[2] > t[0] && box[1] < t[3] && box[3] > t[1])) return;
      taken.push(box);
      ink.textAlign = 'center'; ink.textBaseline = 'middle';
      ink.lineWidth = 4; ink.lineJoin = 'round'; ink.strokeStyle = '#2e261c'; ink.strokeText(text, x, y);
      ink.fillStyle = colour; ink.fillText(text, x, y);
    };
    const named = (x, size = 13) => { const p = nodes[x]; label(p.name, X(p), Y(p) - Math.max(2, p.r * grow) - 10, size, '#f6eedd'); };
    if (centre !== undefined) { named(centre, 15); beside.forEach((x) => named(x)); }
    if (map) nodes.forEach((p, x) => { if (centre === undefined || beside.has(x)) label(p.name, X(p), Y(p), 13, '#fff'); });
    else {
      const sum = new Map();
      for (const p of nodes) { const m = sum.get(p.group) ?? [0, 0, 0]; sum.set(p.group, [m[0] + X(p), m[1] + Y(p), m[2] + 1]); }
      if (sum.size > 1 && centre === undefined) [...sum].sort((a, b) => b[1][2] - a[1][2]).forEach(([g, [x, y, c]]) => { if (groups[g]) label(groups[g].name, x / c, y / c, 14, '#ffe14a'); });
      if (view.zoom > 1.5 || nodes.length < 25) nodes.forEach((_, x) => { if (centre === undefined || beside.has(x)) named(x); });
    }
  }

  // --- What is said beside the drawing ---

  /** A bar split by signal, as wide as `full` (0 to 1). */
  function bar(parts, full = 1) {
    const total = Object.values(parts).reduce((a, b) => a + b, 0) || 1, box = el('div', undefined, { className: 'mix' });
    box.style.width = `${Math.max(2, full * 100)}%`;
    for (const [key, name, colour] of SIGNALS) {
      if (!(parts[key] / total > 0.005)) continue;
      const piece = el('span', undefined, { title: `${name}: ${Math.round(parts[key] / total * 100)}%` });
      piece.style.flexGrow = parts[key] / total;
      piece.style.background = colour;
      box.append(piece);
    }
    return box;
  }

  function table(parts, about) {
    const total = Object.values(parts).reduce((a, b) => a + b, 0) || 1, box = el('ul', undefined, { className: 'parts' });
    for (const [key, name, colour] of SIGNALS.filter(([k]) => parts[k]).sort((a, b) => parts[b[0]] - parts[a[0]])) {
      const row = el('li'), dot = el('i');
      dot.style.background = colour;
      row.append(dot, el('span', name), el('b', about ? about(key) : `${Math.round(parts[key] / total * 100)}%`));
      box.append(row);
    }
    return box;
  }

  /** What the drawn links are made of, all together. */
  function mix(chosen) {
    const sum = {};
    for (const [a, b] of chosen) for (const [k, v] of Object.entries(explain(db, nodes[a].item, nodes[b].item))) sum[k] = (sum[k] ?? 0) + v;
    return sum;
  }

  function tell() {
    const say = (...parts) => side.replaceChildren(...parts);
    if (!nodes.length) { say(); return; }
    if (map) {
      const g = at.get(picked);
      if (g === undefined) { say(el('h3', 'Groups in the whole game'), el('p', 'A bigger circle holds more items. Tap one to see which groups it is tied to, or find an item above.')); return; }
      const near = groups.map((_, b) => b).filter((b) => b !== g && tie(g, b) > 0).sort((a, b) => tie(g, b) - tie(g, a)).slice(0, 6);
      const all = groups.reduce((s, _, b) => s + tie(g, b), 0) || 1;
      const look = el('button', 'Show its items', { className: 'main', onclick: () => { inside = groups[g].examples[0]; picked = null; moved = false; places.group.clear(); update(); } });
      const list = el('ul', undefined, { className: 'parts' });
      for (const b of near) {
        const row = el('li');
        row.append(el('button', groups[b].name, { className: 'link', onclick: () => pick(groups[b].examples[0]) }), el('b', `${(tie(g, b) / all * 100).toFixed(1)}%`));
        list.append(row);
      }
      say(el('h3', groups[g].name), el('p', `${groups[g].items.length.toLocaleString('en')} items. ${Math.round(tie(g, g) / all * 100)}% of the strength of their links stays inside the group.`), look, el('h4', 'Where the rest goes'), list);
      return;
    }
    if (picked === null) {
      const drawn = mix(edges);
      say(el('h3', 'What these links are made of'), bar(drawn), table(drawn),
        el('p', 'If items sit together that you would keep apart, tap one. Its lines take the colour of the signal that counts most, and that is the weight to lower.', { className: 'soft' }));
      return;
    }
    const game = state.graph === 'game', of = (i) => groups.findIndex((g) => g.items.includes(i)), home = of(picked);
    const near = game ? matchesOf(db, picked)
      : edges.filter(([a, b]) => nodes[a].item === picked || nodes[b].item === picked)
        .map(([a, b]) => { const other = nodes[a].item === picked ? nodes[b].item : nodes[a].item; return [other, Object.values(explain(db, picked, other)).reduce((x, y) => x + y, 0)]; })
        .sort((a, b) => b[1] - a[1]).slice(0, 12);
    const list = el('div', undefined, { className: 'near' }), top = near[0]?.[1] ?? 1;
    for (const [other, score] of near) {
      const parts = explain(db, picked, other), row = el('details'), head = el('summary'), g = of(other);
      const line = el('span', undefined, { className: 'pair' });
      line.append(el('span', db.names[other]), el('b', score.toFixed(2)));
      head.append(line, bar(parts, score / top));
      if (g !== home) head.append(el('small', g < 0 ? 'in a group too small to list' : `in ${groups[g].name}`));
      const share = (k) => (k === 'direct_link' ? db.links.share : db.signals.find((s) => s.name === k).share);
      row.append(head, el('p', 'Alike × share of all weights = points', { className: 'soft' }),
        table(parts, (k) => `${Math.round(parts[k] / share(k) * 100)}% × ${Math.round(share(k) * 100)}% = ${parts[k].toFixed(3)}`),
        el('button', `Go to ${db.names[other]}`, { onclick: () => pick(other) }));
      list.append(row);
    }
    say(el('h3', db.names[picked]), el('p', home < 0 ? 'In a group too small to list.' : `In ${groups[home].name}.`),
      el('h4', near.length ? `Best matches ${game ? 'in the whole game' : 'on your list'}` : 'Nothing matches this item.'), list,
      ...(game ? [] : [el('button', 'Move to another group', { onclick: () => move(picked) })]),
      el('button', 'Clear', { onclick: () => pick(null) }));
  }

  /** Pick an item (or a group on the map, by its first example). */
  function pick(key) {
    picked = key;
    if (key !== null && !at.has(key) && state.graph === 'game') {
      // Somewhere else in the game: open its group.
      if (!map && groups.some((g) => g.items.includes(key))) { inside = key; moved = false; places.group.clear(); update(); return; }
    }
    tell();
    draw();
  }

  // --- Moving around ---

  const hold = new Map();
  let far = 0;
  const spot = (e) => { const b = canvas.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
  const zoomBy = (by, x = canvas.clientWidth / 2, y = canvas.clientHeight / 2) => {
    const zoom = Math.min(8, Math.max(0.05, view.zoom * by)), k = zoom / view.zoom;
    view = { zoom, x: x - (x - view.x) * k, y: y - (y - view.y) * k };
    moved = true;
    draw();
  };
  canvas.onpointerdown = (e) => { canvas.setPointerCapture(e.pointerId); hold.set(e.pointerId, spot(e)); if (hold.size === 1) far = 0; };
  canvas.onpointermove = (e) => {
    if (!hold.has(e.pointerId)) return;
    const was = hold.get(e.pointerId), now = spot(e);
    if (hold.size === 1) {
      far += Math.hypot(now[0] - was[0], now[1] - was[1]);
      if (far > 6) { view.x += now[0] - was[0]; view.y += now[1] - was[1]; moved = true; draw(); }
      hold.set(e.pointerId, now);
    } else {
      far = Infinity;
      const [other] = [...hold].filter(([id]) => id !== e.pointerId).map(([, p]) => p);
      const by = Math.hypot(now[0] - other[0], now[1] - other[1]) / (Math.hypot(was[0] - other[0], was[1] - other[1]) || 1);
      hold.set(e.pointerId, now);
      zoomBy(by, other[0], other[1]);
    }
  };
  canvas.onpointercancel = (e) => hold.delete(e.pointerId);
  canvas.onpointerup = (e) => {
    if (!hold.delete(e.pointerId) || far > 6 || hold.size) return;
    const [x, y] = spot(e);
    let best = null, near = 22;
    for (const p of nodes) {
      const d = Math.hypot(p.x * view.zoom + view.x - x, p.y * view.zoom + view.y - y) - (map ? p.r * view.zoom : 0);
      if (d < near) { near = d; best = p.key; }
    }
    pick(best);
  };
  canvas.addEventListener('wheel', (e) => { e.preventDefault(); zoomBy(Math.exp(-e.deltaY * 0.0015), ...spot(e)); }, { passive: false });
  $('zoom-in').onclick = () => zoomBy(1.4);
  $('zoom-out').onclick = () => zoomBy(1 / 1.4);
  $('zoom-fit').onclick = () => { moved = false; fit(); draw(); };
  $('graph-back').onclick = () => { inside = null; picked = null; moved = false; update(); };
  const seen = new ResizeObserver(() => { if (!moved) fit(); draw(); });
  seen.observe(canvas);

  for (const v of ['list', 'game']) $(`graph-${v}`).onclick = () => { state.graph = v; inside = null; picked = null; moved = false; save(); $('graph-find').value = ''; $('graph-picks').replaceChildren(); $('graph').dispatchEvent(new Event('source')); };
  $('graph-find').oninput = () => {
    const typed = nameKey($('graph-find').value);
    const found = !typed || !db ? [] : state.graph === 'game' ? suggest(db, typed) : nodes.map((p) => p.item).filter((i) => nameKey(db.names[i]).includes(typed)).slice(0, 6);
    $('graph-picks').replaceChildren(...found.map((i) => el('button', db.names[i], { onclick: () => {
      $('graph-find').value = '';
      $('graph-picks').replaceChildren();
      if (state.graph === 'game' && (map || !at.has(i)) && groups.some((g) => g.items.includes(i))) { inside = i; picked = i; moved = false; places.group.clear(); update(); } else pick(i);
    } })));
  };
  return { update };
}
