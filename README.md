# TechWisee — Intelligent Electronics Discovery & Advisory Platform

TechWisee is an interactive electronics advisory web application built with **Python (Flask, NumPy)** and a modular **HTML / CSS / ES6 JavaScript** frontend.

It helps buyers translate real-world usage, capability constraints, and budget targets into ranked product shortlists and side-by-side comparisons.

## Key Features

- **12 Electronics Categories**: Laptops, Smartphones, Televisions, Monitors, Cameras, Headphones & Earbuds, Microphones, Keyboards, Computer Mice, Speakers, Tablets, and Gaming Accessories (`126` curated demonstration products).
- **Conversational Adaptive Questionnaire**: One question at a time, keyboard navigation (`1–9`, `Enter`), optional skips, contextual consultant insights, compact flexible/strict budget control, and explicit **Mandatory vs. Preference** toggles.
- **Step 2C Capability-Aware Weighted Utility Engine (`step2c_weighted_utility_v2`)**:
  - Evaluates canonical specifications, boolean capabilities (`is_wireless`, `has_microphone`, `is_battery_powered`, etc.), and explicit `spec_field_states` (`present`, `missing`, `not_applicable`, `invalid`) without artificial sentinel values.
  - Applies monotonic piecewise adaptive budget tolerance when flexible (`mandatory_flags["budget"] = False`) and strict zero tolerance when toggled strict (`budget_strict=True`).
  - Scores candidates with domain-anchored diminishing-returns curves, weighted evidence coverage, and conservative missing-evidence penalties (no visible match `%` pills in UI).
  - Surfaces structured diagnostics and keeps constraint relaxation strictly gated behind explicit user consent (`Preview Near-Matches` vs. `Approve: Relax & Re-run`).
- **Side-by-Side Comparison (`backend/engine/comparator.py`)**: Category-specific spec comparison handling capability non-applicability cleanly alongside practical buyer impact notes.
- **Discovery Search & Today's Tech Discoveries (`search.py`, `discoveries.py`)**: Typo/model-tolerant catalog search and multi-lens discovery buckets.

The Price Radar and Best Time to Buy engines and HTTP APIs remain available for backend use and regression coverage.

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
- **Future PostgreSQL Integration Strategy (Step 4)**: Engine modules contain zero SQL/ORM dependencies (`Step 4B` implements SQLAlchemy 2.x models, Alembic DDL migrations, and PostgreSQL read repositories; `Step 4C` implements transactional demo seeding, integrity verification, and safe seed-specific rollback).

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
│   ├── demo_migration/
│   │   ├── cli.py                     # CLI entry point (dry-run, apply, verify, rollback-preview, rollback)
│   │   ├── manifest.py                # Authoritative source extraction & deterministic checksums
│   │   ├── mapper.py                  # 12-table relational mapping & zero-fabrication validation
│   │   └── pipeline.py                # Atomic locked seeding, verification & safe seed rollback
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
    ├── test_demo_migration_step4c_unit.py # Step 4C manifest determinism, mapping & CLI guard tests
    ├── test_engine.py                 # API endpoints, comparison, search, Radar, quarantine tests
    ├── test_normalization.py          # Category schema & XLSX normalization tests
    ├── test_postgres_integration_step4b.py # Disposable live PostgreSQL Step 4B schema & repo tests
    ├── test_postgres_integration_step4c.py # Disposable live PostgreSQL Step 4C seed & rollback tests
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

## Transactional Demo Data Migration & Safe Rollback (Phase 2.2, Step 4C)

Step 4C transfers the canonical Python demonstration datasets into PostgreSQL cleanly inside `backend/demo_migration/` without duplicating source definitions or misrepresenting demo data as verified market intelligence:

