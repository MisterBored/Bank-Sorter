// Finds and names the items in a picture of the bank. No page code in here, so
// that it runs in a worker, and the tests can run it in Node.
//
// It only looks at pixels it is given. Nothing here can reach the game.
//
// A picture goes through three steps:
//   findGrid   finds the bank window's plain background, then the rows and columns of items on it
//   cutCells   copies each item out at the game's own icon size
//   openIcons().match   compares an item with every icon, pixel by pixel

/** At 100% interface scale an icon fits in 36 x 32 pixels, and the next one starts 44 further on. */
export const PITCH = 44, ICON_WIDTH = 36, ICON_HEIGHT = 32;
const SMALLEST = 0.7, LARGEST = 4; // interface scales to look for
const NEAR = 14; // colours this close to the background are background
const CLEAR = 36; // colours further than this are certainly not
const TEXT_ROWS = 13; // the amount is written over the top of the icon

const far = (d, i, bg) => Math.max(Math.abs(d[i] - bg[0]), Math.abs(d[i + 1] - bg[1]), Math.abs(d[i + 2] - bg[2]));

/** The most common colours, most common first. */
function commonColours({ data, width, height }, most = 5) {
  const count = new Uint32Array(32768), step = Math.max(1, Math.round(Math.sqrt(width * height / 250000)));
  for (let y = 0; y < height; y += step) {
    for (let x = 0; x < width; x += step) {
      const i = (y * width + x) * 4;
      count[(data[i] >> 3) << 10 | (data[i + 1] >> 3) << 5 | data[i + 2] >> 3]++;
    }
  }
  const found = [];
  while (found.length < most) {
    let top = 0;
    for (let c = 1; c < count.length; c++) if (count[c] > count[top]) top = c;
    if (!count[top]) break;
    const colour = [top >> 10, top >> 5 & 31, top & 31].map((v) => v * 8 + 4);
    count[top] = 0;
    // A background with a slight shade spreads over neighbouring colours.
    if (found.every((f) => Math.max(...f.map((v, k) => Math.abs(v - colour[k]))) > 10)) found.push(colour);
  }
  return found;
}

/** Areas of plain background: {bg, left, right, clear: rows with nothing on them}. */
function panels(image, bg) {
  const { data, width, height } = image;
  const shortest = PITCH * SMALLEST * 3;
  const groups = [];
  for (let y = 0; y < height; y++) {
    for (let x = 0, from = 0; x <= width; x++) {
      if (x < width && far(data, (y * width + x) * 4, bg) <= NEAR) continue;
      if (x - from >= shortest) {
        let g = groups.find((p) => Math.abs(p.left - from) <= 2 && Math.abs(p.right - x) <= 2);
        if (!g) groups.push(g = { bg, left: from, right: x, clear: [] });
        if (g.clear.at(-1) !== y) g.clear.push(y);
      }
      from = x + 1;
    }
  }
  return groups.filter((g) => g.clear.length >= 8)
    .sort((a, b) => b.clear.length * (b.right - b.left) - a.clear.length * (a.right - a.left)).slice(0, 3)
    .map((g) => {
      // The scroll bar's arrow makes some rows run further than others, so count again.
      const clear = [];
      for (let y = 0; y < height; y++) {
        let x = g.left + 2;
        while (x < g.right - 2 && far(data, (y * width + x) * 4, bg) <= NEAR) x++;
        if (x >= g.right - 2) clear.push(y);
      }
      return { ...g, clear };
    });
}

/** Stretches of rows with something on them, each with clear rows above and below. */
function bandsOf({ clear }) {
  const bands = [];
  for (let k = 1; k < clear.length; k++) {
    if (clear[k] - clear[k - 1] > 1) bands.push({ top: clear[k - 1] + 1, bottom: clear[k] });
  }
  return bands;
}

/**
 * How much more there is on the columns where icons go than on the gaps between them.
 * `sums[x]` is the total of all columns before x.
 */
