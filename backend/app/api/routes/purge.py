"""Permanent deletes beyond one document (decision 0048): delete a collection
(`collections.py` routes here for the queueing) and purge everything."""

from fastapi import APIRouter, status
from sqlalchemy.orm import Session

from app.api.deps import DbDep, RuntimeDep
from app.api.schemas import PurgeIn, PurgePreviewOut, WipeIn, WipeQueued
from app.jobs import queue
from app.versioning import wipe

router = APIRouter(tags=["purge"])


def enqueue_wipe(db: Session, job_type: str, payload: dict, body: WipeIn) -> WipeQueued:
    """Queues the optional backup, then the wipe. The worker runs jobs oldest
    first, so the backup is done (or failed, which stops the wipe) before it."""
    wipe.ensure_no_active_jobs(db)
    backup_job_id = None
    if body.backup:
        reason = "pre-purge" if job_type == "purge_all" else "pre-delete"
        backup_job_id = queue.enqueue(db, "backup", {"reason": reason}).id
    job = queue.enqueue(db, job_type, {**payload, "backup_job_id": backup_job_id})
    return WipeQueued(job_id=job.id, backup_job_id=backup_job_id)


@router.get("/purge/preview", response_model=PurgePreviewOut)
def purge_preview(db: DbDep, runtime: RuntimeDep):
    """What a purge would delete, for the dashboard's warning dialog."""
    return wipe.purge_preview(db, runtime.settings)


@router.post("/purge", status_code=status.HTTP_202_ACCEPTED, response_model=WipeQueued)
def purge_all(db: DbDep, body: PurgeIn):
    """Purge everything for a fresh start. Cannot be undone, except by restoring
    a backup with the app stopped. `reset_settings` also resets the RAG profiles."""
    return enqueue_wipe(db, "purge_all", {"reset_settings": body.reset_settings}, body)
