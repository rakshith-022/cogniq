"""
COGNIQ - audit trail helper.

    audit.record(db, actor, "verdict.saved", "submission", 12, {"decision": "genuine"})

Call it AFTER the action's own commit. It commits its own row and swallows its
own failures: a problem writing the log must never undo or block the action
being logged (and the action has already succeeded by the time we're here).
"""
import json
import logging
from typing import Any, Optional

import models

log = logging.getLogger("cogniq.audit")


def record(db, actor: Optional[models.User], action: str, target_type: str = "",
           target_id: Any = "", detail: Optional[dict] = None, ip: str = "",
           actor_email: str = "") -> None:
    try:
        db.add(models.AuditLog(
            actor_id=actor.id if actor else None,
            actor_email=(actor.email if actor else actor_email) or "",
            actor_role=(actor.role.value if actor else "") or "",
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else "",
            detail_json=json.dumps(detail or {}, default=str),
            ip_address=ip or "",
        ))
        db.commit()
    except Exception as exc:  # never let logging break the real work
        db.rollback()
        log.error("Could not write audit entry %s: %s", action, exc)
