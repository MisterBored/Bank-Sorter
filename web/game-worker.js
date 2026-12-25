// Does slow work away from the page, so that it stays usable meanwhile.
// In: { id, settings } to sort the whole game, or { id, fit } to work out weights.
// Out: { id, done } while it runs, then { id, natural, tabs, links } or { id, fitted }.
import { fitWeights } from './fit.js';
import { openData, tune } from './grouping.js';
import { packGroups, sortGame } from './whole_game.js';

const ready = fetch('./groups.json').then((answer) => {
  if (!answer.ok) throw new Error(`groups.json: ${answer.status}`);
  return answer.json();
}).then(openData);
let latest = 0;

onmessage = async ({ data: { id, settings, fit } }) => {
  latest = id;
  try {
    const base = await ready, db = fit ? base : tune(base, settings);
    const run = fit ? fitWeights(base, fit) : sortGame(db);
    let next = run.next(), shown = performance.now();
    while (!next.done) {
      if (performance.now() - shown > 200) {
        postMessage({ id, done: next.value });
        // Let a newer request in, and stop if there is one.
        await new Promise((go) => { setTimeout(go); });
        if (id !== latest) return;
        shown = performance.now();
      }
      next = run.next();
    }
    if (fit) { postMessage({ id, fitted: next.value }); return; }
    const { natural, tabs, links } = next.value;
    postMessage({ id, natural: packGroups(db.n, natural), tabs: tabs.map((t) => packGroups(db.n, t)), links });
  } catch (error) {
    postMessage({ id, error: String(error) });
  }
};
