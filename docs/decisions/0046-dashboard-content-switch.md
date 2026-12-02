# 0046: Switch between your own content and the demo from the dashboard

**Status:** accepted (2026-12-02)

## Context

The dashboard offered "Load the demo company" only while the library was empty. Someone
who started with a document of their own (by upload or a watched folder) could no longer
reach the demo. The business database had no UI at all: a database of your own
(decision 0045) needed `BUSINESS_DB_PATH` in `.env` and a restart.

## Decision

The two kinds of content get separate cards, so they can be mixed (your documents with the
demo database, for example). Nothing is removed for good.

**Documents.** With documents of your own, a smaller card offers "Load the demo documents
instead". A confirmation says what moves. `POST /demo/seed` with
`{"replace_documents": true}` then does two things before the job is queued:
- Every live document not tagged `demo` goes to the trash (`service.trash_documents`, one
  transaction, an audit row each). It stays restorable for 30 days.
- Every watched folder is removed. Its files and documents stay, but new files dropped
  there no longer mix back in.

Loading the demo again now **restores** demo documents found in the trash. Before, they
were skipped as duplicates by hash and stayed trashed.

**Business database.** `versioning/business_db.py` is the service-layer side; the agent's
tools still only open the file read-only (invariant 9). The card shows one of three states,
none, demo or your own:
- **Load the demo database** (`POST /business-db/demo`).
- **Upload my database** (`POST /business-db/upload`). The upload must be a `.db`,
  `.sqlite` or `.sqlite3` file, at most `BUSINESS_DB_MAX_MB` (500). It must have the SQLite
  header, pass `PRAGMA quick_check` and have at least one table. It is copied next to the
  target and renamed into place, so a running question never reads half a file.
- A database of yours that gets replaced is renamed to `hilda_luna.<timestamp>.<its name>.bak`
  and listed on the card. The demo database is not kept, since it is rebuilt the same every
  time. The uploaded file's name is kept in `hilda_luna.db.source` to show on the card.
- With `BUSINESS_DB_PATH` set, the file belongs to the operator: the card only shows it, and
  both writes are a 409.

The documents job still creates the demo database when there is none (decision 0041), so the
first-run button loads the whole demo company as before. It never replaces a database.

## Not done

- Restoring a `.bak` takes a rename by hand; the card says how.
- Business databases aren't part of backups (`db/backup.py`). That was already true for the
  demo database, which can be rebuilt. An uploaded database's original stays wherever it came from.

## Update (2026-12-02): upload hidden

The dashboard no longer shows *Upload my database* or the list of `.bak` files.
`OWN_DB_UPLOAD = false` in `frontend/src/pages/Dashboard.tsx` hides them. With only
`sql_select` and no evaluation (decision 0045), a database of your own works noticeably
worse on a small local model than the demo does, so the dashboard offers only the demo.
`POST /business-db/upload` and `BUSINESS_DB_PATH` are unchanged. Setting the flag to
`true` brings the button back.