- **Architecture (`backend/demo_migration/`)**:
  - `manifest.py`: Extracts directly from `CATEGORIES`, `CANONICAL_PRODUCTS`, `DEMO_PRICE_RADAR`, `QUARANTINED_PRICE_RADAR`, `DEMO_PRICE_HISTORY`, and `QUARANTINED_PRICE_HISTORY`, producing seed version `step4c_demo_seed_v1`, product IDs SHA-256 `81753beeb937e913b4f5278d2893e00dc377aec560589b56d1d322901ae6f850`, and deterministic manifest checksum `afe53383cac528faaa8383b3cc69f2bd7889108e747d7495347f9438621da4f8`.
  - `mapper.py`: Maps to all 12 tables with pre-flight validation, conservative 1:1 `product_families` (`fam-<id>` so distinct configurations are never merged by name similarity), preserved `catalog_position` (`0..125`), preserved 5 binary-1024 `storage_gb` ambiguities and unknown laptop `battery_wh`, removed audio sentinels (`None`), internal demo-only listing IDs (`demo-internal:<scope>:<pid>:<retailer_slug>:<idx>`), and zero fabricated GTINs/MPNs/seller IDs/verification dates.
  - `pipeline.py`: Executes `dry-run` / `verify` / `rollback-preview` inside `REPEATABLE READ` + `READ ONLY` transactions (zero writes) and `apply` inside a single `READ COMMITTED` transaction serialized by `pg_advisory_xact_lock`, verifying full post-insertion integrity before commit. On mid-migration error, all domain writes roll back atomically (`T1`), while an isolated secondary transaction (`T2`) records `ingestion_runs.status = 'failed'` without touching domain tables.
- **Expected Migrated Record Counts**:
  - `12` categories, `53` brands, `126` product families, `126` product variants (`is_demo=true`, `data_origin='demo'`, `spec_verification='unverified'`), `444` evaluation metric slots (`441` present, `3` `not_applicable` wired headphone `mic_score`, `scale_min=NULL`, `evaluated_at=NULL`, `is_independent_benchmark=false`).
  - `4` retailers, `82` individual demo offers (`75` active across `22` variants; `7` quarantined across `2` variants; `offer_verification='unverified'`, `discount_verified=false`, `variant_match_confidence='demo_illustrative'`, `last_checked_at=NULL`, `last_verified_at=NULL`, `source_reported_at` preserved).
  - `144` monthly `price_observations` (`132` active across `11` variants; `12` quarantined across `1` variant; `observation_granularity='month'`, `observed_at=NULL`, `retailer_id=NULL`, `verification_status='unverified'`).
  - `3` `quarantine_records` (`lap-zenbook-14` `offer_bundle`, `lap-pavilion-aero` `offer_bundle`, `lap-zenbook-14` `price_history_series`), `1` `data_sources` (`techwisee_demo_reference_catalog`), `1` `ingestion_runs` (`demo-seed:step4c_demo_seed_v1:afe53383cac5:1`), and `165` `field_provenance` rows (`source_url=NULL`, `verified_at=NULL`, `verified_by=NULL`).
- **Required Database Roles & Permissions**:
  - `dry-run`, `verify`, `rollback-preview`: run using `TECHWISEE_DATABASE_URL` (`techwisee_app_ro`, `SELECT`-only).
  - `apply`: runs using `TECHWISEE_INGESTION_DATABASE_URL` (`techwisee_ingest`, `SELECT/INSERT/UPDATE` and append-only `SELECT/INSERT` on `price_observations`, zero `DELETE`).
  - `rollback`: runs strictly using `TECHWISEE_MIGRATION_DATABASE_URL` (`techwisee_migrator`, never Alembic `downgrade`).
- **CLI Commands** (explicit `--target-db` required for mutating/destructive operations):
  ```powershell
  # 1. Read-only dry run (0 DB writes)
  python -m backend.demo_migration.cli dry-run --target-db techwisee

  # 2. Transactional demo seed apply (uses TECHWISEE_INGESTION_DATABASE_URL)
  python -m backend.demo_migration.cli apply --target-db techwisee --confirm-apply

  # 3. Read-only post-migration integrity & quarantine isolation verification (0 DB writes)
  python -m backend.demo_migration.cli verify --target-db techwisee

  # 4. Read-only rollback preview (0 DB writes)
  python -m backend.demo_migration.cli rollback-preview --target-db techwisee --seed-version step4c_demo_seed_v1

  # 5. Controlled seed-specific rollback (uses TECHWISEE_MIGRATION_DATABASE_URL; test DB / explicit cleanup only)
  python -m backend.demo_migration.cli rollback --target-db techwisee_test --database-url-env TECHWISEE_TEST_DATABASE_URL --seed-version step4c_demo_seed_v1 --confirm-rollback
  ```