function columnFit(sums, pitch, start) {
  const scale = pitch / PITCH, wide = sums.length - 1;
  const between = (from, to) => {
    const a = Math.min(wide, Math.max(0, Math.round(from))), b = Math.min(wide, Math.max(0, Math.round(to)));
    return [sums[b] - sums[a], b - a];
  };
  let icons = 0, iconCells = 0, gaps = 0, gapCells = 0;
  for (let x = start - pitch; x < wide; x += pitch) {
    const [on, onCells] = between(x + 3 * scale, x + (ICON_WIDTH - 3) * scale);
    const [off, offCells] = between(x + (ICON_WIDTH + 1) * scale, x + (PITCH - 1) * scale);
    icons += on; iconCells += onCells; gaps += off; gapCells += offCells;
  }
  return gapCells ? icons / iconCells - 3 * gaps / gapCells : 0;
}

/** The pitch and start of the columns. Equally good answers are averaged. */
function fitColumns(sums, known) {
  const search = (pitches, step) => {
    let best = 0, ties = [];
    for (const pitch of pitches) {
      for (let start = 0; start < pitch; start += step) {
        const value = columnFit(sums, pitch, start);
        if (value > best * 1.0001) { best = value; ties = []; }
        if (value && value >= best * 0.9999) ties.push([pitch, start]);
      }
    }
    if (!ties.length) return null;
    const pitch = ties.reduce((n, t) => n + t[0], 0) / ties.length;
    // Starts wrap around: just under one pitch is next to 0.
    let x = 0, y = 0;
    for (const [p, start] of ties) { x += Math.cos(start / p * 2 * Math.PI); y += Math.sin(start / p * 2 * Math.PI); }
    const start = (Math.atan2(y, x) / (2 * Math.PI) * pitch + pitch) % pitch;
    return { value: best, pitch, start };
  };
  const range = (from, to, step) => Array.from({ length: Math.floor((to - from) / step) + 1 }, (_, k) => from + k * step);
  if (known) return search([known], 0.5);
  const rough = search(range(PITCH * SMALLEST, Math.min(PITCH * LARGEST, (sums.length - 1) / 2), 0.5), 1.5);
  if (!rough) return null;
  const fine = search(range(rough.pitch - 0.6, rough.pitch + 0.6, 0.05), 0.5);
  // Most people play at 100%, where pixels can be compared as they are.
  const usual = Math.abs(fine.pitch - PITCH) < 1 && search([PITCH], 0.5);
  return usual && usual.value > fine.value * 0.96 ? usual : fine;
}

/**
 * Where the items are: {bg, pitch, scale, x, columns, rows: [{top, bottom}]}, or null.
 * `known` is the grid of an earlier picture. Only its colour and size are tried, which is quicker.
 */
