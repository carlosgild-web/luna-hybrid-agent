"""Deleting a collection is permanent and takes every document, version, vector,
original file and older generation with it (decision 0048)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import backup
from app.db.models import (
    ChatSession,
    Chunk,
    Collection,
    Document,
    DocumentVersion,
    IngestJob,
    Message,
    MessageSource,
    WatchedFolder,
)
from app.main import create_app


@pytest.fixture
def client(runtime):
    app = create_app(runtime, start_worker=False)
    with TestClient(app) as test_client:
        test_client.drain = app.state.worker.run_until_idle
        test_client.drain()
        yield test_client


def _upload(client, filename: str, content: bytes, collection_id: int | None = None) -> int:
    data = {"collection_id": str(collection_id)} if collection_id else {}
    response = client.post(
        "/api/documents", files=[("files", (filename, content, "text/plain"))], data=data
    )
    assert response.status_code == 202, response.text
    client.drain()
    [doc] = [d for d in client.get("/api/documents").json() if d["filename"] == filename]
    return doc["id"]


def _shelf(client, name: str) -> int:
    response = client.post("/api/collections", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _count(runtime, model, *where) -> int:
    with runtime.session_factory() as db:
        return db.execute(select(func.count()).select_from(model).where(*where)).scalar_one()


@pytest.fixture
def shelves(client, runtime):
    """A 'papers' shelf (2 docs, 1 trashed, rebuilt once: 2 generations, a chat
    citing it, a watched folder) next to an untouched 'default' one."""
    keep_doc = _upload(client, "keep.txt", b"The kiln is fired on Mondays.")
    papers = _shelf(client, "papers")
    a = _upload(client, "a.txt", b"Glaze batches are logged by the hour.", papers)
    b = _upload(client, "b.txt", b"Clay is stored below fifteen degrees.", papers)
    assert client.delete(f"/api/documents/{b}").status_code == 204
    rebuild = client.post(f"/api/collections/{papers}/reindex", json={"chunk_size_tokens": 300})
    assert rebuild.json()["mode"] == "blue_green"
    client.drain()
    active = rebuild.json()["target_collection_id"]
    with runtime.session_factory() as db:
        session = ChatSession(title="glaze", collection_id=active)
        db.add(session)
        db.flush()
        message = Message(session_id=session.id, role="assistant", content="Hourly.")
        db.add(message)
        db.flush()
        chunk_id = (
            db.execute(
                select(Chunk.id).join(DocumentVersion).where(DocumentVersion.document_id == a)
            )
            .scalars()
            .first()
        )
        db.add(MessageSource(message_id=message.id, chunk_id=chunk_id, rank=1, score=0.9))
        db.add(WatchedFolder(path="/watch/papers", collection_id=papers))
        db.commit()
        files = [
            runtime.settings.files_dir / f"{v.sha256}{v.ext}"
            for v in db.execute(select(DocumentVersion)).scalars()
        ]
    assert all(f.is_file() for f in files)
    return {"papers": papers, "active": active, "keep_doc": keep_doc, "session": session.id}


def test_preview_lists_documents_trashed_too(client, shelves):
    preview = client.get(f"/api/collections/{shelves['active']}/delete-preview").json()
    assert preview["name"] == "papers" and preview["generations"] == 2
    assert [(d["filename"], d["trashed"]) for d in preview["documents"]] == [
        ("a.txt", False),
        ("b.txt", True),
    ]
    assert preview["watched_folders"] == ["/watch/papers"]
    assert preview["chat_sessions"] == 1


def test_delete_collection_removes_everything_of_it(client, runtime, shelves):
    with runtime.session_factory() as db:
        chroma = [
            c.chroma_collection
            for c in db.execute(select(Collection).where(Collection.name == "papers")).scalars()
        ]
    response = client.request(
        "DELETE",
        f"/api/collections/{shelves['active']}",
        json={"confirm": True, "backup": False},
    )
    assert response.status_code == 202, response.text
    assert response.json()["backup_job_id"] is None
    client.drain()

    assert _count(runtime, Collection, Collection.name == "papers") == 0
    assert _count(runtime, Document, Document.id != shelves["keep_doc"]) == 0
    assert _count(runtime, MessageSource) == 0
    assert _count(runtime, WatchedFolder) == 0
    with runtime.session_factory() as db:
        assert db.get(ChatSession, shelves["session"]).collection_id is None
        assert db.get(Document, shelves["keep_doc"]) is not None
        [version] = db.execute(select(DocumentVersion)).scalars().all()
        kept_file = runtime.settings.files_dir / f"{version.sha256}{version.ext}"
    assert [p.name for p in runtime.settings.files_dir.iterdir()] == [kept_file.name]
    for name in chroma:
        assert name not in runtime.vector_store._collections
    [entry] = client.get("/api/audit", params={"action": "collection_delete"}).json()
    assert entry["detail"].startswith("papers: 2 document(s), 2 generation(s)")
    [job] = [j for j in client.get("/api/jobs").json() if j["job_type"] == "delete_collection"]
    assert job["status"] == "completed"


def test_delete_needs_the_confirmation_tick(client, shelves):
    url = f"/api/collections/{shelves['active']}"
    assert client.request("DELETE", url, json={"confirm": False}).status_code == 422
    assert client.request("DELETE", url, json={}).status_code == 422
    assert (
        client.request("DELETE", "/api/collections/999", json={"confirm": True}).status_code == 404
    )


def test_delete_refused_while_a_job_runs(client, runtime, shelves):
    with runtime.session_factory() as db:
        db.add(IngestJob(job_type="reindex_collection", status="running"))
        db.commit()
    response = client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True}
    )
    assert response.status_code == 409


def test_backup_runs_first(client, runtime, shelves):
    response = client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True}
    )
    backup_job_id = response.json()["backup_job_id"]
    assert backup_job_id is not None
    client.drain()
    jobs = {j["id"]: j for j in client.get("/api/jobs").json()}
    assert jobs[backup_job_id]["status"] == "completed"
    assert backup.list_backups(runtime.settings), "a zip was written"
    assert _count(runtime, Collection, Collection.name == "papers") == 0


def test_failed_backup_deletes_nothing(client, runtime, shelves, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(backup, "create_backup", broken)
    response = client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True}
    )
    client.drain()
    job = next(j for j in client.get("/api/jobs").json() if j["id"] == response.json()["job_id"])
    assert job["status"] == "failed" and "backup" in job["error"]
    assert _count(runtime, Collection, Collection.name == "papers") == 2


def test_a_failed_wipe_is_not_retried_from_the_queue(client, runtime, shelves, monkeypatch):
    monkeypatch.setattr(backup, "create_backup", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    response = client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True}
    )
    client.drain()
    retry = client.post(f"/api/jobs/{response.json()['job_id']}/retry")
    assert retry.status_code == 409
    assert "dialog" in retry.json()["detail"]


def test_a_job_queued_meanwhile_stops_the_wipe(client, runtime, shelves):
    response = client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True}
    )
    with runtime.session_factory() as db:  # e.g. an upload while the backup runs
        db.add(IngestJob(job_type="reindex_collection", payload="{}", status="pending"))
        db.commit()
    from app.jobs import queue

    worker = client.app.state.worker
    worker.run_once()  # the backup
    worker.run_once()  # the wipe: refused
    with runtime.session_factory() as db:
        job = queue.get_job(db, response.json()["job_id"])
        assert job.status == "failed" and "queued meanwhile" in job.error
    assert _count(runtime, Collection, Collection.name == "papers") == 2


def test_a_deleted_shelf_leaves_intake_batches_unfiled(client, runtime, shelves):
    import json

    ref = f"existing:{shelves['active']}"
    other = "existing:999"
    batch = runtime.settings.uploads_dir / "intake" / "b1"
    batch.mkdir(parents=True)
    manifest = {
        "created_at": "2026-12-03T00:00:00+00:00",
        "files": [
            {"key": "f0", "shelf": ref, "alternatives": [other], "similar_to": None},
            {
                "key": "f1",
                "shelf": other,
                "alternatives": [ref],
                "similar_to": {"shelf_id": shelves["papers"]},
            },
        ],
        "shelves": [{"ref": ref}, {"ref": other}],
    }
    (batch / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True, "backup": False}
    )
    client.drain()

    data = json.loads((batch / "manifest.json").read_text(encoding="utf-8"))
    f0, f1 = data["files"]
    assert f0["shelf"] is None and f0["alternatives"] == [other]
    assert f1["shelf"] == other and f1["alternatives"] == [] and f1["similar_to"] is None
    assert data["shelves"] == [{"ref": other}]


def test_a_reused_name_starts_with_no_old_vectors(client, runtime, shelves):
    client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True, "backup": False}
    )
    client.drain()
    # As if dropping the vectors had failed after the delete was committed.
    runtime.vector_store.get_or_create_collection("papers__g1", {"embedding_model": "x"})
    runtime.vector_store.upsert("papers__g1", ["1:1"], [[0.1] * 8], [{}], ["stale"])

    created = client.post("/api/collections", json={"name": "papers"}).json()
    assert created["chroma_collection"] == "papers__g1"
    assert runtime.vector_store.count("papers__g1") == 0


def test_an_open_original_does_not_fail_the_delete(client, runtime, shelves, monkeypatch):
    from pathlib import Path

    real_unlink = Path.unlink

    def locked(self, *args, **kwargs):
        if self.parent == runtime.settings.files_dir:
            raise PermissionError("in use")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", locked)
    response = client.request(
        "DELETE", f"/api/collections/{shelves['active']}", json={"confirm": True, "backup": False}
    )
    client.drain()
    job = next(j for j in client.get("/api/jobs").json() if j["id"] == response.json()["job_id"])
    assert job["status"] == "completed"
    assert _count(runtime, Collection, Collection.name == "papers") == 0
