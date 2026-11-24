# EVOXIS REST API
All endpoints are under `/api`, JSON, cookie session (`evoxis_session`) or `Authorization: Bearer <token>`.
State-changing requests need header `X-EVOXIS-Client: web` (CSRF guard). Errors: `{"error": "..."}`.

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/register`, `/auth/login`, `/auth/logout`; `GET/PATCH /auth/me` |
| Projects | `GET/POST /projects`, `POST /projects/sample`, `GET/DELETE /projects/{id}`, `POST /projects/{id}/upload` (multipart `files`), `/paste`, `POST /github/import`, `POST /projects/{id}/github/pr` |
| Versions | `GET /versions/{id}/files`, `/file?path=`, `/download`, `/download-file?path=`; `GET /projects/{id}/compare?from=&to=&path=` |
| Analysis | `POST /projects/{id}/analyze`, `GET /projects/{id}/analyses`, `/analyses/{id}`, `/analyses/{id}/issues?severity=&category=&file=` |
| Issues | `GET /issues/{id}`, `POST /issues/{id}/explain` (AI), `/preview-fix`, `/status` |
| Repairs | `POST /projects/{id}/repairs` (`scope`: issue/file/project), `GET /projects/{id}/repairs`, `GET /repairs/{id}`, `POST /repairs/{id}/accept` |
| Tests | `POST /projects/{id}/tests/run`, `GET /projects/{id}/executions`, `GET /suites/{id}` |
| Reports | `POST/GET /projects/{id}/reports`, `GET /reports/{id}`, `/reports/{id}/download?format=md|html|json` |
| Monitoring | `GET/POST /services`, `POST /services/demo`, `GET/PATCH/DELETE /services/{id}`, `POST /services/{id}/start|stop|check|recover|inject`, `GET /services/{id}/telemetry`, `/monitoring/events`, `/monitoring/overhead`, `/self-healing/history`, `/demo-target[/start|/stop]` |
| Admin | `GET /admin/overview|users|audit`, `PATCH /admin/users/{id}`, `GET/PUT /settings`, `GET /integrations`, `GET /overview` |
