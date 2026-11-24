export class ApiError extends Error {
  constructor(msg, status, data) { super(msg); this.status = status; this.data = data || {}; }
}
export async function api(path, { method = 'GET', json, form } = {}) {
  const opts = { method, headers: { 'X-EVOXIS-Client': 'web' }, credentials: 'same-origin' };
  if (json !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(json); }
  if (form) opts.body = form;
  let res;
  try { res = await fetch(path, opts); } catch { throw new ApiError('Cannot reach the EVOXIS server. Is it running?', 0); }
  let data = {};
  try { data = await res.json(); } catch { /* non-JSON */ }
  if (res.status === 401 && !path.startsWith('/api/auth/')) window.dispatchEvent(new Event('evoxis:unauth'));
  if (!res.ok) throw new ApiError(data.error || `Request failed (${res.status})`, res.status, data);
  return data;
}
export const get = (p) => api(p);
export const post = (p, json = {}) => api(p, { method: 'POST', json });
export const patch = (p, json) => api(p, { method: 'PATCH', json });
export const put = (p, json) => api(p, { method: 'PUT', json });
export const del = (p) => api(p, { method: 'DELETE' });
export function upload(path, form, onProgress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', path);
    x.setRequestHeader('X-EVOXIS-Client', 'web');
    x.upload.onprogress = (e) => e.lengthComputable && onProgress && onProgress(Math.round((100 * e.loaded) / e.total));
    x.onload = () => {
      let d = {}; try { d = JSON.parse(x.responseText); } catch { /* ignore */ }
      x.status >= 200 && x.status < 300 ? resolve(d) : reject(new ApiError(d.error || `Upload failed (${x.status})`, x.status, d));
    };
    x.onerror = () => reject(new ApiError('Cannot reach the EVOXIS server.', 0));
    x.send(form);
  });
}
