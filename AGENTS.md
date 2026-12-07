# TechWisee contributor guide

Use [README.md](README.md) for setup and [PROJECT_STATUS.md](PROJECT_STATUS.md) for the current checkpoint.

## Architecture

- `app.py` contains the Flask app factory, API routes, and repository wiring. `templates/` and `static/` contain the HTML, CSS, and vanilla JavaScript frontend.
- `backend/categories/` owns category definitions and spec schemas. `backend/normalization/` handles workbook intake and validation. `backend/data/` holds the canonical demo catalog of 126 products across 12 categories, plus the demo offers and price history.
- `backend/engine/` owns recommendation, comparison, pricing, and discovery policies. Recommendations use deterministic, capability-aware weighted utility with explicit spec evidence and user-approved constraint relaxation.
- `backend/repositories/` provides typed product, offer, and price-history protocols with dependency injection and memory/PostgreSQL adapters. Memory is the default. PostgreSQL 17 uses SQLAlchemy, Alembic, and Psycopg. Flask uses request-scoped read-only transactions. When PostgreSQL is selected, configuration and storage failures must surface through the existing error contracts.
- `backend/db/`, `alembic/`, and `sql/` own database configuration, models, schema migrations, and roles. `backend/demo_migration/` owns deterministic demo seeding, integrity verification, and seed-specific rollback.

## Coding conventions

- Preserve canonical product IDs, public API and UI contracts, and recommendation behavior unless the task expressly changes them. Keep SQL and ORM access in persistence code. Keep ranking, effective price, and eligibility rules in the engine.
- Reuse repository protocols and batch reads. Preserve missing-record results and existing error semantics, including HTTP 400 for invalid queries and 503 for unavailable storage.
- Preserve spec field states, evidence provenance, demo labels, and quarantine boundaries. Keep exact-variant matches and historical price granularity intact. Represent unknown values explicitly and avoid fabricated values or verification evidence.
- Follow nearby Python and JavaScript conventions. Keep edits focused and use the existing test fixtures and entry points.

## Testing and safety

- Start with targeted modules via `python -B tests/run_offline.py -p "test_module.py" -v`. Run the complete offline suite with `python -B tests/run_offline.py -v`. Live PostgreSQL fixtures require `-X techwisee_postgres_tests=live` and a separately verified target. Database URLs in `.env` cannot enable live fixtures.
- Database-mutating tests must exclusively target the verified disposable PostgreSQL database. Before running them, confirm the intended server and database identity via read-only checks, including `current_database()`, for every effective connection used by the tests (including derived role URLs). Use `TECHWISEE_TEST_DATABASE_URL` for the test fixture. A name containing `test` or a reset override is insufficient verification.
- Never modify, truncate, reseed, roll back, or migrate the development database without explicit approval. Keep runtime, ingestion, and migration roles separate. Use Alembic for schema changes and the seed-specific rollback path for approved demo cleanup.
- Never expose `.env` credentials or unredacted connection URLs in output, logs, docs, or Git. Use variable names and sanitized examples.
- Preserve existing work. Never reset, clean, or discard uncommitted changes. Preserve the local `backend/data/pilot/Book.xlsx` and `backend/data/pilot/output/` artifacts. Do not commit or push without approval.
