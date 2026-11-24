import { get, post, patch, put, del, api } from './api.js';
import { h, clear, toast, badge, fmtTime, ago, emptyState, loading, errorBox, modal, btn, confirmBox, table, pageHead, lineChart, tabs, poll, spinner, hbars } from './ui.js';
import { state, loadProject, isAdmin } from './state.js';
import { go, needProject } from './pages1.js';

// ---------------------------------------------------------------- Test & Verification
export async function tests(root) {
  if (needProject(root, 'Test & Verification')) return;
  clear(root).append(loading());
  const [pd, ex] = await Promise.all([loadProject(), get(`/api/projects/${state.pid}/executions`)]);
  const p = pd.project; const mode = ex.execution;
  const out = h('div'); const sel = h('select', {}, pd.versions.map((v) => h('option', { value: v.id }, `v${v.number} ${v.kind} - ${v.label || ''}`)));
  const show = (e) => h('div', { class: 'card', style: { marginBottom: '12px' } }, h('div', { class: 'row', style: { justifyContent: 'space-between' } }, h('div', { class: 'row' }, badge(e.status), h('b', {}, `${e.kind} tests`), h('span', { class: 'muted' }, `v${e.version_id} · ${e.mode} mode · ${e.duration_ms} ms · ${ago(e.created_at)}`)), h('span', {}, `${e.passed} passed · ${e.failed} failed · ${e.errors} errors · ${e.skipped} skipped`)),
    e.note ? h('div', { class: 'muted' }, e.note) : null, e.command ? h('div', { class: 'mono muted', style: { fontSize: '11px' } }, e.command) : null, e.output ? h('details', {}, h('summary', { class: 'muted' }, 'Actual pytest output'), h('pre', { class: 'out' }, e.output)) : null);
  const redraw = (list) => clear(out).append(list.length ? list.map(show) : h('div', { class: 'muted' }, 'No test has been executed yet. Unexecuted tests are never reported as passed.'));
  redraw(ex.executions);
  root.replaceChildren(pageHead('Test & Verification', `${p.name} - real pytest runs in the configured isolated environment`),
    mode.mode === 'disabled' ? h('div', { class: 'note', style: { marginBottom: '14px' } }, `Execution of uploaded code is disabled: ${mode.reason}`) : h('div', { class: 'note info', style: { marginBottom: '14px' } }, `Execution mode: ${mode.mode}. ${mode.reason || ''}`),
    h('div', { class: 'card', style: { marginBottom: '16px' } }, h('div', { class: 'row' }, h('b', {}, 'Run project tests on'), sel, btn('Run tests', async (e) => { e.target.disabled = true; try { const r = await post(`/api/projects/${p.id}/tests/run`, { version_id: Number(sel.value) }); toast(`Tests ${r.execution.status}`, r.execution.status === 'passed' ? 'ok' : 'info'); const n = await get(`/api/projects/${p.id}/executions`); redraw(n.executions); } catch (er) { toast(er.message, 'err'); } e.target.disabled = false; }, 'primary', { id: 'btn-run-tests' }))),
    h('h3', {}, 'Execution history'), out,
    h('h3', { style: { marginTop: '20px' } }, 'Generated test suites'), ex.suites.length ? table([{ label: 'File', render: (s) => h('span', { class: 'mono' }, s.path) }, { label: 'Source', key: 'source' }, { label: 'Repair', render: (s) => `#${s.repair_id}` }, { label: 'Created', render: (s) => ago(s.created_at) }], ex.suites, { onRow: async (s) => { const { suite } = await get(`/api/suites/${s.id}`); modal(suite.path, h('pre', { class: 'out', style: { maxHeight: '60vh' } }, suite.content), [(c) => btn('Close', c)]); } }) : h('div', { class: 'muted' }, 'Generated tests appear here after a repair.'));
}

