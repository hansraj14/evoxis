import { get, post, put } from './api.js';
import { h, clear, toast, badge, fmtTime, ago, emptyState, loading, errorBox, modal, btn, table, pageHead, donut, legend, hbars, SEV_COLORS, tabs, poll, drawer, codeView, diffView, unifiedDiff, spinner } from './ui.js';
import { state, loadProject, latestAnalysis } from './state.js';
import { go, needProject } from './pages1.js';

const SEVS = ['Critical', 'High', 'Medium', 'Low'];
const hashq = (path, q) => `#/${path}?${new URLSearchParams(q)}`;

// ---------------------------------------------------------------- issue drawer (shared)
export async function openIssue(id, onChange) {
  const body = h('div', {}, loading());
  const close = drawer(body);
  const render = async () => {
    try {
      const { issue: i } = await get(`/api/issues/${id}`);
      const preview = h('div'); const aiBox = h('div');
      const loc = i.file ? `${i.file}${i.line ? ':' + i.line : ''}` : 'project-level';
      const aiRender = (a) => clear(aiBox).append(h('div', { class: 'card', style: { marginTop: '12px', borderColor: 'rgba(139,92,246,.5)' } },
        h('div', { class: 'row' }, badge('AI-generated', 'Partially'), h('span', { class: 'muted' }, `${a.provider} / ${a.model} - generated text, not a confirmed finding`)),
        h('dl', { class: 'kv', style: { marginTop: '10px' } }, [['What is wrong', a.what], ['Where', a.where], ['Why it occurred', a.why], ['Impact', a.impact], ['How to correct', a.fix], ['Recommended improvement', a.improvement], ['Why it is better', a.why_better]].flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]))));
      if (i.ai) aiRender(i.ai);
      clear(body).append(
        h('h2', { style: { marginTop: 0 } }, i.title),
        h('div', { class: 'row' }, badge(i.severity), badge(i.category, 'Low'), h('span', { class: 'mono muted' }, `${i.tool} ${i.rule_id || ''}`), i.confirmed ? badge('confirmed tool finding', 'passed') : badge('AI observation', 'Partially'), i.fixable ? badge('auto-fix available', 'passed') : null, badge(i.status, i.status === 'open' ? 'Low' : 'passed')),
        h('p', { class: 'mono' }, loc), i.snippet ? h('pre', { class: 'out' }, i.snippet) : null,
        h('h3', {}, 'Explanation (EVOXIS rule knowledge base)'), h('p', {}, i.explanation), h('h3', {}, 'Possible impact'), h('p', {}, i.impact), h('h3', {}, 'Suggested correction'), h('p', {}, i.suggestion),
        h('div', { class: 'row', style: { margin: '14px 0' } },
          i.file ? btn('Open in code view', () => { close(); go(hashq('analysis', { file: i.file, line: i.line || 1 })); }, 'small') : null,
          btn('Explain with AI', async (e) => { e.target.disabled = true; try { const r = await post(`/api/issues/${id}/explain`); aiRender(r.ai); } catch (er) { clear(aiBox).append(h('div', { class: 'note' }, er.message)); } e.target.disabled = false; }, 'small', { id: 'btn-explain' }),
          i.fixable || i.file ? btn('Preview fix', async () => { try { const r = await post(`/api/issues/${id}/preview-fix`); clear(preview); if (!r.available) preview.append(h('div', { class: 'note' }, r.message)); else preview.append(h('div', {}, h('div', { class: 'muted' }, r.explanation), diffView(r.rows))); } catch (er) { preview.append(errorBox(er)); } }, 'small') : null,
          i.file ? btn('Fix this issue', async () => { try { const r = await post(`/api/projects/${state.pid}/repairs`, { scope: 'issue', analysis_id: i.analysis_id, issue_id: id }); toast('Repair started', 'ok'); close(); go(`#/improvements?repair=${r.repair_id}`); } catch (er) { toast(er.message, 'err'); } }, 'small primary') : null,
          i.file ? btn('Improve this file', async () => { try { const r = await post(`/api/projects/${state.pid}/repairs`, { scope: 'file', analysis_id: i.analysis_id, path: i.file }); toast('Repair started', 'ok'); close(); go(`#/improvements?repair=${r.repair_id}`); } catch (er) { toast(er.message, 'err'); } }, 'small') : null,
          btn(i.status === 'ignored' ? 'Re-open' : 'Ignore', async () => { await post(`/api/issues/${id}/status`, { status: i.status === 'ignored' ? 'open' : 'ignored' }); onChange && onChange(); render(); }, 'small')),
        aiBox, preview);
    } catch (e) { clear(body).append(errorBox(e)); }
  };
  render();
}

