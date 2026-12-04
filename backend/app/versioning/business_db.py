"""The business database Luna's SQL tools read: the demo one or your own (decision 0046).

This is the service layer's side of it (invariant 1): the dashboard loads the demo
database or installs a SQLite file someone uploaded. The agent's tools only ever
open the file read-only (`agent/business_db.py`) and never import this module
(invariant 9).

Nothing is lost by switching: a database of your own is renamed to a `.bak` file
next to it before another one takes its place. The demo database isn't kept, since
`seed_business_db` builds the same one every time.

When `BUSINESS_DB_PATH` is set, the file is the operator's: the dashboard shows it
and changes nothing.
"""

import datetime as dt
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

from sqlalchemy.orm import Session

from app.agent.business_db import open_business_db
from app.agent.tools.business import business_schema
from app.core.config import Settings
from app.ingest.uploads import EmptyUploadError, UploadTooLargeError, safe_filename
from app.versioning import service

SQLITE_HEADER = b"SQLite format 3\x00"
UPLOAD_SUFFIXES = (".db", ".sqlite", ".sqlite3")

Kind = Literal["none", "demo", "own"]


class InvalidBusinessDbError(ValueError):
    """An uploaded file that can't be Luna's business database (a 422)."""


@dataclass(frozen=True)
class BusinessDbStatus:
    kind: Kind
    managed: bool  # False when BUSINESS_DB_PATH names the file: hands off
    path: str
    size: int = 0  # bytes
    modified: dt.datetime | None = None
    tables: int = 0
    backups: tuple[str, ...] = ()  # .bak files next to it, newest first
    source_name: str | None = None  # what an uploaded database was called


def is_managed(settings: Settings) -> bool:
    return settings.business_db_path is None


def get_status(settings: Settings) -> BusinessDbStatus:
    path = settings.business_db_file
    managed = is_managed(settings)
    backups = tuple(p.name for p in _backups(path))
    try:
        schema = business_schema(path)
    except sqlite3.DatabaseError:
        schema = None  # not a database: as good as none
    if schema is None:
        return BusinessDbStatus(kind="none", managed=managed, path=str(path), backups=backups)
    stat = path.stat()
    source = _source_file(path)
    return BusinessDbStatus(
        kind="demo" if schema.demo else "own",
        source_name=source.read_text(encoding="utf-8").strip()
        if not schema.demo and source.is_file()
        else None,
        managed=managed,
        path=str(path),
        size=stat.st_size,
        modified=dt.datetime.fromtimestamp(stat.st_mtime, tz=dt.UTC),
        tables=_count_tables(path),
        backups=backups,
    )


def load_demo(db: Session, settings: Settings) -> BusinessDbStatus:
    """Makes the demo database Luna's, keeping a database of your own as a backup."""
    _require_managed(settings)
    from app.agent.business_seed import seed_business_db

    path = settings.business_db_file
    kept = _keep_own(db, path)
    _source_file(path).unlink(missing_ok=True)
    seed_business_db(path)
    service.audit_event(
        db, "business_db_seed", "business_db", None, path.name + (f" (kept {kept})" if kept else "")
    )
    return get_status(settings)


def install_own(
    db: Session, settings: Settings, stream: BinaryIO, filename: str
) -> BusinessDbStatus:
    """Makes an uploaded SQLite file Luna's business database. The file is checked
    first; the database it replaces is kept as a backup if it was your own."""
    _require_managed(settings)
    name = safe_filename(filename)
    if not name.lower().endswith(UPLOAD_SUFFIXES):
        raise InvalidBusinessDbError(
            f"{name!r} isn't a SQLite database file ({', '.join(UPLOAD_SUFFIXES)})"
        )
    staging_dir = settings.uploads_dir / uuid.uuid4().hex
    staging_dir.mkdir(parents=True)
    try:
        staged = _stage(stream, staging_dir / name, settings.business_db_max_mb)
        _check(staged, name)
        path = settings.business_db_file
        path.parent.mkdir(parents=True, exist_ok=True)
        kept = _keep_own(db, path)
        # Same folder first, then a rename: a reader never sees half a file.
        incoming = path.with_name(path.name + ".incoming")
        shutil.copyfile(staged, incoming)
        incoming.replace(path)
        _source_file(path).write_text(name, encoding="utf-8")
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
    service.audit_event(
        db, "business_db_upload", "business_db", None, name + (f" (kept {kept})" if kept else "")
    )
    return get_status(settings)


