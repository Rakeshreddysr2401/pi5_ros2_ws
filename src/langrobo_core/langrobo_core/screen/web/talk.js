// The conversation: what was said and shown, newest at the bottom (screen/state.py "talk").
// A photo, a web result or a list shows small here; a tap opens it full size beside.
import { figure } from './cards.js';

const pane = document.querySelector('#talk');
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const host = url => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; } };
let last = '', open = () => {};
export const onOpen = fn => { open = fn; };

const SMALL = {                                   // one line per kind of thing (screen/ui.py COMPONENTS)
  photo: p => figure(p.picture, 'thumb'),
  web: p => {
    const row = el('div', 'thumbs');
    row.append(...p.pictures.slice(0, 4).map(pic => figure(pic, 'thumb')));
    if (p.links.length) row.append(el('small', 'src', p.links.map(l => host(l.url)).filter(Boolean).join(' · ')));
    return row;
  },
  list: p => { const d = el('div', 'mini'); d.append(el('b', '', p.title), el('span', '', p.items.length ? p.items.join(', ') : 'empty')); return d; },
  places: p => { const d = el('div', 'mini'); d.append(el('b', '', p.title), el('span', '', p.places.join(', '))); return d; },
  notice: p => el('div', 'mini', p.text ? `${p.title}: ${p.text}` : p.title),
  ask: p => el('div', 'mini', p.options.length ? p.options.join(' · ') : 'Waiting for your answer'),
};

function bubble(e) {
  const b = el('div', `bubble ${e.who}`);
  if (e.text) b.append(el('p', '', e.text));
  for (const { name, props } of e.items || []) {
    const make = SMALL[name];
    if (!make) continue;
    const x = make(props);
    x.classList.add('tap');
    x.onclick = () => open({ kind: name, ...props });
    b.append(x);
  }
  return b;
}

export function render(talk) {
  const key = JSON.stringify(talk);
  if (key === last) return;
  last = key;
  pane.replaceChildren(...(talk.length ? talk.map(bubble) : [el('p', 'empty', 'Nothing said yet. Say "Hey Kino".')]));
  newest();
}

// The newest message in view: after drawing, when the pane opens (it cannot scroll while hidden) and when it resizes.
export function newest() { requestAnimationFrame(() => { pane.scrollTop = pane.scrollHeight; }); }
new ResizeObserver(newest).observe(pane);