export function findGrid(image, known) {
  const { data, width } = image;
  let best = null;
  for (const bg of known ? [known.bg] : commonColours(image)) {
    for (const panel of panels(image, bg)) {
      const wide = panel.right - panel.left, bands = [];
      for (const band of bandsOf(panel)) {
        const high = band.bottom - band.top;
        band.filled = new Uint8Array(wide);
        bands.push(band);
        if (high > (ICON_HEIGHT + 4) * LARGEST) continue;
        for (let y = band.top; y < band.bottom; y++) {
          for (let x = 0, run = 0; x < wide; x++) {
            const by = far(data, (y * width + panel.left + x) * 4, bg);
            run = by > NEAR ? run + 1 : 0;
            if (run > wide * 0.6) band.line = true; // the line under a tab's name
            if (by > CLEAR) band.filled[x] = 1; // leaves out the outlines of empty slots
          }
        }
      }
      const rows = bands.filter((b) => !b.line && b.bottom - b.top >= 5 && b.bottom - b.top <= (ICON_HEIGHT + 4) * LARGEST);
      if (!rows.length) continue;
      const sums = new Float64Array(wide + 1);
      for (let x = 0; x < wide; x++) sums[x + 1] = sums[x] + rows.reduce((n, r) => n + r.filled[x], 0);
      const fit = fitColumns(sums, known?.pitch);
      if (!fit) continue;
      const scale = fit.pitch / PITCH;
      // Anything taller than an icon, such as the tab bar, ends the part that scrolls.
      const walls = bands.filter((b) => b.bottom - b.top > (ICON_HEIGHT + 4) * scale + 1);
      const firstFor = (r) => walls.reduce((y, w) => (w.bottom <= r.top ? w.bottom : y), panel.clear[0]);
      const endFor = (r) => walls.find((w) => w.top >= r.bottom)?.top ?? panel.clear.at(-1);
      const whole = rows.filter((r) => r.bottom - r.top <= (ICON_HEIGHT + 3) * scale + 1
        && r.bottom - r.top >= 6 * scale
        // A tab's name, just above its line.
        && !bands.some((b) => b.line && b.top >= r.bottom && b.top - r.bottom < 9 * scale && r.bottom - r.top < 18 * scale)
        // A row that the edge of the window cuts off would be misread. Icons are cut off a
        // little before the plain background ends.
        && r.bottom - firstFor(r) > (ICON_HEIGHT + 4) * scale && endFor(r) - r.top > (ICON_HEIGHT + 5) * scale);
      const score = fit.value / Math.sqrt(rows.length) * Math.sqrt(sums[wide]);
      if (whole.length && (!best || score > best.score)) {
        // Cells are cut in the middle of the gaps, so start half a gap before the icons.
        const x = panel.left + fit.start - (PITCH - ICON_WIDTH) / 2 * scale;
        best = { bg: exactColour(image, panel, bg), pitch: fit.pitch, scale, score, x: x < panel.left - scale * 6 ? x + fit.pitch : x,
          right: panel.right, rows: whole.map(({ top, bottom }) => ({ top, bottom })) };
      }
    }
  }
  return best && { ...best, ...sharpest(image, best, known) };
}

/**
 * On a resized screen, icon pixels don't line up with picture pixels. Find the pitch and the
 * offset ("phase") at which icons come out sharpest: anywhere else they are a blur.
 */
function sharpest(image, grid, known) {
  if (isPlain(grid.scale)) return { phase: [0, 0] };
  const row = [...grid.rows].sort((a, b) => b.bottom - b.top - (a.bottom - a.top))[0];
  const across = Math.floor((grid.right - grid.x) / grid.pitch);
  const columns = [0, 1, 2, 3, across - 3, across - 2, across - 1].filter((c, k, all) => c >= 0 && all.indexOf(c) === k);
  const sharpness = (pitch, px, py) => {
    const g = { ...grid, pitch, scale: pitch / PITCH };
    let sum = 0;
    for (const c of columns) {
      const x = px + Math.round((grid.x - px) / g.scale) * g.scale + c * pitch;
      const cell = cutCell(image, g, x, py + Math.round((row.top - py) / g.scale) * g.scale);
      for (let i = 3; i < cell.length; i++) sum += (cell[i] - cell[i - 3]) ** 2;
      for (let i = PITCH * 3; i < cell.length; i++) sum += (cell[i] - cell[i - PITCH * 3]) ** 2;
    }
    return sum;
  };
  let best = { sharp: -1 };
  const pitches = known ? [grid.pitch] : [-4, -3, -2, -1, 0, 1, 2, 3, 4].map((k) => grid.pitch + k * 0.05);
  if (!known) pitches.push(Math.round(grid.pitch), Math.round(grid.pitch * 2) / 2);
  const steps = Math.max(3, Math.ceil(grid.scale * 3));
  for (const pitch of pitches) {
    // Left to right and top to bottom are apart, so there is no need to try every pair.
    let px = 0, py = 0;
    for (const which of ['x', 'y', 'x']) {
      let top = -1, at = 0;
      for (let k = 0; k < steps; k++) {
        const phase = k / steps * pitch / PITCH;
        const sharp = which === 'x' ? sharpness(pitch, phase, py) : sharpness(pitch, px, phase);
        if (sharp > top) { top = sharp; at = phase; }
      }
      if (which === 'x') px = at; else py = at;
      if (top > best.sharp) best = { sharp: top, pitch, phase: [px, py] };
    }
  }
  return { pitch: best.pitch, scale: best.pitch / PITCH, phase: best.phase };
}