- **Idempotency & Safety Limitations**: Re-running an unchanged seed is an idempotent no-op (`status: "already_seeded"`, `records_inserted: 0`), while changed source checksums (`ChecksumMismatchError`), differing active seed versions (`SeedConflictError`), or colliding external/verified records (`ExternalDataConflictError`) fail closed without overwriting data. Rollback preview and rollback accept only completed demo seed runs from a demo source, including runs completed with warnings. Rollback deletes only unshared, unmodified demo-owned rows for the specified seed run in dependency-safe order, preserves shared reference rows still in use, refuses when external dependents or subsequent `last_ingestion_run_id` edits exist, and retains `data_sources` + `ingestion_runs(status='rolled_back')` audit records.
- **Provenance supersession**. Rollback refuses when a provenance row in the seed points to a superseding row or when external provenance references the seed's provenance. The same-field foreign key and per-run uniqueness make a linked row pair ineligible for deletion as a single seed. Rollback locks the seed variants and provenance before checking dependent records so new foreign-key references cannot enter between the checks and deletion.
- **CLI results**. Successful operations return exit code `0` and JSON on stdout. Database configuration, connection, and SQL errors return exit code `1` and a JSON error on stderr with the `error` and `message` fields. A completed dry run with conflicts, verification with discrepancies, or rollback preview with blockers returns exit code `2` and its normal JSON report on stdout.

## Stage 6B private collector preview

`TECHWISEE_COLLECTOR_PRICING` defaults to `off`. The optional `synthetic_preview` mode requires the default memory catalogue. It adds two loopback-only diagnostic endpoints and leaves existing public routes on their normal repositories. Use a trusted local collector checkout and the provided synthetic crosswalk. Bind the dev server to loopback and stop it when finished.

```powershell
$env:TECHWISEE_STORAGE_BACKEND = 'memory'
$env:TECHWISEE_COLLECTOR_PRICING = 'synthetic_preview'
$env:TECHWISEE_COLLECTOR_ROOT = 'C:\path\to\techwisee_collector'
$env:TECHWISEE_COLLECTOR_CROSSWALK = (Resolve-Path 'tests/fixtures/collector_integration/identity.json').Path
$env:TECHWISEE_COLLECTOR_FIXTURE_AS_OF = '2026-12-12T10:00:00+00:00'
python -B app.py
```

POST JSON with `category_id`, optional `answers` and `mandatory_flags` to `/api/diagnostic/collector/recommend`. POST two fixture IDs in `product_ids` to `/api/diagnostic/collector/compare`. A missing collector installation yields an unavailable fixture price. Source observations use a disposable synthetic SQLite file and the Stage 5B reader; no live transport is injected. Stop the preview to release its cache, or set the flag to `off` and restart to remove diagnostic routes.

For catalogue evidence run `python -B -m backend.normalization.external_ingestion_cli --collector-observations <envelope> --synthetic-review`. Review mode blocks write and activation flags. The documented offline suite can regenerate private workbooks. Use a disposable source and private-fixture copy when preserving original artefact bytes.

## Running Tests & Disposable PostgreSQL Integration Tests

1. **Offline tests**. The explicit offline runner forces the memory backend for discovery, clears the test URL for that process, and blocks Psycopg connections. Plain unittest discovery also skips live PostgreSQL fixtures without their interpreter opt-in.
   ```bash
   python -B tests/run_offline.py -v
   python -B tests/run_offline.py -p "test_postgres_test_safety.py" -v
   ```
