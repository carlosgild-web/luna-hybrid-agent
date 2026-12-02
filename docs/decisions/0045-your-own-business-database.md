# 0045: A business database of your own

**Status:** accepted (2026-12-02)

## Context

A user who cloned the repo asked how to test the SQL tools, both with the demo data and
with a database of their own. `BUSINESS_DB_PATH` could already point to any SQLite file,
but every tool assumed the demo company:

- `check_inventory`, `sales_report` and `supplier_purchases` query the demo's Spanish tables.
- `sql_select`'s description gives the demo schema (`SCHEMA_SUMMARY`), so the model writes
  queries for tables that don't exist.
- The system prompt introduces Hilda & Luna Beadworks, and `fx_rate`'s stored rate comes
  from the demo's `pedidos` table.
- `python -m app.cli seed-business-db` replaces whatever file `BUSINESS_DB_PATH` names. That
  includes a user's own database. So does the fake agent eval when the variable is set in
  the environment.

This goes beyond the finished PLAN_HYBRID.md, which only covers the demo database.

## Decision

1. **Detection.** A business database that has all seven demo tables is the demo one.
   Anything else is "your own". `business_schema()` (in `tools/business.py`) reads this from
   `sqlite_master` on the read-only connection. The result is cached until the file's mtime
   or size changes.
2. **Tools.** With your own database, the business tools are `sql_select` alone. Its
   description holds each table's and view's CREATE statement, plus the values of text
   columns that have at most 8 short values, so a WHERE clause can match them. It is capped
   at 8,000 characters. Tables past the cap are only named, with a hint to read their CREATE
   statement from `sqlite_master`. Looking for the values stops after 2 s in total.
   `fx_rate` is not offered: there is no stored rate to fall back on (invariant 10).
   `search_documents` and `make_chart` are unchanged.
3. **Prompt.** `BUSINESS_NAME` and `BUSINESS_DESCRIPTION` replace the demo company in the
   prompt's first line. The document rules lose the demo's subjects (stock, sales,
   purchases, SKUs). The rules on numbers and citations stay the same.
4. **Safety.**
   - `seed-business-db` refuses to replace an existing file that isn't the demo database
     unless `--force` is given.
   - The fake agent eval always uses the demo database in its temporary data dir.
   - The real eval refuses to run on your own database, because its questions are about
     the demo company.
   - An empty `BUSINESS_DB_PATH=` (as compose.yaml passes it) now means the default. Before,
     it meant the current folder.

The read-only layers (`business_db.py`, `sql_guard.py`) are unchanged. They apply to any file.

## Not done

- Only SQLite. Another engine would need its own read-only connection layer.
- No typed tools are generated for your own schema. `sql_select` with the schema in its
  description is what a small local model can use reliably.
- The agent suite has no questions on a custom database. `tests/test_own_business_db.py`
  covers the behaviour with a scripted model.
