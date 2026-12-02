"""Luna's business database from the dashboard: the demo one or your own (decision 0046)."""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, File, UploadFile

from app.api.deps import DbDep, RuntimeDep
from app.api.schemas import BusinessDbOut
from app.versioning import business_db

router = APIRouter(prefix="/business-db", tags=["business database"])


def _out(status: business_db.BusinessDbStatus) -> BusinessDbOut:
    return BusinessDbOut(**{**asdict(status), "backups": list(status.backups)})


@router.get("", response_model=BusinessDbOut)
def get_business_db(runtime: RuntimeDep):
    """Which database Luna's SQL tools read: none yet, the demo one, or your own."""
    return _out(business_db.get_status(runtime.settings))


@router.post("/demo", response_model=BusinessDbOut)
def load_demo_business_db(db: DbDep, runtime: RuntimeDep):
    """Builds the demo database (stock, sales, purchases). A database of your own
    is kept next to it as a .bak file. A 409 when BUSINESS_DB_PATH is set."""
    return _out(business_db.load_demo(db, runtime.settings))


@router.post("/upload", response_model=BusinessDbOut)
def upload_business_db(
    db: DbDep,
    runtime: RuntimeDep,
    file: Annotated[UploadFile, File(description="A SQLite file (.db, .sqlite, .sqlite3)")],
):
    """Makes a SQLite file of yours Luna's business database, read-only. It is
    checked first (a 422 says why it can't be used). The database it replaces is
    kept as a .bak file if it was yours. A 409 when BUSINESS_DB_PATH is set."""
    return _out(business_db.install_own(db, runtime.settings, file.file, file.filename or ""))