def remove_all(settings: Settings, *, keep_in: Path | None = None) -> list[str]:
    """Purge everything (decision 0048): takes away the managed business database,
    the name it was uploaded under and its `.bak` copies. With `keep_in` they are
    moved there (backup zips don't hold them), otherwise deleted. Returns the file
    names. The caller audits; an operator's file (BUSINESS_DB_PATH) is never touched."""
    _require_managed(settings)
    path = settings.business_db_file
    removed = []
    for candidate in [path, _source_file(path), *_backups(path)]:
        if not candidate.is_file():
            continue
        if keep_in is not None:
            keep_in.mkdir(parents=True, exist_ok=True)
            shutil.move(str(candidate), keep_in / candidate.name)
        else:
            candidate.unlink()
        removed.append(candidate.name)
    return removed


# ---------------------------------------------------------------------- helpers


def _require_managed(settings: Settings) -> None:
    if not is_managed(settings):
        raise service.ConflictError(
            f"the business database is set by BUSINESS_DB_PATH ({settings.business_db_file}); "
            "change it there, or unset it to manage it here"
        )


def _source_file(path: Path) -> Path:
    """Holds the name an uploaded database had, since it's stored under Luna's."""
    return path.with_name(path.name + ".source")


def _backups(path: Path) -> list[Path]:
    if not path.parent.is_dir():
        return []
    found = path.parent.glob(f"{path.stem}.*.bak")
    return sorted(found, key=lambda p: p.name, reverse=True)


def _keep_own(db: Session, path: Path) -> str | None:
    """Renames a database of your own to `<stem>.<timestamp>.bak`; returns that name.
    The demo database (or a file that isn't a database) is simply replaced."""
    try:
        schema = business_schema(path)
    except sqlite3.DatabaseError:
        schema = None
    if schema is None or schema.demo:
        return None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    source = _source_file(path)
    if source.is_file():
        # The name it was uploaded under, so the backup says whose it was.
        stamp += "." + Path(source.read_text(encoding="utf-8").strip()).stem
        source.unlink()
    backup = path.with_name(f"{path.stem}.{stamp}.bak")
    n = 1
    while backup.exists():
        n += 1
        backup = path.with_name(f"{path.stem}.{stamp}-{n}.bak")
    path.replace(backup)
    service.record_audit(db, "business_db_backup", "business_db", None, backup.name)
    return backup.name


def _stage(stream: BinaryIO, target: Path, max_mb: int) -> Path:
    max_bytes = max_mb * 1024 * 1024
    written = 0
    with target.open("wb") as out:
        while chunk := stream.read(1024 * 1024):
            written += len(chunk)
            if written > max_bytes:
                raise UploadTooLargeError(
                    f"{target.name!r} exceeds {max_mb} MB (BUSINESS_DB_MAX_MB)"
                )
            out.write(chunk)
    if written == 0:
        raise EmptyUploadError(f"{target.name!r} is empty")
    return target


def _check(path: Path, name: str) -> None:
    """A readable SQLite file with at least one table, or an error that says why."""
    with path.open("rb") as f:
        if f.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
            raise InvalidBusinessDbError(f"{name!r} is not a SQLite database")
    try:
        # A plain read-only connection: the agent's one refuses PRAGMA.
        cx = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            result = cx.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            cx.close()
        if result != "ok":
            raise InvalidBusinessDbError(f"{name!r} is damaged: {result}")
        if _count_tables(path) == 0:
            raise InvalidBusinessDbError(f"{name!r} has no tables for Luna to read")
    except sqlite3.DatabaseError as exc:
        raise InvalidBusinessDbError(f"{name!r} can't be read as a database: {exc}") from exc


def _count_tables(path: Path) -> int:
    cx = open_business_db(path)
    try:
        return cx.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
    finally:
        cx.close()