// ---------------------------------------------------------------- Code Analysis
export async function analysis(root, params = {}) {
  if (needProject(root, 'Code Analysis')) return;
  clear(root).append(loading());
  const pd = await loadProject(); const p = pd.project; const vid = pd.current_version_id;
  if (!vid) { clear(root).append(pageHead('Code Analysis', p.name), emptyState('📦', 'No source code yet', 'Upload or paste code first.', btn('Connect Software', () => go('#/connect'), 'primary'))); return; }
  let a = await latestAnalysis(); let issues = []; let selFile = params.file || null; let selLine = params.line ? Number(params.line) : null; let sevFilter = null;
  const head = h('div'); const dash = h('div'); const work = h('div');
  const run = async () => {
    try {
      const r = await post(`/api/projects/${p.id}/analyze`, { version_id: vid });
      const status = h('div', { class: 'card' }); clear(dash).append(status);
      const fin = await poll(async () => (await get(`/api/analyses/${r.analysis_id}`)).analysis, (x) => x.status !== 'running', 700, 600000).catch((e) => { throw e; });
      if (fin.status === 'failed') throw new Error(fin.error || 'Analysis failed');
      toast('Analysis complete', 'ok'); a = fin; await load();
    } catch (e) { toast(e.message, 'err'); await load(); }
  };
  const runningLabel = h('span');
  const load = async () => {
    if (a) issues = (await get(`/api/analyses/${a.id}/issues`)).issues; else issues = [];
    clear(head).append(pageHead('Code Analysis', `${p.name} - version ${pd.versions.find((v) => v.id === vid)?.number}`, btn(a ? 'Re-run analysis' : 'Run analysis', async (e) => { e.target.disabled = true; clear(runningLabel).append(spinner('Analysing… parsing, Ruff, security rules, complexity')); await run(); e.target.disabled = false; clear(runningLabel); }, 'primary', { id: 'btn-analyze' }), runningLabel));
    renderDash(); renderWork();
  };
  const renderDash = () => {
    clear(dash);
    if (!a) { dash.append(emptyState('🔬', 'No analysis yet', 'Run an analysis to see real findings from the Python AST, Ruff, security rules and complexity metrics.')); return; }
    const s = a.summary; const sev = SEVS.map((k) => ({ label: k, value: s.by_severity[k] || 0 })); const cats = Object.entries(s.by_category).map(([label, value]) => ({ label, value }));
    const cmp = s.comparison; const cx = s.complexity || {};
    dash.append(h('div', { class: 'grid g-main' },
      h('div', { class: 'card' }, h('div', { class: 'row', style: { gap: '28px', alignItems: 'flex-start' } }, h('div', {}, donut(sev, SEV_COLORS, 140, 'findings'), legend(sev, SEV_COLORS)), h('div', { style: { flex: 1, minWidth: '220px' } }, h('h3', {}, 'By category'), cats.length ? hbars(cats) : h('div', { class: 'muted' }, 'No findings.')))),
      h('div', { class: 'card' }, h('dl', { class: 'kv' }, h('dt', {}, 'Status'), h('dd', {}, badge(a.status)), h('dt', {}, 'Files'), h('dd', {}, `${s.files_total} total / ${s.python_files} Python / ${s.files_ok} parsed OK`),
        h('dt', {}, 'Findings'), h('dd', {}, `${s.total_issues} (${s.security_findings} security)`), h('dt', {}, 'Duration'), h('dd', {}, `${a.duration_ms} ms`),
        h('dt', {}, 'Complexity'), h('dd', {}, cx.functions_measured ? `avg CC ${cx.average_cc}, max ${cx.max_cc} (${cx.max_cc_function}), MI ${cx.average_mi} [${cx.engine}]` : 'no functions measured'),
        h('dt', {}, 'vs previous'), h('dd', {}, cmp ? `${cmp.delta_total >= 0 ? '+' : ''}${cmp.delta_total} (${cmp.previous_total} → ${s.total_issues})` : 'first analysis')),
        h('details', { style: { marginTop: '10px' } }, h('summary', { class: 'muted' }, 'Tools executed'), a.tools.map((t) => h('div', { style: { padding: '3px 0' } }, badge(t.ran ? 'ran' : 'did not run', t.ran ? 'passed' : 'Medium'), ' ', h('b', {}, t.name), t.note ? h('div', { class: 'muted', style: { fontSize: '12px' } }, t.note) : null))))));
  };
  const renderWork = async () => {
    clear(work); if (!a) return;
    const counts = {}; issues.forEach((i) => { if (i.file) counts[i.file] = (counts[i.file] || 0) + 1; });
    const { files } = await get(`/api/versions/${a.version_id}/files`);
    if (!selFile) selFile = (files.find((f) => counts[f.path]) || files[0])?.path;
    const explorer = h('div', { class: 'explorer' }, files.map((f) => h('div', { class: f.path === selFile ? 'active' : '', onclick: () => { selFile = f.path; selLine = null; renderWork(); } }, h('span', {}, f.path), counts[f.path] ? h('span', { class: 'cnt' }, counts[f.path]) : null)));
    const viewer = h('div'); const findings = h('div');
    work.append(h('div', { class: 'split', style: { marginTop: '16px' } }, h('div', { class: 'card' }, h('h3', {}, 'Project files'), explorer), h('div', { class: 'grid' }, h('div', { class: 'card' }, h('h3', {}, selFile || ''), viewer), h('div', { class: 'card' }, findings))));
    if (selFile) {
      try {
        const lang = files.find((f) => f.path === selFile)?.language; const { content } = await get(`/api/versions/${a.version_id}/file?path=${encodeURIComponent(selFile)}`);
        const marks = {}; issues.filter((i) => i.file === selFile && i.line).forEach((i) => { (marks[i.line] = marks[i.line] || []).push(`[${i.severity}] ${i.title}`); });
        viewer.append(codeView(content, { marks, selected: selLine, python: lang === 'python' }));
        if (selLine) setTimeout(() => viewer.querySelector(`#L${selLine}`)?.scrollIntoView({ block: 'center' }), 50);
      } catch (e) { viewer.append(errorBox(e)); }
      if (!files.find((f) => f.path === selFile)?.language) viewer.prepend(h('div', { class: 'note', style: { marginBottom: '8px' } }, 'No analyzer is implemented for this file type.'));
    }
    const fi = issues.filter((i) => i.file === selFile && (!sevFilter || i.severity === sevFilter));
    findings.append(h('div', { class: 'row', style: { justifyContent: 'space-between' } }, h('h3', { style: { margin: 0 } }, `Findings in this file (${fi.length})`), h('div', { class: 'chips' }, SEVS.map((s) => h('span', { class: `chip ${sevFilter === s ? 'on' : ''}`, onclick: () => { sevFilter = sevFilter === s ? null : s; renderWork(); } }, s)))),
      fi.length ? table([{ label: 'Sev', render: (r) => badge(r.severity) }, { label: 'Line', render: (r) => r.line ?? '-' }, { label: 'Finding', key: 'title' }, { label: 'Tool', render: (r) => h('span', { class: 'mono muted' }, r.tool) }], fi, { onRow: (r) => { if (r.line) { selLine = r.line; viewer.querySelectorAll('tr.sel').forEach((t) => t.classList.remove('sel')); const tr = viewer.querySelector(`#L${r.line}`); tr?.classList.add('sel'); tr?.scrollIntoView({ block: 'center' }); } openIssue(r.id, load); } }) : h('div', { class: 'muted', style: { padding: '12px 0' } }, 'No findings in this file for the selected filter.'));
  };
  root.replaceChildren(head, dash, work); await load();
}

