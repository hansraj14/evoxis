// Tiny DOM toolkit. All dynamic text goes through textContent (no innerHTML) so data can never inject markup.
// Make append/replaceChildren tolerant of arrays and null/false children (otherwise they render as text).
for (const name of ['append', 'prepend', 'replaceChildren']) {
  const orig = Element.prototype[name];
  Element.prototype[name] = function (...nodes) { return orig.apply(this, nodes.flat(Infinity).filter((n) => n != null && n !== false)); };
}
export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
export const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };
export const $ = (sel, root = document) => root.querySelector(sel);

export function toast(msg, kind = 'info') {
  const t = h('div', { class: `toast ${kind}` }, msg);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), kind === 'err' ? 7000 : 3800);
}
export function fmtTime(ts) { return ts ? new Date(ts * 1000).toLocaleString() : '-'; }
export function ago(ts) {
  if (!ts) return '-'; const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `${Math.floor(s)}s ago`; if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`; return `${Math.floor(s / 86400)}d ago`;
}
export const badge = (text, cls) => h('span', { class: `badge b-${(cls || text).split(' ')[0]}` }, text);
export const spinner = (label) => h('span', { class: 'row' }, h('span', { class: 'spin' }), label ? h('span', { class: 'muted' }, label) : null);
export const loading = (label = 'Loading') => h('div', { class: 'empty' }, spinner(label));
export function emptyState(icon, title, text, ...actions) {
  return h('div', { class: 'card empty' }, h('div', { class: 'big' }, icon), h('h2', {}, title), h('p', {}, text), h('div', { class: 'row', style: { justifyContent: 'center' } }, actions));
}
export function errorBox(e) { return h('div', { class: 'note bad' }, e.message || String(e)); }

export function modal(title, body, actions = []) {
  const bg = h('div', { class: 'modal-bg' });
  const close = () => bg.remove();
  const box = h('div', { class: 'card modal' }, h('h2', {}, title), body, h('div', { class: 'row', style: { justifyContent: 'flex-end', marginTop: '16px' } }, actions.map((a) => a(close))));
  bg.append(box); bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(); });
  document.body.append(bg); return close;
}
export const btn = (label, onclick, cls = '', attrs = {}) => h('button', { class: cls, onclick, ...attrs }, label);
export function confirmBox(title, text, okLabel, onOk, danger = true) {
  modal(title, h('p', { class: 'muted' }, text), [(c) => btn('Cancel', c), (c) => btn(okLabel, async () => { c(); await onOk(); }, danger ? 'danger' : 'primary')]);
}
export function drawer(content) {
  const d = h('div', { class: 'drawer' }); const close = () => d.remove();
  d.append(h('div', { class: 'row', style: { justifyContent: 'flex-end' } }, btn('Close', close, 'small')), content);
  document.body.append(d); return close;
}
export function table(cols, rows, { onRow } = {}) {
  return h('table', {}, h('thead', {}, h('tr', {}, cols.map((c) => h('th', {}, c.label)))),
    h('tbody', {}, rows.map((r) => h('tr', { class: onRow ? 'click' : '', onclick: onRow ? () => onRow(r) : null }, cols.map((c) => h('td', {}, c.render ? c.render(r) : r[c.key] ?? '-'))))));
}
export function tabs(items, active, onPick) {
  return h('div', { class: 'tabs' }, items.map(([k, label]) => h('a', { class: k === active ? 'active' : '', onclick: () => onPick(k) }, label)));
}
export function poll(fn, done, every = 900, max = 300000) {
  return new Promise((resolve, reject) => {
    const t0 = Date.now();
    const tick = async () => {
      try { const v = await fn(); if (done(v)) return resolve(v); } catch (e) { return reject(e); }
      if (Date.now() - t0 > max) return reject(new Error('Timed out waiting for the server.'));
      setTimeout(tick, every);
    };
    tick();
  });
}
export function pageHead(title, sub, ...actions) {
  return h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, title), h('div', { class: 'sub' }, sub)), h('div', { class: 'row' }, actions));
}

// ---------------- charts (inline SVG)
const NS = 'http://www.w3.org/2000/svg';
const s = (tag, attrs = {}) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };
export const SEV_COLORS = { Critical: '#f87171', High: '#fb923c', Medium: '#fbbf24', Low: '#38bdf8' };
export function donut(data, colors, size = 150, label = '') {
  const total = data.reduce((a, d) => a + d.value, 0);
  const svg = s('svg', { viewBox: '0 0 100 100', width: size, height: size });
  svg.append(s('circle', { cx: 50, cy: 50, r: 36, fill: 'none', stroke: '#141c33', 'stroke-width': 12 }));
  let off = 0; const C = 2 * Math.PI * 36;
  if (total) for (const d of data) {
    if (!d.value) continue; const len = (d.value / total) * C;
    svg.append(s('circle', { cx: 50, cy: 50, r: 36, fill: 'none', stroke: colors[d.label] || '#8b5cf6', 'stroke-width': 12, 'stroke-dasharray': `${len} ${C - len}`, 'stroke-dashoffset': -off, transform: 'rotate(-90 50 50)' }));
    off += len;
  }
  const t = s('text', { x: 50, y: 52, 'text-anchor': 'middle', fill: '#e6ecff', 'font-size': 16, 'font-weight': 700 }); t.textContent = total; svg.append(t);
  const t2 = s('text', { x: 50, y: 64, 'text-anchor': 'middle', fill: '#8d9abd', 'font-size': 6 }); t2.textContent = label; svg.append(t2);
  return svg;
}
export function legend(data, colors) { return h('div', { class: 'legend' }, data.map((d) => h('span', {}, h('i', { style: { background: colors[d.label] || '#8b5cf6' } }), `${d.label} ${d.value}`))); }
export function hbars(data, color = '#22d3ee') {
  const max = Math.max(1, ...data.map((d) => d.value));
  return h('div', {}, data.map((d) => h('div', { style: { margin: '8px 0' } }, h('div', { class: 'row', style: { justifyContent: 'space-between' } }, h('span', {}, d.label), h('b', {}, d.value)), h('div', { class: 'bar' }, h('i', { style: { width: `${(100 * d.value) / max}%`, background: color } })))));
}
export function lineChart(points, { w = 520, h: ht = 140, color = '#22d3ee', unit = '', marks = [] } = {}) {
  const svg = s('svg', { viewBox: `0 0 ${w} ${ht}`, width: '100%', height: ht, preserveAspectRatio: 'none' });
  const vals = points.map((p) => p.y).filter((v) => v != null);
  if (!vals.length) { const t = s('text', { x: w / 2, y: ht / 2, 'text-anchor': 'middle', fill: '#8d9abd', 'font-size': 12 }); t.textContent = 'No data yet'; svg.append(t); return svg; }
  const max = Math.max(...vals, 1) * 1.15, pad = 6; const x = (i) => pad + (i * (w - 2 * pad)) / Math.max(1, points.length - 1); const y = (v) => ht - pad - (v / max) * (ht - 2 * pad);
  for (let i = 1; i < 4; i++) svg.append(s('line', { x1: 0, x2: w, y1: (ht / 4) * i, y2: (ht / 4) * i, stroke: '#1f2a47', 'stroke-width': 1 }));
  let d = ''; let started = false;
  points.forEach((p, i) => { if (p.y == null) { started = false; return; } d += `${started ? 'L' : 'M'}${x(i)},${y(p.y)} `; started = true; });
  svg.append(s('path', { d, fill: 'none', stroke: color, 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke' }));
  points.forEach((p, i) => { if (p.bad) svg.append(s('circle', { cx: x(i), cy: p.y == null ? ht - pad : y(p.y), r: 3.5, fill: '#f87171' })); });
  const t = s('text', { x: w - 4, y: 12, 'text-anchor': 'end', fill: '#8d9abd', 'font-size': 10 }); t.textContent = `max ${Math.round(Math.max(...vals))}${unit}`; svg.append(t);
  return svg;
}

// ---------------- minimal Python highlighter (safe: builds spans from text)
const KW = new Set('False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield'.split(' '));
export function highlightLine(line) {
  const out = []; const re = /(#.*$)|("""|'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(\b\d+(?:\.\d+)?\b)|([A-Za-z_]\w*)/g; let last = 0, m;
  while ((m = re.exec(line))) {
    if (m.index > last) out.push(line.slice(last, m.index));
    if (m[1]) out.push(h('span', { class: 'tk-c' }, m[1])); else if (m[2]) out.push(h('span', { class: 'tk-s' }, m[2]));
    else if (m[3]) out.push(h('span', { class: 'tk-n' }, m[3])); else if (KW.has(m[4])) out.push(h('span', { class: 'tk-k' }, m[4])); else out.push(m[4]);
    last = re.lastIndex;
  }
  if (last < line.length) out.push(line.slice(last)); return out;
}
export function codeView(text, { marks = {}, selected = null, python = true } = {}) {
  const lines = text.split('\n'); const tb = h('tbody');
  lines.forEach((ln, i) => tb.append(h('tr', { id: `L${i + 1}`, class: `${marks[i + 1] ? 'hl' : ''} ${selected === i + 1 ? 'sel' : ''}`, title: marks[i + 1] ? marks[i + 1].join('\n') : null },
    h('td', { class: 'ln' }, i + 1), h('td', {}, python ? highlightLine(ln) : ln))));
  return h('div', { class: 'code' }, h('table', {}, tb));
}
export function diffView(rows) {
  const tb = h('tbody');
  rows.forEach((r) => {
    const lc = r.t === 'del' ? 'del' : r.t === 'mod' ? 'mod-l' : ''; const rc = r.t === 'add' ? 'add' : r.t === 'mod' ? 'mod-r' : '';
    tb.append(h('tr', {}, h('td', { class: `n ${lc}` }, r.l ?? ''), h('td', { class: lc }, r.lt ?? ''), h('td', { class: `n ${rc}` }, r.r ?? ''), h('td', { class: rc }, r.rt ?? '')));
  });
  return h('div', { class: 'diff' }, h('table', {}, h('colgroup', {}, h('col', { style: { width: '44px' } }), h('col'), h('col', { style: { width: '44px' } }), h('col')), tb));
}
export function unifiedDiff(text) {
  return h('pre', { class: 'out' }, (text || '').split('\n').map((l) => h('div', { style: { color: l.startsWith('+') && !l.startsWith('+++') ? '#34d399' : l.startsWith('-') && !l.startsWith('---') ? '#f87171' : l.startsWith('@@') ? '#22d3ee' : '' } }, l || ' ')));
}