const isPlain = (scale) => Math.abs(scale - 1) < 0.004;

/** The average background colour of the panel's clear rows. */
function exactColour({ data, width }, { left, right, clear }, bg) {
  const sum = [0, 0, 0];
  let n = 0;
  for (let k = 0; k < clear.length; k += Math.ceil(clear.length / 40)) {
    for (let x = left; x < right; x += 3) {
      const i = (clear[k] * width + x) * 4;
      if (far(data, i, bg) > NEAR) continue;
      for (let c = 0; c < 3; c++) sum[c] += data[i + c];
      n++;
    }
  }
  return n ? sum.map((v) => v / n) : bg;
}

/**
 * Every item of the grid at the game's own size: [{x, y, data, blank}], where x and y
 * are in the picture and data is PITCH x CELL_HEIGHT pixels of RGB.
 */
export const CELL_HEIGHT = ICON_HEIGHT + 4;
export function cutCells(image, grid, compressed = false) {
  const cells = [];
  const { scale, pitch, phase: [px, py] } = grid;
  // The same whole number of icon pixels from the phase for every cell.
  const onPhase = (at, phase) => phase + Math.round((at - phase) / scale) * scale;
  for (const row of grid.rows) {
    for (let x = onPhase(grid.x, px); x + ICON_WIDTH * scale <= grid.right; x += pitch) {
      const cell = cutCell(image, grid, x, onPhase(row.top - scale, py));
      const bg = clearBox(cell, grid.bg);
      let marks = 0;
      for (let i = 0; i < cell.length; i += 3) marks += far(cell, i, bg) > CLEAR;
      if (marks >= 12) cells.push({ x, y: row.top, data: cell, bg, sharp: isPlain(scale), compressed });
    }
  }
  return cells;
}

/**
 * The first item of a tab sits in a shaded box. Wipe the box and return its colour, which
 * is then the background of this one item. For any other item, return `bg`.
 */
function clearBox(cell, bg) {
  const corners = [[6, 30], [37, 30], [37, 5]].map(([x, y]) => (y * PITCH + x) * 3);
  const box = [0, 1, 2].map((c) => corners.reduce((n, i) => n + cell[i + c], 0) / 3);
  const by = Math.max(...box.map((v, c) => Math.abs(v - bg[c])));
  if (by < 4 || by > 40 || corners.some((i) => far(cell, i, box) > 10)) return bg;
  for (let y = 0, i = 0; y < CELL_HEIGHT; y++) {
    for (let x = 0; x < PITCH; x++, i += 3) {
      const outside = x < 5 || x > 38 || y < 2 || y > 31;
      if (outside ? far(cell, i, box) < 60 : far(cell, i, box) <= 22) for (let c = 0; c < 3; c++) cell[i + c] = box[c];
    }
  }
  return box;
}

function cutCell({ data, width, height }, { scale, bg, right }, left, top) {
  const end = Math.min(width, right); // the scroll bar starts there
  const out = new Uint8ClampedArray(PITCH * CELL_HEIGHT * 3);
  const plain = isPlain(scale); // nothing to resize
  const size = plain ? 1 : scale;
  if (plain) { left = Math.round(left); top = Math.round(top); }
  // Each output pixel comes from the middle of the area it covers, where resizing has mixed it least.
  const reach = Math.max(1, size - 1) / 2;
  const spans = (from, most) => Array.from({ length: most }, (_, k) => {
    const middle = from + (k + 0.5) * size, a = middle - reach, b = middle + reach, parts = [];
    for (let p = Math.floor(a); p < b - 1e-6; p++) parts.push([p, Math.min(b, p + 1) - Math.max(a, p)]);
    return parts;
  });
  const across = spans(left, PITCH), down = spans(top, CELL_HEIGHT);
  for (let y = 0, o = 0; y < CELL_HEIGHT; y++) {
    for (let x = 0; x < PITCH; x++, o += 3) {
      let r = 0, g = 0, b = 0, all = 0;
      for (const [py, hy] of down[y]) {
        for (const [px, hx] of across[x]) {
          const w = hy * hx, inside = px >= 0 && py >= 0 && px < end && py < height;
          const i = (py * width + px) * 4;
          r += w * (inside ? data[i] : bg[0]); g += w * (inside ? data[i + 1] : bg[1]); b += w * (inside ? data[i + 2] : bg[2]);
          all += w;
        }
      }
      out[o] = r / all; out[o + 1] = g / all; out[o + 2] = b / all;
    }
  }
  return out;
}

