// KINO's face (glossy orange eyes, owner's choice 2026-12-27), drawn and moved here. Two tables describe it:
//   MODES     what KINO is doing          FEELINGS   how it feels about it
// Both set the same few numbers, and springs move the face there, so every change is soft:
//   h, w  eye size     lid, tilt  upper lid down 0..1 and its slant (+ = sad)     odd  one eye smaller
//   x, y  where it looks           smile  mouth curve (- = sad), shown only while speaking
//   low   cheek up 0..1 (a smile)   open  mouth open 0..1      eyes  'heart' instead of the eyes
// Colours belong to style.css (.listening, .sad, ...).
const FACE = { gap: 230, w: 110, h: 140, r: 50, mouth: 46 };
const REST = { h: 1, w: 1, lid: 0, tilt: 0, odd: 0, low: 0, x: 0, y: 0, smile: 15, open: 0 };
const MODES = {
  idle: {},
  listening: { h: 1.1, w: 1.05 },
  thinking: { h: .84, x: 30, y: -16 },
  speaking: { smile: 13 },
  sleeping: { h: .07, w: 1.05, y: 24 },
};
const FEELINGS = {
  happy: { low: .54, y: 8 },
  love: { eyes: 'heart' },
  surprised: { h: 1.2, w: 1.1 },
  sad: { lid: .32, tilt: 16, y: 10 },
  worried: { h: .92, lid: .2, tilt: 11 },
  confused: { odd: .38, lid: .13, x: 14, y: -4 },
};
const FLOAT = { love: '♥', happy: '✦', confused: '?', surprised: '!' };       // what drifts up beside the eyes
const LABELS = {                                   // one line at the top: whose turn it is
  listening: ['Listening', '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/>'],
  thinking: ['Thinking', '<circle class="full" cx="5" cy="12" r="2"/><circle class="full" cx="12" cy="12" r="2"/><circle class="full" cx="19" cy="12" r="2"/>'],
  speaking: ['Speaking', '<path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM15.5 9a4.5 4.5 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11"/>'],
};
const SLEEP_AFTER_MS = 90000, EYE_Y = 112, MOUTH_Y = 226;

const $ = s => document.querySelector(s);
const root = $('#face'), stage = $('#eyes');
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const between = (a, b) => a + Math.random() * (b - a);
const clamp = (v, m) => Math.max(-m, Math.min(m, v));

// ── drawing: every eye is built around its own middle, 0,0 ──
const face = FACE;
let eyes, mouth;
function draw() {
  const { gap, w, h, r } = face, k = w / 100;                       // hearts as big as the eyes
  const ears = () => [-1, 1].map(side => [0, 1, 2].map(i => {                    // sound coming in from both sides
    const x = 280 + side * (gap / 2 + w / 2 + 24 + i * 19), tall = 22 + i * 9;
    return `<path class="ear" style="animation-delay:${(2 - i) * .18}s" d="M${x} ${EYE_Y - tall}Q${x + side * (11 + i * 4)} ${EYE_Y} ${x} ${EYE_Y + tall}"/>`;
  }).join('')).join('');
  const eye = side => `<g class="eye"><ellipse class="halo" rx="${w * 1.05}" ry="${h * 1.05}"/>
    <mask id="m${side}" maskUnits="userSpaceOnUse" x="${-w}" y="${-h}" width="${w * 2}" height="${h * 2}">
      <rect x="${-w}" y="${-h}" width="${w * 2}" height="${h * 2}" fill="#fff"/>
      <g transform="translate(0 ${-h / 2})"><rect class="lid" x="-140" y="-200" width="280" height="200"/></g>
      <ellipse class="cheek" cy="${h / 2 + 82}" rx="100" ry="72"/></mask>
    <g class="shape look" mask="url(#m${side})"><rect class="ball" x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="${r}"/>
      <ellipse class="glint shine" cx="${-w * .2}" cy="${-h * .24}" rx="13" ry="18" transform="rotate(18 ${-w * .2} ${-h * .24})"/><circle class="glint shine" cx="-3" cy="${-h * .37}" r="5"/></g>
    <path class="shape heart" transform="scale(${k})" d="M0 52 C-78 -6 -42 -58 0 -24 C42 -58 78 -6 0 52Z"/></g>`;
  stage.innerHTML = `<defs><radialGradient id="glow"><stop offset="0" class="glow-in"/><stop offset="1" class="glow-out"/></radialGradient>
    <radialGradient id="gloss" cx=".5" cy=".35" r=".75"><stop offset="0" class="eye-light"/><stop offset=".45" class="eye-mid"/><stop offset="1" class="eye-deep"/></radialGradient></defs>
    ${eye(0)}${eye(1)}<path id="mouth"/>${ears()}
    <g id="dots"><circle cx="258" cy="${MOUTH_Y}" r="5"/><circle cx="280" cy="${MOUTH_Y}" r="5"/><circle cx="302" cy="${MOUTH_Y}" r="5"/></g>`;
  eyes = [...stage.querySelectorAll('.eye')].map((g, i) => ({ g, cx: 280 + (i ? gap : -gap) / 2, lid: g.querySelector('.lid'), cheek: g.querySelector('.cheek') }));
  mouth = $('#mouth');
}

