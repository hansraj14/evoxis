import { get } from './api.js';
export const state = { user: null, pid: Number(localStorage.getItem('evoxis.pid')) || null, projects: [] };
export function setPid(id) { state.pid = id; try { id ? localStorage.setItem('evoxis.pid', id) : localStorage.removeItem('evoxis.pid'); } catch { /* storage may be blocked */ } window.dispatchEvent(new Event('evoxis:project')); }
export async function refreshProjects() {
  state.projects = (await get('/api/projects')).projects;
  if (state.pid && !state.projects.find((p) => p.id === state.pid)) state.pid = null;
  if (!state.pid && state.projects.length) state.pid = state.projects[0].id;
  return state.projects;
}
export async function loadProject() { return state.pid ? get(`/api/projects/${state.pid}`) : null; }
export async function latestAnalysis() {
  if (!state.pid) return null;
  const { analyses } = await get(`/api/projects/${state.pid}/analyses`);
  return analyses.find((a) => a.status === 'completed') || null;
}
export const isAdmin = () => state.user?.role === 'admin';