// ---------------------------------------------------------------- Runtime Monitoring
let monTimer = null;
export function stopTimers() { if (monTimer) clearInterval(monTimer); monTimer = null; }
export async function monitoring(root) {
  stopTimers(); clear(root).append(loading());
  let { services, demo_target: demo } = await get('/api/services'); let sid = services[0]?.id;
  const body = h('div');
  const addForm = () => {
    const f = { name: h('input', { placeholder: 'Orders API' }), base_url: h('input', { placeholder: 'http://localhost:9000' }), health_path: h('input', { value: '/health' }), interval_s: h('input', { type: 'number', value: 3, min: 1 }), timeout_s: h('input', { type: 'number', value: 2, min: 0.5, step: 0.5 }), failure_threshold: h('input', { type: 'number', value: 3, min: 1, max: 10 }), degraded_latency_ms: h('input', { type: 'number', value: 1000 }) };
    const rec = h('select', {}, ['none', 'auto_heal'].map((v) => h('option', { value: v }, v === 'none' ? 'Alert only (no action)' : 'Auto-heal endpoint call'))); const heal = h('input', { value: '/auto-heal' });
    if (isAdmin()) rec.append(h('option', { value: 'process_restart' }, 'Process restart (admin)'));
    const argv = h('input', { placeholder: 'restart command, e.g. systemctl restart myapp (admin only; no shell)' });
    modal('Register a service to monitor', h('div', {}, ...Object.entries({ name: 'Service name', base_url: 'Base URL', health_path: 'Health-check endpoint', interval_s: 'Monitoring interval (s)', timeout_s: 'Timeout (s)', failure_threshold: 'Anomaly threshold (consecutive failures)', degraded_latency_ms: 'Degraded latency (ms)' }).flatMap(([k, l]) => [h('label', {}, l), f[k]]), h('label', {}, 'Recovery action'), rec, h('label', {}, 'Auto-heal path'), heal, isAdmin() ? [h('label', {}, 'Restart command'), argv] : null),
      [(c) => btn('Cancel', c), (c) => btn('Register', async () => { try { const d = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value])); const cfg = { heal_path: heal.value, method: 'POST' }; if (rec.value === 'process_restart') cfg.argv = argv.value.trim().split(/\s+/); const r = await post('/api/services', { ...d, recovery_action: rec.value, recovery_config: cfg }); c(); sid = r.service.id; toast('Service registered', 'ok'); monitoring(root); } catch (e) { toast(e.message, 'err'); } }, 'primary')]);
  };
  const regDemo = async () => { try { if (!demo.running) { toast('Starting the demo target…'); await post('/api/demo-target/start'); } const r = await post('/api/services/demo'); sid = r.service.id; monitoring(root); } catch (e) { toast(e.message, 'err'); } };
  root.replaceChildren(pageHead('Runtime Monitoring', 'MAPE-K loop: monitor → analyse → plan → execute → knowledge. Telemetry is only what the target really reports.', btn('Use built-in demo target', regDemo, '', { id: 'btn-demo' }), btn('+ Register service', addForm, 'primary')), body);
  if (!services.length) { body.append(emptyState('📡', 'No services connected', 'Register a service with a health endpoint, or use the built-in demo target to try the self-healing loop (including a synthetic crash).', btn('Use built-in demo target', regDemo, 'primary'), btn('+ Register service', addForm))); return; }
  const tabsBar = h('div'); const detail = h('div');
  body.append(tabsBar, detail);
  const drawTabs = () => clear(tabsBar).append(h('div', { class: 'tabs' }, services.map((s) => h('a', { class: s.id === sid ? 'active' : '', onclick: () => { sid = s.id; drawTabs(); refresh(true); } }, h('span', { class: `dot ${s.state}` }), ' ', s.name))));
  let built = false; const refs = {};
  const refresh = async (rebuild) => {
    try {
      const [{ telemetry, service: s }, ev, oh, dt] = await Promise.all([get(`/api/services/${sid}/telemetry?limit=60`), get('/api/monitoring/events'), get('/api/monitoring/overhead'), get('/api/demo-target')]);
      const idx = services.findIndex((x) => x.id === sid); if (idx >= 0) services[idx] = s; demo = dt;
      if (rebuild || !built) { built = true; build(s); }
      const last = telemetry[telemetry.length - 1];
      clear(refs.state).append(h('div', { class: 'row' }, h('span', { class: `dot ${s.state}` }), h('b', { style: { fontSize: '20px' } }, s.state), s.monitoring ? badge('monitoring ON', 'passed') : badge('monitoring OFF', 'Low')), h('div', { class: 'muted' }, `Consecutive failures: ${s.consecutive_failures}/${s.failure_threshold} · last check ${s.last_checked ? ago(s.last_checked) : 'never'}`));
      refs.start.disabled = s.monitoring; refs.stop.disabled = !s.monitoring;
      clear(refs.metrics).append(...[['HTTP status', last?.status_code ?? (last?.timed_out ? 'timeout' : '-')], ['Latency', last?.latency_ms != null ? `${last.latency_ms} ms` : 'n/a'], ['CPU', last?.cpu_percent != null ? `${last.cpu_percent}%` : 'unavailable'], ['Memory', last?.memory_percent != null ? `${last.memory_percent}%` : 'unavailable'], ['DB connections', last?.db_connections != null ? last.db_connections : 'unavailable'], ['Timeouts (60)', telemetry.filter((t) => t.timed_out).length]].map(([k, v]) => h('div', { class: 'card stat' }, h('b', { style: { fontSize: '18px' } }, v), h('span', {}, k))));
      clear(refs.chart).append(lineChart(telemetry.map((t) => ({ y: t.latency_ms, bad: t.status_code >= 500 || t.timed_out })), { color: '#22d3ee', unit: ' ms' }), h('div', { class: 'muted', style: { fontSize: '12px' } }, 'Latency per probe; red dots = HTTP 5xx or timeout. Gaps = no response.'));
      clear(refs.log).append(ev.events.filter((e) => true).slice(0, 25).map((e) => h('div', {}, h('span', { class: 'muted' }, new Date(e.ts * 1000).toLocaleTimeString() + ' '), badge(e.kind === 'anomaly' ? (e.resolved ? 'anomaly (resolved)' : 'anomaly') : e.outcome, e.kind === 'anomaly' ? (e.resolved ? 'passed' : 'Failed') : e.outcome === 'recovered' ? 'passed' : 'Failed'), ' ', h('b', {}, e.service), ' ', e.text)));
      if (!ev.events.length) refs.log.append(h('div', { class: 'muted' }, 'No self-healing events yet.'));
      clear(refs.overhead).append(h('span', { class: 'muted' }, `EVOXIS server CPU: ${oh.of_host_cpu_percent}% of host (${oh.evoxis_process_cpu_percent}% of one core) · ${oh.active_monitors} active monitor(s) · measured over ${oh.window_seconds}s`));
      refs.demoState.textContent = `Demo target ${dt.running ? 'running' : 'stopped'} at ${dt.url}`;
    } catch (e) { if (refs.state) clear(refs.state).append(errorBox(e)); }
  };
  const build = (s) => {
    clear(detail);
    const cfgCard = h('div', { class: 'card' }, h('h3', {}, 'Configuration & thresholds'), h('dl', { class: 'kv' }, h('dt', {}, 'Endpoint'), h('dd', { class: 'mono' }, s.base_url + s.health_path), h('dt', {}, 'Interval / timeout'), h('dd', {}, `${s.interval_s}s / ${s.timeout_s}s`), h('dt', {}, 'Anomaly threshold'), h('dd', {}, `${s.failure_threshold} consecutive HTTP 5xx / timeouts`), h('dt', {}, 'Degraded latency'), h('dd', {}, `> ${s.degraded_latency_ms} ms`), h('dt', {}, 'Recovery action'), h('dd', {}, s.recovery_action + (s.is_demo ? ' (demo target)' : ''))),
      h('div', { class: 'row', style: { marginTop: '10px' } }, btn('Configure thresholds', () => {
        const iv = h('input', { type: 'number', value: s.interval_s, min: 1 }), to = h('input', { type: 'number', value: s.timeout_s, step: 0.5 }), th = h('input', { type: 'number', value: s.failure_threshold, min: 1, max: 10 }), dl = h('input', { type: 'number', value: s.degraded_latency_ms });
        modal('Configure thresholds', h('div', {}, h('label', {}, 'Monitoring interval (s)'), iv, h('label', {}, 'Timeout (s)'), to, h('label', {}, 'Consecutive failures before anomaly'), th, h('label', {}, 'Degraded latency (ms)'), dl), [(c) => btn('Cancel', c), (c) => btn('Save', async () => { try { await patch(`/api/services/${s.id}`, { interval_s: iv.value, timeout_s: to.value, failure_threshold: th.value, degraded_latency_ms: dl.value }); c(); toast('Thresholds saved', 'ok'); refresh(true); } catch (e) { toast(e.message, 'err'); } }, 'primary')]); }, 'small', { id: 'btn-thresholds' }),
        btn('Remove', () => confirmBox('Remove service?', 'Monitoring stops and its telemetry is deleted.', 'Remove', async () => { await del(`/api/services/${s.id}`); sid = null; monitoring(root); }), 'small danger')));
    refs.state = h('div', { class: 'card' }); refs.metrics = h('div', { class: 'grid g3' }); refs.chart = h('div', { class: 'card' }); refs.log = h('div', { class: 'log' }); refs.overhead = h('div'); refs.demoState = h('span', { class: 'muted' });
    refs.start = btn('▶ Start monitoring', async () => { try { await post(`/api/services/${s.id}/start`); toast('Monitoring started', 'ok'); refresh(); } catch (e) { toast(e.message, 'err'); } }, 'primary', { id: 'btn-start-mon' });
    refs.stop = btn('■ Stop monitoring', async () => { try { await post(`/api/services/${s.id}/stop`); toast('Monitoring stopped'); refresh(); } catch (e) { toast(e.message, 'err'); } }, '', { id: 'btn-stop-mon' });
    const ctl = [refs.start, refs.stop, btn('Check now', async () => { try { const r = await post(`/api/services/${s.id}/check`); toast(`Probe: ${r.state}`); refresh(); } catch (e) { toast(e.message, 'err'); } }, '', { id: 'btn-check' }),
      s.recovery_action !== 'none' ? btn('Run recovery now', async () => { try { const r = await post(`/api/services/${s.id}/recover`); toast(`Recovery ${r.outcome} → ${r.verified_state}`, r.outcome === 'recovered' ? 'ok' : 'err'); refresh(); } catch (e) { toast(e.message, 'err'); } }, '', { id: 'btn-recover' }) : null];
    const demoCtl = s.is_demo ? h('div', { class: 'card', style: { borderColor: 'rgba(139,92,246,.5)' } }, h('h3', {}, 'Synthetic failure injection ', h('span', { class: 'demo-tag' }, 'demo target only')), h('div', { class: 'muted', style: { marginBottom: '10px' } }, 'Only the built-in local demo service can be crashed. Arbitrary services are never affected.'),
      h('div', { class: 'row' }, btn('💥 Trigger crash (HTTP 500)', async () => { try { await post(`/api/services/${s.id}/inject`, { mode: 'crash' }); toast('Crash injected - watch the MAPE-K loop', 'info'); refresh(); } catch (e) { toast(e.message, 'err'); } }, 'danger', { id: 'btn-crash' }),
        btn('⏳ Trigger hang (timeouts)', async () => { try { await post(`/api/services/${s.id}/inject`, { mode: 'hang' }); toast('Hang injected', 'info'); refresh(); } catch (e) { toast(e.message, 'err'); } }, 'danger', { id: 'btn-hang' }),
        btn('Reset demo state', async () => { try { await post(`/api/services/${s.id}/inject`, { mode: 'reset' }); toast('Demo target reset', 'ok'); refresh(); } catch (e) { toast(e.message, 'err'); } }, 'small'),
        btn('Start demo process', async () => { await post('/api/demo-target/start'); refresh(); }, 'small'), btn('Stop demo process', async () => { await post('/api/demo-target/stop'); refresh(); }, 'small'), refs.demoState)) : null;
    detail.append(h('div', { class: 'grid g2' }, refs.state, h('div', { class: 'card' }, h('div', { class: 'row' }, ctl))), h('div', { style: { margin: '16px 0' } }, refs.metrics), h('div', { class: 'grid g2' }, refs.chart, cfgCard), demoCtl ? h('div', { style: { marginTop: '16px' } }, demoCtl) : null,
      h('div', { class: 'card', style: { marginTop: '16px' } }, h('h3', {}, 'Live self-healing log'), refs.log), h('div', { style: { marginTop: '10px' } }, refs.overhead));
  };
  drawTabs(); await refresh(true); monTimer = setInterval(() => { if (!document.body.contains(refs.state)) return stopTimers(); refresh(); }, 2000);
}

