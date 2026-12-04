# TechWisee — Intelligent Electronics Discovery & Advisory Platform

TechWisee is an interactive electronics advisory web application built with **Python (Flask, NumPy)** and a modular **HTML / CSS / ES6 JavaScript** frontend.

It helps buyers translate real-world usage, capability constraints, and budget targets into ranked product shortlists, side-by-side comparisons, exact-variant Price Radar views, and historical buying-window guidance.

## Key Features

- **12 Electronics Categories**: Laptops, Smartphones, Televisions, Monitors, Cameras, Headphones & Earbuds, Microphones, Keyboards, Computer Mice, Speakers, Tablets, and Gaming Accessories (`126` curated demonstration products).
- **Conversational Adaptive Questionnaire**: One question at a time, keyboard navigation (`1–9`, `Enter`), optional skips, contextual consultant insights, compact flexible/strict budget control, and explicit **Mandatory vs. Preference** toggles.
- **Step 2C Capability-Aware Weighted Utility Engine (`step2c_weighted_utility_v2`)**:
  - Evaluates canonical specifications, boolean capabilities (`is_wireless`, `has_microphone`, `is_battery_powered`, etc.), and explicit `spec_field_states` (`present`, `missing`, `not_applicable`, `invalid`) without artificial sentinel values.
  - Applies monotonic piecewise adaptive budget tolerance when flexible (`mandatory_flags["budget"] = False`) and strict zero tolerance when toggled strict (`budget_strict=True`).
  - Scores candidates with domain-anchored diminishing-returns curves, weighted evidence coverage, and conservative missing-evidence penalties (no visible match `%` pills in UI).
  - Surfaces structured diagnostics and keeps constraint relaxation strictly gated behind explicit user consent (`Preview Near-Matches` vs. `Approve: Relax & Re-run`).
- **Side-by-Side Comparison (`backend/engine/comparator.py`)**: Category-specific spec comparison handling capability non-applicability cleanly alongside practical buyer impact notes.
- **Price Radar & Best Time to Buy (`price_radar.py`, `price_timing.py`)**: Exact-variant cross-retailer comparison and historical price trend analysis with variant-conflict quarantine isolation.
- **Discovery Search & Today's Tech Discoveries (`search.py`, `discoveries.py`)**: Typo/model-tolerant catalog search and multi-lens discovery buckets.

## Architecture & Repository Abstraction Layer (Phase 2.2, Step 3)

Backend engines and Flask HTTP routes are decoupled from raw data storage behind a typed repository package (`backend/repositories/`):

- **Interface Choice (`typing.Protocol`)**: Defined `@runtime_checkable` Protocols in `backend/repositories/interfaces.py` rather than rigid ABC inheritance so in-memory implementations, isolated test doubles, and future SQL adapters satisfy contracts structurally without coupling business logic to persistence inheritance.
- **Separated Repository Interfaces**:
  - `ProductRepository`: Retrieves canonical product records (and isolated compatibility views) by ID or batch IDs, lists by category or across categories with deterministic ordering, counts, brand indexes, and optional `max_price`/pagination filters without moving recommendation or search relevance logic into storage.
  - `OfferRepository`: Retrieves exact-variant retailer offers by ID, batch IDs, or active entries, preserving retailer identity, `INR` currency, timestamps, verification states, and provenance while excluding quarantined variant conflicts by default (`include_quarantined=False`). Discount math and effective price resolution stay in the engine layer (`price_radar.py`, `budget_policy.py`).
  - `PriceHistoryRepository`: Retrieves chronological historical price observations with optional date-range and retailer filtering without fabricating missing retailer names or performing forecasting in storage, excluding quarantined ambiguous histories by default.