/**
 * Which part of a cell the amount covers: {right, bottom}, 0 when there is none. It is written
 * in yellow, white or green over the icon, from the top left, so what is under it can't be
 * compared. The limits are loose because resizing and screen sharing water the colours down.
 */
function amountArea(cell, deepest) {
  const filled = new Uint8Array(PITCH);
  let bottom = 0;
  for (let y = 0; y < deepest; y++) {
    for (let x = 0; x < PITCH; x++) {
      const i = (y * PITCH + x) * 3, r = cell[i], g = cell[i + 1], b = cell[i + 2];
      const yellow = r > 150 && g > 150 && b < Math.min(r, g) - 60 && Math.abs(r - g) < 50;
      const white = Math.min(r, g, b) > 215, green = g > 170 && g > r + 80;
      if (yellow || white || green) filled[x] = y + 1;
    }
  }
  // The first figure is always at the left. Further ones follow within a few pixels, so
  // yellow, white or green parts of an icon on their own are not taken for an amount.
  let right = 0;
  for (let x = 0; x < PITCH && x <= (right || 9) + 3; x++) {
    if (filled[x]) { right = x; bottom = Math.max(bottom, filled[x]); }
  }
  return right ? { right: right + 3, bottom: Math.min(deepest, bottom + 2) } : { right: 0, bottom: 0 };
}

/**
 * Write a colour as brightness and two hues. Hue counts for a quarter of what brightness
 * does, because screen sharing keeps brightness sharp and smears hue.
 */
function split(from, i, to, j) {
  const r = from[i], g = from[i + 1], b = from[i + 2], light = (r + 2 * g + b) / 4;
  to[j] = light * 4;
  to[j + 1] = r - light;
  to[j + 2] = b - light;
}

const EDGE = 28; // a brightness this far from the background is part of the icon
const CAP = 360;
const BLURS = [0, 0.06, 0.12]; // how much of each neighbour mixes into a pixel
const HOPELESS = 180; // after a few pixels this far off on average, it is another icon
const THIN = 260; // icons with fewer pixels than this, such as staffs, only fit in one place
// These three, and every error, are in the units of split(): 4 for each step of brightness.
 // one odd pixel counts for no more than this
const FIRST_LOOK = 6; // look at one pixel in this many before choosing which icons to compare in full

/**
 * Get the icons ready. `atlas` is one picture {width, data: RGBA} with every icon in it,
 * and `places` says where: [[x, y, width, height], ...].
 */
export function openIcons(atlas, places) {
  const icons = places.map(([left, top, w, h]) => {
    const seen = [];
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) if (atlas.data[((top + y) * atlas.width + left + x) * 4 + 3] > 127) seen.push([x, y]);
    }
    // In mixed order, so that the first few pixels are a fair sample of the icon.
    const n = seen.length, at = new Uint8Array(n * 2), lit = new Int16Array(n * 3);
    let step = Math.max(1, Math.round(n * 0.618));
    while (n > 1 && gcd(step, n) > 1) step++;
    for (let k = 0, j = 0; k < n; k++, j = (j + step) % n) {
      const [x, y] = seen[j], i = ((top + y) * atlas.width + left + x) * 4;
      at[k * 2] = x; at[k * 2 + 1] = y;
      split(atlas.data, i, lit, k * 3);
    }
    return { w, h, n, at, lit };
  });
  return { icons, match: (cell, most) => match(icons, cell, most) };
}

const gcd = (a, b) => (b ? gcd(b, a % b) : a);