// ---------------------------------------------------------------- Self-Healing History
export async function healing(root) {
  clear(root).append(loading());
  const d = await get('/api/self-healing/history'); const s = d.stats;
  root.replaceChildren(pageHead('Self-Healing History', 'Every anomaly, recovery plan, executed action and verified outcome (knowledge base).'),
    h('div', { class: 'grid g4' }, [[s.total, 'Recovery actions'], [s.recovered, 'Recovered'], [s.failed, 'Failed'], [s.success_rate == null ? '-' : `${s.success_rate}%`, 'Success rate']].map(([v, l]) => h('div', { class: 'card stat' }, h('b', {}, v), h('span', {}, l)))),
    h('div', { class: 'note info', style: { margin: '16px 0' } }, `Average decision time (anomaly → recovery plan formulated): ${s.avg_decision_ms ?? 'n/a'} ms. REQ-NF01 (< 2 s) concerns this decision step; detection itself needs the configured number of consecutive failed probes, so total time depends on the monitoring interval.`),
    h('div', { class: 'card' }, h('h3', {}, 'Recovery actions'), d.recoveries.length ? table([{ label: 'When', render: (r) => fmtTime(r.ts) }, { label: 'Service', key: 'service' }, { label: 'Plan', key: 'plan' }, { label: 'Trigger', key: 'triggered_by' }, { label: 'Outcome', render: (r) => badge(r.outcome) }, { label: 'Target state', render: (r) => badge(r.verified_state || 'UNKNOWN') }, { label: 'Detail', render: (r) => h('span', { class: 'muted' }, r.detail) }], d.recoveries) : h('div', { class: 'muted' }, 'No recovery has been executed yet. Trigger a synthetic failure on the demo target in Runtime Monitoring.')),
    h('div', { class: 'card', style: { marginTop: '16px' } }, h('h3', {}, 'Anomalies'), d.anomalies.length ? table([{ label: 'Detected', render: (r) => fmtTime(r.ts) }, { label: 'Service', key: 'service' }, { label: 'Cause', key: 'cause' }, { label: 'Status', render: (r) => badge(r.resolved ? 'resolved' : 'open', r.resolved ? 'passed' : 'Failed') }], d.anomalies) : h('div', { class: 'muted' }, 'No anomalies recorded.')));
}

