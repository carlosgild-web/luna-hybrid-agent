"""Loads the fictional Hilda & Luna Beadworks corpus (decision 0010).

Each subfolder of `demo/hilda-luna/` becomes a shelf of the same name and
each file is ingested through the normal service, tagged with its folder.
Running it again is a no-op: files already stored are duplicates by hash.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import AuditLog, Document, IngestJob
from app.llm.base import EmbeddingClient
from app.retrieval.vector_store import VectorStore
from app.versioning import glossary, service, watched

DEMO_DIR = Path(__file__).resolve().parents[2] / "demo" / "hilda-luna"


@dataclass
class SeededFile:
    shelf: str
    path: Path
    status: str  # "ingested", "skipped_duplicate" or "restored" (it was in the trash)
    chunk_count: int = 0


def is_demo_document(document: Document) -> bool:
    return "demo" in (tag.strip().lower() for tag in document.tags.split(","))


def own_documents(db: Session) -> list[Document]:
    """The live documents that aren't the demo company's."""
    live = db.execute(select(Document).where(Document.trashed_at.is_(None))).scalars()
    return [d for d in live if not is_demo_document(d)]


def replace_with_demo(db: Session) -> tuple[int, int]:
    """Clears the way for the demo company alone (decision 0046): every document
    that isn't the demo's goes to the trash, restorable for 30 days, and every
    watched folder stops being watched (its documents stay where they are), so new
    files don't mix back in. Returns (documents trashed, folders removed)."""
    trashed = service.trash_documents(
        db, [d.id for d in own_documents(db)], reason="replaced by the demo company"
    )
    folders = watched.list_folders(db)
    for folder in folders:
        watched.remove_folder(db, folder.id)
    return trashed, len(folders)


def seed_demo(
    db: Session,
    *,
    settings: Settings,
    embedding_client_for: Callable[[str], EmbeddingClient],
    vector_store: VectorStore,
    root: Path = DEMO_DIR,
    progress: service.ProgressCallback | None = None,
) -> list[SeededFile]:
    """`progress`, if given, is called with the fraction done between files."""
    if not root.is_dir():
        raise service.NotFoundError(f"demo folder not found: {root}")

    folders = sorted(p for p in root.iterdir() if p.is_dir())
    total = sum(len(service.discover_files(folder)) for folder in folders) or 1
    results: list[SeededFile] = []
    for folder in folders:
        shelf = folder.name
        collection = service.get_active_collection(db, shelf) or service.create_collection(
            db,
            vector_store,
            name=shelf,
            embedding_model=settings.embedding_model,
            chunk_size_tokens=settings.chunk_size_tokens,
            chunk_overlap_pct=settings.chunk_overlap_pct,
        )
        embedding_client = embedding_client_for(collection.embedding_model)
        for path in service.discover_files(folder):
            result = service.ingest_document(
                db,
                collection=collection,
                source_path=path,
                settings=settings,
                embedding_client=embedding_client,
                vector_store=vector_store,
                tags=f"demo,{shelf}",
            )
            status = result.status
            if status == "skipped_duplicate" and _restore_if_trashed(db, result.document_id):
                status = "restored"
            results.append(SeededFile(shelf, path, status, result.chunk_count))
            if progress is not None:
                progress(len(results) / total)
    # The demo company's words (decision 0021), unless someone has a glossary already.
    if glossary.demo_glossary_available() and not glossary.list_terms(db):
        glossary.load_demo_glossary(db)
    return results


def _restore_if_trashed(db: Session, document_id: int) -> bool:
    """A demo file already stored is skipped as a duplicate, even when its document
    is in the trash, so a reload would bring nothing back. It is restored instead."""
    document = db.get(Document, document_id)
    if document is None or document.trashed_at is None:
        return False
    try:
        service.restore_document(db, document_id)
    except service.ConflictError:
        return False  # a newer file of that name is live: it stays
    return True


def ensure_business_db(db: Session, settings: Settings) -> bool:
    """Builds the demo company's business database when there is none, so one
    click on "Load the demo company" also gives Luna her sales and stock data
    (decision 0041). An existing database is never replaced: rebuilding it is
    `python -m app.cli seed-business-db`. Returns whether it was created."""
    path = settings.business_db_file
    if path.exists():
        return False
    from app.agent.business_seed import seed_business_db

    seed_business_db(path)
    service.audit_event(db, "business_db_seed", "business_db", None, path.name)
    return True


def demo_glossary_missing(db: Session) -> bool:
    """True when the demo company was loaded but its glossary never was: a
    library loaded before v0.9.0, which added the glossary (decision 0021).
    The vacation→PTO kind of question then answers "not found". Someone who
    removed glossary words on purpose isn't asked again."""
    if not glossary.demo_glossary_available() or glossary.list_terms(db):
        return False
    seeded = db.execute(
        select(IngestJob.id)
        .where(IngestJob.job_type == "seed_demo", IngestJob.status == "completed")
        .limit(1)
    ).first()
    if seeded is None:
        return False
    removed = db.execute(
        select(AuditLog.id).where(AuditLog.action == "glossary_delete").limit(1)
    ).first()
    return removed is None


def demo_available(root: Path | None = None) -> bool:
    return (root or DEMO_DIR).is_dir()