// ---------------------------------------------------------------- Issues & Findings
export async function issuesPage(root, params = {}) {
  if (needProject(root, 'Issues & Findings')) return;
  clear(root).append(loading());
  const a = await latestAnalysis();
  if (!a) { clear(root).append(pageHead('Issues & Findings', ''), emptyState('🔍', 'No analysis yet', 'Run an analysis to see findings.', btn('Go to Code Analysis', () => go('#/analysis'), 'primary'))); return; }
  const f = { severity: '', category: params.cat || '', file: '', status: 'open' };
  const list = h('div');
  const load = async () => {
    const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
    const { issues } = await get(`/api/analyses/${a.id}/issues?${q}`);
    clear(list).append(issues.length ? table([{ label: 'Severity', render: (r) => badge(r.severity) }, { label: 'Category', key: 'category' }, { label: 'Finding', key: 'title' }, { label: 'Location', render: (r) => h('span', { class: 'mono' }, r.file ? `${r.file}${r.line ? ':' + r.line : ''}` : 'project') },
      { label: 'Source', render: (r) => h('span', {}, h('span', { class: 'mono muted' }, r.tool), ' ', r.confirmed ? null : badge('AI', 'Partially')) }, { label: '', render: (r) => r.fixable ? badge('auto-fix', 'passed') : '' }], issues, { onRow: (r) => openIssue(r.id, load) }) : h('div', { class: 'empty' }, 'No findings match these filters.'));
  };
  const files = [...new Set((await get(`/api/analyses/${a.id}/issues`)).issues.map((i) => i.file).filter(Boolean))];
  const sel = (key, opts, label) => h('select', { onchange: (e) => { f[key] = e.target.value; load(); }, 'aria-label': label }, h('option', { value: '' }, label), opts.map((o) => h('option', { value: o, selected: f[key] === o }, o)));
  root.replaceChildren(pageHead('Issues & Findings', `Analysis #${a.id} - confirmed tool findings, ordered by severity. Click a row for the explanation and fix actions.`),
    h('div', { class: 'card', style: { marginBottom: '16px' } }, h('div', { class: 'row' }, sel('severity', SEVS, 'All severities'), sel('category', ['Syntax error', 'Programming problem', 'Static analysis', 'Security', 'Code quality', 'Complexity', 'Maintainability', 'Upgrade suggestion', 'Other'], 'All categories'), sel('file', files, 'All files'),
      h('select', { onchange: (e) => { f.status = e.target.value; load(); } }, [['open', 'Open'], ['ignored', 'Ignored'], ['', 'All']].map(([v, l]) => h('option', { value: v }, l))))),
    h('div', { class: 'card' }, list)); await load();
}