// ---------------------------------------------------------------- Reports
export async function reports(root, params = {}) {
  if (needProject(root, 'Reports')) return;
  clear(root).append(loading());
  const { reports: list } = await get(`/api/projects/${state.pid}/reports`); const view = h('div');
  const open = async (id) => { clear(view).append(loading()); try { const { report } = await get(`/api/reports/${id}`); clear(view).append(h('div', { class: 'card' }, h('div', { class: 'row', style: { justifyContent: 'space-between' } }, h('h2', { style: { margin: 0 } }, report.title), h('div', { class: 'row' }, ['md', 'html', 'json'].map((f) => h('a', { class: 'btn small', href: `/api/reports/${id}/download?format=${f}` }, `⬇ ${f.toUpperCase()}`)))), h('pre', { class: 'out', style: { maxHeight: '70vh', fontSize: '12.5px' }, id: 'report-body' }, report.markdown))); } catch (e) { clear(view).append(errorBox(e)); } };
  const gen = async () => { try { const r = await post(`/api/projects/${state.pid}/reports`, {}); toast('Report generated', 'ok'); reports(root, { id: r.report_id }); } catch (e) { toast(e.message, 'err'); } };
  root.replaceChildren(pageHead('Reports', 'Final reports: findings, root causes, repairs, diffs, test output, verification and remaining issues.', btn('Generate report for latest analysis', gen, 'primary', { id: 'btn-report' })),
    h('div', { class: 'split' }, h('div', { class: 'card' }, h('h3', {}, 'Saved reports'), list.length ? h('div', { class: 'explorer' }, list.map((r) => h('div', { onclick: () => open(r.id) }, h('span', {}, `#${r.id} ${r.title}`), h('span', { class: 'muted' }, ago(r.created_at))))) : h('div', { class: 'muted' }, 'No reports yet.')), view));
  if (params.id) open(params.id); else if (list[0]) open(list[0].id); else view.append(emptyState('📄', 'No report selected', 'Generate a report after running an analysis (and a repair).'));
}