- **`max_price` Policy Boundary**: `ProductRepository(..., max_price=...)` filters strictly on stored catalog `price` for lightweight catalog/search filtering only; `recommend_products()` never pre-filters by repository `max_price` so `budget_policy.resolve_effective_price()` can prioritize verified live offers and adaptive budget tolerances cleanly.
- **In-Memory Indexing & Mutation Isolation (`in_memory.py`)**: `InMemoryProductRepository`, `InMemoryOfferRepository`, and `InMemoryPriceHistoryRepository` pre-build category/brand indexes, chronological histories, and legacy compatibility views once at initialization and return defensive `copy.deepcopy` copies on reads. Engines avoid N+1 query loops through batch calls (`get_by_ids`, `get_offers_by_product_ids`, `get_histories_by_product_ids`).
- **Dependency Injection (`provider.py` + `app.py`)**: `RepositoryContainer`, `create_app(repositories=...)`, `resolve_repositories(...)`, and `override_repositories(...)` (`contextvars`) support clean per-app and per-test substitution with synthetic datasets while preserving existing public engine signatures.
- **Error Handling Contract (`exceptions.py`)**: Storage layers distinguish normal missing records (`None`, `[]`, `{}`) from invalid query arguments (`InvalidRepositoryQueryError` → HTTP `400`) and backing-store outages (`DataSourceUnavailableError` / `RepositoryError` → HTTP `503`) without leaking internal stack traces or converting failures into empty successful responses.
- **Future PostgreSQL Integration Strategy (Step 4)**: Engine modules contain zero SQL/ORM dependencies (`Step 4B` implements SQLAlchemy 2.x models, Alembic DDL migrations, and PostgreSQL read repositories; `Step 4C` implements idempotent demo seeding & safe rollback).

## PostgreSQL Schema & Persistence Architecture (Phase 2.2, Step 4B)

Step 4B introduces PostgreSQL 17 persistence via **SQLAlchemy 2.x**, **Alembic**, and **Psycopg 3** (`backend/db/`, `alembic/`, `sql/provision_roles.sql`, and `backend/repositories/postgres.py`), preserving `memory` as the default backend:

- **12-Table Relational + JSONB Design**:
  - `categories`, `brands`, `product_families`, `product_variants` (canonical IDs, normalized `gtin_14` verified via schema-qualified `public.fn_is_valid_gs1_gtin14`, separated `internal_dedup_key` vs `variant_identity_status`, `objective_specs` / `capabilities` / `spec_field_states` JSONB with GIN indexes, honest `INR` `reference_price_amount`),
  - `product_evaluations` (category evaluation metrics separated from specs, preserving `scale_label`, nullable `scale_min`, `scoring_version` precedence in `backend/db/eval_policy.py`, and source-scoped uniqueness),
  - `retailers`, `retailer_offers` (marketplace `offer_scope` + `seller_id_external`/`seller_name` + `item_condition` + `variant_config_fingerprint`, non-empty `match_evidence` verification gates, separate `source_reported_at` / `last_checked_at` / `last_verified_at` / `ingested_at`),
  - `price_observations` (append-only `INR` historical series supporting `month`/`date`/`timestamp` granularity with `observed_at = NULL` for aggregate/date rows, preserving listing & external seller snapshots cleanly),
  - `data_sources`, `ingestion_runs`, `field_provenance` (versioned non-overwriting evidence chain via `is_current` + same-field `superseded_by_id` composite FK), and `quarantine_records` (supporting multiple simultaneous open conflicts via `conflict_dedup_key` and composite scope/variant FKs).
- **Transaction Consistency & Security**: Flask runtime requests use `PostgreSQLProductRepository`, `PostgreSQLOfferRepository`, and `PostgreSQLPriceHistoryRepository` inside request-scoped **`REPEATABLE READ` + `READ ONLY`** transactions (`ReadOnlySessionManager`) with bounded pooling and unconditional `teardown_appcontext` rollback/release. Four least-privilege roles are provisioned via `sql/provision_roles.sql`: `techwisee_migrator` (DDL only), `techwisee_app_ro` (Flask runtime `SELECT`-only), `techwisee_ingest` (upsert + append-only `price_observations`), and optional `techwisee_analytics` (`SELECT`-only).
- **Strict Fail-Closed Guarantee**: Setting `TECHWISEE_STORAGE_BACKEND=postgres` disables silent fallback to demo in-memory data; missing config fails startup cleanly, and runtime PostgreSQL outages return HTTP `503` without exposing credentials or stack traces.

## Project Structure