/**
 * The icons that look most like a cell of cutCells: [{icon, error, faded}], best first. `error` is the
 * average colour difference per pixel, 0 for a perfect copy. `faded` marks an empty
 * placeholder, which the game draws half see-through.
 */
function match(icons, { data: cell, bg, sharp, compressed }, most = 5) {
  const slack = sharp && !compressed ? 1 : 2; // resizing makes an icon's edges uncertain
  const text = amountArea(cell, TEXT_ROWS + (compressed ? 3 : 0));
  const size = PITCH * CELL_HEIGHT;
  const own = new Int16Array(size * 3), back = new Int16Array(3); // colours, as split() writes them
  for (let i = 0; i < size * 3; i += 3) split(cell, i, own, i);
  split(bg, 0, back, 0);
  const hidden = new Uint8Array(size), plain = new Float32Array(size);
  const columns = new Uint16Array(PITCH), rows = new Uint16Array(CELL_HEIGHT);
  let total = 0, marks = 0;
  for (let y = 0, p = 0; y < CELL_HEIGHT; y++) {
    for (let x = 0; x < PITCH; x++, p++) {
      if (x < text.right && y < text.bottom) { hidden[p] = 1; continue; }
      const i = p * 3;
      const light = Math.abs(own[i] - back[0]);
      plain[p] = Math.min(CAP, light + Math.abs(own[i + 1] - back[1]) + Math.abs(own[i + 2] - back[2]));
      if (light <= EDGE && plain[p] <= EDGE * 2) plain[p] = 0;
      total += plain[p];
      if (light <= EDGE) continue; // perhaps only hue smeared past the icon's edge
      marks++;
      columns[x]++;
      rows[y]++;
    }
  }
  // Compression leaves specks around an icon. One on its own does not count as its edge.
  const enough = compressed ? 2 : 1, first = (n) => n >= enough;
  const left = columns.findIndex(first), right = columns.findLastIndex(first);
  const top = rows.findIndex(first), bottom = rows.findLastIndex(first);
  if (left < 0 || top < 0) return [];

  // The bottom and right edges of the icon are in sight, so they say where it can be.
  const hopeless = HOPELESS * (sharp ? 1 : 1.4);
  const wide = right - left + 1, high = bottom - top + 1;
  // Rather than fade every icon, undo the fading of the cell.
  const solid = (fade) => own.map((v, i) => back[i % 3] + (v - back[i % 3]) / fade);
  const cost = (icon, ox, oy, step, seen, fade) => {
    let sum = 0, off = 0, looked = 0;
    const { at, lit, n } = icon, corner = oy * PITCH + ox, cap = CAP / fade;
    for (let k = 0; k < n; k += step) {
      const p = corner + at[k * 2 + 1] * PITCH + at[k * 2];
      if (hidden[p]) continue;
      const i = p * 3, j = k * 3;
      const a = lit[j] - seen[i], b = lit[j + 1] - seen[i + 1], c = lit[j + 2] - seen[i + 2];
      let d = (a < 0 ? -a : a) + (b < 0 ? -b : b) + (c < 0 ? -c : c);
      if (d > cap) d = cap;
      off += d;
      sum += d * fade - plain[p];
      if (++looked === 16 && step > 1 && off > 16 * hopeless) return Infinity;
    }
    return sum * step;
  };
  const search = (fade) => {
    const seen = fade === 1 ? own : solid(fade);
    const lowest = bottom + 1 + slack, last = Math.max(right + slack, Math.min(text.right, right + 8));
    /** The best of the places where an icon can be: [cost, x, y]. */
    const place = (icon, sample, step, x0, x1, y0, y1) => {
      let best = [Infinity, 0, 0];
      for (let y = Math.max(0, y0); y <= y1 && y + icon.h <= CELL_HEIGHT; y += step) {
        for (let x = Math.max(0, x0); x <= x1 && x + icon.w <= PITCH; x += step) {
          const c = cost(icon, x, y, sample, seen, fade);
          if (c < best[0]) best = [c, x, y];
        }
      }
      return best;
    };
    let likely = [], worst = Infinity;
    for (let k = 0; k < icons.length; k++) {
      const icon = icons[k];
      if (icon.w < wide - 1 - slack || icon.h < high - 1 - slack) continue;
      if (!text.right && (icon.w > wide + 1 + slack || icon.h > high + 1 + slack)) continue;
      // A blurred icon still fits when it is one pixel off, so skip every other place at first.
      const [best, x, y] = place(icon, FIRST_LOOK, icon.n < THIN || sharp ? 1 : slack, right - slack - icon.w + 1, last - icon.w + 1,
        bottom - slack - icon.h + 1, lowest - icon.h);
      if (best >= worst) continue;
      likely.push([best, icon, k, x, y]);
      if (likely.length >= 240) {
        likely.sort((a, b) => a[0] - b[0]);
        likely.length = 80;
        worst = likely[79][0];
      }
    }
    likely = likely.sort((a, b) => a[0] - b[0]).slice(0, 80);
    return likely.map(([, icon, k, x, y]) => {
      const by = slack - 1;
      return [...place(icon, 1, 1, x - by, x + by, y - by, y + by), icon, k];
    }).sort((a, b) => a[0] - b[0]).slice(0, 20)
      .map(([, x, y, icon, k]) => ({ icon: k, faded: fade < 1, error: compare(icon, x, y, fade) }));
  };

  /** Draw the icon as the screen would show it, a little blurred if need be, and compare it all. */
  const drawn = new Float32Array(size * 3), soft = new Float32Array(size * 3);
  const compare = (icon, ox, oy, strength) => {
    for (let i = 0; i < drawn.length; i++) drawn[i] = back[i % 3];
    for (let k = 0; k < icon.n; k++) {
      const i = ((oy + icon.at[k * 2 + 1]) * PITCH + ox + icon.at[k * 2]) * 3;
      for (let c = 0; c < 3; c++) drawn[i + c] = back[c] + (icon.lit[k * 3 + c] - back[c]) * strength;
    }
    let least = Infinity;
    for (const blur of BLURS) {
      if (blur) {
        const row = PITCH * 3, last = drawn.length;
        for (let i = 0; i < last; i++) {
          const around = (drawn[i < 3 ? i : i - 3] + drawn[i + 3 < last ? i + 3 : i]
            + drawn[i < row ? i : i - row] + drawn[i + row < last ? i + row : i]);
          soft[i] = drawn[i] * (1 - 4 * blur) + around * blur;
        }
      }
      const seen = blur ? soft : drawn;
      let sum = 0;
      for (let p = 0, i = 0; p < size; p++, i += 3) {
        if (hidden[p]) continue;
        const d = Math.abs(own[i] - seen[i]) + 2 * (Math.abs(own[i + 1] - seen[i + 1]) + Math.abs(own[i + 2] - seen[i + 2]));
        if (d > 6) sum += Math.min(d, CAP);
      }
      least = Math.min(least, sum);
    }
    return least / 4 / Math.max(marks, icon.n * 0.7);
  };
  let found = search(1);
  found.sort((a, b) => a.error - b.error);
  // An empty placeholder always has a 0 written on it, so its amount is one figure wide.
  if (text.right && text.right <= ONE_FIGURE && !(found[0]?.error < 12)) {
    found = [...found, ...search(FADE)].sort((a, b) => a.error - b.error);
  }
  return found.slice(0, most);
}