// ---------------------------------------------------------------- Project History
export async function history(root) {
  if (needProject(root, 'Project History')) return;
  clear(root).append(loading());
  const { events } = await get(`/api/projects/${state.pid}/history`);
  const icon = { version: '📦', analysis: '🔬', repair: '🛠️', test: '🧪', report: '📄' }; const target = { analysis: '#/analysis', repair: '#/improvements', test: '#/tests', report: '#/reports', version: '#/compare' };
  root.replaceChildren(pageHead('Project History', 'Versions, scans, repair attempts, test executions and reports - newest first.'),
    events.length ? h('div', { class: 'card' }, events.map((e) => h('div', { class: 'row', style: { padding: '10px 4px', borderBottom: '1px solid var(--line)', cursor: target[e.type] ? 'pointer' : '', justifyContent: 'space-between' }, onclick: () => target[e.type] && go(target[e.type]) }, h('div', { class: 'row' }, h('span', { style: { fontSize: '18px' } }, icon[e.type]), h('div', {}, h('b', {}, e.title), h('div', { class: 'muted' }, e.detail))), h('span', { class: 'muted' }, `${fmtTime(e.ts)} (${ago(e.ts)})`)))) : emptyState('🕘', 'No history yet', 'Upload code to start the project history.'));
}

// ---------------------------------------------------------------- Settings
export async function settings(root) {
  clear(root).append(loading());
  const [st, ints] = await Promise.all([get('/api/settings'), get('/api/integrations')]); const u = state.user;
  const name = h('input', { value: u.name }); const cur = h('input', { type: 'password', autocomplete: 'current-password' }); const np = h('input', { type: 'password', autocomplete: 'new-password' });
  const profile = h('div', { class: 'card' }, h('h2', {}, 'Profile'), h('dl', { class: 'kv' }, h('dt', {}, 'Email'), h('dd', {}, u.email), h('dt', {}, 'Role'), h('dd', {}, badge(u.role, 'Low'))), h('label', {}, 'Display name'), name,
    h('div', { style: { margin: '10px 0' } }, btn('Save name', async () => { try { const r = await patch('/api/auth/me', { name: name.value }); state.user = { ...state.user, name: r.user.name }; toast('Profile updated', 'ok'); window.dispatchEvent(new Event('evoxis:project')); } catch (e) { toast(e.message, 'err'); } }, 'primary')),
    h('label', {}, 'Current password'), cur, h('label', {}, 'New password'), np, h('div', { style: { marginTop: '10px' } }, btn('Change password', async () => { try { await patch('/api/auth/me', { current_password: cur.value, new_password: np.value }); cur.value = np.value = ''; toast('Password changed', 'ok'); } catch (e) { toast(e.message, 'err'); } })));
  const mine = h('div', { class: 'card' }, h('h2', {}, 'Integrations & tools'), table([{ label: 'Name', key: 'name' }, { label: 'Status', render: (r) => badge(r.status, ['available', 'configured'].includes(r.status) ? 'passed' : r.status.startsWith('not') || r.status === 'unavailable' ? 'Medium' : 'info') }, { label: 'Details', render: (r) => h('span', { class: 'muted' }, r.detail) }], ints.integrations));
  const admin = !st.editable ? h('div', { class: 'note info' }, 'Administrators can change execution mode, repair-attempt limits and the LLM provider here.') : (() => {
    const em = h('select', { id: 'set-exec' }, ['auto', 'docker', 'subprocess', 'disabled'].map((v) => h('option', { value: v, selected: v === st.execution_mode }, v))); const ma = h('input', { type: 'number', value: st.max_repair_attempts, min: 1, max: 10, id: 'set-attempts' }); const ft = h('input', { type: 'number', value: st.default_failure_threshold, min: 1, max: 10 });
    const lp = h('select', {}, [['', 'Auto (first configured key)'], ['anthropic', 'Anthropic'], ['openai', 'OpenAI-compatible']].map(([v, l]) => h('option', { value: v, selected: v === st.llm.provider_setting }, l))); const lm = h('input', { value: st.llm.model_setting, placeholder: st.llm.model || 'model name' });
    return h('div', { class: 'card' }, h('h2', {}, 'Administrator settings'), h('div', { class: 'note', style: { marginBottom: '10px' } }, 'API keys are read from server environment variables only (ANTHROPIC_API_KEY / OPENAI_API_KEY). They are never shown or stored in the browser.'),
      h('div', { class: 'grid g2' }, h('div', {}, h('label', {}, 'Execution mode for untrusted code'), em, h('div', { class: 'muted', style: { fontSize: '12px' } }, 'docker = recommended isolated runner; subprocess = restricted local runner (weaker); disabled; auto = docker if reachable else disabled.'), h('label', {}, 'Max repair attempts'), ma, h('label', {}, 'Default anomaly threshold'), ft),
        h('div', {}, h('label', {}, 'LLM provider'), lp, h('label', {}, 'Model'), lm, h('div', { class: 'row', style: { marginTop: '10px' } }, badge(st.llm.configured ? 'key configured' : 'no key configured', st.llm.configured ? 'passed' : 'Medium')))),
      h('div', { style: { marginTop: '14px' } }, btn('Save settings', async () => { try { await put('/api/settings', { execution_mode: em.value, max_repair_attempts: Number(ma.value), default_failure_threshold: Number(ft.value), llm_provider: lp.value, llm_model: lm.value }); toast('Settings saved', 'ok'); settings(root); } catch (e) { toast(e.message, 'err'); } }, 'primary', { id: 'btn-save-settings' })));
  })();
  root.replaceChildren(pageHead('Settings', 'Your profile, integrations and (for administrators) system configuration.'), h('div', { class: 'grid' }, h('div', { class: 'grid g2' }, profile, admin), mine));
}