```text
techwise/
├── app.py                             # create_app() Flask factory, DI container & REST API
├── alembic.ini                        # Alembic migration configuration (PostgreSQL only)
├── alembic/
│   ├── env.py                         # Migration runner reading TECHWISEE_MIGRATION_DATABASE_URL
│   └── versions/
│       └── 0001_initial_postgresql_schema.py  # 12 tables, composite FKs, constraints, GTIN fn
├── .env.example                       # Sanitized environment variable configuration template
├── requirements.txt                   # Python dependencies (Flask, pandas, SQLAlchemy, Alembic, psycopg)
├── README.md                          # Project & architecture documentation
├── sql/
│   └── provision_roles.sql            # Reusable least-privilege role & grant script (no hardcoded secrets)
├── backend/
│   ├── categories/
│   │   ├── registry.py                # 12 category schemas, adaptive questionnaires, weights
│   │   └── spec_schemas.py            # Canonical category field definitions & validation rules
│   ├── data/                          # Demo reference datasets & compatibility adapter (`compat.py`)
│   ├── db/
│   │   ├── config.py                  # Env config resolver, dialect enforcement & password masking
│   │   ├── eval_policy.py             # Versioned evaluation scale & scoring-version precedence
│   │   ├── gtin.py                    # GS1 GTIN-8/UPC-12/EAN-13/GTIN-14 check-digit normalizer
│   │   ├── models.py                  # SQLAlchemy 2.x 12-table declarative schema definitions
│   │   └── session.py                 # Bounded pooling & REPEATABLE READ READ ONLY session manager
│   ├── normalization/                 # Step 2A spreadsheet/pilot normalization pipeline
│   ├── repositories/
│   │   ├── _validation.py             # Shared query identifier, pagination & date validation helpers
│   │   ├── exceptions.py              # RepositoryError, InvalidRepositoryQueryError, DataSourceUnavailableError
│   │   ├── interfaces.py              # ProductRepository, OfferRepository, PriceHistoryRepository Protocols
│   │   ├── in_memory.py               # Indexed, deep-copied in-memory repository implementations
│   │   ├── postgres.py                # PostgreSQL SQLAlchemy implementations + quarantine aggregation
│   │   └── provider.py                # RepositoryContainer & TECHWISEE_STORAGE_BACKEND resolver
│   └── engine/                        # Capability-aware recommendation, search, comparison & pricing engines
├── templates/index.html               # SPA entry shell
├── static/                            # CSS, images, modular ES6 frontend (state, api, pages, components)
└── tests/
    ├── step2b_baseline_fixtures.py    # Frozen Step 2B vs Step 2C baseline parity fixtures
    ├── step3_parity_fixtures.py       # Pre-Step-3 engine & API baseline parity fixtures
    ├── test_catalog_migration.py      # Canonical data, sentinel removal & baseline parity tests
    ├── test_db_step4b_unit.py         # Step 4B schema, Alembic DDL, GTIN, fail-closed & session tests
    ├── test_engine.py                 # API endpoints, comparison, search, Radar, quarantine tests
    ├── test_normalization.py          # Category schema & XLSX normalization tests
    ├── test_postgres_integration_step4b.py # Disposable live PostgreSQL integration tests
    ├── test_recommender_step2c.py     # Step 2C utility, tolerance, stale offer, capability & UI tests
    └── test_repositories_step3.py     # Step 3 repository contracts, batch, DI, error & parity tests
```

## Running Locally (Default In-Memory Mode)

1. Ensure Python 3.10+ (verified on 3.13) is installed and install Python dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Leave `TECHWISEE_STORAGE_BACKEND` unset (defaults to `memory`) and start the app:
   ```bash
   python app.py
   ```
3. Open `http://127.0.0.1:5000` in your browser.

## PostgreSQL 17 Local Setup, Roles & Migrations

1. **Install PostgreSQL 17 (Windows)**: Download and run the official PostgreSQL 17 Windows installer locally (`localhost:5432`, default service or manual start), adding PostgreSQL `bin/` to `PATH` so `psql` and `pg_isready` are available. Never commit database credentials.
2. **Provision Least-Privilege Roles**: Create a `.env` file from `.env.example` (`.env` is gitignored and auto-loaded cleanly by `backend.db.config` when unset in shell env) and run `sql/provision_roles.sql` as a PostgreSQL admin (note: no extra single quotes inside `-v` values):
   ```powershell
   & "C:\Program Files\PostgreSQL\17\bin\psql.exe" -h 127.0.0.1 -U postgres -d postgres `
     -v db_name=techwisee `
     -v migrator_password=CHANGE_ME_MIGRATOR `
     -v app_ro_password=CHANGE_ME_APP_RO `
     -v ingest_password=CHANGE_ME_INGEST `
     -v analytics_password=CHANGE_ME_ANALYTICS `
     -f sql/provision_roles.sql
   ```
