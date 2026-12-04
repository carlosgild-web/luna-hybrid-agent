"""Permanent deletes beyond one document (decision 0048): delete a whole collection,
or purge everything for a fresh start.

Both are an exception to the trash rule (invariant 3), asked for on purpose: the
dialog lists what goes, needs an "I have read the warnings" tick, and offers a
backup first. Both run in the job worker and are audited (invariant 7). The audit
log, RAG profiles, settings, backups and the model caches always survive.
"""

import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db import fts
from app.db.models import (
    AgentTraceRecord,
    ChatSession,
    Chunk,
    Collection,
    Document,
    DocumentVersion,
    EvalCase,
    EvalResult,
    EvalRun,
    EvalSet,
    Feedback,
    GlossaryTerm,
    IngestJob,
    Message,
    MessageSource,
    RagProfile,
    WatchedFolder,
    utcnow,
)
from app.retrieval.vector_store import VectorStore
from app.versioning import business_db, profiles, service
from app.versioning.service import ConflictError, ProgressCallback

ACTIVE_JOB_STATUSES = ("pending", "running")

log = logging.getLogger(__name__)


class WipePreconditionError(ValueError):
    """The wipe must not run (its backup failed): retrying cannot fix it."""


# ---------------------------------------------------------------------- previews


@dataclass
class PreviewDocument:
    id: int
    filename: str
    versions: int
    trashed: bool


@dataclass
class CollectionDeletePreview:
    id: int
    name: str
    generations: int
    documents: list[PreviewDocument] = field(default_factory=list)
    watched_folders: list[str] = field(default_factory=list)
    chat_sessions: int = 0


def _generations(db: Session, collection_id: int) -> list[Collection]:
    """Every blue/green generation that shares the collection's name."""
    collection = service.get_collection(db, collection_id)
    return list(
        db.execute(select(Collection).where(Collection.name == collection.name)).scalars().all()
    )


def collection_delete_preview(db: Session, collection_id: int) -> CollectionDeletePreview:
    generations = _generations(db, collection_id)
    ids = [c.id for c in generations]
    active = next((c for c in generations if c.is_active), generations[0])
    version_counts = (
        select(func.count(DocumentVersion.id))
        .where(DocumentVersion.document_id == Document.id)
        .scalar_subquery()
    )
    rows = db.execute(
        select(Document, version_counts)
        .where(Document.collection_id.in_(ids))
        .order_by(Document.filename, Document.id)
    ).all()
    folders = db.execute(
        select(WatchedFolder.path).where(WatchedFolder.collection_id.in_(ids))
    ).scalars()
    sessions = db.execute(
        select(func.count(ChatSession.id)).where(ChatSession.collection_id.in_(ids))
    ).scalar_one()
    return CollectionDeletePreview(
        id=active.id,
        name=active.name,
        generations=len(generations),
        documents=[
            PreviewDocument(
                id=d.id, filename=d.filename, versions=n, trashed=d.trashed_at is not None
            )
            for d, n in rows
        ],
        watched_folders=list(folders),
        chat_sessions=sessions,
    )


def purge_preview(db: Session, settings: Settings) -> dict:
    def count(model) -> int:
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    status = business_db.get_status(settings)
    return {
        "documents": count(Document),
        "versions": count(DocumentVersion),
        "collections": db.execute(select(func.count(func.distinct(Collection.name)))).scalar_one(),
        "chat_sessions": count(ChatSession),
        "agent_traces": count(AgentTraceRecord),
        "eval_sets": count(EvalSet),
        "eval_runs": count(EvalRun),
        "glossary_terms": count(GlossaryTerm),
        "watched_folders": count(WatchedFolder),
        "rag_profiles": count(RagProfile),
        "business_db": status.kind,
        "business_db_managed": status.managed,
    }


# ---------------------------------------------------------------------- guards


def ensure_no_active_jobs(db: Session) -> None:
    """A delete must not race an ingest, reindex or eval touching the same data."""
    active = db.execute(
        select(func.count(IngestJob.id)).where(IngestJob.status.in_(ACTIVE_JOB_STATUSES))
    ).scalar_one()
    if active:
        raise ConflictError(
            f"{active} job(s) are still queued or running; wait for them or cancel them first"
        )