// ---------------------------------------------------------------- AI Improvements
export async function improvements(root, params = {}) {
  if (needProject(root, 'AI Improvements')) return;
  clear(root).append(loading());
  const [pd, a, ints, st] = await Promise.all([loadProject(), latestAnalysis(), get('/api/integrations'), get('/api/settings')]);
  const p = pd.project; const ai = ints.ai; const list = h('div'); const banner = h('div');
  const start = async (scope, path) => {
    if (!a) return toast('Run an analysis first.', 'err');
    try { const r = await post(`/api/projects/${p.id}/repairs`, { scope, analysis_id: a.id, path }); toast('Repair started', 'ok'); await load(r.repair_id); } catch (e) { toast(e.message, 'err'); }
  };
  const load = async (focus) => {
    const { repairs } = await get(`/api/projects/${p.id}/repairs`);
    clear(list);
    if (!repairs.length) list.append(emptyState('🛠️', 'No repairs yet', 'Generate an improved project version. Your original code is never overwritten.'));
    for (const r of repairs) { const card = h('div', { class: 'card', style: { marginBottom: '14px' } }); list.append(card); renderRepair(card, r.id, r.id === (focus || Number(params.repair))); }
    if (!a) return;
  };
  const files = a ? [...new Set((await get(`/api/analyses/${a.id}/issues`)).issues.map((i) => i.file).filter((f) => f && f.endsWith('.py')))] : [];
  const fileSel = h('select', {}, files.map((f) => h('option', { value: f }, f)));
  banner.append(ai.configured ? h('div', { class: 'note info' }, `AI provider active: ${ai.selected} / ${ai.model}. AI-generated changes are always labelled and must pass verification.`) :
    h('div', { class: 'note' }, 'AI repair is unavailable: no LLM provider is configured on the server (set ANTHROPIC_API_KEY or OPENAI_API_KEY). Rule-based repair (Ruff fixes + EVOXIS fixers) still works and is verified the same way.'));
  const execm = ints.execution;
  root.replaceChildren(pageHead('AI Improvements', `${p.name} - repair, test and verify (max ${st.max_repair_attempts} attempts per repair)`), banner,
    execm.mode === 'disabled' ? h('div', { class: 'note', style: { marginTop: '10px' } }, `Test execution is disabled: ${execm.reason} Repairs will be at most “Partially Verified”.`) : null,
    h('div', { class: 'card', style: { margin: '16px 0' } }, h('h3', {}, 'Start a repair'), a ? h('div', { class: 'row' }, btn('Generate improved project version', () => start('project'), 'primary', { id: 'btn-repair-project' }), h('span', { class: 'muted' }, 'or'), fileSel, btn('Improve selected file', () => fileSel.value && start('file', fileSel.value), '', { id: 'btn-repair-file' }), h('span', { class: 'muted' }, `Based on analysis #${a.id} (${a.summary.total_issues} findings). To fix one issue, open it from Issues & Findings.`)) : h('div', { class: 'muted' }, 'Run an analysis first.', ' ', btn('Code Analysis', () => go('#/analysis'), 'small'))), list);
  await load();
}

