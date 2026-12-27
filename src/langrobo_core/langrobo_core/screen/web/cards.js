// The cards beside the face. A new kind = one more function in KINDS.
// Every text goes in with textContent: names come from outside (restaurants) and must never run as code.
const el = (tag, cls = '', text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const rupees = n => n == null ? '' : '₹' + Math.round(n);
let send = () => {}, key = '';
export const onTap = fn => { send = fn; };
export const setKey = k => { key = k; };
const src = u => u.startsWith('/img/') ? `${u}?key=${encodeURIComponent(key)}` : u;   // our own pictures need the key

// A picture, and what it points at (box: fractions of the picture), for cards and the conversation.
export function figure(p, cls = '') {
  const f = el('div', `fig ${cls}`), img = el('img');
  img.alt = p.caption || '';
  img.referrerPolicy = 'no-referrer';
  img.onerror = () => f.remove();
  img.src = src(p.src);
  f.append(img);
  if (p.box) {
    const [x0, y0, x1, y1] = p.box, b = el('div', 'box');
    Object.assign(b.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
    f.append(b);
  }
  if (p.caption && cls !== 'thumb') f.append(el('span', 'cap', p.caption));
  return f;
}
const host = url => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return url; } };

const button = (cls, text, action, value = '') => {
  const b = el('button', cls, text);
  b.onclick = () => { enable(false); send(action, value); };
  return b;
};
export const enable = on => document.querySelectorAll('#card button').forEach(b => { b.disabled = !on; });

function picture(dish) {
  if (!/^https:\/\//.test(dish.image || '')) return null;        // no picture is calmer than a drawn one
  const img = el('img', 'pic');
  img.alt = '';
  img.referrerPolicy = 'no-referrer';
  img.onerror = () => img.remove();
  img.src = dish.image;
  return img;
}
function item(b, name, small, price, pic) {
  const text = el('span', 'name');
  text.append(el('b', '', name));
  if (small) text.append(el('small', '', small));
  b.classList.add('item');
  if (pic) b.append(pic);
  b.append(text, el('span', 'price', price));
  return b;
}
const row = (cls, a, b) => { const r = el('div', `row ${cls}`); r.append(el('span', '', a), el('span', 'price', b)); return r; };
const close = () => [];                           // no buttons of its own: a small x in the corner

// kind: card => { list: [elements that may scroll], actions: [buttons that always stay visible] }
const KINDS = {
  dishes: c => ({
    list: c.items.map(d => item(button('', null, 'add', d.number), d.name,
      [d.veg && 'Veg', d.rating && `★ ${d.rating}`, d.restaurant].filter(Boolean).join(' · '), rupees(d.price), picture(d))),
    actions: close(),
  }),
  choice: c => ({
    list: c.items.map(o => item(button('', null, 'choose', JSON.stringify([c.number, `${c.picked} ${o.name}`.trim()])), o.name, '', rupees(o.price))),
    actions: close(),
  }),
  added: c => ({
    list: c.items.map(i => row('', `${i.quantity} × ${i.name}`, '')),
    actions: [button('stop', 'Cancel', 'cancel'), button('go', 'Review order', 'review')],
  }),
  order: c => ({
    list: c.items.map(i => row('', `${i.quantity} × ${i.name}`, rupees(i.total))),
    total: row('total', 'Total', rupees(c.total)),
    actions: [button('stop', 'Cancel', 'cancel', c.token), button('go', 'Confirm order', 'confirm', c.token)],
  }),
  photo: c => ({ list: [figure(c.picture, 'big')], actions: close() }),
  web: c => {
    const g = el('div', 'pics');
    g.append(...c.pictures.map(p => figure(p, 'tile')));
    const links = c.links.map(l => { const r = el('div', 'link'); r.append(el('span', '', l.title), el('small', '', host(l.url))); return r; });
    return { list: [...(c.pictures.length ? [g] : []), ...links], actions: close() };
  },
  replace: c => ({
    list: [],
    actions: [button('', 'Keep it', 'close'), button('go', 'Replace', 'replace', JSON.stringify([c.number, c.picked]))],
  }),
  timer: c => ({ list: [], actions: [button('', 'Cancel timer', 'untimer', c.id), button('go', 'Keep', 'close')] }),
  home: c => {
    const grid = buttons => { const g = el('div', 'grid'); g.append(...buttons); return g; };
    const list = [];
    if (c.places.length) list.push(el('h3', '', 'Go to'), grid(c.places.map(p => button('', p[0].toUpperCase() + p.slice(1), 'say', `go to the ${p}`))));
    list.push(el('h3', '', 'Timer'), grid([5, 10, 20].map(m => button('', `${m} min`, 'timer', m))),
      el('h3', '', 'Ask me'), grid([['Look around', 'look around and tell me what you see'], ['Weather', 'what is the weather today'], ['Play music', 'play some music']]
        .map(([name, words]) => button('', name, 'say', words))));
    return { list, actions: close() };
  },
  list: c => ({
    list: c.items.length ? c.items.map(i => row('', i, '')) : [el('p', 'note', 'Nothing on it.')],
    actions: close(),
  }),
  places: c => {
    const g = el('div', 'grid');
    g.append(...c.places.map(p => button('', p[0].toUpperCase() + p.slice(1), 'say', `go to the ${p}`)));
    return { list: [g], actions: close() };
  },
  alarm: () => ({ list: [], actions: [button('', 'OK', 'close'), button('go', 'Stop', 'stop')] }),
  notice: () => ({ list: [], actions: close() }),
  ask: c => ({                                   // ask_user: the answer, tapped; saying it works the same
    list: [...c.options.map(o => button('opt', o, 'answer', JSON.stringify([c.qid, o]))),
      el('p', 'hint', c.options.length ? 'Tap one, or just say it.' : 'Just say it.')],
    actions: close(),
  }),
};

export function show(card) {
  const box = document.querySelector('#card');
  document.body.classList.toggle('open', !!card);
  if (!card) return;                              // the old card stays while the panel slides shut
  const parts = (KINDS[card.kind] || KINDS.notice)(card);
  const before = box.querySelector('h2')?.textContent === card.title ? box.querySelector('.list')?.scrollTop : 0;
  const list = el('div', 'list'), actions = el('div', 'actions');
  list.append(...parts.list);
  actions.append(...parts.actions);
  const head = el('header');
  head.append(el('h2', '', card.title));
  if (!parts.actions.length) {
    const x = button('', null, 'close');
    x.setAttribute('aria-label', 'Close');
    x.innerHTML = '<svg class="icon" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
    head.append(x);
  }
  box.replaceChildren(head);
  if (card.text) box.append(el('p', 'about', card.text));
  box.append(list);
  if (card.credit) box.append(el('p', 'credit', card.credit));
  if (parts.total) { box.append(parts.total); }
  if (parts.actions.length) box.append(actions);
  const fade = () => list.classList.toggle('more', list.scrollHeight - list.scrollTop - list.clientHeight > 4);   // more below
  list.onscroll = fade;
  requestAnimationFrame(fade);
  setTimeout(fade, 600);                                       // after the card has slid in
  list.scrollTop = before || 0;                   // the same card again: stay where one was
}
