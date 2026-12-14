# ClauseLens backend

Standalone FastAPI service. Follow [local setup](../README.md) for SQLite and Redis. The versioned upstream contract, file formats, permissions, and retry semantics are described in [UPSTREAM-INTEGRATION.md](../UPSTREAM-INTEGRATION.md). No provider API keys or real upstream records are included.

## PostgreSQL schema

PostgreSQL requires the [pgvector](https://github.com/pgvector/pgvector) extension to be available on the server.
On a new dedicated database, set `DATABASE_URL` to a `postgresql+psycopg://` URL and run
`.venv/bin/python -m alembic upgrade head` from this directory. This creates the schema only;
configure users and other deployment settings separately. The optional legacy form mappings
and watermark references start empty, with no packaged customer data or image dependency.

To enable watermark matching, an administrator may register an authorized reference image
in **Contract templates → Watermark recognition** after installing the OCR dependencies.
Do not copy an old tenant database into a new public or demonstration environment.