// ---------------------------------------------------------------- Admin Panel
export async function adminPanel(root) {
  if (!isAdmin()) { clear(root).append(emptyState('🔒', 'Administrators only', 'You do not have access to this section.')); return; }
  let tab = 'overview'; const body = h('div'); const bar = h('div');
  const draw = async () => {
    clear(bar).append(tabs([['overview', 'Overview'], ['users', 'Users'], ['audit', 'Audit log'], ['services', 'Services & recoveries'], ['activity', 'Analyses & repairs']], tab, (k) => { tab = k; draw(); }));
    clear(body).append(loading());
    try {
      if (tab === 'overview') { const o = await get('/api/admin/overview'); clear(body).append(h('div', { class: 'grid g4' }, Object.entries(o.counts).map(([k, v]) => h('div', { class: 'card stat' }, h('b', {}, v), h('span', {}, k.replace('_', ' '))))), h('div', { class: 'card', style: { marginTop: '16px' } }, h('h3', {}, 'All projects'), table([{ label: 'Project', key: 'name' }, { label: 'Owner', key: 'owner' }, { label: 'Language', key: 'language' }, { label: 'Created', render: (r) => ago(r.created_at) }], o.projects))); }
      if (tab === 'users') { const { users } = await get('/api/admin/users'); clear(body).append(h('div', { class: 'card' }, table([{ label: 'User', render: (u) => h('div', {}, h('b', {}, u.name), h('div', { class: 'muted' }, u.email)) }, { label: 'Role', render: (u) => badge(u.role, u.role === 'admin' ? 'Partially' : 'Low') }, { label: 'Projects', key: 'projects' }, { label: 'Last login', render: (u) => (u.last_login ? ago(u.last_login) : 'never') }, { label: 'Status', render: (u) => badge(u.active ? 'active' : 'disabled', u.active ? 'passed' : 'Failed') },
        { label: 'Actions', render: (u) => h('div', { class: 'row' }, btn(u.role === 'admin' ? 'Make developer' : 'Make admin', async () => { try { await patch(`/api/admin/users/${u.id}`, { role: u.role === 'admin' ? 'developer' : 'admin' }); toast('Role updated', 'ok'); draw(); } catch (e) { toast(e.message, 'err'); } }, 'small'), btn(u.active ? 'Disable' : 'Enable', async () => { try { await patch(`/api/admin/users/${u.id}`, { active: !u.active }); toast('Account updated', 'ok'); draw(); } catch (e) { toast(e.message, 'err'); } }, 'small') ) }], users))); }
      if (tab === 'audit') { const { events } = await get('/api/admin/audit?limit=200'); clear(body).append(h('div', { class: 'card' }, table([{ label: 'Time', render: (e) => fmtTime(e.ts) }, { label: 'Actor', key: 'actor' }, { label: 'Action', render: (e) => h('span', { class: 'mono' }, e.action) }, { label: 'Entity', render: (e) => `${e.entity || ''} ${e.entity_id || ''}` }, { label: 'Detail', render: (e) => h('span', { class: 'muted' }, e.detail) }, { label: 'IP', key: 'ip' }], events))); }
      if (tab === 'services') { const o = await get('/api/admin/overview'); clear(body).append(h('div', { class: 'card' }, h('h3', {}, 'Connected services'), table([{ label: 'Service', key: 'name' }, { label: 'Owner', key: 'owner' }, { label: 'State', render: (s) => badge(s.state) }, { label: 'Recovery', key: 'recovery_action' }, { label: 'Monitoring', render: (s) => (s.enabled ? 'on' : 'off') }], o.services)), h('div', { class: 'card', style: { marginTop: '16px' } }, h('h3', {}, 'Recent recoveries'), o.recoveries.length ? table([{ label: 'When', render: (r) => ago(r.ts) }, { label: 'Service', key: 'service' }, { label: 'Plan', key: 'plan' }, { label: 'Outcome', render: (r) => badge(r.outcome) }], o.recoveries) : h('div', { class: 'muted' }, 'None yet.'))); }
      if (tab === 'activity') { const o = await get('/api/admin/overview'); clear(body).append(h('div', { class: 'card' }, h('h3', {}, 'Analyses'), table([{ label: '#', key: 'id' }, { label: 'Project', key: 'project' }, { label: 'Status', render: (a) => badge(a.status) }, { label: 'Findings', render: (a) => JSON.parse(a.summary_json || '{}').total_issues ?? '-' }, { label: 'When', render: (a) => ago(a.started_at) }], o.analyses)), h('div', { class: 'card', style: { marginTop: '16px' } }, h('h3', {}, 'Repairs & verification'), table([{ label: '#', key: 'id' }, { label: 'Project', key: 'project' }, { label: 'Scope', key: 'scope' }, { label: 'Verification', render: (r) => badge(r.verification_status) }, { label: 'When', render: (r) => ago(r.created_at) }], o.repairs))); }
    } catch (e) { clear(body).append(errorBox(e)); }
  };
  root.replaceChildren(pageHead('Admin Panel', 'Users, platform activity, analysis and repair records, services and the audit log.'), bar, body); await draw();
}
