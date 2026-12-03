"""Permanent deletes beyond one document (decision 0048): delete a whole collection,
or purge everything for a fresh start.

Both are an exception to the trash rule (invariant 3), asked for on purpose: the
dialog lists what goes, needs an "I have read the warnings" tick, and offers a
backup first. Both run in the job worker and are audited (invariant 7). The audit
log, RAG profiles, settings, backups and the model caches always survive.
"""

import json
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
    WatchedFolder,
)
from app.retrieval.vector_store import VectorStore
from app.versioning import business_db, service
from app.versioning.service import ConflictError, ProgressCallback

ACTIVE_JOB_STATUSES = ("pending", "running")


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
        files += service._purge(db, vector_store, document, f"collection {name!r} deleted")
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
    for chroma_name in chroma_names:
        vector_store.delete_collection(chroma_name)
    removed_files = service.remove_files(settings, files)
    batches = _drop_intake_batches(settings, {f"existing:{i}" for i in ids})
    return {
        "name": name,
        "documents": len(documents),
        "generations": len(generations),
        "watched_folders": folders,
        "files_removed": removed_files,
        "intake_batches_removed": batches,
    }


def purge_everything(
    db: Session,
    vector_store: VectorStore,
    settings: Settings,
    *,
    keep_job_ids: set[int] | None = None,
) -> dict:
    """The fresh start: deletes all documents, collections, vectors and original
    files, chat history, agent traces, evaluation data, glossary, watched folders,
    intake batches, finished jobs and the (managed) business database. Keeps the
    audit log, RAG profiles, settings, the password and backups."""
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
    keep = keep_job_ids or set()
    db.execute(
        delete(IngestJob).where(
            IngestJob.status.notin_(ACTIVE_JOB_STATUSES), IngestJob.id.notin_(keep)
        )
    )
    business_removed: list[str] = []
    if business_db.is_managed(settings):
        business_removed = business_db.remove_all(settings)
    service.record_audit(
        db,
        "purge_all",
        "system",
        None,
        json.dumps({k: v for k, v in counts.items() if not k.startswith("business_db")})
        + (f"; business DB removed: {', '.join(business_removed)}" if business_removed else ""),
    )
    db.commit()

    for name in chroma_names:
        vector_store.delete_collection(name)
    files_removed = _empty_folder(settings.files_dir)
    _empty_folder(settings.uploads_dir)  # staged uploads and intake batches
    return {
        **counts,
        "files_removed": files_removed,
        "business_db_removed": business_removed,
        "business_db_kept": not business_db.is_managed(settings)
        and counts["business_db"] != "none",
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


def _drop_intake_batches(settings: Settings, shelves: set[str]) -> int:
    """Cancels intake batches that would file something into a deleted collection."""
    root = settings.uploads_dir / "intake"
    if not root.is_dir():
        return 0
    removed = 0
    for folder in root.iterdir():
        manifest = folder / "manifest.json"
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if any(f.get("shelf") in shelves for f in data.get("files", [])):
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
    return removed
