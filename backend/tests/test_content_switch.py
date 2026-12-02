"""Switching between your own content and the demo from the dashboard (decision 0046).

Documents: loading the demo with `replace_documents` moves yours to the trash and
stops watching folders; reloading the demo brings trashed demo files back.
Business database: none, the demo one, or a SQLite upload of yours; a database of
yours is kept as a .bak file when another takes its place.
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import AuditLog, Document
from app.main import create_app
from app.versioning import demo


@pytest.fixture
def demo_root(tmp_path, monkeypatch):
    root = tmp_path / "demo"
    (root / "hr").mkdir(parents=True)
    (root / "hr" / "vacation.txt").write_text("Sixteen vacation days in year three.")
    (root / "hr" / "holidays.txt").write_text("The workshop closes from December 24 to January 1.")
    monkeypatch.setattr(demo, "DEMO_DIR", root)
    return root


@pytest.fixture
def client(runtime):
    app = create_app(runtime, start_worker=False)
    with TestClient(app) as test_client:
        test_client.drain = app.state.worker.run_until_idle
        yield test_client


def upload_doc(client, name="notes.txt", text="My own notes about the shop."):
    response = client.post("/api/documents", files={"files": (name, text.encode(), "text/plain")})
    assert response.status_code == 202, response.text
    client.drain()


def live_documents(runtime) -> dict[str, bool]:
    """Every document's name -> whether it's live (not in the trash)."""
    with runtime.session_factory() as db:
        docs = db.execute(select(Document)).scalars().all()
        return {d.filename: d.trashed_at is None for d in docs}


def actions(runtime) -> list[str]:
    with runtime.session_factory() as db:
        return db.execute(select(AuditLog.action)).scalars().all()


def sqlite_bytes(tmp_path, name="shop.db", script="CREATE TABLE bikes (id INTEGER, model TEXT);"):
    path = tmp_path / name
    cx = sqlite3.connect(path)
    cx.executescript(script)
    cx.commit()
    cx.close()
    return path.read_bytes()


def upload_db(client, content: bytes, name="shop.db"):
    return client.post(
        "/api/business-db/upload", files={"file": (name, content, "application/octet-stream")}
    )


# ------------------------------------------------------------------ documents


def test_status_counts_your_own_documents(client, demo_root, tmp_path):
    upload_doc(client)
    body = client.get("/api/demo").json()
    assert (body["documents"], body["own_documents"], body["watched_folders"]) == (1, 1, 0)


def test_loading_the_demo_without_replacing_keeps_your_documents(client, demo_root, runtime):
    upload_doc(client)
    assert client.post("/api/demo/seed").status_code == 202
    client.drain()
    assert all(live_documents(runtime).values())
    assert len(live_documents(runtime)) == 3


def test_replacing_trashes_your_documents_and_stops_watching_folders(
    client, demo_root, runtime, tmp_path
):
    upload_doc(client)
    runtime.settings.watch_roots = str(tmp_path)  # CI's tmp is outside the home folder
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    shelf = client.get("/api/collections").json()[0]["id"]
    added = client.post("/api/watched-folders", json={"path": str(inbox), "collection_id": shelf})
    assert added.status_code == 201, added.text
    assert client.get("/api/demo").json()["watched_folders"] == 1

    response = client.post("/api/demo/seed", json={"replace_documents": True})
    assert response.status_code == 202, response.text
    client.drain()

    assert live_documents(runtime) == {
        "notes.txt": False,  # in the trash, restorable
        "vacation.txt": True,
        "holidays.txt": True,
    }
    assert client.get("/api/watched-folders").json()["folders"] == []
    body = client.get("/api/demo").json()
    assert (body["own_documents"], body["watched_folders"]) == (0, 0)
    assert {"delete", "watch_remove", "demo_seed"} <= set(actions(runtime))

    trashed = client.get("/api/documents", params={"trashed": True}).json()
    [notes] = [d for d in trashed if d["filename"] == "notes.txt"]
    assert client.post(f"/api/documents/{notes['id']}/restore").status_code < 300
    assert live_documents(runtime)["notes.txt"] is True


def test_loading_the_demo_again_restores_trashed_demo_files(client, demo_root, runtime):
    client.post("/api/demo/seed")
    client.drain()
    with runtime.session_factory() as db:
        ids = [d.id for d in db.execute(select(Document)).scalars()]
    for document_id in ids:
        assert client.delete(f"/api/documents/{document_id}").status_code == 204
    assert client.get("/api/demo").json()["documents"] == 0

    client.post("/api/demo/seed")
    client.drain()
    body = client.get("/api/demo").json()
    assert body["documents"] == 2
    assert body["job"]["result"]["restored"] == 2


# ------------------------------------------------------------ business database


def test_no_database_yet(client):
    body = client.get("/api/business-db").json()
    assert body["kind"] == "none" and body["managed"] is True and body["backups"] == []


def test_load_the_demo_database(client, runtime):
    body = client.post("/api/business-db/demo").json()
    assert body["kind"] == "demo" and body["tables"] >= 7
    assert runtime.settings.business_db_file.is_file()
    assert "business_db_seed" in actions(runtime)


def test_upload_your_own_database_over_the_demo(client, runtime, tmp_path):
    client.post("/api/business-db/demo")
    response = upload_db(client, sqlite_bytes(tmp_path))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "own" and body["tables"] == 1 and body["source_name"] == "shop.db"
    assert body["backups"] == []  # the demo one is rebuilt on demand, not kept
    assert "business_db_upload" in actions(runtime)


def test_your_database_is_kept_when_the_demo_replaces_it(client, runtime, tmp_path):
    upload_db(client, sqlite_bytes(tmp_path))
    body = client.post("/api/business-db/demo").json()
    assert body["kind"] == "demo"
    [backup] = body["backups"]
    assert backup.endswith(".shop.bak") and body["source_name"] is None
    kept = runtime.settings.business_db_file.with_name(backup)
    with sqlite3.connect(kept) as cx:
        assert cx.execute("SELECT name FROM sqlite_master").fetchone()[0] == "bikes"
    assert "business_db_backup" in actions(runtime)


def test_your_database_is_kept_when_another_upload_replaces_it(client, tmp_path):
    upload_db(client, sqlite_bytes(tmp_path, "a.db"))
    body = upload_db(client, sqlite_bytes(tmp_path, "b.db", "CREATE TABLE x (y);")).json()
    assert body["kind"] == "own" and len(body["backups"]) == 1


@pytest.mark.parametrize(
    ("name", "content", "status", "says"),
    [
        ("shop.db", b"just some text, not a database at all", 422, "not a SQLite database"),
        ("shop.db", b"SQLite format 3\x00" + b"\x00" * 200, 422, "shop.db"),
        ("shop.csv", b"a,b\n1,2\n", 422, "isn't a SQLite database file"),
        ("shop.db", b"", 422, "empty"),
    ],
)
def test_a_file_that_cant_be_used_is_refused(client, runtime, name, content, status, says):
    response = upload_db(client, content, name)
    assert response.status_code == status, response.text
    assert says in response.text
    assert client.get("/api/business-db").json()["kind"] == "none"
    assert not list(runtime.settings.uploads_dir.iterdir())  # staging cleaned up


def test_a_database_with_no_tables_is_refused(client, tmp_path):
    response = upload_db(client, sqlite_bytes(tmp_path, script="PRAGMA user_version = 1;"))
    # An empty SQLite file has no header page at all; a VACUUMed one is just as empty.
    assert response.status_code == 422


def test_a_database_too_large_is_refused(client, runtime, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.settings, "business_db_max_mb", 1)
    big = sqlite_bytes(
        tmp_path,
        script="CREATE TABLE t (x); WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1"
        " FROM n WHERE i < 3000) INSERT INTO t SELECT randomblob(500) FROM n;",
    )
    assert len(big) > 1024 * 1024
    assert upload_db(client, big).status_code == 413


def test_hands_off_when_business_db_path_is_set(client, runtime, tmp_path, monkeypatch):
    original = sqlite_bytes(tmp_path, "operators-source.db")
    mine = tmp_path / "operators.db"
    mine.write_bytes(original)
    monkeypatch.setattr(runtime.settings, "business_db_path", mine)
    body = client.get("/api/business-db").json()
    assert body["managed"] is False and body["kind"] == "own" and body["path"] == str(mine)
    assert client.post("/api/business-db/demo").status_code == 409
    assert upload_db(client, sqlite_bytes(tmp_path, "b.db")).status_code == 409
    assert mine.read_bytes() == original


def test_luna_reads_the_uploaded_database(client, runtime, tmp_path):
    from app.agent.registry import ToolContext
    from app.agent.tools import build_registry

    upload_db(
        client,
        sqlite_bytes(
            tmp_path,
            script="CREATE TABLE bikes (model TEXT); INSERT INTO bikes VALUES ('Trail'), ('City');",
        ),
    )
    registry = build_registry(settings=runtime.settings)
    assert "sql_select" in registry.names and "check_inventory" not in registry.names
    result = registry.execute(
        "sql_select", {"query": "SELECT COUNT(*) FROM bikes"}, ToolContext(runtime.settings)
    )
    assert result.ok and result.content["rows"] == [[2]]