// ── springs: `at` follows `goal`; the loop stops when nothing moves, so a quiet face costs nothing ──
const at = { ...REST, blink: 1 }, goal = { ...REST, blink: 1 }, speed = {};
const SPRING = { blink: [800, 56], open: [420, 38], x: [120, 21], y: [120, 21] }, SOFT = [95, 19];     // stiffness, damping
const LIVELY = { blink: [1500, 62], x: [210, 21], y: [210, 21], h: [330, 21], w: [330, 21], low: [240, 26], lid: [240, 26], tilt: [240, 26] };
let running = 0, before = 0;
function step(now) {
  let left = Math.min(.05, (now - before) / 1000), moving = false;
  before = now;
  for (; left > 0; left -= .008) {
    const dt = Math.min(left, .008);
    for (const k in at) {
      const [stiff, damp] = LIVELY[k] || SPRING[k] || SOFT;
      speed[k] = (speed[k] || 0) + ((goal[k] - at[k]) * stiff - (speed[k] || 0) * damp) * dt;
      at[k] += speed[k] * dt;
    }
  }
  for (const k in at) {
    if (Math.abs(goal[k] - at[k]) > .002 || Math.abs(speed[k]) > .02) moving = true;
    else { at[k] = goal[k]; speed[k] = 0; }
  }
  paint();
  running = moving ? requestAnimationFrame(step) : 0;
}
function paint() {
  eyes.forEach((e, i) => {
    const side = i ? -1 : 1, open = Math.max(.05, at.h * (i ? 1 - at.odd : 1) * at.blink);
    const wide = at.w * (1 + .08 * (1 - Math.min(1, at.blink)));
    e.g.style.transform = `translate(${e.cx + at.x}px, ${EYE_Y + at.y}px) scale(${wide}, ${open})`;
    e.lid.style.transform = `translateY(${at.lid * face.h}px) rotate(${-at.tilt * side}deg)`;
    e.cheek.style.transform = `translateY(${-at.low * face.h}px)`;
  });
  const m = face.mouth * (1 - .22 * at.open), up = at.smile * 1.33 * (1 - at.open), low = at.smile * 1.33 + at.open * 34;
  const full = .5 + .42 * Math.min(1, at.open * 2);                             // a talking mouth is round, a smile is not
  mouth.setAttribute('d', `M${-m} 0C${-m * .5} ${up} ${m * .5} ${up} ${m} 0C${m * full} ${low} ${-m * full} ${low} ${-m} 0Z`);
  mouth.style.transform = `translate(${280 + at.x * .45}px, ${MOUTH_Y - at.smile * .5 + at.y * .2}px)`;
}

