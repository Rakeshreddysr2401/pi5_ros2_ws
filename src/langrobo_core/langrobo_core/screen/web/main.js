// Joins the page to the brain: what to show comes in on /events, taps go out to /tap.
import { awake, feel, setMode, turn, words as wordsShown } from './face.js';
import { enable, onTap, setKey, show } from './cards.js';
import { newest as newestTalk, onOpen, render as renderTalk } from './talk.js';
import { connect, showStrip } from './tray.js';

const caption = document.querySelector('#caption');
let shown = 'null', felt = null, done, lastTalk = '[]';

// A phone brings its private key in the link, once; then it keeps it. (On the robot itself no key is needed.)
const KEEP = 'kinoKey', link = new URL(location.href);
let key = link.searchParams.get('key') || '';
try {
  if (key) {
    localStorage.setItem(KEEP, key);
    link.searchParams.delete('key');
    history.replaceState(null, '', link);
  } else key = localStorage.getItem(KEEP) || '';
} catch { /* storage is off: the key stays in the address */ }
setKey(key);

async function tap(action, value = '') {
  awake();
  try {
    const r = await fetch('/tap', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Kino': 'screen', 'X-Kino-Key': key },
      body: JSON.stringify({ action, value: String(value) }) });
    if (!r.ok) throw new Error(r.status);
  } catch {
    caption.textContent = 'That did not reach me. Please try again.';
    feel('confused');
    enable(true);
  }
}
// Cards the page opens by itself (menu, one timer) close with any tap; the robot does not know about them.
let own = false, ownEnds;
const closeOwn = () => { if (own) { own = false; show(null); } };
const openOwn = card => { own = true; show(card); clearTimeout(ownEnds); ownEnds = setTimeout(closeOwn, 45000); };
// the menu and the timer card close by themselves 45 s after the last touch, like any card nobody uses
document.querySelector('#panel').addEventListener('pointerdown', () => {
  if (own) { clearTimeout(ownEnds); ownEnds = setTimeout(closeOwn, 45000); }
});
onTap((action, value) => {
  if (own) { own = false; show(null); if (action === 'close') return; }
  tap(action, value);
});
// The conversation view (web/talk.js) instead of the eyes; back to the face by itself after a quiet minute.
let talking = false, talkEnds, talkHas = false, lastTray = {}, lastT = 0;
function setTalking(on) {
  talking = on;
  document.body.classList.toggle('talking', on);
  if (on) newestTalk();
  clearTimeout(talkEnds);
  if (on) talkEnds = setTimeout(() => setTalking(false), 60000);
  showStrip(lastTray, lastT, { has: talkHas, on: talking });
}
document.querySelector('#talk').addEventListener('pointerdown', () => { if (talking) setTalking(true); });
connect(tap, openOwn, () => setTalking(!talking));
onOpen(openOwn);

// The words' row has a fixed height: keep the newest words in view, and fade the older ones at the top.
function newest() {
  requestAnimationFrame(() => {
    caption.scrollTop = caption.scrollHeight;
    caption.classList.toggle('more', caption.scrollHeight > caption.clientHeight + 2);
  });
}
new ResizeObserver(newest).observe(caption);              // the row grows and shrinks smoothly

// Words appear one after another; words already there stay still while the sentence grows.
let written = [];
function write(text, theirs) {
  const words = text.split(/\s+/).filter(Boolean);
  const same = words.length >= written.length && written.every((w, i) => w === words[i]) && caption.classList.contains('theirs') === theirs;
  if (!same) { caption.replaceChildren(); written = []; }
  caption.classList.toggle('theirs', theirs);
  words.slice(written.length).forEach((w, i) => {
    const span = document.createElement('span');
    span.className = 'word';
    span.textContent = i + written.length ? ` ${w}` : w;
    span.style.animationDelay = `${i * .06}s`;
    caption.append(span);
  });
  written = words;
  wordsShown(words.length > 0);
  newest();
}

const events = new EventSource(`/events?key=${encodeURIComponent(key)}&w=${innerWidth}&h=${innerHeight}&dpr=${devicePixelRatio}`);
events.onmessage = e => {
  document.querySelector('#face').classList.remove('offline');
  const now = JSON.parse(e.data);
  clearTimeout(done);
  awake();
  setMode(now.face, now.step);
  faceNow = now.face;
  hint();
  turn(now.turn || 0);
  const yourTurn = now.face === 'listening' && !now.step;
  write(now.caption.replace(/^kino,\s*/i, '') || (yourTurn ? 'Speak now' : ''), now.face === 'thinking');
  caption.classList.toggle('hint', yourTurn && !now.caption);
  const n = now.feeling ? now.feeling.n : 0;      // a page just opened does not replay an old feeling
  if (n !== felt && felt !== null && n) feel(now.feeling.name, now.feeling.seconds);
  felt = n;
  const card = JSON.stringify(now.card);
  talkHas = (now.talk || []).length > 0;
  if (talking && JSON.stringify(now.talk) !== lastTalk) setTalking(true);        // something new: stay
  lastTalk = JSON.stringify(now.talk);
  renderTalk(now.talk || []);
  lastTray = now.tray || {}; lastT = now.t;
  showStrip(lastTray, lastT, { has: talkHas, on: talking });
  if (card !== shown) { shown = card; own = false; show(now.card); } else if (!own) enable(now.face !== 'thinking');
  if (now.brief) {                                // nobody will report the end of this sentence
    if (parent !== window) parent.postMessage({ kino: now.caption }, location.origin);
    done = setTimeout(() => { setMode('idle'); write('', false); }, Math.max(3500, now.caption.length * 75));
  }
};
events.onerror = () => {
  document.querySelector('#face').classList.add('offline');
  const refused = events.readyState === EventSource.CLOSED;
  document.querySelector('#state').textContent = refused ? '' : 'Reconnecting';
  if (refused) { caption.textContent = 'I do not know this phone yet. Please scan my QR code.'; feel('confused', 600); }
};

const form = document.querySelector('#type'), words = document.querySelector('#words');
form.hidden = !new URLSearchParams(location.search).has('type');
form.onsubmit = e => {
  e.preventDefault();
  if (words.value.trim()) tap('say', words.value.trim());
  words.value = '';
};

// Not full screen yet and very short (Chrome's bars on a phone on its side): the idle face says one touch fixes it.
const small = () => innerHeight < 300 && !document.fullscreenElement && matchMedia('(pointer: coarse)').matches;
let faceNow = 'idle';
function hint() {
  const top = document.querySelector('#state');
  if (faceNow === 'idle') top.innerHTML = small()
    ? '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg><span>Tap to fill the screen</span>' : '';
}
addEventListener('resize', hint);
document.addEventListener('fullscreenchange', hint);

// A phone as the screen: the first touch fills it, turns it on its side and keeps it awake.
// Wake lock works only over https or localhost; else set the phone's own screen timeout.
if (matchMedia('(pointer: coarse)').matches) {
  let lock;
  const awakePlease = async () => { try { lock = await navigator.wakeLock.request('screen'); } catch { lock = null; } };
  addEventListener('click', async () => {
    try {
      if (!document.fullscreenElement) await document.documentElement.requestFullscreen({ navigationUI: 'hide' });
      await screen.orientation.lock('landscape');
    } catch { /* not every browser allows it */ }
    if (!lock) awakePlease();
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && lock) awakePlease(); });
}