const SURE = 18; // errors up to this are the usual difference between the wiki's icon and the screen
const FADE = 0.5;
const ONE_FIGURE = 15;

/**
 * A running list of the items seen, across many pictures. Pictures of a scrolling bank show
 * the same item again and again, so each new look is compared with the ones before, and only
 * an item not seen before has to be named. `next` names one, and is slow, so call it between
 * pictures. Nothing seen is lost when the pictures come faster than the naming.
 */
export function bankList(icons, usual) {
  const looks = [], waiting = [];
  let grid = null;

  /** Take in one picture, `compressed` if it is from a recording. Returns {grid, spots: [{x, y, look}]}, with grid null if no bank is in sight. */
  function add(image, compressed = false) {
    // The bank stays put while someone scrolls, so try the last place before searching everywhere.
    const again = grid && findGrid(image, grid);
    const found = again && again.score > grid.score * 0.15 ? { ...again, score: Math.max(again.score, grid.score) } : findGrid(image);
    if (!found) return { grid: null, spots: [] };
    // Which items are in sight nudges the fit sideways by a pixel. Hold it still, so that an
    // item is cut the same way each time and is known again.
    if (grid && found.pitch === grid.pitch && Math.abs(found.x - grid.x) < 3 * grid.scale) {
      found.x = grid.x;
      found.phase = [grid.phase[0], found.phase[1]];
    }
    grid = found;
    const spots = cutCells(image, found, compressed).map((cell) => {
      const mark = fingerprint(cell, 0, 0);
      let look = looks.find((l) => l.marks.some((m) => same(m, mark, compressed ? 2 : 1)));
      if (!look) {
        // In a recording the edges of a row are fuzzy, so the same cell can be cut a pixel off.
        const marks = compressed ? OFFSETS.map(([x, y]) => fingerprint(cell, x, y)) : [mark];
        look = { id: looks.length, cell, marks, seen: 0, best: null };
        looks.push(look);
      }
      // Naming is slow, and a recording has many smudges that are gone in the next picture.
      if (++look.seen === (compressed ? 3 : 1)) waiting.push(look);
      return { x: cell.x, y: cell.y, look };
    });
    return { grid, spots };
  }

  /** Name one waiting item and return its look, or undefined when none is waiting. */
  function next() {
    // The newest first: they are the ones in sight.
    const look = waiting.pop();
    if (!look) return undefined;
    look.best = choose(icons.match(look.cell, 8), usual, look.cell.compressed);
    return look;
  }

  return { looks, add, next, waiting: () => waiting.length };
}

