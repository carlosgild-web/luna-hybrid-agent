# 0048: Delete a collection, or purge everything

**Status:** accepted (2026-12-03)

## Context

A collection could be created, rebuilt and hidden, but never removed. The only fresh start was
stopping the app and deleting `DATA_DIR` by hand. Invariant 3 says deletes go through the
30-day trash, and until now only single documents could be deleted for good, from the trash.

## Decision

Two permanent deletes, both an explicit exception to invariant 3:

1. **Delete collection** (Collections page). It removes the shelf with every blue/green
   generation of the same name, and every document on it, including trashed ones: versions,
   chunks, FTS rows, vectors (each Chroma collection is dropped) and the original files.
   Chats keep their messages but lose their citations into the shelf (`message_sources`), and
   their `collection_id` becomes empty. Watched folders feeding it are removed, and so are
   intake batches that would file into it.
2. **Purge everything** (Dashboard, Danger zone). It deletes all documents and collections,
   chat history, agent traces, feedback, evaluation data, glossary terms, watched folders,
   staged uploads and intake batches, and finished jobs. It also removes the business database
   with its `.bak` copies, but only when the app manages it: a `BUSINESS_DB_PATH` file is the
   operator's and is kept. The audit log, the password, backups and downloaded models survive. RAG
   profiles survive too, unless **Reset settings too** is ticked (off by default): then every
   profile version is deleted and a fresh `default` v1 is made from the values in `.env`. That
   is safe because messages and evaluation runs, the only rows that point at a profile, are
   purged in the same transaction. The next upload recreates the `default` shelf.

Guards:

- The dialog shows every warning and what will go (the document list, or the counts). Its
  button works only after "I have read all the warnings" is ticked. The API needs
  `confirm: true` (otherwise 422).
- **Backup first** is ticked by default. The route queues a `backup` job before the wipe job,
  and the worker runs jobs oldest-first. If that backup did not complete, the wipe fails at
  once without retrying, and nothing is deleted.
- Nothing is queued while another job is pending or running (409), so an ingest or a reindex
  cannot race the delete. The handler checks again when it runs: a job queued while the
  backup ran makes the wipe fail and delete nothing. A failed wipe is not retried from the
  queue; it is started again from its dialog, confirmed and backed up again.
- Backup zips hold `app.db`, `chroma` and `files`, not the business database. With the backup
  ticked, purge moves the business database and its `.bak` copies to
  `backups/business-before-purge-<time>/`; without it, they are deleted.
- Cleanup after the commit (dropping Chroma collections, original files, intake suggestions)
  is best effort and logged. A Chroma collection left behind is emptied when a new collection
  reuses its name.
- Both run as jobs (`delete_collection`, `purge_all`) through the service layer
  (`versioning/wipe.py`) and are audited (`collection_delete`, `purge_all`).

Purging a single document now also removes its original file from `files/`. A hash belongs to
one version only, so no other document shares the file. Before this, a purge left the file on
disk.

## Not done

- No undo other than restoring a backup with the app stopped.
- No collection rename and no moving documents between shelves.
