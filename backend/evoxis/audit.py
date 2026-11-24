from __future__ import annotations

from . import db


def log(action: str, user: dict | None = None, entity: str = "", entity_id: object = "",
        detail: str = "", ip: str = "") -> None:
    db.insert("audit_logs", ts=db.now(), user_id=(user or {}).get("id"),
              actor=(user or {}).get("email", "system"), action=action, entity=entity,
              entity_id=str(entity_id), detail=detail[:2000], ip=ip)
