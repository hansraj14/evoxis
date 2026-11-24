import { get, post, del, upload, api } from './api.js';
import { h, clear, toast, badge, fmtTime, ago, emptyState, loading, errorBox, modal, btn, confirmBox, table, pageHead, donut, legend, hbars, lineChart, SEV_COLORS, tabs } from './ui.js';
import { state, setPid, refreshProjects, loadProject } from './state.js';

export const go = (hash) => { location.hash = hash; };

export function needProject(root, what = 'this page') {
  if (state.pid) return false;
  clear(root).append(emptyState('📁', 'Select or create a project', `Pick a project to use ${what}.`, btn('Go to Projects', () => go('#/projects'), 'primary')));
  return true;
}

// ---------------------------------------------------------------- Overview
export async function overview(root) {
  clear(root).append(loading());
  const o = await get('/api/overview');
  clear(root);
  root.append(pageHead('Overview', 'Live state of your projects, analyses, repairs and monitored services. Every number is computed from your real data.'));
  if (o.empty) {
    root.append(emptyState('🧬', 'Start your first project', 'Upload code, paste a snippet or import from GitHub. EVOXIS will analyse it, explain the problems, fix what it can, test the fix and suggest upgrades.',
      btn('Create project', () => go('#/projects'), 'primary'), btn('Try the sample project', async () => { try { const r = await post('/api/projects/sample'); await refreshProjects(); setPid(r.project.id); go('#/analysis'); } catch (e) { toast(e.message, 'err'); } })));
    return;
  }
  const stat = (v, l, cls = '') => h('div', { class: `card stat ${cls}` }, h('b', {}, v), h('span', {}, l));
  root.append(h('div', { class: 'grid g4' },
    stat(o.projects, 'Projects'), stat(o.analyses, 'Analyses run'), stat(o.open_issues, 'Open issues'), stat(o.critical_findings, 'Critical findings', o.critical_findings ? 'crit' : ''),
    stat(o.verification_passed, 'Verified repairs (Passed)', 'ok'), stat(o.verification_failed, 'Failed verification runs'), stat(o.connected_services, 'Connected services'), stat(o.healthy_services, 'Services healthy', 'ok')));
  const sev = Object.entries(o.by_severity).map(([label, value]) => ({ label, value }));
  root.append(h('div', { class: 'grid g-main', style: { marginTop: '16px' } },
    h('div', { class: 'card' }, h('h3', {}, 'Open findings by severity (latest analysis per project)'),
      h('div', { class: 'row', style: { gap: '28px' } }, donut(sev, SEV_COLORS, 150, 'open'), legend(sev, SEV_COLORS)),
      h('h3', { style: { marginTop: '18px' } }, 'Findings per analysis (trend)'),
      lineChart(o.trend.map((t) => ({ y: t.total })), { color: '#8b5cf6' }), o.trend.length < 2 ? h('div', { class: 'muted' }, 'Run more analyses to see a trend.') : null),
    h('div', { class: 'grid' },
      h('div', { class: 'card' }, h('h3', {}, 'Suggested upgrades'), h('b', { style: { fontSize: '26px' } }, o.upgrade_suggestions), h('div', { class: 'muted' }, 'open upgrade suggestions (modern syntax, dependencies, tests)'), h('div', { style: { marginTop: '10px' } }, btn('Review upgrades', () => go('#/issues?cat=Upgrade suggestion'), 'small'))),
      h('div', { class: 'card' }, h('h3', {}, 'Recent anomalies'),
        o.recent_anomalies.length ? o.recent_anomalies.map((a) => h('div', { style: { padding: '6px 0' } }, h('b', {}, a.service), ' ', badge(a.resolved ? 'resolved' : 'open', a.resolved ? 'passed' : 'Failed'), h('div', { class: 'muted' }, `${ago(a.ts)} - ${a.cause}`))) : h('div', { class: 'muted' }, 'No anomalies recorded.')))));
  root.append(h('div', { class: 'grid g2', style: { marginTop: '16px' } },
    h('div', { class: 'card' }, h('h3', {}, 'Recent repairs'), o.recent_repairs.length ? table([{ label: 'Repair', render: (r) => `#${r.id}` }, { label: 'Scope', key: 'scope' }, { label: 'Verification', render: (r) => badge(r.verification_status) }, { label: 'When', render: (r) => ago(r.created_at) }], o.recent_repairs, { onRow: () => go('#/improvements') }) : h('div', { class: 'muted' }, 'No repairs yet.')),
    h('div', { class: 'card' }, h('h3', {}, 'Recent activity'), o.recent_activity.map((e) => h('div', { class: 'row', style: { justifyContent: 'space-between', padding: '4px 0' } }, h('span', { class: 'mono' }, e.action), h('span', { class: 'muted' }, ago(e.ts)))))));
}

