// The strip under the face: STOP and where it goes, timers with a ring, music, and the menu button.
import { feel } from './face.js';

const strip = document.querySelector('#strip');
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const press = (cls, text, act) => { const b = el('button', cls, text); b.onclick = act; return b; };
const ICON = {
  Menu: '<circle class="full" cx="5" cy="12" r="1.8"/><circle class="full" cx="12" cy="12" r="1.8"/><circle class="full" cx="19" cy="12" r="1.8"/>',
  Talk: '<path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-7l-4 3.5V16H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z"/>',
  Face: '<rect x="6" y="7" width="4" height="8" rx="2"/><rect x="14" y="7" width="4" height="8" rx="2"/>',
  Pause: '<path d="M9 6v12M15 6v12"/>', Play: '<path class="full" d="M8 5.5v13l11-6.5z"/>', Next: '<path class="full" d="M6 6v12l9-6z"/><path d="M18 6v12"/>',
};
const icon = (name, act, cls = '') => {
  const b = press(cls, null, act);
  b.setAttribute('aria-label', name);
  b.innerHTML = `<svg class="icon" viewBox="0 0 24 24">${ICON[name]}</svg>`;
  return b;
};
let tap = () => {}, open = () => {}, flip = () => {}, ahead = 0, rings = [], last = '';
export const connect = (onTap, onOpen, onTalk) => { tap = onTap; open = onOpen; flip = onTalk; };

const now = () => Date.now() / 1000 + ahead;                    // the robot's clock, not the phone's
const left = s => s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min`
  : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

function ring(t) {
  const b = press('timer', null, () => open({ kind: 'timer', title: t.label ? `${t.label} ${t.kind}` : t.kind[0].toUpperCase() + t.kind.slice(1),
    text: `Rings at ${new Date(t.due * 1000).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' })}`, id: t.id }));
  b.innerHTML = '<svg class="ring" viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r="15"/><circle class="gone" cx="18" cy="18" r="15" pathLength="1"/></svg>';
  const time = el('b'), name = el('span', 'what', t.label);
  b.append(time, name);
  rings.push({ t, time, arc: b.querySelector('.gone'), rang: false });
  return b;
}
function tick() {
  for (const r of rings) {
    const s = Math.max(0, r.t.due - now());
    r.time.textContent = s > 0 ? left(Math.ceil(s)) : 'Time!';
    r.arc.style.strokeDashoffset = 1 - Math.min(1, s / r.t.total);
    if (s <= 0 && !r.rang) {                      // done: say so on the screen too, with a way to quieten it
      r.rang = true;
      feel('surprised', 5);
      const what = r.t.kind === 'alarm' ? 'Alarm' : r.t.kind === 'reminder' ? 'Reminder' : 'Timer done';
      open({ kind: 'alarm', title: r.t.label ? `${what}: ${r.t.label}` : what, text: 'Stop quietens me, and stops me if I am moving.' });
    }
  }
}
setInterval(() => rings.length && tick(), 500);

export function showStrip(tray, robotTime, talk = { has: false, on: false }) {
  if (robotTime) ahead = robotTime - Date.now() / 1000;
  const key = JSON.stringify([tray, talk]);
  if (key === last) return;
  last = key; rings = [];
  const parts = [];
  if (tray.going) parts.push(press('halt', 'Stop', () => tap('stop')), el('span', 'going room', tray.going));
  else parts.push(icon('Menu', () => open({ kind: 'home', title: 'What shall I do?', places: tray.places || [] }), 'menu quiet-icon'));
  if (!tray.going && (talk.has || talk.on)) parts.push(icon(talk.on ? 'Face' : 'Talk', flip, 'talk-toggle quiet-icon'));
  (tray.timers || []).slice(0, tray.going || tray.music ? 1 : 3).forEach(t => parts.push(ring(t)));
  if (tray.music) {                               // while driving: Stop and where it goes first, music only a pause
    const { title, paused } = tray.music;
    const playPause = icon(paused ? 'Play' : 'Pause', () => tap('music', paused ? 'resume' : 'pause'));
    parts.push(...(tray.going ? [playPause]
      : [el('span', 'room'), el('span', 'song what', title), playPause, icon('Next', () => tap('music', 'next'))]));
  }
  strip.replaceChildren(...parts);
  document.body.classList.toggle('driving', !!tray.going);
  document.body.classList.toggle('busy', !!(tray.going || tray.music || (tray.timers || []).length));
  tick();
}
