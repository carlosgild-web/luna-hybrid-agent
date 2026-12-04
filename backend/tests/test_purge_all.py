"""Purge everything: the fresh start from the dashboard (decision 0048). It keeps
the audit log, RAG profiles, backups and an operator's business database."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.agent.business_seed import seed_business_db
from app.db import fts
from app.db.models import (
    AuditLog,
    ChatSession,
    Chunk,
    Collection,
    Document,
    EvalSet,
    GlossaryTerm,
    Message,
    RagProfile,
    WatchedFolder,
)
from app.main import create_app


def _client(runtime):
    app = create_app(runtime, start_worker=False)
    client = TestClient(app)
    client.__enter__()
    client.drain = app.state.worker.run_until_idle
    client.drain()
    return client


@pytest.fixture
def client(runtime):
    test_client = _client(runtime)
    yield test_client
    test_client.__exit__(None, None, None)


def _count(runtime, model) -> int:
    with runtime.session_factory() as db:
        return db.execute(select(func.count()).select_from(model)).scalar_one()


@pytest.fixture
def filled(client, runtime):
    response = client.post(
        "/api/documents",
        files=[("files", ("kiln.txt", b"The kiln is fired on Mondays.", "text/plain"))],
    )
    assert response.status_code == 202
    client.post("/api/collections", json={"name": "papers"})
    client.drain()
    seed_business_db(runtime.settings.business_db_file)
    with runtime.session_factory() as db:
        session = ChatSession(title="kiln")
        db.add(session)
        db.flush()
        db.add(Message(session_id=session.id, role="user", content="When?"))
        db.add(EvalSet(name="smoke"))
        db.add(GlossaryTerm(term="kiln", means="oven"))
        db.add(
            WatchedFolder(
                path="/watch", collection_id=db.execute(select(Collection.id)).scalars().first()
            )
        )
        db.commit()
    (runtime.settings.uploads_dir / "stray").mkdir()


def test_preview_counts(client, filled):
    preview = client.get("/api/purge/preview").json()
    assert preview["documents"] == 1 and preview["collections"] == 2
    assert preview["chat_sessions"] == 1 and preview["eval_sets"] == 1
    assert preview["glossary_terms"] == 1 and preview["watched_folders"] == 1
    assert preview["business_db"] == "demo" and preview["business_db_managed"] is True
    assert preview["rag_profiles"] == 0, "the default profile is made on first use"


def test_purge_everything(client, runtime, filled):
    profiles = _count(runtime, RagProfile)
    response = client.post("/api/purge", json={"confirm": True, "backup": True})
    assert response.status_code == 202, response.text
    client.drain()

    for model in (
        Document,
        Chunk,
        Collection,
        ChatSession,
        Message,
        EvalSet,
        GlossaryTerm,
        WatchedFolder,
    ):
        assert _count(runtime, model) == 0, model.__name__
    assert _count(runtime, RagProfile) == profiles, "settings survive"
    assert runtime.vector_store._collections == {}
    assert list(runtime.settings.files_dir.iterdir()) == []
    assert list(runtime.settings.uploads_dir.iterdir()) == []
    assert not runtime.settings.business_db_file.exists()
    [kept] = runtime.settings.backups_dir.glob("business-before-purge-*")
    assert (kept / runtime.settings.business_db_file.name).is_file(), (
        "backup zips don't hold the business DB, so it is moved aside"
    )
    assert list(runtime.settings.backups_dir.glob("*.zip")), "the backup made first is kept"
    with runtime.session_factory() as db:
        assert fts.search(db, "kiln Mondays", 5) == []
        assert db.execute(select(AuditLog).where(AuditLog.action == "purge_all")).scalar_one()
        assert db.execute(select(AuditLog).where(AuditLog.action == "upload")).first(), (
            "the audit log is kept"
        )
    jobs = client.get("/api/jobs").json()
    assert {j["job_type"] for j in jobs} == {"backup", "purge_all"}
    assert all(j["status"] == "completed" for j in jobs)

    # A fresh start: the next upload brings the default shelf back.
    client.post("/api/documents", files=[("files", ("new.txt", b"Fresh start.", "text/plain"))])
    client.drain()
    [shelf] = client.get("/api/collections").json()
    assert shelf["name"] == "default" and shelf["document_count"] == 1


def test_operator_business_db_is_kept(runtime, tmp_path):
    external = tmp_path / "theirs.db"
    seed_business_db(external)
    runtime.settings.business_db_path = external
    client = _client(runtime)
    try:
        client.post("/api/purge", json={"confirm": True, "backup": False})
        client.drain()
        [job] = [j for j in client.get("/api/jobs").json() if j["job_type"] == "purge_all"]
        assert job["status"] == "completed"
        assert external.is_file()
    finally:
        client.__exit__(None, None, None)


def test_purge_needs_the_tick(client):
    assert client.post("/api/purge", json={"confirm": False}).status_code == 422
    assert client.post("/api/purge", json={}).status_code == 422


def test_without_backup_the_business_db_is_deleted(client, runtime, filled):
    client.post("/api/purge", json={"confirm": True, "backup": False})
    client.drain()
    assert not runtime.settings.business_db_file.exists()
    assert not list(runtime.settings.backups_dir.glob("business-before-purge-*"))


def _profiles(runtime) -> list[tuple[str, int, int]]:
    with runtime.session_factory() as db:
        rows = db.execute(select(RagProfile).order_by(RagProfile.id)).scalars()
        return [(p.name, p.version, p.retrieval_top_k) for p in rows]


def _change_settings(client) -> None:
    [profile] = client.get("/api/profiles").json()
    changed = client.post("/api/profiles", json={"name": profile["name"], "retrieval_top_k": 3})
    assert changed.status_code == 201, changed.text


def test_settings_are_kept_unless_reset(client, runtime, filled):
    _change_settings(client)
    before = _profiles(runtime)
    assert len(before) == 2

    client.post("/api/purge", json={"confirm": True, "backup": False})
    client.drain()
    assert _profiles(runtime) == before


def test_reset_settings_starts_from_the_defaults(client, runtime, filled):
    _change_settings(client)
    response = client.post(
        "/api/purge", json={"confirm": True, "backup": False, "reset_settings": True}
    )
    assert response.status_code == 202
    client.drain()

    assert _profiles(runtime) == [("default", 1, runtime.settings.retrieval_top_k)]
    [entry] = client.get("/api/audit", params={"action": "purge_all"}).json()
    assert "settings reset to the defaults" in entry["detail"]
    [created] = client.get("/api/audit", params={"action": "settings_change"}).json()[:1]
    assert "reset by purge everything" in created["detail"]