function renderRepair(card, rid, open) {
  const body = h('div'); const head = h('div', { class: 'row', style: { justifyContent: 'space-between', cursor: 'pointer' } });
  card.append(head, body);
  let expanded = open;
  const draw = async () => {
    let r;
    try { r = (await get(`/api/repairs/${rid}`)).repair; } catch (e) { clear(body).append(errorBox(e)); return; }
    clear(head).append(h('div', { class: 'row' }, h('b', {}, `Repair #${r.id}`), h('span', { class: 'muted' }, `${r.scope}${r.target ? ' - ' + r.target : ''} - ${ago(r.created_at)}`)), h('div', { class: 'row' }, badge(r.status), badge(r.verification_status), r.accepted ? badge('accepted', 'passed') : null));
    head.onclick = () => { expanded = !expanded; draw(); };
    clear(body);
    if (r.status === 'queued' || r.status === 'running') { body.append(h('div', { style: { marginTop: '10px' } }, spinner('Analysing, repairing, testing and verifying…'))); setTimeout(draw, 1200); return; }
    if (!expanded) return;
    if (r.error) body.append(errorBox(new Error(r.error)));
    body.append(h('p', { style: { whiteSpace: 'pre-wrap' } }, r.explanation || ''));
    if (r.verification_status !== 'Passed') body.append(h('div', { class: 'note', style: { marginBottom: '10px' } }, r.verification_status === 'Failed' ? 'Verification FAILED. This version should not be used without review.' : r.verification_status === 'Partially Verified' ? 'Partially verified: see the verification checks for what did and did not run.' : 'Needs review: automated checks could not fully confirm this repair.'));
    r.steps.forEach((s) => body.append(h('div', { class: 'step' }, h('div', { class: 'row' }, h('b', {}, `Attempt ${s.attempt_no}`), h('span', { class: 'muted' }, s.strategy), badge(s.verification_status), s.version_id && s.version_id === r.final_version_id ? badge('selected version', 'passed') : null),
      s.explanation ? h('div', { class: 'muted', style: { whiteSpace: 'pre-wrap', margin: '6px 0' } }, s.explanation) : null,
      s.checks.map((c) => h('div', { style: { padding: '2px 0' } }, badge(c.status.replace('_', ' '), c.status), ' ', h('b', {}, c.name), ' ', h('span', { class: 'muted' }, c.detail))),
      s.failure_output ? h('details', {}, h('summary', { class: 'muted' }, 'Failure output (kept visible - failed attempts are never hidden)'), h('pre', { class: 'out' }, s.failure_output)) : null,
      s.changes.length ? h('details', {}, h('summary', { class: 'muted' }, `${s.changes.length} changed file(s)`), s.changes.map((c) => h('div', {}, h('div', { class: 'mono' }, `${c.path} (+${c.added} / -${c.removed})`), h('div', { class: 'muted' }, c.reason), unifiedDiff(c.diff)))) : null)));
    r.executions.filter((e) => e.kind !== 'baseline').length && body.append(h('div', { class: 'muted' }, 'Test runs: ' + r.executions.map((e) => `${e.kind} ${e.status} (${e.passed}✓ ${e.failed}✗)`).join(' · ')));
    if (r.final_version_id) {
      const base = r.base_version_id;
      body.append(h('div', { class: 'row', style: { marginTop: '12px' } }, btn('Compare original vs improved', () => go(hashq('compare', { from: base, to: r.final_version_id })), 'primary small'),
        h('a', { class: 'btn small', href: `/api/versions/${r.final_version_id}/download` }, '⬇ Download improved project'),
        btn('Generate report', async () => { try { const x = await post(`/api/projects/${r.project_id}/reports`, { analysis_id: r.analysis_id, repair_id: r.id }); toast('Report generated', 'ok'); go(`#/reports?id=${x.report_id}`); } catch (e) { toast(e.message, 'err'); } }, 'small'),
        r.accepted ? null : btn('Accept improved version', async () => { try { const x = await post(`/api/repairs/${r.id}/accept`); toast(x.warning || 'Accepted', x.warning ? 'info' : 'ok'); draw(); } catch (e) { toast(e.message, 'err'); } }, 'small')));
    }
  };
  draw();
}