def ensure_still_alone(db: Session) -> None:
    """At run time: nothing may be queued next to the wipe (one worker, so the only
    running job is the wipe itself). Jobs queued while its backup ran, an upload or
    a watched folder, would lose their staged files or write into what is deleted."""
    others = db.execute(
        select(func.count(IngestJob.id)).where(IngestJob.status == "pending")
    ).scalar_one()
    if others:
        raise WipePreconditionError(
            f"{others} other job(s) were queued meanwhile; nothing was deleted. "
            "Let them finish, then start the delete again"
        )


def ensure_backup_done(db: Session, backup_job_id: int | None) -> None:
    if backup_job_id is None:
        return
    job = db.get(IngestJob, backup_job_id, populate_existing=True)
    if job is None or job.status != "completed":
        status = job.status if job else "missing"
        raise WipePreconditionError(
            f"the backup made first did not complete ({status}); nothing was deleted"
        )


# ---------------------------------------------------------------------- deletes


def delete_collection(
    db: Session,
    vector_store: VectorStore,
    settings: Settings,
    collection_id: int,
    progress: ProgressCallback | None = None,
) -> dict:
    """Deletes a collection permanently: every generation, document (trashed ones
    too), version, chunk, vector and original file. Chats keep their messages but
    lose their citations into it; watched folders feeding it are removed."""
    generations = _generations(db, collection_id)
    ids = [c.id for c in generations]
    name = generations[0].name
    documents = list(
        db.execute(select(Document).where(Document.collection_id.in_(ids))).scalars().all()
    )
    files: list[tuple[str, str]] = []
    if progress:
        progress(0.0)
    for document in documents:
        # The Chroma collections are dropped whole below, so no per-chunk deletes
        # (they would also fail on a generation whose Chroma collection is gone).
        files += service._purge(
            db, vector_store, document, f"collection {name!r} deleted", drop_vectors=False
        )
    # Chunks a rebuild left in a generation for documents purged above are gone;
    # any left over (none expected) would block the collection row.
    leftover = select(Chunk.id).where(Chunk.collection_id.in_(ids))
    db.execute(delete(MessageSource).where(MessageSource.chunk_id.in_(leftover)))
    db.execute(delete(Chunk).where(Chunk.collection_id.in_(ids)))
    db.execute(
        update(ChatSession).where(ChatSession.collection_id.in_(ids)).values(collection_id=None)
    )
    folders = db.execute(delete(WatchedFolder).where(WatchedFolder.collection_id.in_(ids))).rowcount
    chroma_names = [c.chroma_collection for c in generations]
    for collection in generations:
        db.delete(collection)
    service.record_audit(
        db,
        "collection_delete",
        "collection",
        collection_id,
        f"{name}: {len(documents)} document(s), {len(generations)} generation(s), "
        f"{folders} watched folder(s)",
    )
    db.commit()
    # After the commit the delete has happened: cleanup is best effort, so a failure
    # here is logged and never turns a done delete into a failed (retried) job.
    # A Chroma collection left behind is dropped when its name is used again
    # (service._new_generation).
    for chroma_name in chroma_names:
        _best_effort(f"drop vectors {chroma_name}", vector_store.delete_collection, chroma_name)
    removed_files = service.remove_files(settings, files)
    batches = _best_effort(
        "update intake batches", _unfile_intake_batches, settings, ids, default=0
    )
    return {
        "name": name,
        "documents": len(documents),
        "generations": len(generations),
        "watched_folders": folders,
        "files_removed": removed_files,
        "intake_batches_updated": batches,
    }