// ---------------------------------------------------------------- Projects
export async function projects(root) {
  clear(root).append(loading());
  const list = await refreshProjects();
  const create = () => {
    const name = h('input', { placeholder: 'My service', maxlength: 120 }); const desc = h('textarea', { style: { minHeight: '70px' }, placeholder: 'What does this project do?' });
    modal('New project', h('div', {}, h('label', {}, 'Project name'), name, h('label', {}, 'Description'), desc), [(c) => btn('Cancel', c), (c) => btn('Create project', async () => {
      try { const r = await post('/api/projects', { name: name.value, description: desc.value }); c(); await refreshProjects(); setPid(r.project.id); toast('Project created. Add source code next.', 'ok'); go('#/connect'); } catch (e) { toast(e.message, 'err'); } }, 'primary')]);
  };
  clear(root).append(pageHead('Projects', 'Create, open and manage your software projects.', btn('Load sample project', async () => { try { const r = await post('/api/projects/sample'); await refreshProjects(); setPid(r.project.id); toast('Sample project (demo data) added.', 'ok'); go('#/analysis'); } catch (e) { toast(e.message, 'err'); } }), btn('+ New project', create, 'primary')));
  if (!list.length) { root.append(emptyState('🚀', 'No projects yet', 'Create a project, then upload or import its code.', btn('+ New project', create, 'primary'))); return; }
  root.append(h('div', { class: 'grid g3' }, list.map((p) => {
    const la = p.last_analysis; const sev = la?.by_severity || {};
    return h('div', { class: 'card', style: { borderColor: p.id === state.pid ? 'rgba(34,211,238,.5)' : '' } },
      h('div', { class: 'row', style: { justifyContent: 'space-between' } }, h('h2', { style: { margin: 0 } }, p.name, p.is_sample ? h('span', { class: 'demo-tag' }, 'sample data') : null), badge(p.language === 'unknown' ? 'no code' : p.language, 'Low')),
      h('div', { class: 'muted', style: { margin: '6px 0 12px', minHeight: '36px' } }, p.description || 'No description'),
      h('div', { class: 'row', style: { gap: '14px', marginBottom: '12px' } }, h('span', {}, h('b', {}, p.versions), ' versions'), h('span', {}, h('b', {}, p.analyses), ' analyses'), la ? h('span', {}, h('b', {}, la.total_issues), ' findings') : h('span', { class: 'muted' }, 'not analysed')),
      la ? h('div', { class: 'row', style: { marginBottom: '12px' } }, Object.entries(sev).filter(([, v]) => v).map(([k, v]) => badge(`${k} ${v}`, k))) : null,
      h('div', { class: 'row' }, btn('Open', () => { setPid(p.id); go('#/analysis'); }, 'primary small'), btn('History', () => { setPid(p.id); go('#/history'); }, 'small'),
        btn('Delete', () => confirmBox('Delete project?', `"${p.name}" and all of its versions, analyses, repairs and reports will be permanently deleted.`, 'Delete project', async () => { try { await del(`/api/projects/${p.id}`); await refreshProjects(); toast('Project deleted'); projects(root); } catch (e) { toast(e.message, 'err'); } }), 'small danger')),
      h('div', { class: 'muted', style: { marginTop: '8px', fontSize: '12px' } }, `Created ${fmtTime(p.created_at)}`));
  })));
}

