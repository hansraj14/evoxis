import { get, post } from './api.js';
import { h, clear, toast, btn, errorBox, loading } from './ui.js';
import { state, setPid, refreshProjects, isAdmin } from './state.js';
import { overview, projects, connect } from './pages1.js';
import { analysis, issuesPage, improvements, compare } from './pages2.js';
import { tests, monitoring, healing, reports, history, settings, adminPanel, stopTimers } from './pages3.js';

const ICON = (d) => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('viewBox', '0 0 24 24'); d.split('|').forEach((p) => { const e = document.createElementNS('http://www.w3.org/2000/svg', 'path'); e.setAttribute('d', p); s.append(e); }); return s; };
const NAV = [
  ['sec', 'Workspace'],
  ['overview', 'Overview', 'M3 12l9-9 9 9|M5 10v10h14V10', overview], ['projects', 'Projects', 'M3 7h18v13H3z|M3 7l3-4h5l2 4', projects], ['connect', 'Connect Software', 'M10 13a5 5 0 007 0l3-3a5 5 0 00-7-7l-1 1|M14 11a5 5 0 00-7 0l-3 3a5 5 0 007 7l1-1', connect],
  ['sec', 'Analyse & Improve'],
  ['analysis', 'Code Analysis', 'M21 21l-5-5|M10 17a7 7 0 100-14 7 7 0 000 14z', analysis], ['issues', 'Issues & Findings', 'M12 9v4|M12 17h.01|M10.3 3.9L2 18a2 2 0 001.7 3h16.6a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z', issuesPage],
  ['improvements', 'AI Improvements', 'M12 3l2.5 5.5L20 11l-5.5 2.5L12 19l-2.5-5.5L4 11l5.5-2.5z', improvements], ['compare', 'Code Comparison', 'M8 3v18|M16 3v18|M3 8h5|M16 16h5', compare], ['tests', 'Test & Verification', 'M9 3h6|M10 3v6L4 20h16L14 9V3|M7 15h10', tests],
  ['sec', 'Runtime'],
  ['monitoring', 'Runtime Monitoring', 'M3 12h4l3-8 4 16 3-8h4', monitoring], ['healing', 'Self-Healing History', 'M12 21s-7-4.5-7-11a4 4 0 017-2.6A4 4 0 0119 10c0 6.5-7 11-7 11z', healing],
  ['sec', 'Records'],
  ['reports', 'Reports', 'M6 2h9l5 5v15H6z|M14 2v6h6|M9 13h6|M9 17h6', reports], ['history', 'Project History', 'M12 7v5l3 2|M3 12a9 9 0 109-9 9 9 0 00-7 3.3L3 8|M3 3v5h5', history],
  ['sec', 'System'],
  ['settings', 'Settings', 'M12 15a3 3 0 100-6 3 3 0 000 6z|M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z', settings],
  ['admin', 'Admin Panel', 'M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6z|M9 12l2 2 4-4', adminPanel, true],
];
const PAGES = Object.fromEntries(NAV.filter((n) => n[0] !== 'sec').map((n) => [n[0], n]));
const root = document.getElementById('app');

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, ''); const [path, q = ''] = raw.split('?');
  return { route: path || 'overview', params: Object.fromEntries(new URLSearchParams(q)) };
}