/**
 * Order the matches of one item and say how sure the first one is. `usual[icon]` is true for
 * icons of tradeable items. Some quest items look just like a common item, and the common
 * one is the better guess when the picture can't tell them apart.
 */
export function choose(matches, usual, compressed = false) {
  if (!matches.length) return { matches, sure: false, faded: false };
  const top = matches[0];
  const close = matches.findIndex((m) => usual[m.icon] && m.faded === top.faded && m.error <= top.error * 1.15 + 0.3);
  const ordered = usual[top.icon] || close < 0 ? matches : [matches[close], ...matches.filter((_, k) => k !== close)];
  const rest = ordered.find((m) => m.icon !== ordered[0].icon && m !== top);
  const { error, faded } = ordered[0];
  const ahead = rest ? rest.error / error : Infinity;
  const sure = error <= (compressed ? SURE * 1.4 : SURE) || (error <= 32 && ahead > 1.25) || (error <= 45 && ahead > 1.6);
  return { matches: ordered, sure, faded };
}

const OFFSETS = [[0, 0], [0, 1], [0, -1], [1, 0], [-1, 0], [1, 1], [-1, -1], [1, -1], [-1, 1]];

/** Average colours of 4 x 4 blocks, with the cell moved by a pixel or none. */
function fingerprint({ data }, right, down) {
  const mark = new Float32Array(PITCH / 4 * CELL_HEIGHT / 4 * 3);
  for (let y = 0; y < CELL_HEIGHT; y++) {
    for (let x = 0; x < PITCH; x++) {
      const to = ((y >> 2) * PITCH / 4 + (x >> 2)) * 3;
      const fromX = Math.min(PITCH - 1, Math.max(0, x - right)), fromY = Math.min(CELL_HEIGHT - 1, Math.max(0, y - down));
      const i = (fromY * PITCH + fromX) * 3;
      for (let c = 0; c < 3; c++) mark[to + c] += data[i + c] / 16;
    }
  }
  return mark;
}

function same(a, b, loose) {
  let sum = 0;
  for (let i = 0; i < a.length; i++) {
    const by = Math.abs(a[i] - b[i]);
    if (by > 10 * loose) return false;
    sum += by;
  }
  return sum < a.length * 1.6 * loose;
}