// ---------------------------------------------------------------- Connect Software
export async function connect(root) {
  if (needProject(root, 'Connect Software')) return;
  clear(root).append(loading());
  const [pdata, ints] = await Promise.all([loadProject(), get('/api/integrations')]);
  const p = pdata.project;
  let tab = 'upload';
  const out = h('div');
  const status = h('div', { style: { marginTop: '14px' } });
  const showValidation = (res) => {
    const v = res.validation; clear(status);
    status.append(h('div', { class: 'card' }, h('div', { class: 'row' }, badge('Validated', 'passed'), h('b', {}, `Version ${res.number} created`)),
      h('dl', { class: 'kv', style: { marginTop: '10px' } }, h('dt', {}, 'Files'), h('dd', {}, `${v.total_files} (${Math.round(v.total_bytes / 1024)} KB)`), h('dt', {}, 'Language'), h('dd', {}, v.primary_language),
        h('dt', {}, 'Python files'), h('dd', {}, `${v.python_files} (${v.test_files} test files)`), h('dt', {}, 'Config files'), h('dd', {}, v.config_files.join(', ') || 'none')),
      v.warnings.length ? h('div', { class: 'note', style: { marginTop: '10px' } }, v.warnings.map((w) => h('div', {}, '• ' + w))) : null,
      h('div', { class: 'row', style: { marginTop: '12px' } }, btn('Analyse now →', () => go('#/analysis'), 'primary'))));
  };
  const progress = (label, pct) => { clear(status).append(h('div', { class: 'card' }, h('div', { class: 'row' }, h('span', { class: 'spin' }), h('b', {}, label)), h('div', { class: 'bar', style: { marginTop: '10px' } }, h('i', { style: { width: `${pct}%` } })))); };
  const doUpload = async (files, mode = 'add') => {
    if (!files.length) return toast('Choose at least one file or a ZIP.', 'err');
    const fd = new FormData(); files.forEach((f) => fd.append('files', f, f.name)); fd.append('mode', mode);
    try { progress('Uploading', 0); const res = await upload(`/api/projects/${p.id}/upload`, fd, (pc) => progress(pc < 100 ? 'Uploading' : 'Validating project', pc)); showValidation(res); toast('Project validated', 'ok'); }
    catch (e) { clear(status).append(errorBox(e)); }
  };
  const render = () => {
    clear(out);
    if (tab === 'upload') {
      const files = h('input', { type: 'file', multiple: true, id: 'file-input', accept: '.py,.txt,.md,.json,.toml,.cfg,.ini,.yml,.yaml,.js,.ts,.html,.css,.zip,.sh,.sql' });
      const zip = h('input', { type: 'file', accept: '.zip', id: 'zip-input' });
      out.append(h('div', { class: 'grid g2' },
        h('div', { class: 'card' }, h('h2', {}, 'Upload source files'), h('div', { class: 'muted' }, 'One or many files. They are added to the latest version.'), files, h('div', { style: { marginTop: '12px' } }, btn('Upload files', () => doUpload([...files.files]), 'primary'))),
        h('div', { class: 'card' }, h('h2', {}, 'Upload a ZIP project'), h('div', { class: 'muted' }, 'Safely extracted; path traversal, links and oversized archives are rejected.'), zip, h('div', { style: { marginTop: '12px' } }, btn('Upload ZIP', () => doUpload([...zip.files]), 'primary')))));
    } else if (tab === 'paste') {
      const name = h('input', { value: 'snippet.py' }); const code = h('textarea', { placeholder: 'Paste source code here…', id: 'paste-code' });
      out.append(h('div', { class: 'card' }, h('h2', {}, 'Paste source code'), h('label', {}, 'File name'), name, h('label', {}, 'Code'), code,
        h('div', { style: { marginTop: '12px' } }, btn('Add to project', async () => { try { progress('Validating', 60); const r = await post(`/api/projects/${p.id}/paste`, { filename: name.value, content: code.value }); showValidation(r); } catch (e) { clear(status).append(errorBox(e)); } }, 'primary'))));
    } else {
      const repo = h('input', { placeholder: 'owner/name or https://github.com/owner/name' }); const ref = h('input', { placeholder: 'branch, tag or commit (optional)' }); const tok = h('input', { type: 'password', placeholder: 'Token for private repos (optional, never stored)', autocomplete: 'off' });
      const gh = ints.github;
      out.append(h('div', { class: 'grid g2' },
        h('div', { class: 'card' }, h('h2', {}, 'Import from GitHub'), h('div', { class: 'note info' }, gh.note, gh.server_token_configured ? ' A server token is configured.' : ''),
          h('label', {}, 'Repository'), repo, h('label', {}, 'Ref'), ref, h('label', {}, 'Access token'), tok,
          h('div', { style: { marginTop: '12px' } }, btn('Import repository', async () => { try { progress('Downloading from GitHub', 50); const r = await post('/api/github/import', { repo: repo.value, ref: ref.value, token: tok.value, project_id: p.id }); tok.value = ''; showValidation(r); toast('Repository imported', 'ok'); } catch (e) { clear(status).append(errorBox(e)); } }, 'primary'))),
        prCard(p, pdata)));
    }
  };
  root.replaceChildren(pageHead('Connect Software', `Add code to “${p.name}” and validate it before analysis.`),
    h('div', { class: 'tabs' }, [['upload', 'Upload files / ZIP'], ['paste', 'Paste code'], ['github', 'GitHub']].map(([k, l]) => h('a', { class: tab === k ? 'active' : '', id: `tab-${k}`, onclick: () => { tab = k; root.querySelectorAll('.tabs a').forEach((a) => a.classList.toggle('active', a.id === `tab-${k}`)); render(); } }, l))), out, status,
    h('div', { class: 'card', style: { marginTop: '18px' } }, h('h3', {}, 'Integration status (honest)'), table([{ label: 'Integration', key: 'name' }, { label: 'Status', render: (r) => badge(r.status, ['available', 'configured'].includes(r.status) ? 'passed' : r.status === 'unavailable' || r.status.startsWith('not') ? 'Medium' : 'info') }, { label: 'Details', render: (r) => h('span', { class: 'muted' }, r.detail) }], ints.integrations)));
  render();
}

function prCard(p, pdata) {
  const improved = pdata.versions.filter((v) => v.kind === 'improved');
  const repo = h('input', { placeholder: 'owner/name' }); const tok = h('input', { type: 'password', placeholder: 'GitHub token with repo scope', autocomplete: 'off' });
  const sel = h('select', {}, improved.map((v) => h('option', { value: v.id }, `v${v.number} - ${v.label}`)));
  return h('div', { class: 'card' }, h('h2', {}, 'Push improved version as a pull request'), improved.length ? h('div', {},
    h('label', {}, 'Improved version'), sel, h('label', {}, 'Target repository'), repo, h('label', {}, 'Token'), tok,
    h('div', { style: { marginTop: '12px' } }, btn('Open pull request', async () => { try { const r = await post(`/api/projects/${p.id}/github/pr`, { version_id: Number(sel.value), repo: repo.value, token: tok.value }); tok.value = ''; toast('Pull request opened', 'ok'); window.open(r.url, '_blank', 'noopener'); } catch (e) { toast(e.message, 'err'); } }, 'primary'))) :
    h('div', { class: 'muted' }, 'No improved versions yet. Run an AI Improvement first; only changed files are pushed to a new branch.'));
}