3. **Run Alembic Schema Migrations** (using `TECHWISEE_MIGRATION_DATABASE_URL`, never exposed to the Flask web process):
   ```powershell
   $env:TECHWISEE_MIGRATION_DATABASE_URL = "postgresql+psycopg://techwisee_migrator:CHANGE_ME_MIGRATOR@127.0.0.1:5432/techwisee"
   python -m alembic upgrade head
   # Re-run table/sequence grants cleanly after initial schema creation:
   & "C:\Program Files\PostgreSQL\17\bin\psql.exe" -h 127.0.0.1 -U postgres -d postgres -v db_name=techwisee -v migrator_password=CHANGE_ME_MIGRATOR -v app_ro_password=CHANGE_ME_APP_RO -v ingest_password=CHANGE_ME_INGEST -v analytics_password=CHANGE_ME_ANALYTICS -f sql/provision_roles.sql
   ```
   To inspect generated DDL offline without a live server:
   ```bash
   python -m alembic upgrade head --sql
   ```
   > **Important**: Never use `alembic downgrade` to roll back demo/catalog data. Schema downgrades apply only to empty or disposable test databases.
4. **Select PostgreSQL Backend at Runtime** (Flask uses strictly read-only `techwisee_app_ro` credentials):
   ```powershell
   $env:TECHWISEE_STORAGE_BACKEND = "postgres"
   $env:TECHWISEE_DATABASE_URL = "postgresql+psycopg://techwisee_app_ro:CHANGE_ME_APP_RO@127.0.0.1:5432/techwisee"
   python app.py
   ```
   To switch back to the in-memory demo catalog, unset `TECHWISEE_STORAGE_BACKEND` or set `TECHWISEE_STORAGE_BACKEND=memory`.

## Running Tests & Disposable PostgreSQL Integration Tests

1. **Standard Suite (Unit, Recommender, Normalization, Repository & Offline Step 4B Tests)**:
   ```bash
   python -m unittest discover -s tests -v
   ```
   *Note*: Live PostgreSQL tests in `tests/test_postgres_integration_step4b.py` skip explicitly unless `TECHWISEE_TEST_DATABASE_URL` points to a reachable disposable PostgreSQL test database (never SQLite).
2. **Disposable Live PostgreSQL Integration Suite**:
   Create an isolated empty test database (`techwisee_test`) owned by `techwisee_migrator`, then run:
   ```powershell
   $env:TECHWISEE_TEST_DATABASE_URL = "postgresql+psycopg://techwisee_migrator:CHANGE_ME_MIGRATOR@127.0.0.1:5432/techwisee_test"
   python -m unittest discover -s tests -v
   ```

## Known Limitations & Safe Troubleshooting

- **Step 4B Scope Boundary**: Full 126-product demo seeding and safe rollback (`Step 4C`), dual-backend benchmarks (`Step 5`), and external/pilot workbook DB ingestion (`Step 6`) are not implemented yet. Connecting Flask with `TECHWISEE_STORAGE_BACKEND=postgres` against an empty migrated database serves an empty catalog cleanly (`total_products: 0`).
- **Connection Failures (`503`)**: Check `pg_isready -h 127.0.0.1 -p 5432` and verify `TECHWISEE_DATABASE_URL` matches `.env`/PostgreSQL service status. Flask never masks outages with demo fallback data.
- **Permission Denied (`techwisee_app_ro`)**: Re-run `sql/provision_roles.sql` as `postgres` after `alembic upgrade head` so table `SELECT` and `fn_is_valid_gs1_gtin14` `EXECUTE` grants apply to newly created tables.
- **Never Reset Non-Test Databases**: Integration tests refuse to truncate/downgrade databases unless `"test"` is in the database name (or `TECHWISEE_ALLOW_TEST_DB_RESET=1` is set deliberately).

> **Transparency Note**: All built-in catalogue products, specifications, reference prices (`demo_reference` / `importer_estimate`), historical monthly price series, illustrative ratings, and retailer Price Radar offers are **unverified illustrative demonstration data** (`is_demo: true`, `data_origin: "demo"`, placeholder `example.com` URLs). Nothing in the built-in demonstration dataset is claimed to be independently verified live retail or manufacturer-audited data. The recommendation engine uses deterministic category weights, domain-anchored diminishing-returns curves, and explicit specification coverage adjustments rather than a trained machine learning model.
