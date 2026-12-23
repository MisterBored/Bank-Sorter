// Reads pictures of the bank away from the page, so that reading goes on at full speed
// while the game covers the browser window. Browsers slow hidden pages, but not workers.
import { openIcons, bankList } from './reader.js';

const EVERY = 120; // milliseconds between pictures of a shared screen
let icons, usual, list, canvas, stream = 0;

function start() { list = bankList(icons, usual); }

const tell = (look) => ({ id: look.id, seen: look.seen, cell: look.cell.data, ...look.best });

/** Name waiting items until there are none, or for `most` milliseconds. */
function nameSome(most) {
  const until = performance.now() + most, named = [];
  let look;
  while (performance.now() < until && (look = list.next())) named.push(tell(look));
  if (named.length) postMessage({ type: 'named', named, waiting: list.waiting() });
}

let naming;
function keepNaming() {
  clearTimeout(naming);
  if (!list?.waiting()) return;
  naming = setTimeout(() => { nameSome(80); keepNaming(); }, 0);
}

function read(image, compressed) {
  const { grid, spots } = list.add(image, compressed);
  postMessage({ type: 'read', width: image.width, height: image.height, waiting: list.waiting(),
    cell: grid && grid.pitch, spots: spots.map(({ x, y, look }) => ({ x, y, id: look.id })) });
  keepNaming();
}

function pixels(source, width, height) {
  if (canvas?.width !== width || canvas?.height !== height) canvas = new OffscreenCanvas(width, height);
  const brush = canvas.getContext('2d', { willReadFrequently: true });
  brush.drawImage(source, 0, 0);
  return brush.getImageData(0, 0, width, height);
}

async function watch(readable) {
  const mine = ++stream, frames = readable.getReader();
  let last = -Infinity;
  for (;;) {
    const { done, value: frame } = await frames.read();
    if (done || mine !== stream) { frame?.close(); frames.cancel().catch(() => {}); return; }
    try {
      if (performance.now() - last >= EVERY) {
        const image = pixels(frame, frame.displayWidth, frame.displayHeight);
        read(image);
        last = performance.now();
      }
    } finally { frame.close(); }
  }
}

onmessage = async ({ data: m }) => {
  try {
    if (m.type === 'icons') { icons = openIcons(m.atlas, m.places); usual = m.usual; start(); postMessage({ type: 'ready' }); }
    if (m.type === 'clear') { start(); }
    if (m.type === 'picture') { read(pixels(m.picture, m.picture.width, m.picture.height), m.compressed); m.picture.close(); }
    if (m.type === 'watch') await watch(m.readable);
    if (m.type === 'stop') stream++;
  } catch (error) {
    postMessage({ type: 'failed', message: String(error?.message ?? error) });
  }
};