def purge_everything(
    db: Session,
    vector_store: VectorStore,
    settings: Settings,
    *,
    keep_job_ids: set[int] | None = None,
    backed_up: bool = False,
    reset_settings: bool = False,
) -> dict:
    """The fresh start: deletes all documents, collections, vectors and original
    files, chat history, agent traces, evaluation data, glossary, watched folders,
    intake batches, finished jobs and the (managed) business database. Keeps the
    audit log, the password and backups, and the RAG profiles unless
    `reset_settings`: then every version goes and a fresh "default" v1 is made
    from the defaults in .env."""
    counts = purge_preview(db, settings)
    chroma_names = list(db.execute(select(Collection.chroma_collection)).scalars())

    # Children before parents: foreign keys are enforced.
    db.execute(delete(MessageSource))
    db.execute(delete(Feedback))
    db.execute(delete(Message))
    db.execute(delete(AgentTraceRecord))
    db.execute(delete(ChatSession))
    db.execute(delete(EvalResult))
    db.execute(delete(EvalRun))
    db.execute(delete(EvalCase))
    db.execute(delete(EvalSet))
    fts.clear(db)
    db.execute(delete(Chunk))
    db.execute(delete(DocumentVersion))
    db.execute(delete(Document))
    db.execute(delete(GlossaryTerm))
    db.execute(delete(WatchedFolder))
    db.execute(delete(Collection))
    if reset_settings:
        # Messages and eval runs, the only rows that point at a profile, are gone.
        db.execute(delete(RagProfile))
    keep = keep_job_ids or set()
    db.execute(
        delete(IngestJob).where(
            IngestJob.status.notin_(ACTIVE_JOB_STATUSES), IngestJob.id.notin_(keep)
        )
    )
    managed = business_db.is_managed(settings)
    # The backup zip holds app.db, chroma and files, not the business database: when
    # a backup was asked for, the database is moved next to the backups instead.
    keep_dir = (
        settings.backups_dir / f"business-before-purge-{utcnow().strftime('%Y%m%d-%H%M%S')}"
        if backed_up
        else None
    )
    business_note = ""
    if managed and counts["business_db"] != "none":
        business_note = (
            f"; business DB moved to backups/{keep_dir.name}"
            if keep_dir
            else "; business DB removed"
        )
    service.record_audit(
        db,
        "purge_all",
        "system",
        None,
        json.dumps(
            {
                k: v
                for k, v in counts.items()
                if not k.startswith("business_db") and (reset_settings or k != "rag_profiles")
            }
        )
        + business_note
        + ("; settings reset to the defaults" if reset_settings else ""),
    )
    db.commit()

    if reset_settings:
        # Its own commit, so after the purge's. Were it to fail, the default profile
        # is still made from .env on first use (profiles.get_active_profile).
        _best_effort(
            "create the default profile",
            lambda: profiles.create_profile_version(
                db, settings, audit_note="reset by purge everything"
            ),
        )

    # Files go only after the rows are committed (a rolled-back purge loses nothing).
    business_removed: list[str] = []
    if managed:
        business_removed = business_db.remove_all(settings, keep_in=keep_dir)
    for name in chroma_names:
        _best_effort(f"drop vectors {name}", vector_store.delete_collection, name)
    files_removed = _empty_folder(settings.files_dir)
    _empty_folder(settings.uploads_dir)  # staged uploads and intake batches
    return {
        **counts,
        "files_removed": files_removed,
        "business_db_removed": business_removed,
        "business_db_moved_to": str(keep_dir) if keep_dir and business_removed else None,
        "business_db_kept": not managed and counts["business_db"] != "none",
        "settings_reset": reset_settings,
    }


# ---------------------------------------------------------------------- helpers


def _empty_folder(folder: Path) -> int:
    """Deletes what is inside `folder`, keeping the folder. Returns the entry count."""
    if not folder.is_dir():
        return 0
    removed = 0
    for entry in folder.iterdir():
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)
        removed += 1
    return removed


def _unfile_intake_batches(settings: Settings, collection_ids: list[int]) -> int:
    """Takes a deleted shelf out of pending intake batches: files suggested for it
    get no shelf (the user picks another), and it leaves the alternatives, the
    near-duplicate hints and the suggestions. Other files stay as they were.
    Returns how many batches changed."""
    refs = {f"existing:{i}" for i in collection_ids}
    root = settings.uploads_dir / "intake"
    if not root.is_dir():
        return 0
    changed = 0
    for folder in root.iterdir():
        manifest = folder / "manifest.json"
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        touched = False
        for item in data.get("files", []):
            similar = item.get("similar_to") or {}
            if similar.get("shelf_id") in collection_ids:
                item["similar_to"] = None
                touched = True
            if item.get("shelf") in refs:
                item["shelf"] = None
                item["confidence"] = "low"
                item["reason"] = "Its suggested shelf was deleted: pick another"
                touched = True
            alternatives = [a for a in item.get("alternatives", []) if a not in refs]
            if alternatives != item.get("alternatives", []):
                item["alternatives"] = alternatives
                touched = True
        shelves = [s for s in data.get("shelves", []) if s.get("ref") not in refs]
        if shelves != data.get("shelves", []):
            data["shelves"] = shelves
            touched = True
        if touched:
            manifest.write_text(
                json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
            )
            changed += 1
    return changed


def _best_effort(what: str, fn, *args, default=None):
    try:
        return fn(*args)
    except Exception:
        log.exception("wipe cleanup failed: %s", what)
        return default
