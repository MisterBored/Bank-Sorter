// Adds the sort of the whole game to groups.json, with the settings saved in it.
// Run by build_data.py: node build_whole_game.mjs path/to/groups.json
import { readFileSync, writeFileSync } from 'node:fs';
import { openData } from './grouping.js';
import { packGroups, sortGame } from './whole_game.js';

const file = process.argv[2];
const data = JSON.parse(readFileSync(file, 'utf8'));
const db = openData(data);
const run = sortGame(db);
let next = run.next();
while (!next.done) next = run.next();
const { natural, tabs, links } = next.value;
data.game = { links: Math.round(links), natural: packGroups(db.n, natural), tabs: tabs.map((t) => packGroups(db.n, t)) };
writeFileSync(file, JSON.stringify(data));
console.log(`${db.n} items, ${data.game.links} links, ${natural.length} natural groups`);