// ---------------------------------------------------------------- Code Comparison
export async function compare(root, params = {}) {
  if (needProject(root, 'Code Comparison')) return;
  clear(root).append(loading());
  const pd = await loadProject(); const vs = pd.versions;
  if (vs.length < 2) { clear(root).append(pageHead('Code Comparison', pd.project.name), emptyState('↔️', 'Nothing to compare yet', 'Create an improved version with AI Improvements, or upload a second version.', btn('AI Improvements', () => go('#/improvements'), 'primary'))); return; }
  const improved = vs.find((v) => v.kind === 'improved');
  let from = Number(params.from) || (improved ? improved.parent_version_id : vs[vs.length - 1].id); let to = Number(params.to) || (improved ? improved.id : vs[0].id); let path = null;
  const mk = (val, set) => h('select', { onchange: (e) => { set(Number(e.target.value)); path = null; draw(); } }, vs.map((v) => h('option', { value: v.id, selected: v.id === val }, `v${v.number} ${v.kind} - ${v.label || ''}`)));
  const area = h('div');
  const draw = async () => {
    clear(area).append(loading());
    try {
      const c = await get(`/api/projects/${pd.project.id}/compare?from=${from}&to=${to}${path ? '&path=' + encodeURIComponent(path) : ''}`);
      if (!path && c.changed_files.length) { path = c.changed_files[0].path; return draw(); }
      clear(area).append(h('div', { class: 'split' }, h('div', { class: 'card' }, h('h3', {}, `Changed files (${c.changed_files.length})`), c.changed_files.length ? h('div', { class: 'explorer' }, c.changed_files.map((f) => h('div', { class: f.path === path ? 'active' : '', onclick: () => { path = f.path; draw(); } }, h('span', {}, f.path), badge(f.status, f.status === 'added' ? 'passed' : f.status === 'removed' ? 'Failed' : 'Medium')))) : h('div', { class: 'muted' }, 'These versions are identical.')),
        h('div', { class: 'card' }, c.rows ? h('div', {}, h('div', { class: 'row', style: { justifyContent: 'space-between', marginBottom: '8px' } }, h('div', {}, h('b', {}, 'Original'), h('span', { class: 'muted' }, ` v${c.from.number} (${c.from.kind})   →   `), h('b', {}, 'Improved'), h('span', { class: 'muted' }, ` v${c.to.number} (${c.to.kind})`)),
          h('div', { class: 'row' }, h('a', { class: 'btn small', href: `/api/versions/${to}/download-file?path=${encodeURIComponent(path)}` }, '⬇ File'), h('a', { class: 'btn small', href: `/api/versions/${to}/download` }, '⬇ Project'))), diffView(c.rows)) : h('div', { class: 'muted' }, 'Select a changed file.'))));
    } catch (e) { clear(area).append(errorBox(e)); }
  };
  root.replaceChildren(pageHead('Code Comparison', 'Removed lines are red, added lines green, modified lines amber/cyan. The original version is never changed.'), h('div', { class: 'card', style: { marginBottom: '16px' } }, h('div', { class: 'row' }, h('b', {}, 'From'), mk(from, (v) => (from = v)), h('b', {}, 'To'), mk(to, (v) => (to = v)))), area);
  await draw();
}