function authView(mode = 'login') {
  clear(root);
  const email = h('input', { type: 'email', placeholder: 'you@company.com', autocomplete: 'username', id: 'auth-email' }); const pw = h('input', { type: 'password', placeholder: 'Password', autocomplete: mode === 'login' ? 'current-password' : 'new-password', id: 'auth-password' }); const name = h('input', { placeholder: 'Your name', id: 'auth-name' });
  const err = h('div');
  const submit = async (e) => {
    e.preventDefault(); clear(err);
    try { const r = await post(mode === 'login' ? '/api/auth/login' : '/api/auth/register', mode === 'login' ? { email: email.value, password: pw.value } : { email: email.value, password: pw.value, name: name.value }); state.user = r.user; boot(); } catch (x) { err.append(errorBox(x)); }
  };
  root.append(h('div', { class: 'auth' }, h('form', { class: 'card', onsubmit: submit }, h('div', { class: 'brand', style: { padding: '0 0 18px' } }, h('div', { class: 'logo' }, ICON('M4 6h16|M4 12h10|M4 18h16')), 'EVOXIS'),
    h('h1', {}, mode === 'login' ? 'Welcome back' : 'Create your account'), h('div', { class: 'sub', style: { marginBottom: '14px' } }, 'Self-evolving code analysis, repair & runtime self-healing.'),
    mode === 'register' ? [h('label', {}, 'Name'), name] : null, h('label', {}, 'Email'), email, h('label', {}, 'Password'), pw, mode === 'register' ? h('div', { class: 'muted', style: { fontSize: '12px' } }, 'At least 8 characters with letters and digits.') : null, h('div', { style: { margin: '12px 0' } }, err),
    h('button', { class: 'primary', style: { width: '100%', justifyContent: 'center' }, type: 'submit', id: 'auth-submit' }, mode === 'login' ? 'Sign in' : 'Create account'),
    h('div', { class: 'muted', style: { marginTop: '14px', textAlign: 'center' } }, mode === 'login' ? 'New here? ' : 'Already registered? ', h('a', { onclick: () => authView(mode === 'login' ? 'register' : 'login'), id: 'auth-switch', style: { cursor: 'pointer' } }, mode === 'login' ? 'Create an account' : 'Sign in')))));
}

let content, topProject;
function shell() {
  clear(root);
  const nav = h('div', { class: 'nav' }, NAV.filter((n) => !n[4]).concat(isAdmin() ? [NAV[NAV.length - 1]] : []).map((n) => n[0] === 'sec' ? h('div', { class: 'sec' }, n[1]) : h('a', { href: `#/${n[0]}`, id: `nav-${n[0]}`, 'data-route': n[0] }, ICON(n[2]), h('span', {}, n[1]))));
  topProject = h('select', { id: 'project-select', onchange: (e) => { setPid(Number(e.target.value)); route(); }, style: { minWidth: '200px' } });
  content = h('div', { class: 'content', id: 'content' });
  root.append(h('div', { class: 'shell' }, h('aside', { class: 'side' }, h('div', { class: 'brand' }, h('div', { class: 'logo' }, ICON('M4 6h16|M4 12h10|M4 18h16')), h('span', {}, 'EVOXIS')), nav),
    h('main', { class: 'main' }, h('div', { class: 'top' }, h('span', { class: 'muted' }, 'Project'), topProject, h('div', { class: 'grow' }), h('span', { class: 'muted', id: 'whoami' }, `${state.user.name} · ${state.user.role}`), btn('Sign out', async () => { await post('/api/auth/logout'); state.user = null; setPid(null); authView(); }, 'small', { id: 'btn-logout' })), content)));
  fillProjects();
}
function fillProjects() {
  if (!topProject) return; clear(topProject);
  if (!state.projects.length) topProject.append(h('option', { value: '' }, 'No projects')); state.projects.forEach((p) => topProject.append(h('option', { value: p.id, selected: p.id === state.pid }, p.name)));
  const w = document.getElementById('whoami'); if (w && state.user) w.textContent = `${state.user.name} · ${state.user.role}`;
}

let renderToken = 0;
async function route() {
  if (!state.user) return;
  stopTimers();
  const { route: r, params } = parseHash(); const page = PAGES[r] || PAGES.overview; const mine = ++renderToken;
  document.querySelectorAll('.nav a').forEach((a) => a.classList.toggle('active', a.dataset.route === page[0]));
  try { await refreshProjects(); fillProjects(); } catch { /* handled by page */ }
  const holder = h('div'); clear(content).append(holder);
  try { await page[3](holder, params); } catch (e) { if (mine === renderToken) clear(holder).append(errorBox(e)); }
}

async function boot() {
  shell(); if (!location.hash) location.hash = '#/overview'; await route();
}
window.addEventListener('hashchange', route);
window.addEventListener('evoxis:unauth', () => { if (state.user) { state.user = null; toast('Your session expired. Please sign in again.', 'err'); authView(); } });
window.addEventListener('evoxis:project', fillProjects);
(async () => {
  try { const r = await get('/api/auth/me'); state.user = r.user; boot(); } catch { authView(); }
})();