// ── what it shows ──
let mode = 'idle', feeling = '', feelingEnds, lastTouch = Date.now(), talk, quiet = true, heard = false, glance = [0, 0], turning = 0;
function aim() {
  const p = { ...REST, ...MODES[mode], ...(mode === 'sleeping' ? {} : FEELINGS[feeling]) };
  const { eyes: shape = 'look', ...numbers } = p;
  numbers.x += glance[0] + turning * 40;
  numbers.y += glance[1];
  if (mode === 'speaking' && !still) for (const k of ['open', 'h']) delete numbers[k];        // moveVoice moves these
  Object.assign(goal, numbers);
  const hour = new Date().getHours();
  root.className = `${mode} ${mode === 'sleeping' ? '' : feeling} as-${shape} ${quiet ? 'quiet' : ''} ${heard ? 'heard' : ''} ${hour >= 22 || hour < 6 ? 'night' : ''}`;
  if (still) { Object.assign(at, goal); paint(); return; }
  if (!running) { before = performance.now(); running = requestAnimationFrame(step); }
}
export function setMode(name, doing = '') {
  if (name !== mode) glance = [0, 0];
  mode = name;
  heard = name === 'listening' && !!doing;         // it has your sentence: no more waves
  const [words, icon] = LABELS[name] || [];
  $('#state').innerHTML = words ? `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${icon}</svg><span></span>` : '';
  if (words) $('#state span').textContent = doing || words;
  clearInterval(talk);
  if (name === 'speaking' && !still) talk = setInterval(moveVoice, 110);
  aim();
}
export function feel(name, seconds = 3) {
  if (!FEELINGS[name]) return;
  awake();
  feeling = name;
  if (FLOAT[name]) floatUp(FLOAT[name], name === 'love' ? 7 : name === 'happy' ? 4 : 1);
  clearTimeout(feelingEnds);
  feelingEnds = setTimeout(() => { feeling = ''; aim(); }, seconds * 1000);
  aim();
}
function floatUp(sign, count) {
  if (still) return;
  root.querySelectorAll('.float').forEach(s => s.remove());
  for (let i = 0; i < count; i++) {
    const s = document.createElement('span');
    s.className = 'float';
    s.textContent = sign;
    s.style.left = count > 1 ? `${between(6, 92)}%` : '89%';
    s.style.fontSize = `${count > 1 ? between(20, 44) : 64}px`;
    s.style.animationDelay = `${i * .16}s`;
    s.onanimationend = () => s.remove();
    root.append(s);
  }
}
export function words(any) { quiet = !any; aim(); }
export function turn(amount) { if (amount !== turning) { turning = amount; awake(); aim(); } }
export function awake() {
  lastTouch = Date.now();
  if (mode === 'sleeping') setMode('idle');
}
function moveVoice() {
  const t = Date.now() / 1000;
  const beat = Math.abs(Math.sin(t * 6.3) * Math.sin(t * 2.7 + 1));                             // syllables, more or less
  goal.open = .06 + .74 * beat;
  goal.h = .97 + .07 * beat;                       // the eyes talk along
  aim();
}

// ── on its own: blinking, a glance now and then, falling asleep ──
(function blinking() {
  setTimeout(() => {
    if (!still && mode !== 'sleeping') {
      goal.blink = .04; aim();
      setTimeout(() => { goal.blink = 1; aim(); }, 150);
    }
    blinking();
  }, between(3200, 7500));
})();
(function living() {
  setTimeout(() => {
    if (mode === 'idle' && !feeling) {
      if (Date.now() - lastTouch > SLEEP_AFTER_MS) setMode('sleeping');
      else if (!still) { glance = Math.random() < .55 ? [0, 0] : [between(-26, 26), between(-9, 9)]; aim(); }   // mostly at you
    }
    living();
  }, between(3000, 7000));
})();

// ── touch: it looks at the finger, a tap makes it smile, stroking is love ──
let stroked = 0, finger = null;
root.addEventListener('pointerdown', e => {
  if (e.target.closest('form, button, #talk')) return;      // the conversation is not the face
  awake(); stroked = 0; finger = [e.clientX, e.clientY];
  follow(e);
  feel('happy', 1.4);
});
root.addEventListener('pointermove', e => {
  if (finger) {
    stroked += Math.hypot(e.clientX - finger[0], e.clientY - finger[1]);
    finger = [e.clientX, e.clientY];
    if (stroked > 260) { stroked = 0; feel('love', 3); }
  }
  follow(e);
});
function follow(e) {
  if (mode !== 'idle') return;
  const b = root.getBoundingClientRect();
  glance = [((e.clientX - b.x) / b.width - .5) * 70, ((e.clientY - b.y) / b.height - .5) * 40];
  aim();
}
for (const up of ['pointerup', 'pointercancel']) addEventListener(up, () => { finger = null; });

// ── the clock: small while awake, large while resting ──
function tick() {
  const now = new Date();
  $('#time').textContent = now.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' });
  $('#date').textContent = now.toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' });
  setTimeout(tick, 60000 - now.getSeconds() * 1000 - now.getMilliseconds() + 20);
}
draw(); tick(); paint(); aim();
