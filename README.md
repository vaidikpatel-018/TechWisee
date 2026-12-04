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
- **Future PostgreSQL Integration Strategy (Step 4)**: Engine modules contain zero SQL/ORM dependencies. Step 4 can introduce PostgreSQL implementations of `ProductRepository`, `OfferRepository`, and `PriceHistoryRepository` targeting variant-aware tables (explicit `product_id`, `family_id`, `manufacturer_model`, JSONB/normalized `objective_specs`, separated `evaluations`, field provenance, indexed `(product_id, retailer, last_verified)` offers, and time-indexed price history) plus indexed text/trigram search (`ProductRepository` extension) before claiming production DB scale.

## Project Structure

```text
techwise/
├── app.py                             # create_app() Flask factory, DI container & REST API
├── requirements.txt                   # Python dependencies
├── README.md                          # Project & architecture documentation
├── backend/
│   ├── categories/
│   │   ├── registry.py                # 12 category schemas, adaptive questionnaires, weights
│   │   └── spec_schemas.py            # Canonical category field definitions & validation rules
│   ├── data/
│   │   ├── catalog.py                 # Canonical 126 demo product records & migration audit
│   │   ├── catalog_migration.py       # Objective spec / capability / evaluation builders
│   │   ├── compat.py                  # Isolated derived `specs` adapter & feature accessors
│   │   ├── price_history.py           # Demo historical monthly curves & quarantine records
│   │   └── price_radar.py             # Demo exact-variant offers & quarantined variant conflicts
│   ├── normalization/                 # Step 2A spreadsheet/pilot normalization pipeline
│   ├── repositories/
│   │   ├── exceptions.py              # RepositoryError, InvalidRepositoryQueryError, DataSourceUnavailableError
│   │   ├── interfaces.py              # ProductRepository, OfferRepository, PriceHistoryRepository Protocols
│   │   ├── in_memory.py               # Indexed, deep-copied in-memory repository implementations
│   │   └── provider.py                # RepositoryContainer, override_repositories, resolve_repositories
│   └── engine/
│       ├── budget_policy.py           # Adaptive tolerance & stale/verified price resolution
│       ├── comparator.py              # Side-by-side comparison & verdict engine
│       ├── constraints.py             # Capability-aware hard constraint filtering
│       ├── discoveries.py             # Today's Tech Discoveries curation engine
│       ├── explanations.py            # Grounded, jargon-free buyer reasons & caveats
│       ├── price_radar.py             # Price Radar enrichment & highlight aggregation
│       ├── price_timing.py            # Best Time to Buy historical & seasonal analysis
│       ├── profiler.py                # User Tech Profile synthesis
│       ├── recommender.py             # Step 2C recommendation orchestrator
│       ├── search.py                  # Exact/partial/fuzzy catalog search
│       └── utility_model.py           # Domain-anchored diminishing-returns utility & coverage scoring
├── templates/index.html               # SPA entry shell
├── static/                            # CSS, images, modular ES6 frontend (state, api, pages, components)
└── tests/
    ├── step2b_baseline_fixtures.py    # Frozen Step 2B vs Step 2C baseline parity fixtures
    ├── step3_parity_fixtures.py       # Pre-Step-3 engine & API baseline parity fixtures
    ├── test_catalog_migration.py      # Canonical data, sentinel removal & baseline parity tests
    ├── test_engine.py                 # API endpoints, comparison, search, Radar, quarantine tests
    ├── test_normalization.py          # Category schema & XLSX normalization tests
    ├── test_recommender_step2c.py     # Step 2C utility, tolerance, stale offer, capability & UI tests
    └── test_repositories_step3.py     # Step 3 repository contracts, batch, DI, error & parity tests
```

## Running Locally

1. Ensure Python 3.10+ is installed along with the packages in `requirements.txt`:
   ```bash
   pip install -r requirements.txt
   ```
2. Run the application:
   ```bash
   python app.py
   ```
3. Open `http://127.0.0.1:5000` in your browser.

## Running Tests & Parity Verification

Run the complete automated test suite (including schema normalization, migration integrity, Step 2C scoring evaluation, repository contract tests, DI isolation, and Step 3 API/engine parity tests):

```bash
python -m unittest discover -s tests -v
```

> **Transparency Note**: All built-in catalogue products, specifications, reference prices (`demo_reference` / `importer_estimate`), historical monthly price series, illustrative ratings, and retailer Price Radar offers are **unverified illustrative demonstration data** (`is_demo: true`, `data_origin: "demo"`, placeholder `example.com` URLs). Nothing in the built-in demonstration dataset is claimed to be independently verified live retail or manufacturer-audited data. The recommendation engine uses deterministic category weights, domain-anchored diminishing-returns curves, and explicit specification coverage adjustments rather than a trained machine learning model.
