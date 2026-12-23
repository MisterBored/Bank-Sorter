// The "Read my bank" view: gets pictures of the bank, hands them to reader-worker.js and
// shows what it found. It imports nothing, so that build_page.py can put it in one file.

const LOOK_WIDTH = 44, LOOK_HEIGHT = 36; // the size of a cell from reader.js
const VIDEO_STEP = 0.2; // seconds between the pictures taken from a recording

/**
 * @param page  { $, el, db, open(name) -> Response, startWorker() -> Worker, useItems(indexes) }
 */
export function setUpReader(page) {
  const { $, el, db } = page;
  const looks = new Map(); // id -> { id, cell, seen, matches, sure, faded, pick }
  let worker, icons, sheet, ready, stopSharing = null, moving = false, waiting = 0, last = null, answer = null;

  const canShare = Boolean(navigator.mediaDevices?.getDisplayMedia)
    && (document.featurePolicy?.allowsFeature?.('display-capture') ?? window.top === window);
  $('share').hidden = !canShare;
  $('no-share').hidden = canShare;

  const say = (text) => { $('read-status').textContent = text; };

  /** Load the icons when they are first needed: they are 14 MB. */
  function prepare() {
    ready ??= (async () => {
      say('Loading the item icons…');
      const [list, picture] = await Promise.all(
        ['icons.json', 'icons.webp'].map(async (name) => {
          const response = await page.open(name);
          if (!response.ok) throw new Error(`${name}: ${response.status}`);
          return name.endsWith('.json') ? response.json() : new Blob([await response.arrayBuffer()], { type: 'image/webp' });
        }));
      icons = list;
      sheet = await createImageBitmap(picture, { premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
      const canvas = new OffscreenCanvas(sheet.width, sheet.height);
      const brush = canvas.getContext('2d', { willReadFrequently: true });
      brush.drawImage(sheet, 0, 0);
      const { data } = brush.getImageData(0, 0, sheet.width, sheet.height);
      worker = page.startWorker();
      worker.onerror = (e) => { say(`The reader stopped: ${e.message}. Reload the page to try again.`); answer?.(); };
      await new Promise((done) => {
        worker.onmessage = ({ data: m }) => (m.type === 'ready' ? done() : null);
        worker.postMessage({ type: 'icons', atlas: { width: sheet.width, data }, places: icons.map((i) => i.at),
          usual: icons.map((i) => Boolean(i.usual)) }, [data.buffer]);
      });
      worker.onmessage = ({ data: m }) => hear(m);
      say('');
    })().catch((error) => { ready = undefined; throw error; });
    return ready;
  }

  function hear(m) {
    if (m.type === 'failed') { say(`That picture could not be read: ${m.message}`); answer?.(); return; }
    waiting = m.waiting;
    if (m.type === 'read') {
      for (const { id } of m.spots) if (looks.has(id)) looks.get(id).seen++;
      last = m;
      showPicture();
      answer?.();
    }
    if (m.type === 'named') {
      for (const look of m.named) looks.set(look.id, { ...look, pick: undefined });
      showPicture();
    }
    draw();
  }

  // Getting pictures

  let shown = null; // what the preview draws: a playing video or a still picture
  function showPicture() {
    if (!last || !shown) return;
    const canvas = $('preview'), wide = Math.min(last.width, 1000), scale = wide / last.width;
    canvas.hidden = false;
    canvas.width = wide;
    canvas.height = Math.round(last.height * scale);
    const brush = canvas.getContext('2d');
    brush.drawImage(shown, 0, 0, canvas.width, canvas.height);
    if (!last.cell) return;
    brush.lineWidth = 2;
    for (const { x, y, id } of last.spots) {
      const look = looks.get(id);
      brush.strokeStyle = !look ? '#cdbfa5' : look.sure ? '#7ee06a' : '#ff9d5c';
      brush.strokeRect(x * scale, y * scale, last.cell * scale * 0.95, last.cell * scale * 0.8);
    }
  }

  /** Have the worker read one picture, and wait until it has. */
  function readPicture(picture, compressed = false) {
    return new Promise((done) => {
      answer = () => { answer = null; done(); };
      worker.postMessage({ type: 'picture', picture, compressed }, [picture]);
    });
  }

  async function share() {
    if (stopSharing) { stopSharing(); return; }
    let stream;
    try {
      // Asked for first: the browser only allows it straight after a click.
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 15 }, cursor: 'never', displaySurface: 'window' }, audio: false,
      });
    } catch (error) {
      say(error.name === 'NotAllowedError' ? 'Nothing was shared.' : `Sharing did not start: ${error.message}`);
      return;
    }
    const [track] = stream.getVideoTracks();
    let timer;
    stopSharing = () => {
      stopSharing = null;
      clearInterval(timer);
      worker?.postMessage({ type: 'stop' });
      stream.getTracks().forEach((t) => t.stop());
      $('share').textContent = 'Share the RuneScape window';
      draw();
    };
    track.onended = () => stopSharing?.();
    $('share').textContent = 'Stop sharing';
    try { await prepare(); } catch (error) { failedToLoad(error); stopSharing?.(); return; }
    if (!stopSharing) return;
    moving = true;
    const video = Object.assign(document.createElement('video'), { srcObject: stream, muted: true });
    await video.play();
    shown = video;
    if (window.MediaStreamTrackProcessor) {
      const { readable } = new MediaStreamTrackProcessor({ track });
      worker.postMessage({ type: 'watch', readable }, [readable]);
    } else {
      // Slows down while another window covers this one, but there is no other way here.
      let busy = false;
      timer = setInterval(async () => {
        if (busy || !video.videoWidth) return;
        busy = true;
        await readPicture(await createImageBitmap(video));
        busy = false;
      }, 200);
    }
    draw();
  }

  async function openFiles(files) {
    const pictures = [...files].filter((f) => /^(image|video)\//.test(f.type));
    if (!pictures.length) { say('Choose screenshots (PNG or JPEG) or a screen recording (MP4 or WebM).'); return; }
    stopSharing?.();
    $('files').disabled = true;
    try {
      await prepare();
      for (const [k, file] of pictures.entries()) {
        const of = pictures.length > 1 ? ` ${k + 1} of ${pictures.length}` : '';
        try {
          if (file.type.startsWith('video/')) await readVideo(file, of);
          else {
            say(`Reading picture${of}…`);
            shown = await createImageBitmap(file);
            moving = moving && looks.size > 0;
            await readPicture(await createImageBitmap(file));
          }
        } catch (error) {
          console.error(error);
          say(`${file.name} could not be opened.`);
          continue;
        }
        say(last?.cell || file.type.startsWith('video/') ? '' : `No bank was found in ${file.name}.`);
      }
    } catch (error) { failedToLoad(error); }
    $('files').disabled = false;
    $('files').value = '';
    draw();
  }

  async function readVideo(file, of) {
    const video = Object.assign(document.createElement('video'), { muted: true, preload: 'auto' });
    const url = URL.createObjectURL(file);
    const event = (name) => new Promise((done, fail) => {
      video.addEventListener(name, done, { once: true });
      video.addEventListener('error', () => fail(video.error), { once: true });
    });
    try {
      const loaded = event('loadeddata');
      video.src = url;
      await loaded;
      if (!Number.isFinite(video.duration)) {
        // A recording made by a browser doesn't say how long it is until it has been to its end.
        const moved = event('durationchange');
        video.currentTime = 1e7;
        await moved;
      }
      moving = true;
      shown = video;
      const { duration } = video;
      for (let t = 0; t < duration; t += VIDEO_STEP) {
        const there = event('seeked');
        video.currentTime = t;
        await there;
        say(`Reading recording${of}: ${Math.round(t / duration * 100)}%`);
        await readPicture(await createImageBitmap(video), true);
      }
    } finally { URL.revokeObjectURL(url); }
  }

  function failedToLoad(error) {
    console.error(error);
    say('The item icons did not load. Check your connection and try again.');
  }

  // Showing what was found

  /** The items an icon can stand for, likeliest first. */
  const itemsOf = (icon) => icons[icon].ids.map((id) => db.byId.get(String(id))).filter((i) => i !== undefined);

  function choices(look) {
    const found = new Map();
    for (const match of look.matches) {
      if (match.error > look.matches[0].error * 1.8) continue; // nothing like it
      let some = 0;
      for (const i of itemsOf(match.icon)) {
        if (some < 4 && !found.has(db.names[i])) { found.set(db.names[i], { index: i, icon: match.icon }); some++; }
      }
    }
    return [...found.values()].slice(0, 6);
  }

  const itemFor = (look) => (look.pick !== undefined ? look.pick : look.matches.length ? itemsOf(look.matches[0].icon)[0] : undefined);

  function sorted() {
    const found = new Map(), check = [], empty = new Set();
    for (const look of looks.values()) {
      if (look.pick === null || !look.matches.length) continue; // turned down, or only the edge of an icon
      const item = itemFor(look);
      if (look.pick === undefined && !look.sure) {
        // While the bank scrolls, a half hidden icon comes and goes. A real item stays a moment.
        if (!moving || look.seen > 2) check.push(look);
        continue;
      }
      if (item === undefined) continue;
      if (look.faded && look.pick === undefined && !$('placeholders').checked) { empty.add(item); continue; }
      if (!found.has(item)) found.set(item, look);
    }
    return { found, check: check.filter((l) => !found.has(itemFor(l))), empty };
  }

  function drawLook(look) {
    const canvas = el('canvas', undefined, { width: LOOK_WIDTH, height: LOOK_HEIGHT });
    const brush = canvas.getContext('2d'), image = brush.createImageData(LOOK_WIDTH, LOOK_HEIGHT);
    for (let i = 0, o = 0; i < look.cell.length; i += 3, o += 4) {
      image.data.set([look.cell[i], look.cell[i + 1], look.cell[i + 2], 255], o);
    }
    brush.putImageData(image, 0, 0);
    return canvas;
  }

  function drawIcon(icon) {
    const canvas = el('canvas', undefined, { width: LOOK_WIDTH, height: LOOK_HEIGHT });
    const [x, y, w, h] = icons[icon].at;
    canvas.getContext('2d').drawImage(sheet, x, y, w, h, (LOOK_WIDTH - w) >> 1, (LOOK_HEIGHT - h) >> 1, w, h);
    return canvas;
  }

  let open = null; // the found item whose other choices are showing
  function chooser(look) {
    const row = el('div', undefined, { className: 'choices' });
    const pick = (value) => () => { look.pick = value; open = null; draw(true); };
    for (const { index, icon } of choices(look)) {
      const button = el('button', undefined, { onclick: pick(index) });
      button.append(drawIcon(icon), el('span', db.names[index]));
      row.append(button);
    }
    row.append(el('button', 'None of these', { onclick: pick(null) }));
    return row;
  }

  let drawing = 0;
  /** Redraw at most a few times a second: a scrolling bank reports far more often. */
  function draw(now) {
    if (now === true) { clearTimeout(drawing); drawing = 0; paint(); return; }
    drawing ||= setTimeout(() => { drawing = 0; paint(); }, 300);
  }

  const things = (n, one, many) => `${n.toLocaleString('en')} ${n === 1 ? one : many}`;

  function paint() {
    const { found, check, empty } = sorted();
    $('read-count').textContent = things(found.size, 'item found', 'items found');
    const notes = [];
    if (stopSharing && last && !last.cell) notes.push('No bank in sight. Open your bank in the game and make sure nothing covers it.');
    else if (stopSharing) notes.push(last ? 'Watching. Scroll slowly through your bank from top to bottom.' : 'Waiting for the first picture…');
    if (waiting) notes.push(`Still naming ${waiting}.`);
    if (empty.size) notes.push(`${things(empty.size, 'empty placeholder', 'empty placeholders')} left out.`);
    $('read-notes').textContent = notes.join(' ');
    $('use-items').disabled = $('forget').disabled = !looks.size;
    $('use-items').disabled ||= !found.size;

    $('check').hidden = !check.length;
    $('check-title').textContent = `Check ${things(check.length, 'item', 'items')}`;
    // Rebuilding a list under someone's finger would make them press the wrong button.
    const wanted = check.slice(0, 20), box = $('check-list');
    const now = new Map([...box.children].map((c) => [Number(c.dataset.id), c]));
    for (const [id, row] of now) if (!wanted.some((l) => l.id === id)) row.remove();
    for (const look of wanted) {
      if (now.has(look.id)) continue;
      const row = el('div', undefined, { className: 'look' });
      row.dataset.id = look.id;
      row.append(drawLook(look), chooser(look));
      box.append(row);
    }

    const list = $('found-list'), have = new Map([...list.children].map((c) => [c.dataset.key, c]));
    const keys = new Set();
    for (const [item, look] of found) {
      const key = `${look.id}-${item}-${open === look.id}`;
      keys.add(key);
      if (have.has(key)) continue;
      const li = el('li');
      li.dataset.key = key;
      const button = el('button', undefined, { title: 'Wrong item? Press to change it.',
        onclick: () => { open = open === look.id ? null : look.id; draw(true); } });
      button.setAttribute('aria-expanded', open === look.id);
      button.append(drawLook(look), el('span', db.names[item]));
      li.append(button);
      if (open === look.id) li.append(chooser(look));
      // Keep an opened item where it was.
      const before = [...list.children].find((c) => c.dataset.key.startsWith(`${look.id}-`));
      if (before) before.replaceWith(li); else list.append(li);
    }
    for (const c of [...list.children]) if (!keys.has(c.dataset.key)) c.remove();
  }

  $('share').onclick = share;
  $('files').onchange = () => openFiles($('files').files);
  $('placeholders').onchange = () => draw(true);
  $('forget').onclick = () => {
    looks.clear();
    last = null; waiting = 0; moving = Boolean(stopSharing); open = null;
    $('preview').hidden = true;
    worker?.postMessage({ type: 'clear' });
    draw(true);
  };
  $('use-items').onclick = () => page.useItems([...sorted().found.keys()]);
  const inView = () => !$('read').hidden;
  addEventListener('paste', (e) => {
    if (inView() && e.clipboardData?.files.length) { e.preventDefault(); openFiles(e.clipboardData.files); }
  });
  addEventListener('dragover', (e) => { if (inView()) e.preventDefault(); });
  addEventListener('drop', (e) => {
    if (inView() && e.dataTransfer?.files.length) { e.preventDefault(); openFiles(e.dataTransfer.files); }
  });
  draw(true);
}