2. **Full suite with disposable PostgreSQL**. Step 4B, Step 4C and Step 5A fixtures require `-X techwisee_postgres_tests=live` and a configured `TECHWISEE_TEST_DATABASE_URL`. An invalid or unreachable configured URL fails setup. The URL must use `techwisee_migrator` and an explicit direct PostgreSQL TCP host for the exact database name `techwisee_test`. The legacy `TECHWISEE_ALLOW_TEST_DB_RESET` override has no effect.

   Confirm that the target database is disposable and provision the test database roles before running. Step 4C uses `techwisee_app_ro` and `techwisee_ingest` credentials from the runtime and ingestion settings, so both must specify the same host and port as the test URL. The suite connects those roles to `techwisee_test`, verifies the server, database, and roles before setup can write, and checks identity again on connection checkout. Both suites restore object grants after each schema upgrade. The roles must already exist with test database connection privileges.

   ```powershell
   $env:TECHWISEE_TEST_DATABASE_URL = "postgresql+psycopg://techwisee_migrator:CHANGE_ME_MIGRATOR@127.0.0.1:5432/techwisee_test"
   python -B -X techwisee_postgres_tests=live -m unittest discover -s tests -v
   ```

   To verify the live suites independently or in either order after approval, run their discovery patterns individually.

   ```powershell
   python -B -X techwisee_postgres_tests=live -m unittest discover -s tests -p "test_postgres_integration_step4b.py" -v
   python -B -X techwisee_postgres_tests=live -m unittest discover -s tests -p "test_postgres_integration_step4c.py" -v
   ```

   Step 4C includes CLI tests that compare table contents before and after read-only operations, and a memory/PostgreSQL smoke test covering the catalog, recommendations, search, comparison, Price Radar, price timing, and quarantine isolation.

   Final Step 4C verification on PostgreSQL 17.12 passed 4 Step 4B tests and 10 Step 4C tests independently, all 14 in each execution order, and all 136 tests under `python -B -m unittest discover -s tests -v` with zero failures, errors, or skips. Mutations ran only on `techwisee_test`. Read-only `verify` passed on development `techwisee`, and fingerprints of all 12 development tables matched before and after. See [PROJECT_STATUS.md](PROJECT_STATUS.md#final-live-verification) for the recorded results.

## Backend Parity and Ordering (Step 5A)

Step 5A completed comprehensive memory and PostgreSQL parity checks against the same seeded catalogue. Coverage includes all 126 product detail responses, all 12 categories, both serialization modes, filters and pagination, the 16 recommendation fixtures, recommendation ties and relaxation, search, comparison, Price Radar, price timing, Discoveries, quarantine isolation, and HTTP error responses.

- Products and active offer bundles retain catalogue order through filtering and pagination. PostgreSQL places unpositioned products last and breaks those ties by product ID using the `C` collation. Brand names sort by case-sensitive Unicode code point, while brand filtering remains case-insensitive.
- Batch product, offer, and active history reads preserve the caller's first occurrence of each ID. History batches omit series with no matching observations. History observations sort by date, then timestamp with missing timestamps first, then storage order. A monthly aggregate remains eligible when the lower bound falls within its month. Price Radar preserves stored offer order when availability and price tie. Recommendations retain their existing score, price, and ID tie-breakers.
- PostgreSQL adds variant identity and currency fields, structured listing and availability metadata, and observation dates, granularity, timestamps, and provenance. Tests validate the expected additions against the mapped seed and compare equivalent timestamp instants. Public response content is compared after handling those specific differences.

```powershell
$env:TECHWISEE_PARITY_PROFILE = "1"
python -B -X techwisee_postgres_tests=live -m unittest discover -s tests -p "test_postgres_parity_step5a.py" -v
```

Run the parity suite only with the guarded disposable `techwisee_test` database configured. The opt-in profile reports local Flask test-client medians and PostgreSQL query counts. See [PROJECT_STATUS.md](PROJECT_STATUS.md#step-5a-backend-parity-and-ordering) for the Step 5A audit.

## Scalability Benchmarks (Step 5B)

Run the opt-in driver from the repository root after confirming that the configured `techwisee_test` database is disposable. It verifies all test roles and the separate read-only development connection, then uses the guarded Alembic setup and fixture reset. The driver clears the disposable catalogue during setup and cleanup. Run it separately from other PostgreSQL integration tests.

```powershell
$report = Join-Path $env:TEMP "techwisee-step5b.json"
python -B -X techwisee_postgres_tests=live tests/benchmark_step5b.py --sizes 126 3000 10000 --samples 7 --warmups 2 --concurrency-size 3000 --output $report
```

Step 5B completed optimization and scalability verification at 126 demo variants and 3,000 and 10,000 synthetic variants. The synthetic runs span all 12 categories with three offers per variant. The 3,000-variant fixture includes 30 daily observations per offer, and the 10,000-variant fixture uses two per offer to bound the history workload. These fixtures exist only in the benchmark and the guarded test database. The preserved results include per-operation measurements, connection checkouts, response sizes, selected plans, and a bounded 20-request mix at 1, 5, 10, and 20 workers. [Benchmark methodology and findings](docs/benchmarks/step-5b.md) · [Full comparison CSV](docs/benchmarks/step-5b-comparison.csv)

Search reuses its loaded catalogue and caches repeated fuzzy comparisons within each request. Discoveries batch-loads price information only for eligible candidates and uses observation counts. PostgreSQL pages offer bundles by variant before loading their rows. Radar uses category-scoped reads for valid category requests and retains its global coverage query.

At 10,000 variants, PostgreSQL median time fell from 1,846 ms to 57 ms for a 30-bundle offer page and from 5.20 s to 0.57 s for category Radar. Partial search improved from 6.14 s to 4.53 s. At 3,000 variants with 270,000 observations, Discoveries fell from 13.46 s to 1.17 s. Global Radar still returns a full payload. It reached 67.7 MB at 10,000 variants, and a trial that removed its coverage count was withdrawn after a paired retest showed a higher P95.

The final suite passed 148 of 148 tests on PostgreSQL 17.12 with zero failures, errors, or skips. Guarded test runs left no synthetic records or open sessions. Read-only fingerprints of the development database and the protected local artifacts matched before and after.

The measurements are local Flask test-client results. They include application serialization and client JSON decoding. Outstanding work includes bounding global Price Radar responses, reducing broad search and Discoveries latency, investigating evaluation index usage, and testing sustained concurrency.

Step 6 is a controlled real-world data ingestion pilot. It will validate source reliability, deduplication, and retries. The synthetic results establish how the tested read workloads behaved. Production capacity and ingestion reliability still require separate verification. [Project status](PROJECT_STATUS.md#step-5b-performance-and-readiness)

## Known Limitations & Safe Troubleshooting

- **Runtime scope**. `memory` remains the default runtime backend. The seeded PostgreSQL catalogue serves the same 126 demo products with `is_demo_data: true` and `data_origin: "demo"`. The benchmark fixtures exercise larger synthetic catalogues. External and pilot workbook database ingestion remain pending.
- **Connection Failures (`503`)**: Check `pg_isready -h 127.0.0.1 -p 5432` and verify `TECHWISEE_DATABASE_URL` matches `.env`/PostgreSQL service status. Flask never masks outages with demo fallback data.
- **Permission Denied (`techwisee_app_ro` / `techwisee_ingest`)**: Re-run `sql/provision_roles.sql` as `postgres` after `alembic upgrade head` so table/sequence grants and `fn_is_valid_gs1_gtin14` `EXECUTE` grants apply to newly created objects.
- **Checksum Mismatch or Seed Conflict on `apply`**: If source demo files changed intentionally, explicitly preview and roll back the previous demo seed before applying a new `seed_version`; never force-overwrite modified or external records.

> **Transparency Note**: All built-in catalogue products, specifications, reference prices (`demo_reference` / `importer_estimate`), historical monthly price series, illustrative ratings, and retailer Price Radar offers are **unverified illustrative demonstration data** (`is_demo: true`, `data_origin: "demo"`, placeholder `example.com` URLs). Nothing in the built-in demonstration dataset is claimed to be independently verified live retail or manufacturer-audited data. The recommendation engine uses deterministic category weights, domain-anchored diminishing-returns curves, and explicit specification coverage adjustments rather than a trained machine learning model.

## Catalogue ingestion dry run (Steps 6C and 6E)

Run the dry run on up to 10 permitted local laptop and smartphone records. The command reads the input and writes a validation report to stdout.

```powershell
python -B -m backend.normalization.ingestion_cli path/to/local-manifest.json
```

The manifest is an object with a `sources` array. Each source has a `policy` object and a `records` array.

- A `policy` supplies `source_id`, `licence`, `allowed_operations`, `attribution`, and `policy_reference`. Source `kind` is `oem`, `authorized_feed`, or `reference`. An explicit `permissions` object tracks `retrieval`, `local_storage`, `normalization`, `public_display`, `redistribution`, `media`, and `machine_learning`. Each decision has a `status` (`allowed`, `denied`, `uncertain`, or `not_assessed`), `evidence_url`, and `rationale`. Record the scope of each decision. Explicit reviews take precedence over legacy flags. Older manifests use `inspect` and `normalize` for local review and `publish` with `upstream_reviewed` for public display. Applicable CC BY-SA 4.0 fields also require `--publication-licence CC-BY-SA-4.0`.
- Each record supplies `external_record_key`, `revision`, `retrieved_at` with a timezone, a public HTTPS `source_url`, and a flat `fields` object. Identity fields are `category`, `brand`, `model`, `mpn`, `gtin`, and `region_code`. Use `mpn` for a manufacturer orderable part number and use a country code for `region_code` only when supported. Specifications use the keys in [the category schemas](backend/categories/spec_schemas.py) and their documented units. A numeric value uses the unit declared by its field key. The `resolution_label` field accepts dimensions such as `1920x1200`.
- `evidence` maps supplied fields to a `source_url`, `locator`, `scope` (`family`, `configuration`, or `exact_variant`), and timezone-aware `verified_at`. For configuration identity without a retail identifier, supply `product_family` and `manufacturer_model` as fields with evidence. Add a `configuration_review` with `regional_differences_resolved`, `rationale`, and `evidence` linking the specific configuration to the market. Review core processor, RAM, and storage together with any distinguishing specification in `material_fields`. The laptop GPU contributes to identity when its configuration evidence is present. `applicable_fields` records where checked family-level evidence also applies to the reviewed configuration. Unreviewed or unresolved regional differences keep the record in staging.

The report preserves the retail `identity_status` and adds `configuration_identity` and capability decisions. Search and discovery, product detail, and comparison require verified configuration identity and public display permission for defining facts. Individual unsupported or uncleared descriptive values are listed in `publication.withheld_fields`. The `approved_fields` list identifies the fields cleared for catalogue display. Schema-required completeness is reported independently. Configuration-defining conflicts remain staged, and conflicting observations retain their provenance and quarantine findings.

Retail variants require a checked OEM or authorized-feed MPN or GTIN tied to the configuration. Retail offer matching also requires optional `retail_listing` evidence from an authorized source tying the checked retail identifier to a specific retailer, seller, listing and condition. Price movement requires at least two verified observations of the same comparable INR selling price basis in that listing context. A catalogue observation, starting price or MRP alone is insufficient. The dry run decides eligibility only.

The dry run reuses the recommendation engine's current weighted evidence and constraint checks, using the supplied `--recommendation-context` JSON with questionnaire `answers` and `mandatory_flags`. By default it uses an empty questionnaire. Mandatory requirements need positive evidence. A battery capacity does not imply a battery life in hours, and an unknown price cannot pass a strict budget. Replaying the same input produces byte-identical JSON. A retrieval timestamp change alone leaves idempotency keys stable.

Specification intake leaves catalogue price, rating, review count, and evaluations unset. Keep separately sourced INR price evidence with its price type and observation date. Record individual attributed facts within the reviewed source scope. Review terms and rights independently for reuse of expressive descriptions, media, or substantial database extracts. The CLI reads local files and writes its report to stdout.

External products need verified specs and at least **50% weighted evidence coverage** for recommendations and relaxed previews. This is a provisional engineering heuristic. It has yet to be empirically calibrated. Coverage measures the active questionnaire weights backed by usable inputs. Schema completeness measures which catalogue fields are present. Missing prices and ratings remain explicit in the catalogue and comparison, and a product with unknown pricing cannot satisfy a budget constraint. The memory backend stays the default.

### Multi-source staging

The ingestion CLI also accepts a fusion plan. It uses revisioned LineageOS YAML, Wikidata entity data, byte ranges for selected GPU records, and individually reviewed TechAPI fields. A plan can name up to ten candidate references, with up to 50 product and component records across the run. A reviewed family link can add family descriptions. Configuration facts require a compatible configuration or checked retail match. A GPU match contributes separate component facts with citations. The GPU subsystem power range is kept at component scope.

Keep plans, caches, and reports under the ignored `backend/data/pilot/multi-source-integration/` directory. A plan uses `candidates` in `source_id:external_record_key` form, optional `base_manifest` and `reference_records` for reviewed local evidence, explicit public `requests`, and optional `family_links` and `indian_family_evidence`. Requests pin GitHub revisions, identify Wikidata entities by QID, and supply explicit byte ranges for GPU rows and their citations.

```powershell
$pilot = 'backend/data/pilot/multi-source-integration'
python -B -m backend.normalization.ingestion_cli "$pilot/plan.json" --fusion --capture-cache "$pilot/cache.json"
python -B -m backend.normalization.ingestion_cli "$pilot/plan.json" --fusion --cache "$pilot/cache.json"
```

Capture uses allowlisted HTTPS hosts, validates redirect targets before following them, and limits response size, timeout, and retries. GPU responses must honor the requested byte ranges. Replay uses the cache offline, including its original retrieval timestamps. Reports retain field-level lineage, rights and attribution, missing fields, quarantine, and capability decisions. The LineageOS and TechAPI source licences carry separate share-alike obligations. A mixed adapted export requires a licence decision. This staging path has no database writer.

Step 6I adds objective questionnaire utility for external laptops and phones, with separate configuration and family-stage evidence. Run the offline audit with `python -B tests/audit_step6i.py` against the existing integration cache and questionnaire reports. It saves coverage, feature contributions and source citations under the ignored `backend/data/pilot/objective-feature-engineering/` directory. [Objective feature rules and weight allocation](docs/step-6i-objective-features.md)

Step 6J stages a bounded sample of Blender Open Data and MLCommons Mobile Inference results. Replay the saved sample against the ten existing candidates with `python -B tests/audit_step6j.py`. [Benchmark sources, matching decisions and coverage](docs/step-6j-benchmark-pilot.md)

Step 6K previews reviewed external catalogue records with `python -B -m backend.normalization.external_ingestion_cli`. A write requires a separate staging or activation flag and an explicit target database. The mapping preview reads the existing manifest and cache without opening a database connection. [Persistence contract, command and pilot readiness](docs/step-6k-external-ingestion.md)

```powershell
python -B -m unittest discover -s tests -p test_ingestion_step6c.py -v
python -B -m unittest discover -s tests -p test_ingestion_step6e.py -v
python -B -m unittest discover -s tests -p test_catalog_migration.py -v
python -B -m unittest discover -s tests -p test_repositories_step3.py -v
```

## Stage 6C private synthetic website preview

Stage 6C completes the default-off loopback-only synthetic website integration (`TECHWISEE_COLLECTOR_PRICING=synthetic_preview`) using the memory-backed catalogue and disposable Stage 5B SQLite cache. Normal public routes remain unchanged when the flag is `off` (default).

- `GET /api/diagnostic/collector/preview` (loopback-only) serves reviewed synthetic fixture products with allowlisted `collector_price` DTOs (`fresh`, `stale_usable`, `expired`, `out_of_stock`, `unavailable`, `refresh` pending, `price_movement`, `purchase_link: null`, `strict_budget_eligible: false`).
- Frontend `static/js/state.js`, `app.js`, `product_card.js`, `product_modal.js`, `compare.js`, and `results.js` render synthetic preview banners, decimal INR formatting, provisional timestamps, and stale-response cancellation tokens (`activeModalRequestToken`, `activeCompareToken`).
- Run offline validation: `python -B tests/run_offline.py -v` (with `PYTHONPATH=.venv/step6-verified-deps` if PyYAML is in the local dependency folder).

## Stage 6D engineering checkpoint & feature freeze

Core UI and application feature development is frozen ahead of Stage 7A real-world data acquisition.

- **Centralized product title formatting:** `format_product_title()` ([backend/data/compat.py](backend/data/compat.py)) and `formatProductTitle()` / `getProductTitle()` ([static/js/state.js](static/js/state.js)) prevent duplicated leading brand names across all serialized API payloads, synthetic collector previews, and UI surfaces while preserving canonical records and Step 4C seed checksums.
- **UI refinements:** Removed the black Personalized Buying Verdict box from the comparison page ([static/js/pages/compare.js](static/js/pages/compare.js)), converted Find My Match category selection to a compact text-only grid ([static/js/pages/find_match.js](static/js/pages/find_match.js)), and removed `Explore` from the top navigation bar ([static/js/app.js](static/js/app.js)) while retaining the underlying category browsing page and homepage Explore Categories section.
- **Verification:** TechWisee offline suite (`284` tests run, `7` live PostgreSQL tests skipped, `0` failures/errors) and independent collector offline suite (`172` tests run, `0` failures/errors).

