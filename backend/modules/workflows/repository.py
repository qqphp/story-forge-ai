"""Workflow persistence adapter and creation snapshot logic."""

from collections.abc import Callable
from contextlib import AbstractContextManager
import json
import time
from typing import Any

from fastapi import HTTPException

from backend.modules.serializers import workflow_row


def list_workflows(db: Callable[[], AbstractContextManager[Any]]) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute("SELECT * FROM workflows ORDER BY created_at DESC").fetchall()
    return [workflow_row(row) for row in rows]


def get_workflow(db: Callable[[], AbstractContextManager[Any]], wid: str) -> dict[str, Any]:
    with db() as conn:
        row = conn.execute("SELECT * FROM workflows WHERE id=?", (wid,)).fetchone()
    if not row:
        raise HTTPException(404, "工作流不存在")
    return workflow_row(row)


def save_workflow(
    db: Callable[[], AbstractContextManager[Any]],
    wid: str,
    *,
    status: str | None = None,
    step: int | None = None,
    progress: int | None = None,
    payload_update: dict[str, Any] | None = None,
) -> None:
    """Persist one workflow state transition while retaining its input snapshot."""
    with db() as conn:
        row = conn.execute("SELECT * FROM workflows WHERE id=?", (wid,)).fetchone()
        if not row:
            return
        payload = json.loads(row["payload"])
        payload.update(payload_update or {})
        conn.execute(
            "UPDATE workflows SET status=?,step=?,progress=?,updated_at=?,payload=? WHERE id=?",
            (status or row["status"], step if step is not None else row["step"],
             progress if progress is not None else row["progress"], int(time.time()),
             json.dumps(payload, ensure_ascii=False), wid),
        )


def finish_audio_regeneration(
    db: Callable[[], AbstractContextManager[Any]], wid: str, job_id: str, *,
    options: dict[str, Any] | None = None, assets: dict[str, Any] | None = None, error: str = "",
) -> bool:
    """Publish one completed audio job or release it after a failure."""
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT payload FROM workflows WHERE id=? AND status='completed'", (wid,)).fetchone()
        if not row:
            return False
        payload = json.loads(row["payload"])
        job = payload.get("audio_regenerate_job") or {}
        if not payload.get("audio_regenerating") or job.get("id") != job_id:
            return False
        if options is not None and assets is not None:
            payload.update(options)
            payload.update(assets)
            if isinstance(payload.get("creation_params"), dict):
                payload["creation_params"].update(options)
        payload.pop("audio_regenerate_job", None)
        payload.pop("audio_regenerate_voice", None)
        payload.update(audio_regenerating=False, audio_error=error)
        conn.execute("UPDATE workflows SET payload=?,updated_at=? WHERE id=?",
                     (json.dumps(payload, ensure_ascii=False), int(time.time()), wid))
    return True
